import io
import json
import os
from copy import deepcopy
from datetime import date, datetime, timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

import daily_snapshots
import early_snapshots
import snapshot_rescue
import v4_jobs
from models import DailySnapshot
from snapshot_coverage import coverage
from storage import StorageError, SupabaseSnapshotStore
from time_utils import SESSION_POLICY, parse_time
from v4_acceptance import coverage as admin_coverage
from v4_members import member_data


KEY = date(2030, 11, 13)
NOW = parse_time("2030-11-14T02:10:00Z")


def fixture(sport="nba"):
    event = dict(sport=sport, event_id="nba:7", league="NBA", home="A", away="B",
                 kickoff="2030-11-13T20:00:00Z")
    item = dict(event=event, captured_at="2030-11-13T08:00Z", capture_schema=3,
                projection=dict(home_expected=112, away_expected=110), recommendations=[])
    return dict(sport=sport, date_key=KEY.isoformat(), date_policy=SESSION_POLICY, events=[item])


class Operations(TestCase):
    def setUp(self):
        self.db = Mock(spec=SupabaseSnapshotStore)
        self.db.TABLE = "mock"
        self.db._request.return_value = [{"sport": "nba"}]
        self.db._row.return_value = dict(sport="nba", date_key=KEY.isoformat(), published_payload=None,
                                         automatic_payload=fixture(), automatic_at="2030-11-13T08:00Z",
                                         published_at=None)

    def test_preflight_retries_only_twice_then_stops(self):
        self.db.check_read_access.side_effect = StorageError("private", code="STORAGE_NETWORK")
        state = {}
        with patch("snapshot_rescue.run_one") as run:
            for minute in (0, 1, 3, 4, 12, 13, 14, 15):
                snapshot_rescue.check(parse_time("2030-11-13T04:08Z") + timedelta(minutes=minute),
                                      state, lambda: (self.db, ""))
            run.assert_not_called()
        self.assertEqual(self.db.check_read_access.call_count, 3)
        self.assertNotIn("private", str(state))

    def test_recovery_success_does_not_replay_writes(self):
        self.db.check_read_access.side_effect = [StorageError("x", code="STORAGE_TIMEOUT"), None]
        state = {}
        with patch.dict(os.environ, V4_EARLY_SNAPSHOTS="0"), patch(
                "snapshot_rescue.run_one", side_effect=StorageError("private", code="STORAGE_TIMEOUT")) as run:
            for minute in (0, 2, 3, 15):
                snapshot_rescue.check(parse_time("2030-11-13T04:08Z") + timedelta(minutes=minute),
                                      state, lambda: (self.db, ""))
            self.assertEqual(run.call_count, 3)  # once per sport
        self.assertNotIn("retry_at", state)

    def test_auth_and_rate_limit_are_not_retried(self):
        for code in ("STORAGE_AUTH", "STORAGE_RATE_LIMIT"):
            self.db.check_read_access.side_effect = StorageError("private", code=code)
            state = {}
            snapshot_rescue.check(parse_time("2030-11-13T04:08Z"), state, lambda: (self.db, ""))
            self.assertNotIn("retry_at", state)

    def test_overnight_recovery_only_seeds_schedule_when_enabled(self):
        for sport in ("nba", "mlb"):
            for enabled in ("0", "1"):
                with patch.dict(os.environ, V4_EARLY_SNAPSHOTS=enabled, SNAPSHOT_CRON="43 12 * * *"), patch(
                        "daily_snapshots.datetime") as clock, patch(
                        "daily_snapshots.create_store", return_value=(self.db,"")), patch(
                        "daily_snapshots.run_one", return_value={"status":"saved"}), patch(
                        "early_snapshots.run_early", return_value={"status":"staged"}) as run, patch(
                        "sys.stdout", new_callable=io.StringIO) as output:
                    clock.now.return_value = parse_time("2030-11-13T17:00Z")
                    self.assertEqual(daily_snapshots.main(["--sport",sport,"--phase","recover"]), 0)
                    if enabled == "1":
                        self.assertEqual([c.args[2] for c in run.call_args_list], ["recover", "schedule"])
                        self.assertIn(sport + "_ahead", json.loads(output.getvalue()))
                    else:
                        run.assert_not_called()

    def test_preserved_public_source_no_paid_source_switch(self):
        snap = fixture("football")
        snap["events"][0]["event"].update(league="英超", event_id="football:espn:eng.1:7",
                                         metadata={"source":"espn"})
        self.db.get_member_snapshot.return_value = (snap,"自動更新推薦｜尚未人工校正")
        self.db.get_automatic_snapshot.return_value = snap
        with patch("early_snapshots.build_football_snapshot", return_value=DailySnapshot(
                "football", KEY.isoformat(), NOW.isoformat(), (), ())) as build:
            early_snapshots.run_early(self.db, "football", "recover", clock=lambda: NOW)
        self.assertTrue(build.call_args.kwargs["espn_only"])
        self.db.save_early_automatic.assert_not_called()

    def test_new_overnight_slot_no_writes_to_legacy_or_published(self):
        stamp = parse_time("2030-11-12T17:00Z")
        with patch("early_snapshots._schedule") as schedule:
            self.db.get_member_snapshot.return_value = (fixture(), "人工校正正式推薦")
            result = early_snapshots.run_early(self.db,"nba","schedule",clock=lambda:stamp)
            self.assertEqual(result["status"], "published_preserved")
            self.db.get_member_snapshot.return_value = (None,"")
            self.db.get_automatic_snapshot.return_value = dict(fixture(),date_policy="legacy")
            result = early_snapshots.run_early(self.db,"nba","schedule",clock=lambda:stamp)
            self.assertEqual(result["status"], "legacy_or_mismatch_preserved")
            schedule.assert_not_called()
            self.db.save_early_automatic.assert_not_called()

    def test_window_priority_dry_run_and_write_guard(self):
        with patch.dict(os.environ, SUPABASE_URL="fixture", V4_WRITE_ENABLED="0"), patch(
                "v4_jobs.create_store",return_value=(self.db,"")), patch("v4_jobs.utc",return_value=NOW), patch(
                "v4_jobs.maintain",return_value={"state":"empty"}) as run, patch(
                "sys.stdout",new_callable=io.StringIO), patch("sys.argv",["v4_jobs.py"]):
            self.assertEqual(v4_jobs.main(),0)
            self.assertEqual(run.call_count,15)
            self.assertTrue(all(not call.kwargs["write"] for call in run.call_args_list))
            slots = [(call.args[2].day,call.kwargs["catchup"]) for call in run.call_args_list[::3]]
            self.assertEqual(slots,[(13,False),(14,False),(12,False),(11,True),(10,True)])
            run.reset_mock()
            with patch("sys.argv",["v4_jobs.py","--commit"]):
                self.assertEqual(v4_jobs.main(),2)
                run.assert_not_called()

    def test_missing_counts_ignore_outside_and_do_not_invent_lines(self):
        item = fixture()["events"][0]
        rows = [dict(item, market=dict(spread_line=0)), dict(item, projection=None),
                dict(item, event=dict(item["event"], kickoff="2030-11-14T16:00Z"))]
        report = coverage("nba", KEY, rows)
        self.assertEqual(report["in_window"], 2)
        self.assertEqual(report["missing"], dict(model=1, spread=0, total=1, both_team_reports=1))
        report = admin_coverage(member_data([self.db._row.return_value], NOW), date(2030,11,14))
        self.assertEqual([report[0][key] for key in ("缺讓分","缺大小","傷停未齊","已開賽待確認")], [1]*4)
        self.assertEqual(report[1]["缺大小"], "—")

    def test_preview_is_not_commit_and_repeated_catchup_is_idempotent(self):
        result = {"nba:7": dict(status="final",home_score=110,away_score=111)}
        original = deepcopy(self.db._row.return_value)
        with patch("v4_jobs.fetch_session_results", return_value=result) as fetch:
            def run(write):
                return v4_jobs.maintain(self.db, "nba", KEY, None, write=write, clock=lambda: NOW,
                                        audit=True, catchup=True)
            preview = run(False)
            self.assertEqual(preview["before"]["stored_finals"], 0)
            self.assertEqual(preview["preview_only"]["stored_finals"], 1)
            self.assertNotIn("after_commit", preview)
            self.db._request.assert_not_called()
            saved = run(True)
            self.assertEqual(saved["after_commit"]["started_unconfirmed"], 0)
            self.assertEqual(self.db._row.return_value, original)
            self.db._row.return_value.update(self.db._request.call_args.kwargs["body"])
            self.assertEqual(run(True)["state"], "unchanged")
            self.assertEqual(fetch.call_count, 2)
            self.db._request.assert_called_once()

    def test_catchup_no_metered_calls_and_no_manual_overwrite(self):
        snap = fixture("football")
        snap["events"][0]["event"].update(league="英超", event_id="football:77")
        self.db._row.return_value.update(sport="football", automatic_payload=snap, published_payload=deepcopy(snap))
        budget = Mock()
        with patch("v4_jobs.fetch_final_results") as fetch:
            report = v4_jobs.maintain(self.db, "football", KEY, budget, clock=lambda: NOW,
                                      audit=True, catchup=True, write=True)
            self.assertEqual(report["non_public_deferred"], 1)
            budget.fetch.assert_not_called()
            fetch.assert_not_called()
            self.db._request.assert_not_called()
