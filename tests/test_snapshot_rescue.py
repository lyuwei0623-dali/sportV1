from datetime import datetime, date
from unittest import TestCase
from unittest.mock import Mock, patch
from pathlib import Path

import snapshot_rescue as rescue
from daily_snapshots import run_one
from models import DailySnapshot, Event, EventAnalysis
from providers import ProviderError
from storage import StorageError, SupabaseSnapshotStore


class Rescue(TestCase):
    def setUp(self):
        self.day = date(2030, 11, 13)
        self.store = Mock(spec=SupabaseSnapshotStore)
        self.store.get_member_snapshot.return_value = (None, "")
        self.store.get_automatic_snapshot.return_value = None
        event = Event("football:1", "football", "2030-11-13T16:15:00Z", "home", "away", "英超")
        self.snapshot = DailySnapshot("football", self.day.isoformat(), "2030-11-13T16:30:00Z",
                                      (EventAnalysis(event, None, None, ()),), ())

    def test_slots_taipei_and_midnight(self):
        for t, expected in [("04:07", None), ("04:08", "12:08"), ("10:07", "12:08"),
                            ("10:08", "18:08"), ("15:59", "18:08"), ("16:00", None)]:
            tick = rescue.due(datetime.fromisoformat("2030-11-13T" + t + "+00:00"))
            self.assertEqual(tick, (self.day, expected) if expected else None)
        with self.assertRaises(ValueError):
            rescue.due(datetime(2030, 11, 13))

    @patch("snapshot_rescue.run_one")
    def test_late_start_is_single_pass_and_each_sport_is_independent(self, run):
        now = datetime.fromisoformat("2030-11-13T19:00:00+08:00")
        run.side_effect = [ProviderError("not exposed"), {"status": "saved"}, {"status": "no_events"}]
        state = {}
        for _ in range(3):
            rescue.check(now, state, lambda: (self.store, ""))
        self.assertEqual(run.call_count, 3)
        self.assertEqual(state["football"], "failed")
        self.assertEqual(state["nba"], "saved")
        self.assertNotIn("not exposed", str(state))

    def test_published_snapshot_is_never_rebuilt(self):
        self.store.get_member_snapshot.return_value = ({"release_type": "manual_calibrated"}, "")
        with patch("daily_snapshots.BUILDERS", {}) as builders:
            state = {}
            for hour in (13, 19):
                rescue.check(datetime(2030, 11, 13, hour, tzinfo=rescue.TAIPEI),
                             state, lambda: (self.store, ""))
            self.assertEqual(state["football"], "existing_preserved")
            self.assertEqual(self.store.get_member_snapshot.call_count, 6)
            self.store.insert_automatic.assert_not_called()

    def test_late_schedule_only_row_counts_as_late_not_model(self):
        report = run_one(self.store, "football", self.day, builder=lambda day: self.snapshot)
        self.assertEqual((report["minutes_from_noon"], report["late_unmodeled"], report["models"]),
                         (750, 1, 0))
        self.store.insert_automatic.assert_called_once()
        self.store.save_automatic.assert_not_called()

    def test_conflict_never_turns_into_patch(self):
        store = SupabaseSnapshotStore("https://fixture.invalid", "fixture")
        with patch.object(store, "_request", side_effect=StorageError("conflict")) as request:
            with self.assertRaises(StorageError):
                store.insert_automatic("football", self.day.isoformat(), {})
            self.assertEqual(request.call_count, 1)
            self.assertEqual(request.call_args.args[0], "POST")
            self.assertNotIn("upsert", str(request.call_args))

    def test_reject_previous_session_after_next_noon(self):
        from dataclasses import replace
        with self.assertRaises(ProviderError):
            run_one(self.store, "football", self.day,
                    builder=lambda day: replace(self.snapshot, generated_at="2030-11-14T04:00:00Z"))
        self.store.insert_automatic.assert_not_called()

    @patch("snapshot_rescue.run_one")
    def test_storage_outage_blocks_calls(self, run):
        self.store.check_read_access.side_effect = StorageError("not exposed")
        state = {}
        rescue.check(datetime(2030, 11, 13, 14, tzinfo=rescue.TAIPEI), state, lambda: (self.store, ""))
        self.assertEqual(state["storage"], "unavailable")
        run.assert_not_called()

    def test_workflow_retries(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/daily-snapshots.yml").read_text()
        for cron in ("0 4", "23 4", "43 12"):
            self.assertIn(f"cron: '{cron} * * *'", workflow)
