from types import SimpleNamespace
from unittest import TestCase
from nba_shadow import fit, compare
from time_utils import parse_time


class ShadowTest(TestCase):
    def sample(self):
        items = []
        for i in range(10):
            side = {"listed":{"Test, Guard":"Out" if i<5 else "Available"}, "status":"reported"}
            feature = {"version":1,"reported_at":"2026-11-30T10:00Z","observed_at":"2026-11-30T11:00Z",
                       "sides":{"home":side,"away":side}}
            items.append({"event":{"event_id":str(i),"home":"A","away":"B","kickoff":"2026-12-01T00:00Z"},
                          "model_inputs":{"nba_availability":feature},"capture_schema":3,"captured_at":"2026-11-30T11:01Z",
                          "projection":{"home_expected":100,"away_expected":100},
                          "settlement":{"status":"final","home_score":96 if i<5 else 104,"away_score":99 if i<5 else 101}})
        return {"sport":"nba","settled_at":"2026-12-01T05:00Z","events":items}

    def test_adjust_only_shadow_with_prior_labels_and_known_lineups(self):
        snap = self.sample()
        model = fit([snap],parse_time("2026-12-02T00:00Z"))
        availability = snap["events"][0]["model_inputs"]["nba_availability"]
        availability["observed_at"] = "2026-12-03T05:00Z"
        event, projection = SimpleNamespace(home="A",away="B"), SimpleNamespace(home_expected=104,away_expected=101)
        result = compare(event,projection,availability,model)
        self.assertEqual(result["expected"],{"home":100,"away":100})
        self.assertEqual(result["status"],"shadow_only")
        self.assertEqual(projection.home_expected,104)
        availability["sides"]["home"]["listed"]["Test, Guard"] = "Questionable"
        self.assertNotIn("expected", compare(event,projection,availability,model))

    def test_ineligible_future_duplicates_and_small_samples(self):
        snap,cutoff = self.sample(), parse_time("2026-12-02T00:00Z")
        self.assertEqual(fit([snap],parse_time("2026-12-01T01:00Z"))["teams"],{})
        with self.assertRaises(ValueError):
            fit([snap,snap],cutoff)
        snap["events"][0]["captured_at"] = "2026-12-01T01:00Z"
        self.assertEqual(fit([snap],cutoff)["teams"],{})
