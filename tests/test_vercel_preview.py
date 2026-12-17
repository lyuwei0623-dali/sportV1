import json
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
from models import Event, DailySnapshot, EventAnalysis
from providers import ProviderError, NoEventsError
from preview_probe import verify


class PreviewTests(unittest.TestCase):
    def test_guest_uses_only_public_schedule_and_reports_failure(self):
        def schedule(fetcher, key):
            if fetcher.__name__ == "fetch_mlb_events":
                raise ProviderError("do-not-display")
            if fetcher.__name__ == "fetch_nba_events":
                from datetime import timedelta
                kickoff = (key + timedelta(days=1)).isoformat()+"T10:00:00+08:00"
                return [Event("nba:1", "nba", kickoff, "Home", "Away", "NBA")]
            return []
        with patch("service.fetch_session_events", side_effect=schedule), patch("storage.create_store") as db:
            app = AppTest.from_file("../vercel_guest.py").run()
            self.assertFalse(app.exception)
            self.assertIn("MLB", app.warning[0].value)
            self.assertNotIn("do-not-display", app.warning[0].value)
            today = json.loads(app.get("bidi_component")[0].proto.json)
            self.assertTrue(today["guest"] and today["scheduleOnly"])
            self.assertEqual(today["anchor"], today["games"][0]["day"])
            self.assertNotIn("picks", today["games"][0])
            app.radio[0].set_value("明天").run()
            tomorrow = json.loads(app.get("bidi_component")[0].proto.json)
            self.assertNotEqual(today["initial"], tomorrow["initial"])
            self.assertEqual(tomorrow["initial"], tomorrow["games"][0]["day"])
            db.assert_not_called()

    def test_entrypoint_never_inherits_production_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            from vercel_entry import configure
        env = dict(SUPABASE_URL="unused", ODDS_API_KEY="unused", V4_SNAPSHOT_RESCUE="1")
        self.assertEqual(configure(env), "vercel_guest.py")
        self.assertNotIn("SUPABASE_URL", env)
        self.assertNotIn("ODDS_API_KEY", env)
        self.assertEqual(env["V4_SNAPSHOT_RESCUE"], "0")
        env["VIDALI_MODE"] = "staging"
        with self.assertRaises(RuntimeError):
            configure(env)
        env.update(STAGING_SUPABASE_URL="https://test.invalid", STAGING_SUPABASE_SECRET_KEY="unused",
                   STAGING_APP_ADMIN_PASSWORD="unused")
        self.assertEqual(configure(env), "app.py")
        self.assertEqual(env["SUPABASE_URL"], env["STAGING_SUPABASE_URL"])

    def test_isolated_round_trip_all_sports(self):
        day = date(2030, 12, 18)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.sqlite"
            for sport, league in (("nba", "NBA"), ("football", "英超"), ("mlb", "MLB")):
                def build(key):
                    event = Event(sport+":1", sport, "2030-12-19T00:00:00+08:00", "A", "B", league)
                    return DailySnapshot(sport, key.isoformat(), "2030-12-18T12:01:00+08:00",
                                         (EventAnalysis(event, None, None, ()),), ())
                checked = verify(path, day, sport, build)
                self.assertEqual((checked["readback"], checked["repeat"]), ("ok", "preserved"))
            def empty(key):
                raise NoEventsError("none")
            self.assertEqual(verify(path, date(2030, 12, 20), "nba", empty)["readback"], "not_exercised")
