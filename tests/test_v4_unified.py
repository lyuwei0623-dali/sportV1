from html import escape
from pathlib import Path
import json
import shutil
import subprocess
import tempfile
import unittest
from copy import deepcopy
from datetime import date, datetime
from unittest.mock import patch

import test_v4_pipeline as fixtures
from early_snapshots import phase_day, run_early
from forecasting import probability_recommendations, score_projection
from models import Event, EventAnalysis, Market
from providers import fetch_final_results, fetch_espn_football_standings
from storage import LocalSnapshotStore
from v4_finals import ScoreCache
from v4_members import archive_day, dashboard_assets, member_data
from v4_pipeline import preview_refresh


class MemberFinals(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.OfflineV4()
        self.f.setUp()
        self.row = dict(sport="nba", date_key=self.f.snap["date_key"], automatic_payload=self.f.snap)

    def test_published_markets_graded_without_writing_or_changing_predictions(self):
        f = self.f
        manual, _ = preview_refresh(f.snap, f.batches, f.now, 3)
        manual["events"][0]["manual_calibration"] = {"confirmed": True}
        self.row["published_payload"] = manual
        before = deepcopy(self.row)
        with patch("v4_finals.scores.lookup", return_value=f.final) as lookup:
            pending = member_data([self.row], f.now, auto_check=True)["games"][0]
            lookup.assert_not_called()
            game = member_data([self.row], f.after, auto_check=True)["games"][0]
            lookup.assert_called_once_with("nba", date(2030,11,14), "NBA", False)
        self.assertEqual(game["final"], [100,119])
        self.assertTrue(game["manual"] and game["public_final"])
        self.assertEqual([p[:3] for p in pending["picks"]], [p[:3] for p in game["picks"]])
        self.assertTrue(all(p[3] for p in game["picks"]))
        self.assertEqual(self.row, before)

    def test_late_schedule_gets_score_only_and_existing_final_is_never_replaced(self):
        f = self.f
        f.item.update(captured_at=f.after.isoformat(), projection=None, recommendations=[])
        with patch("v4_finals.scores.lookup", return_value=f.final) as lookup:
            late = member_data([self.row], f.after, auto_check=True)["games"][0]
            self.assertEqual(late["final"], [100,119])
            self.assertTrue(late["late"])
            self.assertTrue(all(not p[3] for p in late["picks"]))
            f.item["settlement"] = dict(status="final", home_score=104, away_score=100)
            self.assertEqual(member_data([self.row], f.after, auto_check=True)["games"][0]["final"], [100,104])
            self.assertEqual(lookup.call_count, 1)

    def test_soccer_draw_and_split_lines_exact_id(self):
        f = self.f
        event = Event("football:espn:ita.1:9","football",f.item["event"]["kickoff"],"H","A","義甲")
        p = score_projection(1.7, .8, "test")
        m = Market("test",f.now.isoformat(),-.25,2.25)
        item = EventAnalysis(event,p,m,probability_recommendations(p,m,sport="football")).as_dict()
        item.update(capture_schema=3,captured_at=f.now.isoformat())
        row = dict(sport="football",date_key=f.snap["date_key"],
                   automatic_payload={**f.snap,"sport":"football","events":[item]})
        draw = dict(status="final",home_score=1,away_score=1)
        with patch("v4_finals.scores.lookup", return_value={"football:9":draw}) as lookup:
            self.assertIsNone(member_data([row],f.after,auto_check=True)["games"][0]["final"])
            lookup.return_value = {event.event_id:draw}
            game = member_data([row],f.after,auto_check=True)["games"][0]
            self.assertEqual(game["final"], [1,1])
            self.assertEqual(game["picks"][0][3], "lost")
            for pick in game["picks"][1:]:
                self.assertIn(pick[3], ("half_won","half_lost"))

    def test_public_check_never_uses_key_or_unrelated_competition(self):
        with patch("providers._api_football") as metered, patch(
                "providers._espn_football_payload", return_value={"events":[]}) as espn:
            fetch_final_results("football",date(2030,11,14), public_league="義甲")
            metered.assert_not_called()
            self.assertEqual([c.kwargs["league"] for c in espn.call_args_list], ["ita.1"]*2)

    def test_cache_nonblocking_shared_and_failure_isolated(self):
        cache = ScoreCache()
        self.addCleanup(cache.pool.shutdown)
        key = "nba", date(2030,11,14), "NBA"
        with patch.object(cache.pool,"submit") as submit:
            for _ in range(3):
                self.assertFalse(cache.lookup(*key,False))
            submit.assert_called_once()
            with patch("v4_finals.fetch_final_results",side_effect=TimeoutError):
                cache._load(key,False)
            cache.lookup(*key,False)
            submit.assert_called_once()
            cache.lookup("football",key[1],"西甲",False)
            self.assertEqual(submit.call_count, 2)

    def test_archive_date_validated(self):
        today = date(2030,11,14)
        self.assertEqual(archive_day("2029-10-02",today), date(2029,10,2))
        for value in ("2026-02-31", "2030-11-15", "2000-01-01", "2030-10-12,limit=0", {}, None):
            self.assertIsNone(archive_day(value,today))

    @unittest.skipUnless(shutil.which("node"), "requires node")
    def test_real_dashboard_script_changes_from_prediction_to_final_and_logout(self):
        f = self.f
        before = member_data([self.row],f.now)
        with patch("v4_finals.scores.lookup",return_value=f.final):
            after = member_data([self.row],f.after,auto_check=True)
        script = """
const {js,views}=JSON.parse(require('fs').readFileSync(0,'utf8'));
const assert=require('node:assert'),els={},listeners={};
const root={querySelector:s=>els[s]??={},querySelectorAll:()=>[],
 addEventListener:(type,fn)=>listeners[type]=fn,scrollIntoView(){}};
const mount=Function(js.replace('export default function','return function'))();
let action;
const draw=data=>mount({data:{...data,member:true},parentElement:{querySelector:()=>root},
 setTriggerValue:k=>action=k,setStateValue:(k,v)=>action=v});
const click=dataset=>listeners.click({target:{closest:()=>({dataset})}});
draw(views[0]);assert.match(els['#app'].innerHTML,/預估比分/);
click({group:'NBA'});draw(views[1]);let html=els['#app'].innerHTML;
assert.match(html,/最終比分/);assert.match(html,/全贏/);assert.match(html,/NBA　·　1 場/);
assert.doesNotMatch(html,/歷史快照表格|NaN|undefined/);
click({page:'1'});click({month:'-1'});assert.equal(action,'2030-10-01');
click({page:'4'});click({logout:''});assert.equal(action,'logout');
"""
        run = subprocess.run(["node","-e",script],input=json.dumps(dict(js=dashboard_assets()["js"],
                              views=[before,after])),capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr[:500])


    @unittest.skipUnless(shutil.which("google-chrome"), "Chrome unavailable")
    def test_chrome_shadow_root_dashboard_and_small_screen(self):
        """No server, credentials, sign-in, external network or real sports data."""
        assets = dashboard_assets()
        feed = member_data([self.row],self.f.now)
        feed.update(member=True, expires="11/20 09:00")
        feed["games"][0]["injuries"] = [
            ["away", 3, 2, "11/13 11:00", "11/13 11:10", {"Doubtful": 0, "Questionable": 1, "Probable": 1}]]
        page = """<!doctype html><meta charset="utf-8"><body style="margin:0"><div id="host"></div>
        <script type="module">
        const host=document.getElementById("host");
        const shadow=host.attachShadow({mode:"open"});
        shadow.innerHTML=STYLE_AND_MARKUP;
        DASHBOARD
        const data=DATA;
        let logout=false;
        const draw=()=>dashboard({parentElement:shadow,data,setTriggerValue:k=>logout=k==="logout"});
        function checkContact(){
          const art=getComputedStyle(shadow.querySelector("header .bar"),"::before");
          if(!art.backgroundImage.includes("data:image/webp;base64,") ||
             art.pointerEvents!=="none" || parseFloat(art.height)<48)throw Error("masthead");
          const link=shadow.querySelector(".left .recent + .member-line .vd-line");
          const recent=shadow.querySelector(".recent");
          if(!link || shadow.querySelectorAll(".vd-line").length!==1 ||
             !link.offsetWidth || !recent.offsetWidth || shadow.querySelector("header .vd-line") ||
             link.href!=="https://line.me/R/ti/p/%40qaz0345" ||
             shadow.querySelector(".line-id").textContent!=="@qaz0345" ||
             host.scrollWidth>innerWidth+1)throw Error("official LINE");
          const card=link.closest(".member-line").getBoundingClientRect();
          const services=shadow.querySelector(".line-services");
          const account=shadow.querySelector(".line-id");
          if(services.querySelectorAll("li").length!==3 ||
             parseFloat(getComputedStyle(account).fontSize)<26 ||
             parseFloat(getComputedStyle(link).fontSize)<16 ||
             [account,services,link].some(el=>el.scrollWidth>el.clientWidth+1) ||
             services.getBoundingClientRect().bottom>link.getBoundingClientRect().top+1)
            throw Error("LINE service typography");
          const scores=recent.getBoundingClientRect();
          if((innerWidth>1000 || innerWidth<=760) &&
             (card.top<scores.bottom || Math.abs(card.width-scores.width)>1))throw Error("layout");
        }
        draw();
        checkContact();
        if(!shadow.querySelector(".game")||host.scrollWidth>innerWidth+1)throw Error("card width");
        shadow.querySelector("summary").click();
        for(const selector of [".inside .availability", ".injuries .availability"]){
          const panel=shadow.querySelector(selector);
          if(!panel || panel.querySelectorAll("dd").length!==4)throw Error("availability");
          if(panel.offsetWidth && [panel,...panel.querySelectorAll("dt,dd")].some(
             el=>el.scrollWidth>el.clientWidth+1))throw Error("availability overflow");
        }
        data.games[0].final=[100,119];data.games[0].picks[0][3]="won";
        draw();
        checkContact();
        if(!shadow.querySelector("details[open]")||!shadow.querySelector(".pick.won"))throw Error("rerender");
        shadow.querySelector(".avatar").click();
        checkContact();
        shadow.querySelector("[data-logout]").click();
        if(logout)parent.document.body.setAttribute("data-tested","yes");
        </script>"""
        page = page.replace("STYLE_AND_MARKUP",json.dumps("<style>"+assets["css"]+"</style>"+assets["html"]))
        page = page.replace("DATA",json.dumps(feed)).replace("DASHBOARD",assets["js"])
        # Run the same template with real mobile and desktop CSS media queries.
        for width in (1440,1024,820,768,390,360):
            outer = f'<!doctype html><body><iframe width="{width}" height="850" srcdoc="{escape(page)}"></iframe>'
            with tempfile.TemporaryDirectory() as folder:
                # Embedded artwork makes a data: URL too large for a single Linux argv entry.
                fixture = Path(folder) / "dashboard.html"
                fixture.write_text(outer, encoding="utf-8")
                run = subprocess.run(["google-chrome","--headless","--disable-gpu","--disable-background-networking",
                                      "--user-data-dir="+folder, f"--window-size={width},900","--dump-dom",
                                      fixture.as_uri()],
                                     text=True,capture_output=True,timeout=25)
                self.assertIn('<body data-tested="yes">',run.stdout[:500],f"Chrome dashboard failed at {width}")


class EuropeanScout(unittest.TestCase):
    def test_overnight_delay_stages_next_taipei_day_and_preserves_pregame(self):
        now = datetime.fromisoformat("2030-12-15T04:29:58+08:00")
        self.assertEqual(phase_day("recover", now).isoformat(),"2030-12-14")
        self.assertEqual(phase_day("scout", now).isoformat(),"2030-12-15")
        event = Event("football:espn:ita.1:77","football","2030-12-15T17:30:00Z","H","A","義甲",
                      dict(league_id=135,home_team_id=1,away_team_id=2,season=2030,source="espn",
                           status="STATUS_SCHEDULED"))
        stats = {135:{1:{"played":10,"for":17,"against":11},2:{"played":10,"for":10,"against":16}}}
        with tempfile.TemporaryDirectory() as folder, patch(
                "service.fetch_espn_football_events",return_value=[event]) as fixtures_read, patch(
                "service.fetch_espn_football_standings",return_value=stats), patch(
                "service.fetch_football_events") as api, patch("service.fetch_odds",return_value=[]) as odds, patch(
                "service.utc_now_iso",side_effect=lambda:now.isoformat()), patch(
                "storage._now",side_effect=lambda:now.isoformat()):
            store = LocalSnapshotStore(folder+"/test.sqlite")
            report = run_early(store,"football","scout",clock=lambda:now)
            self.assertEqual(report["models"],1)
            fixtures_read.assert_called_once_with(date(2030,12,16))
            api.assert_not_called()
            odds.assert_not_called()
            first = store.get_automatic_snapshot("football","2030-12-15")["events"][0]
            self.assertEqual(first["captured_at"],now.isoformat())
            self.assertTrue(all(p["decision"].startswith("PASS") for p in first["recommendations"]))
            now = now.replace(hour=12)
            for _ in range(2):
                run_early(store,"football","recover",clock=lambda:now)
            odds.assert_called_once()
            api.assert_not_called()
            self.assertEqual(store.get_automatic_snapshot("football","2030-12-15")["events"][0],first)
            now = now.replace(day=16)
            later = member_data([dict(sport="football",date_key="2030-12-15",
                                automatic_payload=store.get_automatic_snapshot("football","2030-12-15"))],now)
            self.assertTrue(later["games"][0]["verified"])

    def test_nested_football_standings_do_not_turn_missing_into_zero(self):
        def entry(team, **stats):
            return dict(team=dict(id=team),stats=[dict(name=k,value=v) for k,v in stats.items()])
        entries = [entry(1,gamesPlayed=6,goalsFor=6,goalsAgainst=0),entry(2,gamesPlayed=4,goalsFor=3)]
        payload = {"children":[{"children":[{"standings":{"entries":entries}}]}]}
        with patch("providers._espn_football_payload",return_value=payload):
            table = fetch_espn_football_standings(date(2030,11,14))
        self.assertEqual(table[2],{1:{"played":6,"for":6,"against":0}})
