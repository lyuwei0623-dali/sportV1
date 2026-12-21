"""One bounded maintenance pass. Writes and metered odds are independently opt-in."""
import argparse
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import urlopen

from providers import (ESPN_SOCCER_LEAGUES, FOOTBALL_LEAGUES, HTTP_TIMEOUT, ODDS_URL,
                       ProviderError, fetch_final_results)
from service import fetch_session_results
from snapshot_coverage import coverage
from storage import StorageError, SupabaseSnapshotStore, create_store
from time_utils import TAIPEI, SESSION_POLICY, filter_snapshot_window, parse_time, session_day_matches
from v4_pipeline import plan_refresh, preview_refresh, preview_results, quota_summary, supported_final


def utc():
    return datetime.now(timezone.utc)


def _odds(key, league=None):
    # No generic retries on a metered operation; never log URLs, responses or exceptions.
    params = {"apiKey": key}
    url = "https://api.the-odds-api.com/v4/sports/"
    if league:
        code = {"NBA": "basketball_nba", "MLB": "baseball_mlb"}.get(league)
        url = ODDS_URL.format(sport=code or FOOTBALL_LEAGUES[league][0])
        params.update(regions="us" if league == "NBA" else "eu",
                      markets="h2h,spreads,totals", dateFormat="iso", oddsFormat="decimal")
    with urlopen(url + "?" + urlencode(params), timeout=HTTP_TIMEOUT) as response:
        credit = quota_summary(dict(response.headers)).get("x-requests-remaining")
        data = json.load(response) if league else []
        if not isinstance(data, list):
            raise ValueError("invalid odds batch")
        return credit, data


class Budget:
    """Single serial job, cost capped across all leagues and dates, no guessed balance."""
    def __init__(self, key, cap, reserve):
        if not 0 <= cap <= 24 or reserve < 0:
            raise ValueError("invalid limits")
        self.key, self.cap, self.reserve = key, cap, reserve
        self.remaining = None
        self.batches = {}
        self.failed = False

    def fetch(self, league):
        if league in self.batches:
            return self.batches[league]
        if not self.key or self.failed or self.cap < 3:
            return []
        try:
            if self.remaining is None:
                self.remaining, _ = _odds(self.key)
            if self.remaining is None:
                self.failed = True
                return []
            if self.remaining < self.reserve + 3:
                return []
            self.cap -= 3
            balance, batch = _odds(self.key, league)
            self.batches[league] = batch
            if balance is None:
                self.failed = True
            else:
                self.remaining = min(self.remaining - 3, balance)
            return batch
        except Exception:
            self.failed = True
            return []


def _commit(store, row, changes):
    # Compare both timestamps in the same PATCH. A later manual edit must win.
    filters = {"sport": "eq." + row["sport"], "date_key": "eq." + row["date_key"], "select": "sport"}
    for name in ("automatic_at", "published_at"):
        stamp = row[name]
        if not parse_time(stamp) and (stamp is not None or row.get(name.replace("_at", "_payload"))):
            raise StorageError("快照缺少版本時間", code="STORAGE_CONFLICT")
        filters[name] = "eq." + stamp if stamp else "is.null"
    rows = store._request("PATCH", "/" + store.TABLE, params=filters, body=changes,
                          headers={"Prefer": "return=representation"})
    if not isinstance(rows, list) or len(rows) != 1:
        raise StorageError("版本已變更，未重試", code="STORAGE_CONFLICT")


def _football_finals(pending, key):
    """Keep ESPN leagues and API-Football independent. Only use exact stored IDs."""
    batches = {}
    unknown = 0
    for event in pending:
        if event.get("sport") != "football" or not session_day_matches(event["kickoff"], key):
            continue
        ident, league = event["event_id"], event.get("league")
        code = ESPN_SOCCER_LEAGUES.get(league)
        if code and ident.startswith(f"football:espn:{code}:"):
            batches.setdefault(league, set()).add(ident)
        elif ident.startswith("football:") and ident.removeprefix("football:").isdigit():
            batches.setdefault(None, set()).add(ident)
        else:
            unknown += 1
    results = {}
    failures = int(unknown > 0)
    for league, ids in batches.items():
        try:
            day = key + timedelta(days=1)
            if league is None:
                batch = fetch_final_results("football", day, api_only=True)
            else:
                batch = fetch_final_results("football", day, public_league=league)
        except (ProviderError, TypeError, ValueError, AttributeError, KeyError):
            failures += 1
            continue
        results.update({ident: batch[ident] for ident in ids if ident in batch})
    return results, failures


def maintenance_audit(snap, key, now):
    """Count the selected release only. Never count a preview as persisted."""
    rows = filter_snapshot_window(snap)["events"]
    counts = coverage(snap["sport"], key, rows)
    started = [item for item in rows if parse_time(item["event"]["kickoff"]) < now]
    confirmed = sum(supported_final(snap["sport"], item.get("settlement")) for item in started)
    return dict(counts, stored_finals=confirmed, started_unconfirmed=len(started) - confirmed)


