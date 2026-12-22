from copy import deepcopy
from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

from forecasting import basketball_projection
from early_snapshots import run_early
from models import DailySnapshot, Event, EventAnalysis, Market
from nba_rotation import Rotation, verified_lists
from nba_rotation_history import collect, _box
from service import build_nba_snapshot
from storage import SupabaseSnapshotStore
from time_utils import parse_time, SESSION_POLICY
from v4_members import read_rows

NOW = parse_time("2030-12-21T17:10Z")
GAME = Event("nba:1234", "nba", "2030-12-22T01:00Z", "A", "B", "NBA",
             dict(source="espn", home_team_id=1, away_team_id=2))
BASE = basketball_projection(105, 105, "baseline")
URL = "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2030-12-21_12_00PM.pdf"


def report(status="Probable", name="Guard, Test"):
    home = dict(listed={name: status}, out_count=int(status == "Out"),
                uncertain_count=int(status not in ("Available", "Out")), status="reported")
    away = dict(listed={"Center, Test": "Available"}, out_count=0, uncertain_count=0, status="reported")
    return dict(version=1, used_for_probability=False, status="reported",
                source_url=URL, reported_at="2030-12-21T17:00Z", observed_at=NOW.isoformat(),
                sides=dict(home=home, away=away))


def training():
    # Equal team baselines. A missed 30-minute role corresponds to a six point
    # residual in this synthetic fixture only. Probable DNP rate = 5/25.
    boxes = []
    for n in range(30):
        day = NOW - timedelta(days=32-n)
        absent = n >= 5 and n % 5 == 0
        other = n >= 5 and n % 5 == 1
        boxes.append(dict(id=f"nba:{n}", kickoff=day.isoformat(),
                          observed=(day+timedelta(hours=4)).isoformat(),
                          captured=(day-timedelta(hours=4)).isoformat(), home="A", away="B",
                          listed=dict(home={"test guard": "Probable"}, away={"test center": "Questionable"})
                          if n >= 5 else None,
                          minutes={"home": {"test guard": 0 if absent else 30, "test bench": 10},
                                   "away": {"test center": 0 if other else 30}},
                          residual=6*(int(other)-int(absent))))
    return boxes


