import json
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

from build_v4_demo import demo
from forecasting import basketball_projection, probability_recommendations
from models import Event, EventAnalysis
from time_utils import SESSION_POLICY
from v4_pipeline import plan_refresh, preview_refresh, preview_results, quota_summary


class OfflineV4(unittest.TestCase):
    def setUp(self):
        self.now = datetime.fromisoformat("2030-11-13T19:40:00+00:00")
        start = "2030-11-13T20:00:00Z"
        event = Event("nba:1", "nba", start, "Home", "Away", "NBA")
        p = basketball_projection(115, 110, "demo")
        self.item = EventAnalysis(event, p, None, probability_recommendations(p, None, sport="nba")).as_dict()
        self.item.update(capture_schema=3, captured_at="2030-11-13T04:00:00Z")
        self.snap = dict(sport="nba", date_key="2030-11-13", date_policy=SESSION_POLICY, events=[self.item])
        self.book = dict(key="demo", title="Demo", last_update=self.now.isoformat(), markets=[
            dict(key="spreads", outcomes=[dict(name="Home", point=-3.5, price=1.9),
                                         dict(name="Away", point=3.5, price=1.9)]),
            dict(key="totals", outcomes=[dict(name="Over", point=222.5, price=1.9),
                                        dict(name="Under", point=222.5, price=1.9)])])
        self.batches = {"NBA": [dict(id="fixture", home_team="Home", away_team="Away",
                                     commence_time=start, bookmakers=[self.book])]}
        self.final = {"nba:1": dict(status="final", home_score=119, away_score=100)}
        self.after = self.now + timedelta(hours=4)

    def test_allowlisted_headers(self):
        self.assertEqual(quota_summary({"X-Requests-Remaining": "35", "x-requests-last": "N/A",
                                        "unrelated": "9"}), {"x-requests-remaining": 35})

    def test_batch_per_league_and_reserve(self):
        other = deepcopy(self.item)
        other["event"].update(event_id="nba:2", home="Other")
        self.snap["events"].append(other)
        for budget in (None, 0, 4):
            self.assertFalse(plan_refresh(self.snap, self.now, budget, reserve=2))
        self.assertEqual(plan_refresh(self.snap, self.now, 5, reserve=2), {"NBA": ["nba:1", "nba:2"]})

    def test_manual_and_time_locks(self):
        self.assertFalse(plan_refresh(self.snap, self.now + timedelta(minutes=20), 3))
        self.item["event"]["metadata"]["status"] = "Postponed"
        self.assertFalse(plan_refresh(self.snap, self.now, 3))
        self.item["event"]["metadata"].clear()
        self.item["manual_calibration"] = {}
        self.assertFalse(plan_refresh(self.snap, self.now, 3))
        self.snap["release_type"] = "manual_calibrated"
        with self.assertRaises(ValueError):
            preview_refresh(self.snap, self.batches, self.now, 3)

    def test_reject_stale_future_and_ambiguous(self):
        for minutes in (-31, 1):
            self.book["last_update"] = (self.now + timedelta(minutes=minutes)).isoformat()
            self.assertEqual(preview_refresh(self.snap, self.batches, self.now, 3)[1], 0)
        self.book["last_update"] = self.now.isoformat()
        self.batches["NBA"] *= 2
        self.assertEqual(preview_refresh(self.snap, self.batches, self.now, 3)[1], 0)

    def test_reprice_keeps_prediction_history_and_pass(self):
        original = deepcopy(self.snap)
        new, count = preview_refresh(self.snap, self.batches, self.now, 3)
        self.assertEqual(self.snap, original)
        self.assertEqual(count, 1)
        item = new["events"][0]
        self.assertEqual(item["projection"], self.item["projection"])
        self.assertEqual(len(item["prediction_history"]), 2)
        self.assertIsNone(item["prediction_history"][0]["market"])
        self.assertEqual([p["market_line"] for p in item["recommendations"]], [None, -3.5, 222.5])
        self.assertTrue(all(not p["actionable"] and p["decision"].startswith("PASS")
                            for p in item["recommendations"]))
        self.assertEqual(preview_refresh(new, self.batches, self.now + timedelta(minutes=11), 3)[1], 0)
        settled, n = preview_results(new, self.final, self.after)
        self.assertEqual(n, 1)
        self.assertEqual(set(settled["events"][0]["settlement"]["picks"]), {"moneyline", "spread", "total"})

    def test_no_result_until_valid_final(self):
        self.assertEqual(preview_results(self.snap, self.final, self.now)[1], 0)
        for overrides in (dict(status="pending"), dict(unsupported_rules=True), dict(home_score=100),
                          dict(away_score=-1), dict(home_score=None)):
            results = {"nba:1": dict(self.final["nba:1"], **overrides)}
            self.assertEqual(preview_results(self.snap, results, self.after)[1], 0)
        self.assertEqual(preview_results(self.snap, {"other": self.final["nba:1"]}, self.after)[1], 0)

    def test_reference_excluded_and_repeat_is_noop(self):
        settled, added = preview_results(self.snap, self.final, self.after)
        self.assertEqual(added, 1)
        item = settled["events"][0]
        self.assertEqual(set(item["settlement"]["picks"]), {"moneyline"})
        self.assertEqual(item["recommendations"], self.item["recommendations"])
        self.assertNotIn("settlement", self.item)
        self.assertEqual(preview_results(settled, self.final, self.after), (settled, 0))

    def test_taipei_boundary(self):
        for t, expected in [("2030-11-13T15:59:59Z", 0), ("2030-11-13T16:00:00Z", 1),
                            ("2030-11-14T15:59:59Z", 1), ("2030-11-14T16:00:00Z", 0)]:
            self.item["event"]["kickoff"] = t
            self.assertEqual(len(plan_refresh(self.snap, self.now - timedelta(hours=6), 3)), expected)

    def test_preview_matches_engine(self):
        src = (Path(__file__).resolve().parents[1] / "v4" / "demo.js").read_text(encoding="utf-8")
        self.assertEqual(json.loads(src.strip().removeprefix("const games = ").removesuffix(";")),
                         json.loads(json.dumps(demo())))
