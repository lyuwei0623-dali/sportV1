import io
import json
import os
from datetime import date, datetime, timezone
from http.client import IncompleteRead
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import daily_snapshots as daily
import health_check
import nba_availability
import providers as p
import service
import v4_jobs
from storage import SupabaseSnapshotStore, StorageError
from time_utils import SESSION_POLICY
from models import utc_now_iso
from v4_members import _injuries

DAY = date(2030, 11, 13)


def response(data):
    return io.BytesIO(json.dumps(data).encode())


class SourceTests(TestCase):
    def setUp(self):
        cache = patch.object(p, "_RESPONSE_CACHE", {})
        cache.start()
        self.addCleanup(cache.stop)

    def test_bad_schedule_is_not_cached_or_reported_as_no_games(self):
        for fetch, valid in [(p.fetch_nba_events, {"events": []}),
                             (p.fetch_mlb_events, {"dates": []}),
                             (p.fetch_espn_football_events, {"events": []})]:
            with self.subTest(fetch=fetch), patch("providers.urlopen", return_value=response({})):
                self.assertEqual(health_check.probe("sport", fetch, DAY)["status"], "unavailable")
            with patch("providers.urlopen", side_effect=lambda *a, **k: response(valid)) as get:
                self.assertEqual(fetch(DAY), [])
                self.assertTrue(get.called)

    def test_one_bad_day_cannot_silently_publish_partial_nba_schedule(self):
        with patch("providers.urlopen", side_effect=[response({"events": []}),
                                                     response({"errors": ["private"], "events": []})]):
            with self.assertRaises(p.ProviderError):
                p.fetch_nba_events(DAY)

    @patch("providers.sleep")
    def test_truncated_public_read_recovers_but_paid_timeout_is_not_replayed(self, sleep):
        with patch("providers.urlopen", side_effect=[IncompleteRead(b"private"), response({"dates": []})]):
            self.assertEqual(p.fetch_mlb_events(DAY), [])
        with patch.dict(os.environ, THE_ODDS_API_KEY="dummy"), patch(
                "providers.urlopen", side_effect=TimeoutError) as get:
            with self.assertRaises(p.ProviderError):
                p.fetch_odds("basketball_nba")
            self.assertEqual(get.call_count, 1)

    def test_malformed_football_response_uses_public_fallback(self):
        with patch.dict(os.environ, API_FOOTBALL_KEY="dummy"), patch(
                "providers.urlopen", return_value=response({"response": None})), patch(
                "service.fetch_espn_football_events", return_value=[]) as public:
            self.assertEqual(service.fetch_football_session(DAY), ([], True))
            public.assert_called_once()

    def test_invalid_odds_do_not_abort_model_creation(self):
        with patch.dict(os.environ, THE_ODDS_API_KEY="dummy"), patch(
                "providers.urlopen", return_value=response({"error": "private"})):
            with self.assertRaises(p.ProviderError):
                p.fetch_odds("basketball_nba")

    def test_official_injury_download_retries_transient_failure_only(self):
        with patch("nba_availability.urlopen", side_effect=[TimeoutError, io.BytesIO(b"ok")]):
            self.assertEqual(nba_availability._read(nba_availability.INDEX, 10), b"ok")
        with patch("nba_availability.urlopen", side_effect=HTTPError(
                "private", 403, "private", {}, None)) as get:
            with self.assertRaises(HTTPError):
                nba_availability._read(nba_availability.INDEX, 10)
            get.assert_called_once()

    def test_probe_classifies_without_echoing_response(self):
        with patch("health_check.urlopen", side_effect=HTTPError(
                "private", 303, "private", {}, None)):
            report = health_check.app_probe()
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(report["code"], "HTTP_303")
        self.assertNotIn("private", str(report))

    def test_bad_nba_score_neither_truncated_nor_blocks_another_game(self):
        def game(ident, score):
            return dict(id=ident, date="2030-11-13T02:00Z", status={"type": {"name": "STATUS_FINAL"}},
                        competitions=[dict(competitors=[dict(homeAway="home", score=score),
                                                        dict(homeAway="away", score="100")])])
        with patch("providers._nba_scoreboard", return_value={"events": [
                game("1", 99.9), game("2", ""), game("3", True), game("4", "112")]}):
            self.assertEqual(list(p.fetch_final_results("nba", DAY)), ["nba:4"])

    def test_no_retry_on_quota_or_retry_after(self):
        for status, headers in [(429, {}), (503, {"Retry-After": "30"}), (401, {})]:
            with patch("providers.urlopen", side_effect=HTTPError("private", status, "private", headers, None)) as get:
                with self.assertRaises(p.ProviderError):
                    p.fetch_mlb_events(DAY)
                get.assert_called_once()

    def test_football_recovery_uses_only_matched_provider_and_date(self):
        fixture = dict(event_id="football:77", league="義甲", sport="football", kickoff="2030-11-13T19:00Z")
        with patch("v4_jobs.fetch_final_results", return_value={"football:77": {}, "football:78": {}}) as read:
            batch, failures = v4_jobs._football_finals([fixture, fixture], DAY)
        self.assertEqual(failures, 0)
        self.assertEqual(list(batch), ["football:77"])
        read.assert_called_once_with("football", date(2030, 11, 14), api_only=True)


