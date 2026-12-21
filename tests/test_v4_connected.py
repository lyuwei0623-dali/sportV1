import os
import shutil
import subprocess
import unittest
from copy import deepcopy
from datetime import date
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

import test_v4_pipeline as fixtures
from storage import StorageError
from storage import SupabaseSnapshotStore
from v4_members import member_data, member_html, read_feed
from v4_jobs import Budget, maintain
from v4_pipeline import preview_results


class Connected(unittest.TestCase):
    def setUp(self):
        f = fixtures.OfflineV4()
        f.setUp()
        self.f = f
        self.key = date.fromisoformat(f.snap["date_key"])
        self.row = dict(sport="nba", date_key=self.key.isoformat(),
                        automatic_payload=f.snap, automatic_at=f.item["captured_at"],
                        published_payload=None, published_at=None)
        self.store = Mock(spec=SupabaseSnapshotStore)
        self.store.TABLE = "fixtures"
        self.store._row.return_value = self.row
        self.store._request.return_value = [{"sport": "nba"}]

    def test_member_published_priority_and_private_fields(self):
        manual = deepcopy(self.f.snap)
        item = manual["events"][0]
        item["event"].update(home="</script><img>", away="Golden State Warriors")
        item.update(manual_calibration={"test": 1}, warnings=["DO_NOT_EXPORT"])
        self.row.update(published_payload=manual)
        self.store.TABLE = "fixtures"
        self.store._request.return_value = [self.row]
        feed = read_feed(self.store, self.f.now)
        self.assertEqual(self.store._request.call_args.args[0], "GET")
        self.assertEqual(feed["games"][0]["away"], "金州勇士")
        self.assertTrue(feed["games"][0]["manual"])
        page = member_html(feed)
        for term in ("</script><img>", "DO_NOT_EXPORT", "demo.js", "nba:1"):
            self.assertNotIn(term, page)

    def test_legacy_and_references_not_counted(self):
        snap, _ = preview_results(self.f.snap, self.f.final, self.f.after)
        self.row.update(automatic_payload=snap)
        game = member_data([self.row], self.f.after)["games"][0]
        self.assertEqual(game["final"], [100, 119])
        self.assertEqual([p[3] for p in game["picks"]], ["won", None, None])
        snap["events"][0].pop("capture_schema")
        game = member_data([self.row], self.f.after)["games"][0]
        self.assertIsNone(game["picks"][0][3])

    def test_unknown_and_injury_snapshot(self):
        self.f.item["projection"] = None
        self.f.item["model_inputs"] = {"nba_availability": {
            "reported_at": "2030-11-13T01:00:00Z", "observed_at": "2030-11-13T03:00:00Z",
            "sides": {"home": {"status": "reported", "out_count": 2, "uncertain_count": 1}}}}
        game = member_data([self.row], self.f.now)["games"][0]
        self.assertIsNone(game["score"])
        self.assertIsNone(game["odds"])
        self.assertEqual(game["injuries"], [["home", 2, 1, "11/13 09:00", "11/13 11:00"]])
        self.assertTrue(all(p[2] is None for p in game["picks"]))

    def test_injury_breakdown_is_disjoint_private_and_read_only(self):
        listed = {f"PRIVATE_{n}": status for n, status in enumerate(
            ["Out"] * 3 + ["Doubtful"] + ["Questionable"] * 2 + ["Probable"] * 4 + ["Available"])}
        side = dict(status="reported", out_count=3, uncertain_count=7, listed=listed)
        self.f.item["model_inputs"] = {"nba_availability": {
            "reported_at": "2030-11-13T01:00:00Z", "observed_at": "2030-11-13T03:00:00Z",
            "sides": {"away": side, "home": dict(status="reported", out_count=0, uncertain_count=0,
                                                  listed={"PRIVATE_OTHER": "Available"})}}}
        original = deepcopy(self.row)
        feed = member_data([self.row], self.f.now)
        away, home = feed["games"][0]["injuries"]
        self.assertEqual(away, ["away", 3, 7, "11/13 09:00", "11/13 11:00",
                                {"Doubtful": 1, "Questionable": 2, "Probable": 4}])
        self.assertEqual(home[-1], {"Doubtful": 0, "Questionable": 0, "Probable": 0})
        self.assertNotIn("PRIVATE_", str(feed))
        self.assertEqual(self.row, original)

    def test_injury_unverifiable_split_preserves_only_totals(self):
        side = dict(status="reported", out_count=1, uncertain_count=1)
        self.f.item["model_inputs"] = {"nba_availability": {
            "reported_at": "2030-11-13T01:00:00Z", "observed_at": "2030-11-13T03:00:00Z",
            "sides": {"home": side, "away": {"status": "unknown"}}}}
        for listed in (None, {}, ["Out"], {"A": "Out"}, {"A": "Probable"},
                       {"A": "Out", "B": "Probable", "C": "unknown"}):
            side["listed"] = listed
            game = member_data([self.row], self.f.now)["games"][0]
            self.assertEqual(game["injuries"], [["home", 1, 1, "11/13 09:00", "11/13 11:00"]])

    def test_empty_and_wrong_identity(self):
        self.assertFalse(member_data([], self.f.now)["games"])
        self.row["sport"] = "football"
        with self.assertRaises(StorageError):
            member_data([self.row], self.f.now)

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_status_labels_in_sidebar_details_and_report(self):
        feed = member_data([self.row], self.f.now)
        feed["games"][0]["injuries"] = [
            ["away", 3, 3, "12/21 18:45", "12/21 18:57", {"Doubtful": 0, "Questionable": 2, "Probable": 1}],
            ["home", 1, 2, "12/21 18:45", "12/21 18:57"]]
        script = r"""
const vm=require('node:vm'), assert=require('node:assert');
const html=require('node:fs').readFileSync(0,'utf8');
const els={}, doc={querySelector:k=>els[k]??={remove(){}},querySelectorAll:()=>[],addEventListener:()=>{}};
const ctx=vm.createContext({document:doc});
for(const match of html.matchAll(/<script>([\s\S]*?)<\/script>/g))vm.runInContext(match[1],ctx);
for(const expr of ['rightbar()', 'card(games[0])', 'infoPage()']){
 const out=vm.runInContext(expr,ctx);
 assert.doesNotMatch(out,/待定|undefined|NaN/);
 const rows=out.split('<div class="availability">');
 assert.equal(rows.length,3);
 for(const [label,n] of [['確定缺陣',3],['大概率缺陣',0],['出賽存疑',2],['大概率出賽',1]])
   assert.ok(rows[1].includes('<dt>'+label+'</dt><dd>'+n+' 人</dd>'));
 assert.match(rows[1],/發布 12\/21 18:45 · 取得 12\/21 18:57/);
 assert.match(rows[2],/另有出賽未定<\/dt><dd>2 人/);
 assert.match(rows[2],/無法細分/);
 assert.doesNotMatch(rows[2],/大概率出賽|出賽存疑|大概率缺陣/);
}
"""
        result = subprocess.run(["node", "-e", script], input=member_html(feed), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr[:600])

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_connected_script_renders_without_demo(self):
        # Run trusted template with synthetic data, including the empty-state path.
        script = """
const vm=require('node:vm'), assert=require('node:assert');
const html=require('node:fs').readFileSync(0,'utf8');
const els={}, doc={querySelector:k=>els[k]??={remove(){}},querySelectorAll:()=>[],addEventListener:()=>{}};
const ctx=vm.createContext({document:doc});
for(const match of html.matchAll(/<script>([\\s\\S]*?)<\\/script>/g))vm.runInContext(match[1],ctx);
for(let i=0;i<5;i++){
 vm.runInContext('page='+i+';render()',ctx);
 const output=els['#app'].innerHTML;
 assert.ok(output.length>500);
 assert.ok(!/示範|undefined|NaN|DL-0001|腳踝不適/.test(output));
}
"""
        for rows in ([], [self.row], [self.row]):
            page = member_html(member_data(rows, self.f.now), "2030-11-16T00:00:00Z")
            result = subprocess.run(["node", "-e", script], input=page, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr[:600])
            if rows:
                self.f.item["projection"] = None

    @patch("v4_jobs._odds")
    def test_low_or_unknown_credit_stops(self, odds):
        for value in (None, 102):
            odds.reset_mock()
            odds.return_value = (value, [])
            b = Budget("fixture", 3, 100)
            self.assertEqual(b.fetch("NBA"), [])
            self.assertEqual(b.fetch("MLB"), [])
            self.assertEqual(odds.call_count, 1)

    @patch("v4_jobs._odds")
    def test_refresh_once_per_batch_and_lock(self, odds):
        odds.side_effect = [(105, []), (102, self.f.batches["NBA"])]
        budget = Budget("fixture", 3, 100)
        report = maintain(self.store, "nba", self.key, budget, clock=lambda: self.f.now, write=True)
        self.assertEqual(report["refreshed"], 1)
        self.assertTrue(budget.fetch("NBA"))
        self.assertFalse(budget.fetch("MLB"))
        self.assertEqual(odds.call_count, 2)
        kw = self.store._request.call_args.kwargs
        self.assertEqual(kw["params"]["published_at"], "is.null")
        self.assertNotIn("published_payload", kw["body"])
        self.assertIsNone(self.f.item["market"])

    @patch("v4_jobs.fetch_session_results")
    def test_separate_versions_dry_run_and_conflict(self, fetch):
        fetch.return_value = self.f.final
        published = deepcopy(self.f.snap)
        published.update(release_type="manual_calibrated")
        self.row.update(published_payload=published, published_at=self.row["automatic_at"])
        budget = Mock()
        report = maintain(self.store, "nba", self.key, budget, clock=lambda: self.f.after)
        self.assertEqual(report, dict(state="preview", automatic_settled=1, published_settled=1))
        self.store._request.assert_not_called()
        budget.fetch.assert_not_called()
        self.store._request.return_value = []
        with self.assertRaises(StorageError):
            maintain(self.store, "nba", self.key, budget, clock=lambda: self.f.after, write=True)
        self.assertEqual(self.store._request.call_count, 1)
        self.assertIn("published_payload", self.store._request.call_args.kwargs["body"])
        self.assertNotIn("settlement", published["events"][0])

    @patch("v4_jobs.fetch_session_results")
    def test_no_repeated_final_writes(self, fetch):
        settled, _ = preview_results(self.f.snap, self.f.final, self.f.after)
        self.row["automatic_payload"] = settled
        maintain(self.store, "nba", self.key, None, write=True, clock=lambda: self.f.after)
        self.store._request.assert_not_called()
        fetch.assert_not_called()

    @patch.dict(os.environ, V4_MEMBER_VIEW="0", V4_MEMBER_LEGACY_ONLY="0")
    def test_v4_default_ignores_old_preview_flag_and_preserves_guard(self):
        code = """
import streamlit as st
from app import _guarded_member_page
from storage import SupabaseSnapshotStore
from unittest.mock import Mock
store = Mock(spec=SupabaseSnapshotStore)
store.base = 'mock-v4'
_guarded_member_page(store)
"""
        from membership import MemberError
        info = {"label": "test", "expires_at": "2030-11-16T00:00:00Z"}
        feed = member_data([self.row], self.f.now)
        with patch("app._v4_feed", return_value=feed) as reader, patch("app.MemberRepository") as repo:
            validate = repo.return_value.validate
            validate.side_effect = MemberError("unavailable")
            app = AppTest.from_string(code).run()
            reader.assert_not_called()
            self.assertTrue(app.error)
            self.assertFalse(app.get("bidi_component"))
            validate.side_effect = [info, MemberError("unavailable")]
            app = AppTest.from_string(code).run()
            self.assertFalse(app.get("bidi_component"))
            validate.side_effect = [info, info]
            app = AppTest.from_string(code).run()
            self.assertFalse(app.error)
            self.assertFalse(app.exception)
            self.assertTrue(app.get("bidi_component"))

    @patch.dict(os.environ, V4_MEMBER_VIEW="0", V4_MEMBER_LEGACY_ONLY="0")
    def test_admin_preview_never_offers_legacy_table(self):
        code = """
from app import _member_page
from storage import SupabaseSnapshotStore
from unittest.mock import Mock
store = Mock(spec=SupabaseSnapshotStore)
store.base = "fixture"
store.get_member_snapshot.return_value = (None, "")
_member_page(store)
"""
        with patch("app._v4_feed", return_value=member_data([self.row], self.f.now)) as reader:
            at = AppTest.from_string(code).run()
            self.assertFalse(at.radio)
            self.assertTrue(at.get("bidi_component"))
            reader.assert_called_once()
            os.environ["V4_MEMBER_LEGACY_ONLY"] = "1"
            at = AppTest.from_string(code).run()
            self.assertFalse(at.date_input)
            self.assertTrue(at.get("bidi_component"))
            self.assertEqual(reader.call_count, 2)
