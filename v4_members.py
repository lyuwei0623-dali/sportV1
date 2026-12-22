"""Read-only V4 snapshot views. Project guest data on the server before rendering."""
import hashlib
import json
import math
import re
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

from nba_roster import official, player_rows
from providers import FOOTBALL_LEAGUES
from settlement_math import OUTCOMES
from storage import StorageError, SupabaseSnapshotStore
from time_utils import TAIPEI, filter_snapshot_window, parse_time, pregame
from ui import display_team
from v4_workspace import masthead_css

ROOT = Path(__file__).parent / "v4"
LEAGUES = {"nba": {"NBA"}, "mlb": {"MLB"}, "football": set(FOOTBALL_LEAGUES)}
KINDS = ("moneyline", "spread", "total")


def taipei_now():
    return datetime.now(TAIPEI)


def _number(n):
    return type(n) in (int, float) and math.isfinite(n)


def _percent(n):
    return round(n * 100, 1) if _number(n) and 0 <= n <= 1 else None


def _stamp(s):
    t = parse_time(s)
    return t.astimezone(TAIPEI).strftime("%m/%d %H:%M") if t else None


def _pick(item, kind, final, verified):
    choices = [p for p in item.get("recommendations", []) if p.get("market_type") == kind]
    missing = ["", None, None, None, "unavailable"]
    if len(choices) != 1 or not item.get("projection"):
        return missing
    rec = choices[0]
    side, state = rec.get("side"), rec.get("state")
    line = rec.get("market_line")
    prob = _percent(rec.get("model_probability"))
    if prob is None or state not in {"model", "market_line", "model_reference"}:
        return missing
    if kind == "moneyline":
        if state != "model" or side not in ("home", "away", "draw") or line is not None:
            return missing
    else:
        if state == "model" or not _number(line):
            return missing
        if side not in (("over", "under") if kind == "total" else ("home", "away")):
            return missing
        if state == "market_line" and (item.get("market") or {}).get(kind + "_line") != line:
            return missing
    settled = (item.get("settlement") or {}).get("picks", {}).get(kind, {})
    outcome = settled.get("outcome")
    eligible = (verified and final and settled.get("evaluation_eligible") is True
                and state != "model_reference" and outcome in OUTCOMES)
    return [side, line, prob, outcome if eligible else None, state]


def _injury_breakdown(listed, out, uncertain):
    """Gate the four status counts and any named breakdown on reconciliation."""
    if not isinstance(listed, dict) or not listed:
        return None
    statuses = ("Out", "Doubtful", "Questionable", "Probable", "Available")
    counts = dict.fromkeys(statuses, 0)
    for status in listed.values():
        if status not in statuses:
            return None
        counts[status] += 1
    split = {key: counts[key] for key in ("Doubtful", "Questionable", "Probable")}
    if counts["Out"] != out or sum(split.values()) != uncertain:
        return None
    return split


def _injuries(item):
    data = (item.get("model_inputs") or {}).get("nba_availability") or {}
    issued, observed = parse_time(data.get("reported_at")), parse_time(data.get("observed_at"))
    capture = parse_time(item.get("captured_at"))
    if not (issued and observed and capture and issued <= observed <= capture):
        return []
    rows = []
    for side in ("away", "home"):
        details = data.get("sides", {}).get(side) or {}
        counts = [details.get(k) for k in ("out_count", "uncertain_count")]
        if details.get("status") == "reported" and all(type(x) is int and x >= 0 for x in counts):
            row = [side, *counts, _stamp(issued), _stamp(observed)]
            split = _injury_breakdown(details.get("listed"), *counts)
            if split is not None:
                row.append(split)
                if official(data, item, issued, observed):
                    usage = data.get("usage")
                    sample = usage.get(side) if isinstance(usage, dict) else None
                    roster = player_rows(details, sample, item["event"].get(side))
                    if roster:
                        row.append(roster)
            rows.append(row)
    return rows


