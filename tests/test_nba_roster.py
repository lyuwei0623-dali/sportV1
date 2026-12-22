from copy import deepcopy
from datetime import timedelta
from html import escape
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from nba_availability import parse_report, matchup_features, ET
from nba_reasons import reason_code
from nba_rotation import Rotation
from time_utils import SESSION_POLICY
from v4_members import dashboard_assets, guest_data, member_data
from test_nba_rotation import BASE, GAME, NOW, URL, training, report


def fixture():
    from dataclasses import replace
    game = replace(GAME, home="Oklahoma City Thunder", away="Detroit Pistons")
    issued = NOW.astimezone(ET).replace(minute=0)
    body = """Injury Report: 12/21/30 12:00 PM
12/21/2030 08:00 (ET) DET@OKC Detroit Pistons Jones, Isaac Out G League - Two-Way
Test, New Doubtful Rest
Test, Other Probable Personal Reasons
Oklahoma City Thunder Williams, Jalen Out Injury/Illness - Left Ankle Surgery
Williams, Jaylin Questionable Injury/Illness - Low Back Spasms
Hidden, Player Available
"""
    av = matchup_features(game, (issued, NOW, URL, parse_report(body, issued)))
    av["usage"] = {"home": {"team": game.home, "players": {
        "Williams, Jalen": {"minutes": 31.5, "games": 8}}}}
    item = dict(event=game.__dict__, capture_schema=3, captured_at=NOW.isoformat(),
                model_inputs=dict(nba_availability=av))
    snap = dict(sport="nba", date_policy=SESSION_POLICY, date_key="2030-12-21", events=[item])
    return dict(sport="nba", date_key=snap["date_key"], automatic_payload=snap)


class NamedReport(unittest.TestCase):
    def setUp(self):
        self.row = fixture()
        self.item = self.row["automatic_payload"]["events"][0]
        self.av = self.item["model_inputs"]["nba_availability"]

    def rows(self):
        return member_data([self.row], NOW)["games"][0]["injuries"]

    def test_status_team_reason_and_guest_boundary(self):
        before = deepcopy(self.row)
        away, home = self.rows()
        self.assertEqual(away[6]["Out"][0]["reason"], "G 聯盟雙向合約")
        self.assertEqual(away[6]["Doubtful"][0]["reason"], "輪休")
        self.assertEqual(away[6]["Probable"][0]["reason"], "個人因素")
        out, maybe = home[6]["Out"][0], home[6]["Questionable"][0]
        self.assertEqual((out["name"], out["reason"], out["games"]), ("Jalen Williams", "左腳踝傷勢", 8))
        self.assertEqual(maybe["name"], "Jaylin Williams")
        self.assertNotEqual(out["zh"], maybe["zh"])
        self.assertNotIn("minutes", maybe)
        self.assertNotIn("Hidden", str(home))
        self.assertNotIn("Williams", str(away))
        self.assertNotIn("source_url", str(home))
        public = guest_data(member_data([self.row], NOW))
        for word in ("Williams", "injuries", "腳踝", "minutes", "usage", "listed"):
            self.assertNotIn(word, str(public))
        self.assertEqual(self.row, before)

    def test_legacy_names_without_reasons_or_usage(self):
        self.av.pop("usage")
        self.av["sides"]["home"].pop("reasons")
        self.av["sides"]["away"] = {"status": "unknown"}
        self.av["status"] = "partial"
        self.assertEqual(self.rows()[0][6]["Out"][0], {"name": "Jalen Williams", "zh": "傑倫・威廉斯"})
        self.item["projection_captured_at"] = (NOW-timedelta(minutes=1)).isoformat()
        self.assertNotIn("Williams", str(self.rows()))

    def test_ambiguous_unverified_or_unsafe_data_never_exposes_names(self):
        home = self.av["sides"]["home"]
        original = home["listed"]
        for bad in ("Williams, Jalen", "Bad, <script>", "Bad, A_1", "Williams, Jalén"):
            home["listed"] = {"Williams, Jalen": "Out", bad: "Questionable"}
            self.assertNotIn("Williams", str(self.rows()))
        home["listed"] = original
        home["reasons"]["Williams, Jalen"] = "unsafe"
        self.av["usage"]["home"]["team"] = "Other"
        self.assertNotIn("unsafe", str(self.rows()))
        self.assertNotIn("minutes", str(self.rows()))
        self.av["source_url"] = "https://example.org/other.pdf"
        self.assertNotIn("Williams", str(self.rows()))

    def test_reasons_do_not_guess_free_text(self):
        self.assertEqual(reason_code("G League - On Assignment"), "assignment")
        self.assertEqual(reason_code("Injury/Illness - Right Knee"), "right knee")
        self.assertEqual(reason_code("Injury/Illness - Other"), "health")
        self.assertIsNone(reason_code("unknown"))

    def test_usage_is_team_bound_pregame_and_minimum_five(self):
        boxes = training()
        self.assertFalse(Rotation(boxes[:4], NOW).usage(GAME, report()))
        self.assertEqual(Rotation(boxes[:5], NOW).usage(GAME, report())["home"]["players"]
                         ["Guard, Test"], {"minutes": 30, "games": 5})
        self.assertFalse(Rotation(boxes, NOW).usage(GAME, report(name="Center, Test")))
        self.assertFalse(Rotation(boxes, NOW+timedelta(seconds=1)).usage(GAME, report()))
        self.assertEqual(Rotation(boxes, NOW).usage(GAME, report())["home"]["players"]
                         ["Guard, Test"]["games"], 10)

    def test_shadow_attendance_never_guesses_missing_players(self):
        boxes = training()
        boxes[-1]["listed"]["home"]["unknown person"] = "Out"
        result = Rotation(boxes, NOW).compare(GAME, BASE, report())
        prior = result["prior_attendance"]
        self.assertEqual(prior["Probable"], {"played": 20, "dnp": 5, "unmatched": 0})
        self.assertEqual(prior["Out"], {"played": 0, "dnp": 0, "unmatched": 1})
        self.assertNotIn("unknown person", str(result))
        self.assertEqual(result["decision"], "PASS")

    @unittest.skipUnless(shutil.which("google-chrome"), "Chrome unavailable")
    def test_connected_accordion(self):
        for width in (390, 1440):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "test.html"
                path.write_text(browser_page(width), encoding="utf-8")
                run = subprocess.run(["google-chrome", "--headless", "--disable-gpu",
                                      "--disable-background-networking", "--user-data-dir="+folder,
                                      "--dump-dom", path.as_uri()], capture_output=True, text=True, timeout=25)
                self.assertIn('data-tested="yes"', run.stdout[:500], width)


