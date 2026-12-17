"""Keyless one-shot test. Never connect to a persistent database or a paid provider."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from daily_snapshots import current_session_day, run_one
from nba_availability import fetch_report
from service import build_football_snapshot
from storage import LocalSnapshotStore
from time_utils import TAIPEI
from v4_members import member_data, guest_data


def verify(path, day, sport, builder=None):
    store = LocalSnapshotStore(str(path))
    result = run_one(store, sport, day, builder=builder)
    reopened = LocalSnapshotStore(str(path))
    saved, _ = reopened.get_member_snapshot(sport, day.isoformat())
    if result["status"] == "no_events" and saved is None:
        return {"status": "no_events", "events": 0, "readback": "not_exercised"}
    if result["status"] != "saved" or not saved:
        raise RuntimeError("missing snapshot")
    row = dict(sport=sport, date_key=day.isoformat(), automatic_payload=saved)
    public = guest_data(member_data([row], datetime.now(TAIPEI)))
    target = (day + timedelta(days=1)).isoformat()
    if (len(public["games"]) != result["events"] or not public["games"]
            or any(g["day"] != target for g in public["games"])):
        raise RuntimeError("inconsistent guest schedule")
    if run_one(reopened, sport, day, builder=builder)["status"] != "existing_preserved":
        raise RuntimeError("duplicate write")
    return {"status": "saved", "events": result["events"], "models": result["models"],
            "readback": "ok", "repeat": "preserved"}


def main():
    if any(os.getenv(name) for name in ("API_FOOTBALL_KEY", "ODDS_API_KEY", "THE_ODDS_API_KEY",
                                         "SUPABASE_URL", "SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY")):
        raise SystemExit("Run only without secrets")
    day = current_session_day(datetime.now(TAIPEI))
    report = {"key": day.isoformat(), "site": "isolated SQLite", "private_apis": "not_checked"}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "test.sqlite"
        injury = fetch_report()
        report["nba_injury"] = "parsed" if injury and injury[3] else "unconfirmed"
        with patch("service.fetch_report", return_value=injury):
            for sport in ("nba", "mlb", "football"):
                try:
                    builder = None
                    if sport == "football":
                        builder = lambda d: build_football_snapshot(d, espn_only=True, skip_odds=True)
                    report[sport] = verify(path, day, sport, builder)
                except Exception:
                    report[sport] = {"status": "failed"}
    print(json.dumps(report))
    return int(any(report[s]["status"] == "failed" for s in ("nba", "mlb", "football")))


if __name__ == "__main__":
    raise SystemExit(main())
