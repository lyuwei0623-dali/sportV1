from dataclasses import replace
from datetime import datetime, timedelta
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

from early_snapshots import _keep_market, phase_day, run_early
from forecasting import score_projection
from models import DailySnapshot, Event, EventAnalysis, Market
from providers import ProviderError
from storage import LocalSnapshotStore, StorageError, SupabaseSnapshotStore

KEY = "2030-11-13"
EVENING = "2030-11-12T19:17:00+08:00"
MORNING = "2030-11-13T09:13:00+08:00"
NOON = "2030-11-13T12:00:00+08:00"
LATE = "2030-11-14T00:20:00+08:00"
KICKOFFS = ("2030-11-14T00:10:00+08:00", "2030-11-14T02:00:00+08:00",
            "2030-11-14T03:00:00+08:00", "2030-11-14T20:00:00+08:00")


class TestEarlySnapshots(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = LocalSnapshotStore(folder.name + "/offline.sqlite")
        self.events = [Event(str(i), "football", t, "Home " + str(i), "Away " + str(i), "英超",
                             {"source": "api-football", "status": "NS"}) for i, t in enumerate(KICKOFFS)]
        self.p = score_projection(1.6, 1.1, "fixtures only")
        self.selections = []

    def stage(self, phase, when, available=(), markets=None, events=None, race=None):
        now = datetime.fromisoformat(when)
        events = self.events if events is None else events
        markets = markets or {}
        def factory(day, *, select):
            items = []
            for e in events:
                selected = select(e)
                if selected:
                    self.selections.append(e.event_id)
                items.append(EventAnalysis(e, self.p if selected and e.event_id in available else None,
                                           markets.get(e.event_id) if selected else None, ()))
            if race:
                race()
            return DailySnapshot("football",day.isoformat(),when,tuple(items), ("synthetic",))
        with patch("storage._now", return_value=when):
            return run_early(self.store,"football",phase,clock=lambda: now,
                             schedule=lambda sport,day:events,builder=factory)

    def read(self):
        return self.store.get_member_snapshot("football",KEY)[0]

    def test_three_stages_same_key_with_market_only_recovery(self):
        self.assertEqual(self.stage("schedule",EVENING)["new_fixtures"],4)
        self.assertEqual(self.selections, [])
        self.assertEqual(self.stage("early",MORNING,("0","2"))["added_models"],2)
        old = self.read()
        self.assertEqual(old["events"][0]["captured_at"], MORNING)
        self.assertIsNone(old["events"][0]["recommendations"][1]["model_probability"])
        self.assertIsNone(old["events"][0]["recommendations"][2]["market_line"])
        market = Market("book",NOON,-0.5,2.5,{},{"spread":NOON,"total":NOON},"provider0")
        result = self.stage("recover",NOON,("1",), {"0":market})
        self.assertEqual((result["added_models"],result["added_markets"]),(1,2))
        saved = self.read()
        self.assertEqual(saved["generated_at"],EVENING)
        self.assertEqual(saved["events"][0]["projection"],old["events"][0]["projection"])
        self.assertEqual(saved["events"][0]["projection_captured_at"],MORNING)
        self.assertEqual(saved["events"][0]["captured_at"],NOON)
        self.assertEqual(saved["events"][0]["recommendations"][2]["state"],"market_line")
        self.assertEqual(saved["events"][0]["prediction_history"][0]["captured_at"],MORNING)
        self.assertIsNone(saved["events"][3]["projection"])
        self.assertEqual(self.stage("recover",NOON)["status"],"nothing_to_fill")
        self.assertEqual(saved,self.read())

    def test_late_recovery_does_not_backfill_first_kickoff(self):
        self.stage("schedule",EVENING)
        before = self.read()
        self.assertEqual(self.stage("recover",LATE,("0","1","2"))["added_models"],2)
        after = self.read()
        self.assertEqual(after["events"][0],before["events"][0])
        self.assertEqual(after["events"][3],before["events"][3])
        self.assertNotIn("0",self.selections)

    def test_no_early_save_and_late_run_reports_schedule_without_false_model(self):
        result = self.stage("recover", LATE, ("0","1","2"))
        self.assertEqual((result["new_fixtures"],result["models"],result["late_unmodeled"]),(4,2,1))
        self.assertIsNone(self.read()["events"][0]["projection"])
        self.assertIsNone(self.read()["events"][0]["captured_at"])

    def test_real_nba_builder_only_fetches_data_for_selected_fixtures(self):
        from service import build_nba_snapshot
        events = [replace(e,sport="nba",league="NBA") for e in self.events[:2]]
        from unittest.mock import ANY
        with patch("service.utc_now_iso", return_value=MORNING), \
             patch("service.fetch_session_events", return_value=events), \
             patch("service.fetch_nba_team_profiles", return_value={}) as profiles, \
             patch("service.fetch_report", return_value=None), \
             patch("service.fetch_odds", return_value=[]) as odds:
            result = build_nba_snapshot(datetime.fromisoformat(KEY).date(),
                                        select=lambda e:e.event_id=="1")
        profiles.assert_called_once_with([events[1]],ANY)
        odds.assert_called_once_with("basketball_nba",regions="us")
        self.assertEqual([r.event.event_id for r in result.events],["0","1"])

    def test_publish_during_provider_work_is_never_overwritten(self):
        self.stage("schedule",EVENING)
        before = self.read()
        manual = {**before,"release_type":"manual_calibrated"}
        publish = lambda: self.store.save_manual_published("football",KEY,manual)
        with self.assertRaisesRegex(StorageError,"未寫入"):
            self.stage("early",MORNING,("0",),race=publish)
        self.assertEqual(self.read(),manual)
        self.assertEqual(self.store.get_automatic_snapshot("football",KEY),before)
        self.assertEqual(self.stage("recover",NOON)["status"],"published_preserved")

    def test_changed_time_and_appended_game_before_kickoff(self):
        self.stage("schedule",EVENING)
        self.stage("early",MORNING,("1",))
        old = self.read()["events"][1]
        moved = replace(self.events[1],kickoff="2030-11-14T03:30:00+08:00")
        new = replace(self.events[3],event_id="4",home="New Home",kickoff="2030-11-14T23:00:00+08:00")
        result = self.stage("recover",NOON,("4",),events=[self.events[0],moved,*self.events[2:],new])
        self.assertEqual((result["schedule_changes"],result["new_fixtures"]),(1,1))
        by_id = {r["event"]["event_id"]:r for r in self.read()["events"]}
        self.assertEqual(by_id["1"]["event"]["kickoff"],moved.kickoff)
        self.assertIsNone(by_id["1"]["projection"])
        log = by_id["1"]["prediction_history"][-1]
        self.assertEqual(log["kickoff_at_capture"], old["event"]["kickoff"])
        self.assertEqual(log["projection"],old["prediction_history"][-1]["projection"])
        self.assertIsNotNone(by_id["4"]["projection"])

    def test_no_sources_and_source_switch_do_not_wipe_or_duplicate(self):
        self.stage("schedule",EVENING)
        saved = self.read()
        self.assertEqual(self.stage("early",MORNING,events=[])["status"],"no_events")
        espn = [replace(e,event_id="espn:"+e.event_id,metadata={"source":"espn","status":"STATUS_SCHEDULED"})
                for e in self.events]
        self.assertEqual(self.stage("early",MORNING,events=espn)["status"],"nothing_to_fill")
        self.assertEqual(saved,self.read())

    def test_taipei_boundaries(self):
        t = datetime.fromisoformat
        self.assertEqual(str(phase_day("schedule",t(EVENING))),KEY)
        self.assertEqual(str(phase_day("early",t(MORNING))),KEY)
        self.assertEqual(str(phase_day("recover",t(LATE))),KEY)
        self.assertIsNone(phase_day("early",t(NOON)))
        self.assertEqual(str(phase_day("schedule",t(LATE))),"2030-11-14")
        self.assertIsNone(phase_day("schedule",t(MORNING)))

    def test_delayed_evening_after_midnight_and_missing_fixture(self):
        delayed = "2030-11-13T04:29:00+08:00"
        report = self.stage("schedule", delayed, events=self.events[:3])
        self.assertEqual((report["date_key"], report["events"], report["models"]), (KEY,3,0))
        report = self.stage("early", MORNING, ("0","1","2","3"))
        self.assertEqual((report["new_fixtures"], report["models"]), (1,4))
        self.assertEqual(self.stage("recover", NOON)["status"], "nothing_to_fill")
        self.assertEqual(len(self.read()["events"]),4)

    def test_backup_uses_early_slots_only_when_enabled(self):
        import os
        import snapshot_rescue as rescue
        db = Mock(spec=SupabaseSnapshotStore)
        state = {}
        with patch.dict(os.environ, {"V4_EARLY_SNAPSHOTS":"1"}), patch(
                "early_snapshots.run_early",return_value={"status":"staged"}) as run:
            for hour, minute, phase in [(9,20,"early"),(12,8,"recover"),(19,25,"schedule")]:
                now = datetime.fromisoformat(MORNING).replace(hour=hour, minute=minute)
                run.reset_mock()
                for _ in range(2):
                    rescue.check(now,state,lambda:(db,""))
                self.assertEqual([call.args[2] for call in run.call_args_list],[phase]*3)

    def test_delayed_morning_after_noon_recovers(self):
        import daily_snapshots as daily
        import os
        db = Mock(spec=SupabaseSnapshotStore)
        with patch.dict(os.environ, {"V4_EARLY_SNAPSHOTS":"1"}), patch(
                "daily_snapshots.datetime") as clock, patch("builtins.print"), patch(
                "daily_snapshots.create_store",return_value=(db,"")), patch(
                "early_snapshots.run_early",return_value={"status":"staged"}) as run:
            clock.now.return_value = datetime.fromisoformat(NOON)
            self.assertEqual(daily.main(["--sport","football","--phase","early"]),0)
            run.assert_called_once_with(db,"football","recover")

    def test_partial_market_same_book_can_fill_without_rewriting_existing_line(self):
        old = Market("same",MORNING,-.5,None,{"spread:home":1.9},{"spread":MORNING},"same-id").__dict__
        incoming = Market("same",NOON,-1,2.5,{"spread:home":1.95,"total:over":1.85},
                          {"spread":NOON,"total":NOON},"same-id").__dict__
        got = _keep_market(old,incoming)
        self.assertEqual((got["spread_line"],got["total_line"]),(-.5,2.5))
        self.assertEqual(got["prices"]["spread:home"],1.9)
        self.assertEqual(got["market_updated_at"]["spread"],MORNING)
        self.assertEqual(_keep_market(old,dict(incoming,bookmaker="different")),old)

    def test_request_includes_sql_null_guard_and_optimistic_timestamp(self):
        db = SupabaseSnapshotStore("https://fixture.invalid","fixture")
        db._row = Mock(return_value={"automatic_payload":{"revision_id":"a"},"automatic_at":MORNING,
                                     "published_payload":None})
        db._request = Mock(return_value=[])
        with self.assertRaises(StorageError):
            db.save_early_automatic("football",KEY,{"revision_id":"b"},expected={"revision_id":"a"})
        kwargs = db._request.call_args.kwargs
        self.assertEqual(kwargs["params"]["published_payload"],"is.null")
        self.assertEqual(kwargs["params"]["automatic_at"],"eq."+MORNING)
        self.assertNotIn("published_payload",kwargs["body"])
