"""Public-view contract with synthetic snapshots only."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from html import escape
from pathlib import Path
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest
import test_v4_pipeline as fixtures
from v4_members import dashboard_assets, guest_data, member_data
from v4_pipeline import preview_refresh, preview_results


class GuestTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.OfflineV4()
        self.f.setUp()
        self.snap, _ = preview_refresh(self.f.snap, self.f.batches, self.f.now, 3)
        self.final, _ = preview_results(self.snap, self.f.final, self.f.after)

    def feed(self, snapshot, now):
        row = dict(sport="nba", date_key=snapshot["date_key"],
                   automatic_payload=self.f.snap, published_payload=snapshot)
        return member_data([row], now)

    def test_public_allowlist(self):
        for snap, now in [(self.snap, self.f.now), (self.snap, self.f.after),
                          (self.final, self.f.after), (self.final, self.f.now)]:
            feed = self.feed(snap, now)
            feed["member_info"] = "PRIVATE"
            game = feed["games"][0]
            game.update(unknown="PRIVATE", injuries=["PRIVATE"], chance=87.3, odds=[12.7, 0, 87.3])
            before = deepcopy(feed)
            public = guest_data(feed)
            self.assertEqual(feed, before)
            self.assertNotIn("PRIVATE", json.dumps(public))
            self.assertEqual(set(public), {"games", "anchor", "initial", "first", "last", "archive", "guest"})
            row = public["games"][0]
            self.assertEqual(set(row), {"id", "day", "t", "league", "away", "home",
                                        "started", "status", "final", "results"})
            if row["final"]:
                self.assertEqual(row["final"], [100, 119])
                self.assertEqual(row["results"], [[p[0], p[1], p[3]] for p in game["picks"]])
            else:
                self.assertEqual(row["results"], [None, None, None])
            self.assertNotIn("87.3", json.dumps(public))

    def test_reference_missing_evidence_and_postponement_excluded(self):
        snap, _ = preview_results(self.f.snap, self.f.final, self.f.after)
        public = guest_data(self.feed(snap, self.f.after))
        self.assertEqual(public["games"][0]["results"], [["home", None, "won"], None, None])
        for change in ("legacy", "postponed"):
            bad = deepcopy(self.final)
            if change == "legacy":
                bad["events"][0].pop("capture_schema")
            else:
                bad["events"][0]["event"]["metadata"]["status"] = "PST"
            self.assertFalse(any(guest_data(self.feed(bad, self.f.after))["games"][0]["results"]))

    def test_archive_contains_only_public_results_and_correct_taipei_days(self):
        from app import _v4_feed
        from time_utils import TAIPEI
        older = deepcopy(self.final)
        older["date_key"] = "2030-09-30"
        item = older["events"][0]
        item["event"].update(event_id="nba:archive", kickoff="2030-09-30T16:00:00Z")
        item["captured_at"] = "2030-09-30T14:00:00Z"
        store = Mock()
        store.get_member_snapshot.side_effect = lambda sport, key: (
            (older if sport == "nba" and key == older["date_key"] else None), "")
        with patch("v4_members.taipei_now", return_value=self.f.after.astimezone(TAIPEI)):
            feed = guest_data(_v4_feed(store, date(2030, 10, 1)))
        self.assertEqual(feed["archive"], "2030-10-01")
        self.assertEqual(len(feed["games"]), 1)
        row = feed["games"][0]
        self.assertEqual((row["day"], row["t"]), ("2030-10-01", "00:00"))
        self.assertEqual(row["results"][0], ["home", None, "won"])
        self.assertNotIn("chance", row)
        self.assertNotIn("picks", row)
        self.assertNotIn("odds", row)

    def test_guest_entry_without_device_and_public_deep_link(self):
        store = Mock()
        store.get_member_snapshot.side_effect = lambda sport, key: (
            (self.final if sport == "nba" and key == self.final["date_key"] else None), "")
        with patch.dict(os.environ, APP_ADMIN_PASSWORD="test-only"), patch(
                "membership_ui.browser_device", return_value=None) as device, patch(
                "membership_ui.repository") as repo, patch("snapshot_rescue.ensure_started") as rescue, patch(
                "storage.create_store", return_value=(store, "test")), patch(
                "v4_members.taipei_now", return_value=self.f.after):
            app = AppTest.from_file("../app.py").run()
            self.assertFalse(app.query_params)
            direct = AppTest.from_file("../app.py")
            direct.query_params.update(view="guest", role="admin", member="1")
            direct.run()
            self.assertNotIn("view", direct.query_params)
            self.assertIn("role", direct.query_params)
            for view in (app, direct):
                self.assertFalse(view.exception or view.error or view.text_input or view.radio)
                component = view.get("bidi_component")[0].proto
                self.assertIn("官方賴@qaz0345", component.html_content)
                self.assertIn("line.me/R/ti/p/%40qaz0345", component.html_content)
                data = json.loads(component.json)
                self.assertTrue(data["guest"])
                self.assertEqual(data["games"][0]["final"], [100, 119])
                self.assertNotIn("picks", data["games"][0])
                self.assertNotIn("role", view.session_state)
            device.assert_not_called()
            repo.assert_not_called()
            rescue.assert_not_called()
            self.assertEqual({c[0] for c in store.mock_calls}, {"get_member_snapshot"})

    def test_one_url_login_and_cancel_preserve_cooldown(self):
        store = Mock()
        store.get_member_snapshot.return_value = (None, "")
        with patch.dict(os.environ, APP_ADMIN_PASSWORD="test-only"), patch(
                "storage.create_store", return_value=(store, "test")), patch(
                "membership_ui.browser_device", return_value=None):
            app = AppTest.from_file("../app.py").run()
            app.session_state["login_retry_after"] = 9999999999
            with patch("v4_members.render_guest_dashboard", return_value=Mock(login=True)):
                app.run()
            self.assertFalse(app.exception or app.query_params)
            self.assertEqual(app.subheader[0].value, "會員登入")
            self.assertIn("官方賴@qaz0345", "".join(h.proto.body for h in app.get("html")))
            self.assertTrue(app.button[0].disabled)
            app.button(key="v4_guest_entry").click().run()
            self.assertFalse(app.exception or app.query_params or app.text_input)
            self.assertTrue(json.loads(app.get("bidi_component")[0].proto.json)["guest"])
            self.assertNotIn("role", app.session_state)
            self.assertEqual(app.session_state["login_retry_after"], 9999999999)

    def test_guest_failure_is_safe_and_back_does_not_reset_lockout(self):
        with patch.dict(os.environ, APP_ADMIN_PASSWORD="test-only"), patch(
                "storage.create_store", side_effect=RuntimeError("PRIVATE")), patch(
                "membership_ui.browser_device", return_value=None):
            app = AppTest.from_file("../app.py")
            app.query_params["view"] = "guest"
            app.session_state["login_retry_after"] = 9999999999
            app.run()
            self.assertNotIn("PRIVATE", app.error[0].value)
            self.assertFalse(app.get("bidi_component"))
            app.button(key="guest_back").click().run()
            self.assertNotIn("view", app.query_params)
            self.assertEqual(app.session_state["login_retry_after"], 9999999999)
            self.assertEqual(app.subheader[0].value, "會員登入")

    @unittest.skipUnless(shutil.which("node"), "requires node")
    def test_navigation_and_month_totals(self):
        feed = guest_data(self.feed(self.final, self.f.after))
        template = feed["games"][0]
        for i, outcome in enumerate(("half_won", "half_lost", "push")):
            other = deepcopy(template)
            other["id"] = str(i) * 24
            other["results"][0][2] = outcome
            feed["games"].append(other)
        pending = guest_data(self.feed(self.snap, self.f.after))["games"][0]
        feed["games"].append(dict(pending, id="5"*24))
        script = """
