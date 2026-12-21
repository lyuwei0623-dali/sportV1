"""Durable daily publication; no Streamlit session or public payload logging."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os

from providers import NoEventsError, ProviderError
from snapshot_coverage import coverage
from service import build_mlb_snapshot, build_nba_snapshot, build_football_snapshot, save_snapshot
from storage import create_store, SupabaseSnapshotStore, StorageError, STORAGE_CODES
from time_utils import TAIPEI, parse_time

BUILDERS = {"mlb": build_mlb_snapshot, "nba": build_nba_snapshot,
            "football": build_football_snapshot}


def current_session_day(now: datetime):
    """Noon publication key; delayed overnight runs still query that key's next day."""
    if now.tzinfo is None:
        raise ValueError("Timezone required")
    return (now.astimezone(TAIPEI) - timedelta(hours=12)).date()


def run_one(store, sport, day, *, builder=None):
    # Never invoke publish_automatic: that operation replaces the manual release.
    existing, _ = store.get_member_snapshot(sport, day.isoformat())
    if existing is not None:
        return {"status": "existing_preserved", "events": len(existing.get("events", [])),
                "coverage": coverage(sport, day, existing.get("events", []))}
    try:
        kwargs = {"history_store": store} if not builder and sport == "nba" else {}
        snapshot = (builder or BUILDERS[sport])(day, **kwargs)
    except NoEventsError:
        return {"status": "no_events", "events": 0}
    if snapshot.sport != sport or snapshot.date_key != day.isoformat():
        raise ProviderError("快照運動／日期不符，停止保存")
    generated = parse_time(snapshot.generated_at)
    if generated is None or current_session_day(generated) != day:
        raise ProviderError("已跨越中午排程邊界，取消舊日期任務")
    # Recheck inside save_snapshot, then use the store's compare-and-swap to
    # reject a simultaneous administrator / other scheduler write.
    save_snapshot(store, snapshot, only_if_absent=True)
    # Saving automatic makes it member-visible when no manual release exists.
    late = sum(not item.projection and parse_time(item.event.kickoff) is not None
               and parse_time(item.event.kickoff) <= generated for item in snapshot.events)
    noon = datetime.combine(day, datetime.min.time(), tzinfo=TAIPEI) + timedelta(hours=12)
    return {"status": "saved", "events": len(snapshot.events), "late_unmodeled": late,
            "coverage": coverage(sport, day, snapshot.as_dict()["events"], generated=snapshot.generated_at),
            "minutes_from_noon": int((generated - noon).total_seconds() // 60),
            "models": sum(item.projection is not None for item in snapshot.events),
            "generated_at": snapshot.generated_at}


def _ahead(store, sport, phase):
    """A distinct public-only pass; report independently without retrying writes."""
    from early_snapshots import run_early
    try:
        extra = run_early(store, sport, phase)
        return {key: extra[key] for key in
                ("date_key", "status", "events", "models", "coverage") if key in extra}
    except StorageError as exc:
        return dict(status="failed", code=exc.code if exc.code in STORAGE_CODES else "STORAGE_UNKNOWN")
    except ProviderError:
        return dict(status="failed", code="PROVIDER_UNAVAILABLE")
    except Exception:
        return dict(status="failed", code="UNEXPECTED_ERROR")


def main(argv=None):
    parser = argparse.ArgumentParser(description="台灣中午賽前快照（僅新增，不覆蓋）")
    parser.add_argument("--sport", required=True, choices=tuple(BUILDERS))
    parser.add_argument("--phase", choices=("legacy", "schedule", "early", "recover"), default="legacy")
    args = parser.parse_args(argv)
    day = current_session_day(datetime.now(timezone.utc))
    report = {"sport": args.sport, "date_key": day.isoformat()}
    ahead = {}
    staged = os.getenv("V4_EARLY_SNAPSHOTS") == "1" and args.phase != "legacy"
    if args.phase in ("schedule", "early") and not staged:
        print(json.dumps({**report, "phase": args.phase, "status": "disabled"}, ensure_ascii=False))
        return 0
    if staged:
        from early_snapshots import phase_day, run_early
        observed = datetime.now(timezone.utc)
        # A delayed 09:13 invocation must not become a no-op after noon.
        # Continue only for the current noon key, never replay a stale forecast.
        if args.phase == "early" and phase_day("early", observed) is None:
            args.phase = "recover"
        target = phase_day(args.phase, observed)
        if target is None:
            print(json.dumps({"sport": args.sport, "phase": args.phase, "status": "missed_slot"}, ensure_ascii=False))
            return 0
        report.update(phase=args.phase, date_key=target.isoformat())
    try:
        store, _ = create_store()
        if not isinstance(store, SupabaseSnapshotStore):
            raise StorageError("排程必須使用永久資料庫", code="STORAGE_CONFIG")
        store.check_read_access()
        football_clock = (args.sport == "football" and os.getenv("SNAPSHOT_CRON")
                          and os.getenv("V4_EARLY_SNAPSHOTS") != "0")
        if football_clock:
            from early_snapshots import run_early
            prior = store.get_automatic_snapshot("football", day.isoformat()) if not staged else None
            if prior and prior.get("public_scout"):
                staged = True
                args.phase = "recover"
        try:
            report.update(run_early(store, args.sport, args.phase) if staged else run_one(store, args.sport, day))
        except ProviderError:
            # A different date's public schedule may still be available.
            report.update(status="failed", code="PROVIDER_UNAVAILABLE")
        if football_clock:
            ahead = _ahead(store, "football", "scout")
        elif (args.sport in ("nba", "mlb") and staged and args.phase == "recover"
              and os.getenv("SNAPSHOT_CRON") and phase_day("schedule", observed) is not None):
            # If yesterday's evening job was skipped or late, use the overnight
            # recovery slot to seed tomorrow's slate without any metered reads.
            ahead = _ahead(store, args.sport, "schedule")
        if ahead:
            report[args.sport + "_ahead"] = ahead
    except StorageError as exc:
        report.update(status="failed", code=exc.code if exc.code in STORAGE_CODES else "STORAGE_UNKNOWN")
    except ProviderError:
        report.update(status="failed", code="PROVIDER_UNAVAILABLE")
    except Exception:
        # Never print exception text, tracebacks, secrets or original payloads.
        report.update(status="failed", code="UNEXPECTED_ERROR")
    print(json.dumps(report, ensure_ascii=False))
    return int(report["status"] == "failed" or ahead.get("status") == "failed")


if __name__ == "__main__":
    raise SystemExit(main())