def browser_page(width):
    assets = dashboard_assets()
    page = """<!doctype html><meta charset="utf-8"><body style="margin:0"><div id="host"></div>
    <script type="module">
    const root=document.getElementById('host').attachShadow({mode:'open'});
    root.innerHTML=SHELL;
    DASHBOARD
    const data=FEED, draw=()=>dashboard({parentElement:root,data});
    draw();
    const el=s=>root.querySelector(s);
    el('article summary').click();
    const out='article [data-roster-key$=":home"][data-roster="Out"]';
    const list='article .vd-roster:not([hidden])';
    el(out).click();
    if(!el(list).innerText.includes('Jalen Williams')||!el(list).innerText.includes('主力'))throw Error('out');
    el('article [data-roster="Questionable"]').click();
    if(el(list).innerText.includes('Jalen Williams')||!el(list).innerText.includes('Jaylin Williams'))throw Error('mix');
    data.expires='test';draw();
    if(!el('article details').open||!el(list).innerText.includes('Jaylin Williams'))throw Error('refresh');
    if(document.body.scrollWidth>innerWidth+1)throw Error('width');
    el('nav [data-page="3"]').click();
    el('main [data-roster="Probable"]').click();
    if(!el('main .vd-roster:not([hidden])').innerText.includes('Other Test'))throw Error('report');
    el('main [data-roster="Probable"]').click();
    if(el('main .vd-roster:not([hidden])'))throw Error('close');
    parent.document.body.setAttribute('data-tested','yes');
    </script>"""
    page = page.replace("SHELL", json.dumps("<style>"+assets["css"]+"</style>"+assets["html"]))
    page = page.replace("FEED", json.dumps(member_data([fixture()], NOW))).replace("DASHBOARD", assets["js"])
    return f'<!doctype html><body><iframe width="{width}" height="900" srcdoc="{escape(page)}"></iframe>'