const {js,data}=JSON.parse(require('fs').readFileSync(0,'utf8'));
const assert=require('node:assert/strict'),els={},listeners={};
const root={querySelector:s=>els[s]??={remove(){}},querySelectorAll:()=>[],
 addEventListener:(type,fn)=>listeners[type]=fn,scrollIntoView(){}};
const mount=Function(js.replace('export default function','return function'))();
let action;
const draw=()=>mount({data,parentElement:{querySelector:()=>root},
 setTriggerValue:k=>action=k,setStateValue:(k,v)=>action=v});
const click=dataset=>listeners.click({target:{closest:()=>({dataset})}});
const html=()=>els['#app'].innerHTML;
draw();
assert.match(html(),/會員登入查看賽前預測/);
assert.match(html(),/最終比分/);
assert.doesNotMatch(html(),/勝率預估|讓分過盤率|預估比分|傷兵情報|管理員預覽|NaN|undefined/);
assert.doesNotMatch(els['#nav'].innerHTML,/會員中心|傷兵情報/);
click({page:'1'});assert.match(html(),/2 勝　1 敗　1 走/);
assert.doesNotMatch(html(),/會員登入查看賽前預測/);
click({market:'1'});assert.match(html(),/4 勝　0 敗　0 走/);
click({month:'-1'});assert.equal(action,'2030-10-01');
assert.match(html(),/正在載入當月/);
data.archive=action;draw();assert.match(html(),/10 月合計/);
assert.match(html(),/0 勝　0 敗　0 走/);
click({page:'2'});assert.match(html(),/數據統計/);
click({login:''});assert.equal(action,'login');
"""
        run = subprocess.run(["node", "-e", script], input=json.dumps(
            dict(js=dashboard_assets()["js"], data=feed)), capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr[:600])

    @unittest.skipUnless(shutil.which("google-chrome"), "Chrome unavailable")
    def test_guest_component_desktop_and_phone(self):
        assets = dashboard_assets()
        data = guest_data(self.feed(self.final, self.f.after))
        pending = guest_data(self.feed(self.snap, self.f.now))["games"][0]
        data["games"].append(dict(pending, id="4"*24))
        page = """<!doctype html><meta charset="utf-8"><body style="margin:0"><div id="host"></div>
        <script type="module">
        const host=document.getElementById('host'), root=host.attachShadow({mode:'open'});
        root.innerHTML=SHELL;
        DASHBOARD
        const data=FEED;
        let login=false;
        dashboard({parentElement:root,data,setTriggerValue:k=>login=k==='login'});
        const el=s=>root.querySelector(s);
        if(!getComputedStyle(el('header .bar'),'::before').backgroundImage.includes('data:image/webp;base64,'))
          throw Error('guest masthead');
        if(host.scrollWidth>innerWidth+1||!el('.vd-line')||!el('.guest-cta')||el('.chance'))throw Error('guest');
        if(!el('nav [data-page="2"]').offsetWidth)throw Error('stats hidden');
        el('nav [data-page="1"]').click();
        if(!el('.history-totals')||!el('.pick.won')||el('.guest-cta')||
           el('article').innerText.includes('%')||host.scrollWidth>innerWidth+1)throw Error('history');
        el('.guest-login').click();
        if(login)parent.document.body.setAttribute('data-tested','yes');
        </script>"""
        page = page.replace("SHELL", json.dumps("<style>"+assets["css"]+"</style>"+assets["html"]))
        page = page.replace("FEED", json.dumps(data)).replace("DASHBOARD", assets["js"])
        for width in (1440, 390, 360):
            outer = f'<!doctype html><body><iframe width="{width}" height="850" srcdoc="{escape(page)}"></iframe>'
            with tempfile.TemporaryDirectory() as folder:
                # Embedded artwork makes a data: URL too large for a single Linux argv entry.
                fixture = Path(folder) / "dashboard.html"
                fixture.write_text(outer, encoding="utf-8")
                run = subprocess.run(["google-chrome", "--headless", "--disable-gpu",
                                      "--disable-background-networking", "--user-data-dir="+folder,
                                      f"--window-size={width},900", "--dump-dom",
                                      fixture.as_uri()],
                                     text=True, capture_output=True, timeout=25)
                self.assertIn('<body data-tested="yes">', run.stdout[:500], f"guest layout failed at {width}")
