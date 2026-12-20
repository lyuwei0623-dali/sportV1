from copy import deepcopy
from datetime import date, timedelta
from unittest import TestCase

from nba_holdout import evaluate
from time_utils import SESSION_POLICY, parse_time


class Holdout(TestCase):
    cutoff = parse_time("2030-11-15T00:00Z")
    end = parse_time("2030-11-20T00:00Z")

    def sample(self, n):
        day = date(2030,11,4) + timedelta(days=n)
        stamp = str(day)
        side = {"status":"reported","listed":{"Private, Name":"Out" if n < 5 or n >= 11 else "Available"}}
        feature = dict(version=1, status="reported", used_for_probability=False,
                       reported_at=stamp+"T17:00Z", observed_at=stamp+"T17:10Z",
                       source_url="https://ak-static.cms.nba.com/referee/injury/Injury-Report_"+stamp+"_12_00PM.pdf",
                       sides={"home":side, "away":side})
        event = dict(sport="nba",event_id=f"nba:{n}",kickoff=stamp+"T20:00Z",home="A",away="B")
        item = dict(event=event, model_inputs=dict(nba_availability=feature),
                    capture_schema=3, captured_at=stamp+"T17:11Z",
                    projection=dict(home_expected=110,away_expected=100),
                    settlement=dict(status="final",home_score=106 if n < 5 or n >= 11 else 114,away_score=100))
        return dict(sport="nba",date_policy=SESSION_POLICY,date_key=stamp,settled_at=stamp+"T23:00Z",events=[item])

    def test_later_scores_never_enter_training_and_input_unchanged(self):
        rows = [self.sample(n) for n in range(1,11)] + [self.sample(11)]
        before = deepcopy(rows)
        result = evaluate(rows, self.cutoff, self.end)
        self.assertEqual(rows,before)
        self.assertEqual(result["decision"],"PASS")
        self.assertNotIn("Private",str(result))
        self.assertEqual((result["training"],result["pairs"]), (10, 0))
        rows[9] = self.sample(0)
        result = evaluate(rows,self.cutoff,self.end)
        self.assertEqual((result["pairs"],result["baseline_margin_mae"],result["shadow_margin_mae"]),(1,4,0))
        rows[-1]["events"][0]["settlement"]["home_score"] = 114
        self.assertEqual(evaluate(rows,self.cutoff,self.end)["shadow_margin_mae"],8)

    def test_missing_or_future_evidence_and_repricing_do_not_qualify(self):
        for name in ("late", "repriced", "uncertain", "source", "manual", "not_final", "post_window"):
            sample = self.sample(11)
            item = sample["events"][0]
            info = item["model_inputs"]["nba_availability"]
            if name == "late":
                info["observed_at"] = "2030-11-15T18:00Z"
            elif name == "repriced":
                item["projection_captured_at"] = "2030-11-15T17:09Z"
            elif name == "uncertain":
                info["sides"]["home"]["listed"]["Private, Name"] = "Questionable"
            elif name == "source":
                info["source_url"] = "https://example.invalid/"
            elif name == "manual":
                sample["release_type"] = "manual_calibrated"
            elif name == "not_final":
                item["settlement"]["status"] = "pending"
            else:
                sample["settled_at"] = self.end.isoformat()
            result = evaluate([sample],self.cutoff,self.end)
            self.assertEqual(result["candidates"],0,name)
            self.assertIsNone(result["shadow_margin_mae"])

    def test_duplicates_and_invalid_interval_rejected(self):
        with self.assertRaises(ValueError):
            evaluate([self.sample(11)]*2,self.cutoff,self.end)
        with self.assertRaises(ValueError):
            evaluate([], self.cutoff, self.cutoff + timedelta(days=15))