def _game(item, sport, now):
    e = item["event"]
    if e.get("sport") != sport or e.get("league") not in LEAGUES[sport]:
        return None
    kickoff = parse_time(e["kickoff"]).astimezone(TAIPEI)
    captured = parse_time(item.get("captured_at") or item.get("schedule_observed_at"))
    verified = item.get("capture_schema") == 3 and pregame(e["kickoff"], item.get("captured_at"))
    p = item.get("projection") or {}
    result = item.get("settlement") or {}
    final = [result.get("away_score"), result.get("home_score")]
    if (result.get("status") != "final" or result.get("unsupported_rules") or kickoff >= now
            or any(type(n) is not int or n < 0 for n in final)
            or (sport != "football" and final[0] == final[1])):
        final = None
    score = [p.get("away_expected"), p.get("home_expected")]
    score = [round(x, 2) for x in score] if all(_number(x) for x in score) else None
    exact = str(p.get("score", ""))
    correct = exact.split(":")[::-1] if re.fullmatch(r"[0-9]{1,3}:[0-9]{1,3}", exact) else None
    odds = [_percent(p.get(k)) for k in ("away_win", "draw", "home_win")]
    if sport != "football":
        odds[1] = 0
    def name(side):
        return escape(display_team(str(e.get(side) or "未確認"))[:60])
    meta = e.get("metadata") or {}
    status = meta.get("status")
    return dict(id=hashlib.sha256(f"{sport}:{e['event_id']}".encode()).hexdigest()[:24],
                day=kickoff.date().isoformat(), t=kickoff.strftime("%H:%M"), league=e["league"],
                away=name("away"), home=name("home"), score=score, correct=correct,
                chance=_percent(p.get("score_probability")), odds=odds if None not in odds else None,
                final=final, started=kickoff <= now, captured=_stamp(item.get("captured_at")),
                public_final=bool(final and item.get("public_final")),
                pitchers=[escape(str(meta.get(side + "_pitcher") or "未確認")[:60])
                          for side in ("away","home")] if sport == "mlb" else [],
                status=status if status in ("PST","CANC","STATUS_POSTPONED","STATUS_CANCELED",
                                            "Postponed","Cancelled") else "",
                manual=bool(item.get("manual_calibration")), verified=verified,
                late=captured is not None and captured >= kickoff,
                schedule_seen_pregame=bool(captured and captured < kickoff and item.get("schedule_observed_at")),
                injuries=_injuries(item) if verified and sport == "nba" else [],
                picks=[_pick(item, kind, final, verified) for kind in KINDS])


def member_data(rows, now, *, auto_check=False, archive=None):
    today = now.astimezone(TAIPEI).date()
    games, seen = [], set()
    for row in rows:
        sport, key = row["sport"], row["date_key"]
        snap = row.get("published_payload")
        if snap is None:
            snap = row.get("automatic_payload")
        if not snap:
            continue
        if (sport not in LEAGUES or snap.get("sport") != sport or snap.get("date_key") != key
                or (sport, key) in seen):
            raise StorageError("快照識別不符，暫停顯示。", code="STORAGE_RESPONSE")
        seen.add((sport, key))
        view = filter_snapshot_window(snap)
        if auto_check:
            from v4_finals import check_finals
            check_finals(view, now)
        for item in view["events"]:
            game = _game(item, sport, now)
            if game:
                games.append(game)
    games.sort(key=lambda g: (g["day"], g["t"], g["id"]))
    anchor = today.isoformat()
    tomorrow = (today + timedelta(days=1)).isoformat()
    initial = anchor if any(g["day"] == anchor for g in games) else (
        tomorrow if any(g["day"] == tomorrow for g in games) else anchor)
    return dict(games=games, anchor=anchor, first=(today - timedelta(days=30)).isoformat(),
                archive=archive, last=max([tomorrow, *(g["day"] for g in games)]), initial=initial)