def maintain(store, sport, key, budget, *, write=False, clock=utc, audit=False, catchup=False):
    row = store._row(sport, key.isoformat())
    if not row:
        return {"state": "empty"}
    if row["sport"] != sport or row["date_key"] != key.isoformat():
        raise ValueError("snapshot mismatch")
    versions = {}
    for name in ("automatic", "published"):
        snap = row.get(name + "_payload")
        if not snap or snap.get("date_policy") != SESSION_POLICY:
            continue
        if snap.get("sport") != sport or snap.get("date_key") != key.isoformat():
            raise ValueError("snapshot mismatch")
        versions[name] = snap
    now = clock()
    changes, report = {}, {"state": "unchanged"}
    visible = "published" if row.get("published_payload") is not None else "automatic"
    if audit:
        if visible in versions:
            report["before"] = maintenance_audit(versions[visible], key, now)
        else:
            report["coverage_unavailable"] = True
    if catchup:
        budget = None
    pending = [item["event"] for snap in versions.values() for item in snap["events"]
               if not item.get("settlement") and session_day_matches(item["event"].get("kickoff"), key)
               and parse_time(item["event"]["kickoff"]) < now]
    if sport == "football":
        if catchup:
            # Older passes must not spend additional credits or guess provider IDs.
            public = [e for e in pending if str(e.get("event_id")).startswith("football:espn:")]
            report["non_public_deferred"] = len({e["event_id"] for e in pending} -
                                                {e["event_id"] for e in public})
            pending = public
        results, failures = _football_finals(pending, key)
        if failures:
            report["failed_sources"] = failures
    else:
        results = fetch_session_results(sport, key) if pending else {}
    refresh_ids = set()
    for name, snap in versions.items():
        refreshed = added = 0
        if name == "automatic" and not row.get("published_payload") and budget:
            plan = plan_refresh(snap, clock(), 24)
            batches = {league: budget.fetch(league) for league in plan}
            if batches:
                snap, refreshed = preview_refresh(snap, batches, clock(), 24)
                if refreshed:
                    snap["revision_id"] = uuid.uuid4().hex
                    old = {i["event"]["event_id"]: i.get("captured_at")
                           for i in row["automatic_payload"]["events"]}
                    refresh_ids = {i["event"]["kickoff"] for i in snap["events"]
                                   if i.get("captured_at") != old.get(i["event"]["event_id"])}
                    report["refreshed"] = refreshed
        if results:
            snap, added = preview_results(snap, results, clock())
        if added or refreshed:
            changes[name + "_payload"] = snap
            report[name + "_settled"] = added
    if changes:
        report["state"] = "preview"
        if write:
            stamp = clock()
            if any(parse_time(start) <= stamp for start in refresh_ids):
                raise ValueError("kickoff lock")
            for field in list(changes):
                changes[field.replace("_payload", "_at")] = stamp.isoformat()
            _commit(store, row, changes)
            report["state"] = "saved"
    if audit and visible + "_payload" in changes:
        field = "after_commit" if write else "preview_only"
        report[field] = maintenance_audit(changes[visible + "_payload"], key, clock())
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", action="store_true")
    parser.add_argument("--odds-cap", type=int, default=0)
    parser.add_argument("--reserve", type=int, default=100)
    args = parser.parse_args()
    if args.commit and os.getenv("V4_WRITE_ENABLED") != "1":
        return 2
    try:
        if not os.getenv("SUPABASE_URL"):
            return 2
        store, _ = create_store()
        if not isinstance(store, SupabaseSnapshotStore):
            return 2
        store.check_read_access()
        budget = Budget(os.getenv("THE_ODDS_API_KEY") or os.getenv("ODDS_API_KEY"),
                        args.odds_cap, args.reserve)
    except Exception:
        print("configuration_unavailable")
        return 1
    today, failed = utc().astimezone(TAIPEI).date(), False
    # Current game day, tomorrow, yesterday, then two older public-only passes.
    # Keep priority on the normal three dates if the runner is delayed.
    for offset in (1, 0, 2, 3, 4):
        key = today - timedelta(days=offset)
        for sport in ("nba", "football", "mlb"):
            try:
                report = maintain(store, sport, key, budget if args.odds_cap else None,
                                  write=args.commit, audit=True, catchup=offset > 2)
                if report.get("failed_sources"):
                    failed = True
            except Exception:
                report, failed = {"state": "failed"}, True
            print(json.dumps(dict(report, sport=sport, query_day=key.isoformat(),
                                  game_day=(key + timedelta(days=1)).isoformat())))
    print(json.dumps({"remaining": budget.remaining, "quota_unavailable": budget.failed,
                      "batches": len(budget.batches)}))
    return int(failed or budget.failed or (args.odds_cap > 0 and not budget.key))


if __name__ == "__main__":
    raise SystemExit(main())
