from copy import deepcopy
from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

from models import Market
from nba_context import VERSION, comparison, forecast, paired_result
from nba_rotation import Rotation
from nba_rotation_history import _box
from service import build_nba_snapshot
from snapshot_coverage import coverage
from storage import SupabaseSnapshotStore
from test_nba_rotation import GAME, NOW, BASE, URL, report

LINE = Market("test", NOW.isoformat(), -3, 210)
PROFILES = {t: {"games": 25, "for": 110, "against": 110, "season": 2031, "win_pct": .6}
            for t in (1, 2)}


def boxes():
    result = []
    start = NOW - timedelta(days=18)
    for n in range(12):
        day = start + timedelta(days=n+n//2)
        total = 100 if n % 2 else 110
        result.append(dict(id=f"nba:{n}", home="A", away="B", kickoff=day.isoformat(),
                           games_before=dict(home=13+n, away=13+n),
                           observed=(day+timedelta(hours=4)).isoformat(),
                           scores=dict(home=total, away=105),
                           minutes=dict(home={"test guard": 36, "other": 204}, away={"test center": 240}),
                           context=dict(duration=48, pace=100, points=dict(
                               home={"test guard": 30, "other": total-30}, away={"test center": 105}))))
    return result


def run(history=None, data=None, game=GAME, market=LINE):
    model = Rotation(boxes() if history is None else history, NOW)
    model.rates["Probable"].update({True: 19, False: 1})
    return forecast(model, game, PROFILES, report("Available") if data is None else data,
                    BASE, market, NOW.isoformat())


def summary(period=4):
    def team(t):
        stats = dict(zip(("fieldGoalsMade-fieldGoalsAttempted", "freeThrowsMade-freeThrowsAttempted",
                          "offensiveRebounds", "totalTurnovers"), ("40-90", "15-20", "10", "12")))
        return dict(team=dict(id=t), statistics=[dict(name=k, displayValue=v) for k, v in stats.items()])

    def players(t):
        rows = [dict(athlete=dict(displayName=f"Player {n}"),
                     stats=[str(40 if period == 4 else 44), str(15 if n or t == 1 else 16)]) for n in range(6)]
        return dict(team=dict(id=t), statistics=[dict(labels=["MIN", "PTS"], athletes=rows)])

    comp = dict(date=GAME.kickoff, status=dict(period=period, type=dict(name="STATUS_FINAL")),
                competitors=[dict(homeAway="home", team=dict(id=1), score=90),
                             dict(homeAway="away", team=dict(id=2), score=91)])
    return dict(header=dict(id="1234", competitions=[comp]),
                boxscore=dict(teams=[team(2), team(1)], players=[players(1), players(2)]))


class ContextTests(TestCase):
    def test_summary_exact_teams_overtime_and_missing_fields(self):
        item = dict(event=GAME.__dict__)
        after = NOW + timedelta(days=1)
        box = _box(item, summary(), after)
        self.assertEqual(box["context"]["pace"], 100.8)
        self.assertEqual(box["context"]["points"]["away"]["player 0"], 16)
        self.assertAlmostEqual(_box(item, summary(5), after)["context"]["pace"], 100.8*48/53, places=3)
        broken = summary()
        del broken["boxscore"]["teams"][1]["statistics"][2]
        self.assertNotIn("context", _box(item, broken, after))
        self.assertIn("minutes", _box(item, broken, after))
        alternate = summary(5)
        del alternate["header"]["competitions"][0]["status"]["period"]
        self.assertEqual(_box(item, alternate, after)["context"]["duration"], 53)

    def test_starter_rotation_probable_and_unknown(self):
        healthy, probable, out = run(), run(data=report()), run(data=report("Out"))
        self.assertEqual(healthy["status"], "shadow_only")
        self.assertLess(out["home_expected"], probable["home_expected"])
        self.assertLess(probable["home_expected"], healthy["home_expected"])
        self.assertEqual(out["teams"]["home"]["rotation"]["minutes_at_risk"], 36)
        self.assertEqual(probable["teams"]["home"]["rotation"]["minutes_at_risk"], 1.8)
        for kind in ("moneyline", "spread", "total"):
            self.assertLess(out["candidate"][kind], healthy["candidate"][kind])
        for data in ({}, report("Out", "Unknown"), report("Questionable"),
                     dict(report(), observed_at=GAME.kickoff)):
            shadow = run(data=data)
            self.assertEqual(shadow["status"], "partial_coverage")
            self.assertIsNone(shadow["teams"]["home"]["rotation"]["adjustment"])
            self.assertIsNone(paired_result(shadow, dict(home=98, away=99), NOW))

    def test_form_tempo_rest_and_dynamic_dispersion(self):
        source = boxes()
        initial = run(source)
        team = initial["teams"]["home"]
        self.assertEqual(team["games"], 10)
        self.assertEqual(team["last5"]["offense"], 104)
        self.assertEqual(team["recent"]["offense"], 105)
        self.assertTrue(team["rest"]["applied"])
        self.assertEqual(team["rest"]["days"], 1)
        source[-1]["scores"]["home"] += 12
        changed = run(source)
        self.assertGreater(changed["home_expected"], initial["home_expected"])
        self.assertNotEqual(changed["sd"], initial["sd"])
        source[-1]["context"]["pace"] = 120
        fast = run(source)
        self.assertGreater(fast["pace"], initial["pace"])
        self.assertNotEqual(fast["candidate"]["total"], changed["candidate"]["total"])
        b2b = boxes()
        b2b[-1]["kickoff"] = (NOW - timedelta(days=1)).isoformat()
        b2b[-1]["observed"] = (NOW - timedelta(hours=20)).isoformat()
        tired = run(b2b)
        self.assertEqual(tired["teams"]["home"]["rest"]["days"], 0)
        self.assertNotEqual(tired["home_expected"], initial["home_expected"])

    def test_opponents_have_separate_pace_and_defensive_histories(self):
        history = boxes()
        for n, game in enumerate(boxes()):
            history[n]["away"] = "C"
            game.update(home="D", id=f"nba:{200+n}")
            game["context"]["pace"] = 90
            history.append(game)
        result = run(history)
        self.assertEqual(result["teams"]["home"]["pace"], 100)
        self.assertEqual(result["teams"]["away"]["pace"], 90)
        self.assertEqual(result["pace"], 95)
        self.assertIn("defense", result["teams"]["away"]["last5"])

    def test_same_role_lower_minutes_has_less_impact(self):
        history = boxes()
        for g in history:
            g["minutes"]["home"] = {"test guard": 12, "other": 228}
            g["context"]["points"]["home"] = {"test guard": 10, "other": g["scores"]["home"] - 10}
        starter = run(data=report("Out"))
        bench = run(history, report("Out"))
        self.assertLess(starter["home_expected"], bench["home_expected"])
        self.assertLess(bench["home_expected"], run()["home_expected"])

    def test_no_leakage_or_missing_game_substitution(self):
        source = boxes()
        self.assertEqual(run(source[:-1])["status"], "warming_up")
        self.assertEqual(run(source[:-3]+source[-2:])["status"], "warming_up")
        future = dict(source[-1], id="nba:888", observed=(NOW+timedelta(minutes=5)).isoformat())
        self.assertEqual(run(source+[future]), run(source))
        source[-5].pop("context")
        self.assertEqual(run(source)["status"], "warming_up")
        self.assertEqual(run(boxes()[-5:])["status"], "partial_coverage")
        self.assertEqual(run(game=type(GAME)(**{**GAME.__dict__, "event_id": "nba:0"}))["status"],
                         "missing_evidence")
        self.assertEqual(run(market=None)["candidate"].keys(), {"moneyline"})

    def test_only_original_market_graded_and_matched_brier(self):
        shadow = run()
        before = deepcopy(shadow)
        pair = paired_result(shadow, dict(home=107, away=104), NOW)
        self.assertEqual(pair["markets"]["spread"][-1], 0)
        self.assertEqual(pair["markets"]["total"][-1], 1)
        self.assertEqual(pair["markets"]["moneyline"][-1], 1)
        self.assertIsNone(paired_result(shadow, dict(home=107, away=104), NOW-timedelta(seconds=1)))
        summary = comparison([dict(v41_pair=pair)])
        self.assertEqual(summary["spread"]["n"], 1)
        self.assertAlmostEqual(summary["moneyline"]["brier"][0], .25)
        self.assertEqual(shadow, before)

    def test_calibration_requires_previously_observed_errors(self):
        source = boxes()
        for n in range(60):
            start = NOW-timedelta(days=55)+timedelta(hours=10*n)
            source.append(dict(home="C", away="D", id=f"nba:{100+n}", kickoff=start.isoformat(),
                               observed=(start+timedelta(hours=4)).isoformat(),
                               minutes=dict(home={}, away={}),
                               v41_pair=dict(version=VERSION, errors=[n%3-1.5, n%2])))
        self.assertFalse(run(source[:-1])["adjusted"])
        calibrated = run(source)
        self.assertTrue(calibrated["adjusted"])
        self.assertLess(calibrated["candidate"]["moneyline"], run()["candidate"]["moneyline"])
        self.assertEqual(calibrated["decision"], "PASS")

    def test_pipeline_freezes_comparison_without_changing_published_picks(self):
        source = (NOW-timedelta(minutes=10), NOW, URL, {
            ("2030-12-21", "B", "A", "A"): {"Guard, Test": "Out"},
            ("2030-12-21", "B", "A", "B"): {"Center, Test": "Available"}})
        with patch("service.fetch_session_events", return_value=[GAME]), patch("service._upcoming", return_value=True), \
                patch("service.fetch_nba_team_profiles", return_value=PROFILES), \
                patch("service.utc_now_iso", return_value=NOW.isoformat()), \
                patch("service.fetch_odds", return_value=[]), patch("service.fetch_report", return_value=source), \
                patch("nba_rotation_history.collect", return_value=(Rotation(boxes(), NOW), [])):
            auto = build_nba_snapshot(NOW.date(), history_store=Mock(spec=SupabaseSnapshotStore))
            original = build_nba_snapshot(NOW.date())
        a, b = auto.events[0], original.events[0]
        self.assertEqual(a.projection, b.projection)
        self.assertEqual(a.recommendations, b.recommendations)
        self.assertEqual(a.model_inputs["nba_v41"]["status"], "shadow_only")
        rows = auto.as_dict()["events"]
        self.assertEqual(coverage("nba", NOW.date(), rows, generated=NOW)["nba_v41"]["shadow_only"], 1)
        item = dict(rows[0], capture_schema=3, captured_at=NOW.isoformat())
        pair = _box(item, summary(), NOW+timedelta(days=1))["v41_pair"]
        self.assertEqual(set(pair["markets"]), {"moneyline"})