class PlayerShadow(TestCase):
    def test_automatic_recovery_keeps_original_rotations_and_time(self):
        store = Mock(spec=SupabaseSnapshotStore)
        store.get_member_snapshot.return_value = (None, "")
        store.get_automatic_snapshot.return_value = None
        shadow = Rotation(training(), NOW).compare(GAME, BASE, report())
        inputs = dict(nba_rotation_shadow=shadow, nba_availability=report())
        first = EventAnalysis(GAME, BASE, None, (), model_inputs=inputs)
        key = "2030-12-21"
        initial = DailySnapshot("nba", key, NOW.isoformat(), (first,), (), nba_rotation_batch=({"id": "nba:1"},))
        with patch.dict("early_snapshots.BUILDERS", nba=Mock(return_value=initial)):
            saved = run_early(store, "nba", "recover", clock=lambda: NOW)
        self.assertEqual(saved["coverage"]["rotation"]["shadow_only"], 1)
        prior = store.save_early_automatic.call_args.args[2]
        store.get_automatic_snapshot.return_value = prior
        store.get_member_snapshot.return_value = (prior, "自動更新推薦｜尚未人工校正")
        later = NOW + timedelta(hours=1)
        market = Market("book", later.isoformat(), -1.5, 210)
        new = EventAnalysis(GAME, BASE, market, ())
        next_snap = DailySnapshot("nba", key, later.isoformat(), (new,), ())
        result = run_early(store, "nba", "recover", clock=lambda: later, builder=Mock(return_value=next_snap))
        self.assertEqual(result["added_markets"], 2)
        updated = store.save_early_automatic.call_args.args[2]
        self.assertEqual(updated["nba_rotation_batch"], [{"id": "nba:1"}])
        self.assertEqual(updated["events"][0]["model_inputs"], inputs)
        self.assertEqual(updated["events"][0]["projection_captured_at"], NOW.isoformat())

    def test_probable_uses_observed_dnp_and_minutes_not_headcount(self):
        model = Rotation(training(), NOW)
        data = report()
        before = deepcopy(data)
        core = model.compare(GAME, BASE, data)
        bench = model.compare(GAME, BASE, report(name="Bench, Test"))
        self.assertEqual(core["status"], "shadow_only")
        self.assertEqual(core["decision"], "PASS")
        self.assertEqual(core["supported_minutes_at_risk"]["home"], 6)
        self.assertEqual(bench["supported_minutes_at_risk"]["home"], 2)
        self.assertEqual(core["home_margin"], -1.2)
        self.assertLess(model.compare(GAME, BASE, report("Out"))["home_win"], core["home_win"])
        self.assertLess(core["home_win"], bench["home_win"])
        self.assertLess(bench["home_win"], BASE.home_win)
        self.assertEqual(data, before)
        self.assertNotIn("guard", str(core))
        self.assertEqual(model.compare(GAME, BASE, report("Available"))["covered"], {})

    def test_partial_role_sensitivity_never_scored_as_full_forecast(self):
        model = Rotation(training(), NOW)
        data = report()
        home = data["sides"]["home"]
        home["listed"]["Unmatched, New"] = "Out"
        home["out_count"] = 1
        result = model.compare(GAME, BASE, data)
        self.assertEqual(result["status"], "partial_coverage")
        self.assertEqual(result["covered"], {"Probable": 1})
        self.assertEqual(result["matched_only"]["home_margin"], -1.2)
        self.assertNotIn("home_win", result)
        self.assertNotIn("Unmatched", str(result))

    def test_status_specific_support_both_sides_and_no_future_evidence(self):
        boxes = training()
        for row in boxes[5:]:
            row["listed"]["away"] = {"test center": "Doubtful"}
            row["minutes"]["away"]["test center"] = 0
        model = Rotation(boxes, NOW)
        self.assertEqual(model.compare(GAME, BASE, report("Questionable"))["missing"], {"status": 1})
        self.assertEqual(model.compare(GAME, BASE, report("Doubtful"))["missing"], {"status": 1})
        self.assertEqual(model.compare(GAME, BASE, report(name="Center, Test"))["missing"], {"rotation": 1})
        future = deepcopy(boxes[0])
        future["observed"] = (NOW + timedelta(seconds=1)).isoformat()
        self.assertEqual(len(Rotation([future], NOW).seen), 0)
        with self.assertRaises(ValueError):
            Rotation([*boxes, boxes[0]], NOW)
        self.assertEqual(Rotation([], NOW).compare(GAME, BASE, report())["status"], "partial_coverage")
        data = report()
        data["sides"]["away"].update(listed={"Center, Test": "Questionable"}, uncertain_count=1)
        self.assertEqual(Rotation(training(), NOW).compare(GAME, BASE, data)["home_margin"], 0)
        data["sides"]["home"]["out_count"] = 2
        self.assertIsNone(verified_lists(data, NOW, parse_time(GAME.kickoff)))
        for invalid in (dict(status="partial"), dict(source_url="private"),
                        dict(reported_at=GAME.kickoff), dict(used_for_probability=True)):
            self.assertEqual(model.compare(GAME, BASE, {**report(), **invalid})["status"], "missing_evidence")

    def test_final_box_only_exact_id_team_time_and_frozen_forecast(self):
        def team(t):
            players = [dict(athlete=dict(displayName=f"Starter {i}"), stats=["40"]) for i in range(6)]
            players.append(dict(athlete=dict(displayName="Test Guard"), didNotPlay=True, stats=[]))
            return dict(team=dict(id=t), statistics=[dict(labels=["MIN"], athletes=players)])
        payload = dict(header=dict(id="1234", competitions=[dict(date=GAME.kickoff,
            status=dict(type=dict(name="STATUS_FINAL")), competitors=[
                dict(homeAway="home", team=dict(id="1"), score="100"),
                dict(homeAway="away", team=dict(id="2"), score="99")])]),
            boxscore=dict(players=[team(1), team(2)]))
        item = dict(event=GAME.__dict__, capture_schema=3, captured_at=NOW.isoformat(),
                    model_inputs=dict(nba_availability=report(), nba_rotation_shadow=dict(
                        cutoff=NOW.isoformat(), status="shadow_only", version=1, decision="PASS", home_win=.75)),
                    projection=dict(home_expected=105, away_expected=105, home_win=.5))
        after = NOW + timedelta(days=1)
        self.assertIsNone(_box(item, payload, NOW))
        valid = _box(item, payload, after)
        self.assertEqual(valid["minutes"]["home"]["test guard"], 0)
        self.assertEqual(valid["brier"], [.25, .0625])
        self.assertEqual(valid["residual"], 1)
        self.assertNotIn("listed", _box(dict(item, projection_captured_at="2030-12-21T16:00Z"), payload, after))
        store = Mock(spec=SupabaseSnapshotStore, TABLE=SupabaseSnapshotStore.TABLE)
        row = dict(date_key="2030-12-21", automatic_payload=dict(date_key="2030-12-21",
                   date_policy=SESSION_POLICY, sport="nba", events=[item]))
        store._request.side_effect = [[], [row, row], [dict(batch=[valid])], [row]]
        read = Mock(return_value=payload)
        for count in [1, 0]:
            rotation, batch = collect(store, after.date(), clock=lambda: after, fetch=read)
            self.assertEqual(len(batch), count)
            self.assertEqual(rotation.pairs, [[.25, .0625]])
        read.assert_called_once()
        self.assertTrue(all(call.args[0] == "GET" for call in store._request.call_args_list))
        for change in (dict(home_team_id=3), dict(away_team_id=1)):
            foreign = dict(item, event=dict(item["event"], metadata={**GAME.metadata, **change}))
            self.assertIsNone(_box(foreign, payload, after))
        payload["header"]["id"] = "999"
        self.assertIsNone(_box(item, payload, after))
        row["automatic_payload"]["nba_rotation_batch"] = [valid]
        store._request.side_effect = [[dict(row, sport="nba")]]
        self.assertNotIn("nba_rotation_batch", str(read_rows(store, NOW.date(), NOW.date())))

    def test_scheduled_builder_preserves_official_model_on_success_and_outage(self):
        profile = dict(games=10, win_pct=.5, against=109)
        profile["for"] = 110
        source = (parse_time("2030-12-21T17:00Z"), NOW, URL, {
            ("2030-12-21", "B", "A", "A"): {"Guard, Test": "Probable"},
            ("2030-12-21", "B", "A", "B"): {"Center, Test": "Available"}})
        with patch("service.fetch_session_events", return_value=[GAME]), patch("service._upcoming", return_value=True), \
             patch("service.fetch_nba_team_profiles", return_value={1: profile, 2: profile}), \
             patch("service.fetch_odds", return_value=[]), patch("service.fetch_report", return_value=source), \
             patch("nba_rotation_history.collect", side_effect=[(Rotation(training(), NOW), []), ValueError("private")]):
            snapshots = [build_nba_snapshot(NOW.date(), history_store=Mock(spec=SupabaseSnapshotStore))
                         for _ in range(2)]
        a, b = [s.events[0] for s in snapshots]
        self.assertEqual(a.model_inputs["nba_rotation_shadow"]["status"], "shadow_only")
        self.assertEqual(a.model_inputs["nba_availability"]["usage"]["home"]["players"]["Guard, Test"],
                         {"minutes": 30, "games": 10})
        self.assertEqual(b.model_inputs["nba_rotation_shadow"]["status"], "history_read_failed")
        self.assertNotIn("private", str(b))
        self.assertEqual(a.projection, b.projection)
        self.assertEqual(a.recommendations, b.recommendations)
        self.assertTrue(all(r.decision.startswith("PASS") and not r.actionable for r in a.recommendations))
