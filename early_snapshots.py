"""Opt-in schedule → early model → pregame gap recovery for the next Taipei day."""
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

from forecasting import probability_recommendations
from models import DailySnapshot, EventAnalysis, Market
from snapshot_coverage import coverage
from providers import NoEventsError, ProviderError, fetch_mlb_events, fetch_nba_events
from service import (build_football_snapshot, build_mlb_snapshot, build_nba_snapshot,
                     fetch_football_session, fetch_session_events, _projection_from_saved_payload)
from time_utils import TAIPEI, SESSION_POLICY, parse_time, session_day_matches

BUILDERS = {"football": build_football_snapshot, "mlb": build_mlb_snapshot, "nba": build_nba_snapshot}
SCHEDULED = {None, "NS", "Scheduled", "Preview", "Pre-Game", "Warmup", "STATUS_SCHEDULED"}
LINES = ("spread_line", "total_line")
RECORD_FIELDS = ("captured_at", "market", "projection", "recommendations", "model_version")
# Never publish right on the boundary: the REST request still needs to finish.
SAVE_MARGIN = timedelta(seconds=30)


def phase_day(phase, now):
    if now.tzinfo is None:
        raise ValueError("需要含時區時間")
    t = now.astimezone(TAIPEI)
    if phase == "scout":
        # The regular noon key still points to yesterday when a run starts overnight.
        # Independently seed tomorrow's European slate before the next noon job.
        if t.hour < 12:
            return t.date()
        return t.date() + timedelta(days=1) if t.hour >= 19 else None
    if phase == "schedule":
        # A delayed evening run can still stage the same slate before morning.
        if t.hour >= 19:
            return t.date() + timedelta(days=1)
        return t.date() if t.hour < 9 else None
    if phase == "early":
        return t.date() if 9 <= t.hour < 12 else None
    if phase == "recover":
        return (t - timedelta(hours=12)).date()
    raise ValueError("未知排程階段")


def _schedule(sport, day):
    return (fetch_football_session(day)[0] if sport == "football"
            else fetch_session_events({"mlb": fetch_mlb_events, "nba": fetch_nba_events}[sport], day))


def _status(event):
    return event.get("metadata", {}).get("status")


def _market_gaps(row):
    return {k for k in LINES if (row.get("market") or {}).get(k) is None}


def _identity(event):
    return (event.get("sport"), event.get("home"), event.get("away"), event.get("league"))


def _football_source(event):
    return event.get("metadata", {}).get("source")


def _record(row):
    record = {k: deepcopy(row.get(k)) for k in RECORD_FIELDS}
    if "nba_availability" in row.get("model_inputs", {}):
        record["nba_availability"] = deepcopy(row["model_inputs"]["nba_availability"])
    return record


def _keep_market(old, incoming):
    """Keep captured markets; add missing lines only from the same matched bookmaker."""
    if not incoming:
        return old
    if not old:
        return incoming
    if (not old.get("provider_event_id") or
            old["provider_event_id"] != incoming.get("provider_event_id") or
            old.get("bookmaker") != incoming.get("bookmaker")):
        return old
    result = deepcopy(old)
    for field in LINES:
        if old.get(field) is not None or incoming.get(field) is None:
            continue
        kind = field.removesuffix("_line")
        stamp = incoming.get("market_updated_at", {}).get(kind)
        if not stamp:
            continue
        result[field] = incoming[field]
        result.setdefault("market_updated_at", {})[kind] = stamp
        result.setdefault("prices", {}).update({
            k: v for k, v in incoming.get("prices", {}).items() if k.startswith(kind + ":")})
        if parse_time(stamp) > (parse_time(result.get("updated_at")) or datetime.min.replace(tzinfo=timezone.utc)):
            result["updated_at"] = stamp
    return result


def _picks(projection, market, sport):
    if not projection:
        return []
    picks = probability_recommendations(_projection_from_saved_payload(projection),
                                       Market(**market) if market else None, sport=sport)
    return [asdict(p) if p.state != "model_reference" else {
        **asdict(p), "state": "unavailable", "selection": "", "side": "",
        "model_probability": None, "market_line": None, "decimal_price": None,
        "expected_return": None, "settlement_probabilities": {}, "reason": "待實際盤口",
    } for p in picks]