def read_rows(store, first, last):
    """Inclusive query keys. Keep bulky inputs and revision history out of the shared cache."""
    if not isinstance(store, SupabaseSnapshotStore):
        rows = []
        for n in range((last - first).days + 1):
            key = (first + timedelta(days=n)).isoformat()
            for sport in LEAGUES:
                snap, _ = store.get_member_snapshot(sport, key)
                if snap:
                    rows.append(dict(sport=sport, date_key=key, published_payload=snap))
        return rows
    limit = ((last - first).days + 1) * len(LEAGUES)
    params = {"and": f"(date_key.gte.{first},date_key.lte.{last})",
              "select": "sport,date_key,automatic_payload,published_payload",
              "order": "date_key.desc,sport.asc", "limit": str(limit + 1)}
    rows = store._request("GET", "/" + store.TABLE, params=params)
    if not isinstance(rows, list) or len(rows) > limit:
        raise StorageError("快照查詢異常。", code="STORAGE_RESPONSE")
    compact = []
    for row in rows:
        field = "published_payload" if row.get("published_payload") is not None else "automatic_payload"
        snap = row.get(field) or {}
        items = []
        for item in snap.get("events", []):
            copy = dict(item)
            copy.pop("prediction_history", None)
            copy["model_inputs"] = {"nba_availability": (item.get("model_inputs") or {}).get("nba_availability")}
            items.append(copy)
        public = dict(snap, events=items) if snap else None
        if public:
            public.pop("nba_rotation_batch", None)
        compact.append({"date_key": row["date_key"], "sport": row["sport"], field: public})
    return compact


def read_feed(store, now, *, auto_check=False):
    today = now.astimezone(TAIPEI).date()
    rows = read_rows(store, today - timedelta(days=31), today + timedelta(days=1))
    return member_data(rows, now, auto_check=auto_check)


def archive_day(value, today):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return None
    try:
        selected = date.fromisoformat(value)
    except ValueError:
        return None
    return selected if date(2020, 1, 1) <= selected <= today else None


def guest_data(feed):
    """Allowlist only public schedule fields and eligible, already graded results."""
    public = {key: feed[key] for key in ("anchor", "first", "archive", "last", "initial")}
    games = []
    for game in feed["games"]:
        row = {key: game[key] for key in (
            "id", "day", "t", "league", "away", "home", "started", "status", "final")}
        results = [None] * len(KINDS)
        if game["final"] and game["verified"] and not game["status"]:
            for i, (side, line, _, outcome, state) in enumerate(game["picks"]):
                if outcome in OUTCOMES and state in ("model", "market_line"):
                    results[i] = [side, line, outcome]
        row["results"] = results
        games.append(row)
    return dict(public, guest=True, games=games)


def dashboard_assets():
    def asset(name):
        return (ROOT / name).read_text(encoding="utf-8")
    shell = asset("index.html").split("<body>", 1)[1].split("<script", 1)[0]
    shell = shell.replace("示範資料，非即時賽事或真實績效", "台灣時間 · 賽前預測與完賽核對")
    shell = shell.replace("</header>", '<div class="vd-contact"><small>台灣時間 · 每日 12:00 排程更新</small>'
                          + asset("contact.html") + '</div></header>')
    css = asset("style.css").replace("html{", ".vd-connected{").replace("body{", ".vd-connected{")
    js = asset("connected.js").replace("/* ART */", asset("art.js")).replace("/* APP */", asset("app.js"))
    return dict(html='<div class="vd-connected">' + shell + '</div>', css=css + masthead_css(), js=js)


def render_guest_dashboard(st, feed):
    dashboard = st.components.v2.component("dali.guest", **dashboard_assets())
    return dashboard(key="vd_guest", data=guest_data(feed),
                     on_archive_change=lambda: None, on_login_change=lambda: None)


def render_dashboard(st, feed, key, expires_at):
    dashboard = st.components.v2.component("dali.scores", **dashboard_assets())
    return dashboard(key=key, data=dict(feed, expires=_stamp(expires_at), member=key == "vd_member"),
                     on_archive_change=lambda: None, on_logout_change=lambda: None)


def member_html(feed, expires_at=None):
    def asset(name):
        return (ROOT / name).read_text(encoding="utf-8")
    data = json.dumps(dict(feed, expires=_stamp(expires_at)), ensure_ascii=True, allow_nan=False)
    data = data.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    page = asset("index.html").replace("會員預覽", "會員專區").replace(
        "示範資料，非即時賽事或真實績效", "會員唯讀快照 · 各場以保存時間為準")
    page = page.replace("<body>", '<body class="vd-connected">').replace("</header>", asset("contact.html") + "</header>")
    page = page.replace('<link rel="stylesheet" href="style.css">',
                        "<style>" + asset("style.css") + masthead_css() + "</style>")
    for filename in ("art.js", "app.js"):
        page = page.replace(f'<script src="{filename}"></script>', "<script>" + asset(filename) + "</script>")
    return page.replace('<script src="demo.js"></script>', "<script>const feed=" + data + ";const games=feed.games;</script>")
