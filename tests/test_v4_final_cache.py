"""Synthetic score updates only; no network, credentials or snapshot writes."""
import unittest
from copy import deepcopy
from datetime import date
from unittest.mock import patch

import test_v4_pipeline as fixtures
from v4_finals import ScoreCache, check_finals


class FinalCacheTests(unittest.TestCase):
    def setUp(self):
        self.cache = ScoreCache()
        self.addCleanup(self.cache.pool.shutdown)
        self.key = "nba", date(2030, 11, 14), "NBA"
        self.good = {"nba:1": dict(status="final", home_score=119, away_score=100)}

    def load(self, values, historical=False):
        with patch("v4_finals.fetch_final_results", return_value=values), patch(
                "v4_finals.monotonic", return_value=1000):
            self.cache._load(self.key, historical)
        return self.cache.entries[self.key]

    def test_invalid_first_final_does_not_block_later_valid_score(self):
        bad = {"nba:1": dict(status="final", home_score=0, away_score=0)}
        self.load(bad)
        self.load(self.good)
        fixture = fixtures.OfflineV4()
        fixture.setUp()
        snapshot = deepcopy(fixture.snap)
        with patch.object(self.cache.pool, "submit"):
            check_finals(snapshot, fixture.after, cache=self.cache)
        self.assertEqual(snapshot["events"][0]["settlement"]["home_score"], 119)
        self.assertNotIn("settlement", fixture.item)
        self.assertEqual(snapshot["events"][0]["projection"], fixture.item["projection"])
        self.assertEqual(snapshot["events"][0]["recommendations"], fixture.item["recommendations"])

    def test_invalid_values_not_cached_and_retry_not_extended_for_old_games(self):
        invalid = [None, [], "final", {}, dict(status="pending", home_score=119, away_score=100)]
        invalid += [dict(self.good["nba:1"], **override) for override in (
            dict(home_score=100), dict(home_score=-1), dict(home_score=True),
            dict(home_score=119.0), dict(home_score="119"), dict(home_score=None),
            dict(unsupported_rules=True))]
        for bad in invalid:
            with self.subTest(result=bad):
                self.cache.entries.clear()
                expiry, values = self.load({"nba:1": bad}, historical=True)
                self.assertEqual(values, {})
                self.assertEqual(expiry, 1300)

    def test_existing_invalid_entry_cannot_shadow_valid_refresh(self):
        self.cache.entries[self.key] = (0, {"nba:1": dict(status="final", home_score=0, away_score=0)})
        self.assertEqual(self.load(self.good)[1], self.good)

    def test_confirmed_final_retained_on_update_and_failure(self):
        self.load(self.good)
        self.assertEqual(self.load({"nba:1": dict(self.good["nba:1"], home_score=120)})[1], self.good)
        self.assertEqual(self.load({})[1], self.good)
        with patch("v4_finals.fetch_final_results", side_effect=TimeoutError), patch(
                "v4_finals.monotonic", return_value=1000):
            self.cache._load(self.key, False)
        self.assertEqual(self.cache.entries[self.key], (1180, self.good))

    def test_one_invalid_game_does_not_block_other_games(self):
        mixed = {**self.good, "nba:2": dict(status="final", home_score=0, away_score=0)}
        self.assertEqual(self.load(mixed)[1], self.good)

    def test_football_draw_valid_but_unsupported_rules_rejected(self):
        self.key = "football", self.key[1], "義甲"
        draw = {"football:espn:ita.1:9": dict(status="final", home_score=1, away_score=1)}
        self.assertEqual(self.load(draw, historical=True), (22600, draw))
        other = {"football:espn:ita.1:10": dict(status="final", home_score=2,
                                             away_score=1, unsupported_rules=True)}
        self.assertEqual(self.load(other)[1], draw)

    def test_mlb_unsupported_final_can_be_replaced_by_supported_final(self):
        self.key = "mlb", self.key[1], "MLB"
        final = {"mlb:1": dict(status="final", home_score=3, away_score=2)}
        bad = {"mlb:1": dict(final["mlb:1"], unsupported_rules=True)}
        self.load(bad)
        self.assertEqual(self.load(final)[1], final)