class AutomationTests(TestCase):
    def test_same_second_injury_observation_keeps_time_order(self):
        feature = dict(reported_at="2030-11-13T03:00:00Z", observed_at="2030-11-13T04:00:00.410000Z",
                       sides={"home": dict(status="reported", out_count=2, uncertain_count=1)})
        with patch("models.datetime") as clock:
            clock.now.return_value = datetime.fromisoformat("2030-11-13T04:00:00.420000+00:00")
            item = dict(captured_at=utc_now_iso(), model_inputs={"nba_availability": feature})
        self.assertEqual(len(_injuries(item)), 1)
        feature["observed_at"] = "2030-11-13T04:00:00.430000Z"
        self.assertFalse(_injuries(item))

    def test_coverage_counts_only_pregame_and_never_logs_names(self):
        def game(status):
            return dict(event={"kickoff": "2030-11-14T01:00:00Z"}, projection={"home_expected": 98},
                        market={"spread_line": 0, "total_line": None}, capture_schema=3,
                        captured_at="2030-11-13T07:00:00Z",
                        model_inputs={"nba_availability": {"status": status, "listed": "private",
                                       "reported_at":"2030-11-13T05:00Z","observed_at":"2030-11-13T06:00Z"}})
        events = [game(s) for s in ("reported", "partial", "unknown", "reported")]
        events[-1]["captured_at"] = events[-1]["event"]["kickoff"]
        store = Mock()
        store.get_member_snapshot.return_value = (dict(events=events), "existing")
        result = daily.run_one(store, "nba", DAY)
        self.assertEqual(result["coverage"]["pregame_models"], 3)
        self.assertEqual(result["coverage"]["spread"], 3)
        self.assertEqual(result["coverage"]["total"], 0)
        self.assertEqual(result["coverage"]["injury"], {"reported":1, "partial":1, "unknown":1})
        self.assertNotIn("private", str(result))

    def run_batch(self, regular, ahead):
        store = Mock(spec=SupabaseSnapshotStore)
        store.get_automatic_snapshot.return_value = None
        with patch.dict(os.environ, SNAPSHOT_CRON="test", V4_EARLY_SNAPSHOTS=""), patch(
                "daily_snapshots.create_store", return_value=(store, "")), patch(
                "daily_snapshots.run_one", side_effect=[regular]), patch(
                "early_snapshots.run_early", side_effect=[ahead]) as scout, patch(
                "sys.stdout", new_callable=io.StringIO) as output:
            rc = daily.main(["--sport", "football", "--phase", "recover"])
            self.assertNotIn("private", output.getvalue())
            return rc, json.loads(output.getvalue()), scout

    def test_primary_provider_outage_does_not_block_public_scout(self):
        rc, result, scout = self.run_batch(p.ProviderError("private"), {"status": "staged"})
        self.assertEqual(rc, 1)
        self.assertEqual(result["status"], "failed")
        scout.assert_called_once()
        self.assertEqual(result["football_ahead"]["status"], "staged")

    def test_scout_outage_does_not_relabel_saved_primary(self):
        rc, result, _ = self.run_batch({"status": "saved"}, p.ProviderError("private"))
        self.assertEqual(rc, 1)
        self.assertEqual(result["status"], "saved")
        self.assertEqual(result["football_ahead"]["status"], "failed")

    def test_storage_failure_stops_both_paths(self):
        rc, _, scout = self.run_batch(StorageError("private"), {})
        self.assertEqual(rc, 1)
        scout.assert_not_called()

    def test_finals_only_fetch_pending_leagues_and_isolate_outage(self):
        def row(league, code):
            return {"event": {"event_id": "football:espn:" + code + ":7", "league": league,
                              "sport": "football", "kickoff": "2030-11-13T19:00Z"},
                    "recommendations": []}
        snap = dict(date_key=DAY.isoformat(), date_policy=SESSION_POLICY, sport="football",
                    events=[row("英超", "eng.1"), row("西甲", "esp.1")])
        store = Mock(spec=SupabaseSnapshotStore)
        store._row.return_value = dict(sport="football", date_key=DAY.isoformat(), automatic_payload=snap)
        def read(url, *, league, params):
            if league == "eng.1":
                raise p.ProviderError("private")
            self.assertEqual(league, "esp.1")
            return {"events": [dict(id="7", date="2030-11-13T19:00Z",
                                    status=dict(type=dict(name="STATUS_FINAL"), period=2),
                                    competitions=[dict(competitors=[dict(homeAway="home", score="2"),
                                                                    dict(homeAway="away", score="1")])])]}
        with patch("providers._api_football") as paid, patch("providers._espn_football_payload", side_effect=read):
            result = v4_jobs.maintain(store, "football", DAY, None,
                                     clock=lambda: datetime(2030, 11, 14, tzinfo=timezone.utc))
        self.assertEqual(result["automatic_settled"], 1)
        self.assertEqual(result["failed_sources"], 1)
        self.assertNotIn("private", str(result))
        paid.assert_not_called()
        store._request.assert_not_called()
