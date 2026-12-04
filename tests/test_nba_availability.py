from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch

from models import Event
import nba_availability as av
import service

NOW = datetime.fromisoformat("2026-12-04T06:00:00+00:00")
STAMP = NOW.astimezone(av.ET).replace(hour=0)
URL = "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-04_12_00AM.pdf"
BODY = """Injury Report: 12/04/26 12:00 AM
12/04/2026 07:00 (ET) PHI@ATL Philadelphia 76ers Test, Center Out Injury/Illness
Atlanta Hawks Test, Guard Questionable Injury/Illness
Injury Report: 12/04/26 12:00 AM
Test, Bench Available
12/05/2026 07:00 (ET) PHI@ATL Philadelphia 76ers NOT YET SUBMITTED
"""
EVENT = Event("nba:test", "nba", "2026-12-05T00:00:00Z", "Atlanta Hawks", "Philadelphia 76ers", "NBA")


class AvailabilityTest(TestCase):
    def report(self):
        return (STAMP, NOW, URL, av.parse_report(BODY, STAMP))

    def test_cutoff_and_source_allowlist(self):
        self.assertEqual(av.latest_link(URL + " " + URL.replace("12_00AM","02_00AM"), NOW)[1], URL)
        self.assertIsNone(av.latest_link(URL.replace("nba.com", "example.org"), NOW))
        self.assertIsNone(av.latest_link(URL.replace("12-04", "12-02"), NOW))
        with self.assertRaises(ValueError):
            av.parse_report(BODY.replace("12:00 AM", "01:00 AM"), STAMP)

    def test_identity_partial_future_and_pregame_lock(self):
        result = av.matchup_features(EVENT, self.report())
        self.assertEqual(result["status"], "reported")
        self.assertEqual(result["sides"]["away"]["out_count"], 1)
        self.assertEqual(result["sides"]["home"]["uncertain_count"], 1)
        self.assertFalse(result["used_for_probability"])
        from dataclasses import replace
        for event in [replace(EVENT, kickoff="2026-12-06T00:00Z"), replace(EVENT, home=EVENT.away, away=EVENT.home),
                      replace(EVENT, kickoff=NOW.isoformat())]:
            self.assertEqual(av.matchup_features(event, self.report())["status"], "unknown")
        report = self.report()
        rows = av.parse_report(BODY.replace("Atlanta Hawks Test, Guard Questionable Injury/Illness",
                                            "Atlanta Hawks NOT YET SUBMITTED"), STAMP)
        partial = av.matchup_features(EVENT, (*report[:3], rows))
        self.assertEqual(partial["status"], "partial")
        self.assertIsNone(partial["sides"]["home"]["out_count"])

    def test_builder_calls_once_and_failure_preserves_baseline(self):
        from dataclasses import replace
        event = replace(EVENT, metadata={"home_team_id": 1, "away_team_id": 2})
        profile = {"for": 111, "against": 114, "games": 8, "win_pct": .5}
        with patch("service.fetch_session_events", return_value=[event]), patch("service._upcoming", return_value=True), \
             patch("service.fetch_nba_team_profiles", return_value={1: profile, 2: profile}), \
             patch("service.fetch_odds", return_value=[]), patch("service.fetch_report", side_effect=[self.report(), None]) as fetch:
            a,b = [service.build_nba_snapshot(NOW.date()).events[0] for _ in range(2)]
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(a.model_inputs["nba_availability"]["status"], "reported")
        self.assertEqual(b.model_inputs["nba_availability"]["status"], "unknown")
        self.assertEqual(a.projection, b.projection)
        self.assertEqual(a.recommendations, b.recommendations)