def run_early(store, sport, phase, *, clock=None, schedule=None, builder=None):
    """Provider reads are injected in tests; successful revisions use an unpublished-only CAS."""
    clock = clock or (lambda: datetime.now(timezone.utc))
    observed = clock()
    day = phase_day(phase, observed)
    if day is None:
        return {"status": "missed_slot", "phase": phase}
    key = day.isoformat()
    report = {"phase": phase, "date_key": key}
    visible, label = store.get_member_snapshot(sport, key)
    if visible is not None and label != "自動更新推薦｜尚未人工校正":
        return {**report, "status": "published_preserved",
                "coverage": coverage(sport, day, visible.get("events", []))}
    prior = store.get_automatic_snapshot(sport, key)
    if prior and (prior.get("date_policy") != SESSION_POLICY or prior.get("sport") != sport
                  or prior.get("date_key") != key):
        return {**report, "status": "legacy_or_mismatch_preserved"}
    rows = {row["event"]["event_id"]: row for row in (prior or {}).get("events", [])}
    sources = {_football_source(row["event"]) for row in rows.values()} - {None}
    scout = phase == "scout"
    if scout and (sport != "football" or sources - {"espn"}):
        return {**report, "status": "source_preserved"}
    seeded = sport == "football" and bool((prior or {}).get("public_scout"))
    first_market_pass = seeded and not scout and phase != "schedule" and not prior.get("market_pass_at")

    def eligible(e):
        end = parse_time(e.kickoff)
        if not end or end <= observed + SAVE_MARGIN or e.metadata.get("status") not in SCHEDULED:
            return False
        old = rows.get(e.event_id)
        if not old:
            # API-Football and ESPN IDs aren't interchangeable. Keep a stable source
            # for an existing slate rather than appending duplicate fallback fixtures.
            return not (sport == "football" and sources and e.metadata.get("source") not in sources)
        return (_identity(asdict(e)) == _identity(old["event"]) and not old.get("settlement")
                and not old.get("manual_calibration")
                and (parse_time(old["event"]["kickoff"]) or observed) > observed + SAVE_MARGIN
                and (parse_time(old["event"]["kickoff"]) != end or
                     not old.get("projection") or bool(_market_gaps(old))))

    try:
        if phase == "schedule":
            events = (schedule or _schedule)(sport, day)
            candidate = DailySnapshot(sport, key, clock().isoformat(),
                                      tuple(EventAnalysis(e, None, None, ()) for e in events),
                                      ("提前保存來源賽程，尚未計算模型或實際盤口",))
        elif not builder and (scout or seeded or (sport == "football" and sources == {"espn"})):
            candidate = build_football_snapshot(day, select=eligible, espn_only=True,
                                                skip_odds=scout or (seeded and not first_market_pass))
        else:
            options = {}
            if not builder and sport == "nba" and not (prior or {}).get("nba_rotation_batch"):
                options["history_store"] = store
            candidate = (builder or BUILDERS[sport])(day, select=eligible, **options)
    except NoEventsError:
        return {**report, "status": "no_events"}
    now = clock()
    stamp = parse_time(candidate.generated_at)
    if phase_day(phase, now) != day and not (
            phase == "early" and phase_day("recover", now) == day):
        return {**report, "status": "missed_slot"}
    if candidate.sport != sport or candidate.date_key != key or not stamp or not observed.replace(microsecond=0) <= stamp <= now:
        raise ProviderError("預先快照來源的運動、日期或觀測時間不符")
    if not candidate.events:
        return {**report, "status": "no_events"}
    revised = deepcopy(rows)
    deadline = None
    changes = {"new_fixtures": 0, "added_models": 0, "added_markets": 0, "schedule_changes": 0}
    seen = set()
    for fresh in candidate.as_dict()["events"]:
        event = fresh["event"]
        ident = event["event_id"]
        kickoff = parse_time(event["kickoff"])
        if not kickoff or not ident or ident in seen or event.get("sport") != sport or not session_day_matches(kickoff, day):
            raise ProviderError("預先快照賽事識別或日期不符")
        seen.add(ident)
        old = rows.get(ident)
        if old and (_identity(event) != _identity(old["event"]) or old.get("settlement")
                    or old.get("manual_calibration") or (parse_time(old["event"]["kickoff"]) or now) <= now + SAVE_MARGIN):
            continue
        if not old and sport == "football" and sources and _football_source(event) not in sources:
            continue
        schedule_changed = bool(old and (parse_time(old["event"]["kickoff"]) != kickoff
                                         or _status(old["event"]) != _status(event)))
        if phase == "schedule" and old:
            # Evening is only a preview; schedule corrections are verified on the next fetch.
            continue
        cancelled = _status(event) not in SCHEDULED
        # Don't salvage a pre-reschedule market or forecast for a new fixture time.
        base = {} if schedule_changed and (cancelled or parse_time(old["event"]["kickoff"]) != kickoff) else (old or {})
        usable = phase != "schedule" and not cancelled and kickoff > now + SAVE_MARGIN
        projection = base.get("projection") or (fresh.get("projection") if usable else None)
        market = (_keep_market(base.get("market"), fresh.get("market")) if usable and projection
                  else base.get("market"))
        added_model = bool(projection and not base.get("projection"))
        added_market = len(_market_gaps(base) - _market_gaps({"market": market}))
        if old and not (schedule_changed or added_model or added_market):
            continue
        current = deepcopy(old or {})
        current.update(event=event, projection=projection, market=market, schedule_observed_at=now.isoformat(),
                       first_observed_at=(old or {}).get("first_observed_at") or candidate.generated_at)
        if not base:
            if old and old.get("projection"):
                history = deepcopy(old.get("prediction_history") or [_record(old)])
                if history:
                    history[-1].setdefault("kickoff_at_capture", old["event"]["kickoff"])
                current["prediction_history"] = history
            current.update(model_inputs={}, warnings=[], recommendations=[],
                           captured_at=None, capture_schema=None, model_version=None,
                           projection_captured_at=None)
        if added_model:
            current.update(model_inputs=fresh.get("model_inputs") or {}, model_version=candidate.version,
                           projection_captured_at=now.isoformat())
        if old:
            old_kickoff = parse_time(old["event"]["kickoff"])
            deadline = min(deadline, old_kickoff) if deadline else old_kickoff
        if added_model or added_market:
            if not added_model:
                current["projection_captured_at"] = current.get("projection_captured_at") or current.get("captured_at")
            current.update(capture_schema=3, captured_at=now.isoformat(),
                           recommendations=_picks(projection, market, sport))
            history = deepcopy(current.get("prediction_history") or [])
            if not history and old and old.get("captured_at"):
                history.append(_record(old))
            history.append(_record(current))
            current["prediction_history"] = history[:1] + history[1:][-29:]
            deadline = min(deadline, kickoff) if deadline else kickoff
        current["warnings"] = (["開賽時間或狀態有變更，等待可信賽前資料"] if schedule_changed and not projection
                               else ["尚無實際盤口的項目保留空白"] if projection and _market_gaps(current)
                               else ["已先保存賽程，模型資料待補"] if not projection else [])
        revised[ident] = current
        changes["new_fixtures"] += int(old is None)
        changes["added_models"] += int(added_model)
        changes["added_markets"] += added_market
        changes["schedule_changes"] += int(schedule_changed)
    if not any(changes.values()) and not first_market_pass:
        return {**report, "status": "nothing_to_fill", "events": len(rows),
                "coverage": coverage(sport, day, rows.values())}
    payload = {**(prior or {}), "sport": sport, "date_key": key,
               "date_policy": SESSION_POLICY, "version": (prior or {}).get("version") or candidate.version,
               "generated_at": (prior or {}).get("generated_at") or now.isoformat(),
               "last_staged_at": now.isoformat(), "revision_id": uuid4().hex,
               "source_summary": list(dict.fromkeys([*((prior or {}).get("source_summary") or []), *candidate.source_summary])),
               "events": sorted(revised.values(), key=lambda r: (parse_time(r["event"]["kickoff"]),r["event"]["event_id"]))}
    if sport == "nba" and changes["added_models"] and candidate.nba_rotation_batch:
        payload["nba_rotation_batch"] = candidate.nba_rotation_batch
    if scout and (not prior or not any(i.get("projection") for i in rows.values())):
        payload["public_scout"] = True
    if first_market_pass:
        payload["market_pass_at"] = now.isoformat()
    if changes["new_fixtures"] or changes["schedule_changes"]:
        payload.pop("settlement_summary", None)
    payload = json.loads(json.dumps(payload, ensure_ascii=False, allow_nan=False))
    store.save_early_automatic(sport, key, payload, expected=prior,
                               not_after=(deadline - SAVE_MARGIN) if deadline else None)
    return {**report, **changes, "status": "staged", "events": len(revised),
            "coverage": coverage(sport, day, revised.values()),
            "last_staged_at": now.isoformat(),
            "first_kickoff": min(parse_time(r["event"]["kickoff"]) for r in revised.values()).isoformat(),
            "models": sum(bool(r.get("projection")) for r in revised.values()),
            "late_unmodeled": sum(not r.get("projection") and parse_time(r["event"]["kickoff"]) <= now
                                  for r in revised.values())}
