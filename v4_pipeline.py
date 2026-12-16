"""V4 offline staging. No DB handle, credential, scheduler or publishing side effects."""
from copy import deepcopy
from dataclasses import asdict
from datetime import timedelta

from forecasting import probability_recommendations
from providers import market_for_event
from models import Event
from service import _projection_from_saved_payload, settle_snapshot
from time_utils import parse_time, filter_snapshot_window, SESSION_POLICY


def quota_summary(headers):
    """Discard arbitrary metadata. Missing usage is unknown, never unlimited."""
    keys = {"x-requests-remaining", "x-requests-used", "x-requests-last",
            "x-ratelimit-requests-remaining"}
    return {k.lower(): int(v) for k, v in headers.items()
            if k.lower() in keys and str(v).isascii() and str(v).isdigit() and len(str(v)) <= 12}


def plan_refresh(snapshot, now, remaining, reserve=0):
    """One region × three markets per active league. Budget is supplied, not inferred."""
    if snapshot.get("date_policy") != SESSION_POLICY or snapshot.get("release_type") == "manual_calibrated":
        return {}
    if remaining is None:
        return {}
    if now.tzinfo is None or any(type(n) is not int or n < 0 for n in (remaining, reserve)):
        raise ValueError("需要含時區時間和非負額度")
    plan = {}
    for item in filter_snapshot_window(snapshot)["events"]:
        event = item["event"]
        start = parse_time(event["kickoff"])
        if (event["sport"] != snapshot["sport"] or not item.get("projection")
                or "manual_calibration" in item
                or event.get("metadata", {}).get("status") not in (
                    None, "NS", "Scheduled", "Preview", "Pre-Game", "Warmup", "STATUS_SCHEDULED")
                or item.get("settlement") or start <= now or item.get("capture_schema") != 3):
            continue
        capture = parse_time(item.get("captured_at"))
        if not capture or capture > now:
            continue
        lines = item.get("market") or {}
        missing = any(lines.get(k) is None for k in ("spread_line", "total_line"))
        # Only request missing lines, or a newer batch in the last hour.
        if missing or (start - now <= timedelta(hours=1) and now - capture >= timedelta(minutes=10)):
            plan.setdefault(event["league"], []).append(event["event_id"])
    limit = max(0, (remaining - reserve) // 3)
    return dict(list(plan.items())[:limit])


def preview_refresh(snapshot, batches, now, remaining, reserve=0):
    """Stage a new automatic revision in memory; never mutate a published snapshot."""
    if snapshot.get("date_policy") != SESSION_POLICY or snapshot.get("release_type") == "manual_calibrated":
        raise ValueError("只接受新版自動快照")
    updated = filter_snapshot_window(snapshot)
    plan = plan_refresh(snapshot, now, remaining, reserve)
    changed = 0
    for item in updated["events"]:
        e = item["event"]
        if e["event_id"] not in plan.get(e["league"], []) or e["sport"] != snapshot["sport"]:
            continue
        market = market_for_event(Event(**e), batches.get(e["league"], []), now=now)
        if not market or market.spread_line is None or market.total_line is None:
            continue
        previous = item.get("market") or {}
        times = market.market_updated_at
        if any(not parse_time(t) or not timedelta(0) <= now - parse_time(t) <= timedelta(minutes=30)
               for t in times.values()):
            continue
        if previous.get("provider_event_id") and previous["provider_event_id"] != market.provider_event_id:
            continue
        if previous and not previous.get("market_updated_at"):
            continue
        if any(k not in times or not parse_time(stamp) or parse_time(times[k]) < parse_time(stamp)
               for k, stamp in previous.get("market_updated_at", {}).items()):
            continue
        if previous == asdict(market):
            continue
        projection = _projection_from_saved_payload(item["projection"])
        picks = probability_recommendations(projection, market, sport=e["sport"])
        history = list(item.get("prediction_history") or [])
        fields = ("captured_at", "market", "projection", "recommendations", "model_version")
        def revision():
            entry = {key: deepcopy(item.get(key)) for key in fields}
            if "nba_availability" in item.get("model_inputs", {}):
                entry["nba_availability"] = deepcopy(item["model_inputs"]["nba_availability"])
            return entry
        if not history:
            history.append(revision())
        item.update(market=asdict(market), captured_at=now.isoformat(),
                    recommendations=[asdict(p) for p in picks])
        history.append(revision())
        item["prediction_history"] = history[:1] + history[1:][-29:]
        changed += 1
    return updated, changed


def supported_final(sport, result):
    """One admission rule for result staging and the shared public score cache."""
    return (isinstance(result, dict) and result.get("status") == "final"
            and all(type(result.get(k)) is int and result[k] >= 0
                    for k in ("home_score", "away_score"))
            and (sport == "football" or result["home_score"] != result["away_score"])
            and not result.get("unsupported_rules"))


def preview_results(snapshot, results, now):
    """Process verified provider finals only, one version at a time, without a write."""
    if now.tzinfo is None:
        raise ValueError("時間必須有時區")
    current = filter_snapshot_window(snapshot)
    matching = {}
    for item in current["events"]:
        event = item["event"]
        result = results.get(event["event_id"])
        if (event["sport"] == current["sport"] and parse_time(event["kickoff"]) < now
                and supported_final(current["sport"], result) and not item.get("settlement")):
            matching[event["event_id"]] = result
    if not matching:
        return current, 0
    settled, _ = settle_snapshot(current, results=matching)
    # Never silently re-grade a previously settled game using a newer algorithm.
    for before, after in zip(current["events"], settled["events"]):
        if before.get("settlement") and before["settlement"] != after.get("settlement"):
            raise ValueError("既有結算與目前規則不一致；需人工核對")
    added = sum(i["event"]["event_id"] in matching and
                (i.get("settlement") or {}).get("status") == "final" for i in settled["events"])
    if not added:
        return current, 0
    settled["settled_at"] = now.isoformat()
    return settled, added
