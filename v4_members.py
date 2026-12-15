"""Member-only, read-only snapshot adapter. No credentials or provider I/O in the browser."""
import hashlib
import json
import math
import re
from datetime import timedelta
from html import escape
from pathlib import Path

from providers import FOOTBALL_LEAGUES
from settlement_math import OUTCOMES
from storage import StorageError
from time_utils import TAIPEI, filter_snapshot_window, parse_time, pregame
from ui import display_team

ROOT = Path(__file__).parent / "v4"
LEAGUES = {"nba": {"NBA"}, "mlb": {"MLB"}, "football": set(FOOTBALL_LEAGUES)}
KINDS = ("moneyline", "spread", "total")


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


def _injuries(item):
    data = item.get("model_inputs", {}).get("nba_availability") or {}
    issued, observed = parse_time(data.get("reported_at")), parse_time(data.get("observed_at"))
    capture = parse_time(item.get("captured_at"))
    if not (issued and observed and capture and issued <= observed <= capture):
        return []
    rows = []
    for side in ("away", "home"):
        details = data.get("sides", {}).get(side) or {}
        counts = [details.get(k) for k in ("out_count", "uncertain_count")]
        if details.get("status") == "reported" and all(type(x) is int and x >= 0 for x in counts):
            rows.append([side, *counts, _stamp(issued), _stamp(observed)])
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
    return dict(id=hashlib.sha256(f"{sport}:{e['event_id']}".encode()).hexdigest()[:24],
                day=kickoff.date().isoformat(), t=kickoff.strftime("%H:%M"), league=e["league"],
                away=name("away"), home=name("home"), score=score, correct=correct,
                chance=_percent(p.get("score_probability")), odds=odds if None not in odds else None,
                final=final, started=kickoff <= now, captured=_stamp(item.get("captured_at")),
                manual=bool(item.get("manual_calibration")), verified=verified,
                late=captured is not None and captured >= kickoff,
                schedule_seen_pregame=bool(captured and captured < kickoff and item.get("schedule_observed_at")),
                injuries=_injuries(item) if verified and sport == "nba" else [],
                picks=[_pick(item, kind, final, verified) for kind in KINDS])


def member_data(rows, now):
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
        for item in filter_snapshot_window(snap)["events"]:
            game = _game(item, sport, now)
            if game:
                games.append(game)
    games.sort(key=lambda g: (g["day"], g["t"], g["id"]))
    anchor = today.isoformat()
    tomorrow = (today + timedelta(days=1)).isoformat()
    return dict(games=games, anchor=anchor, first=(today - timedelta(days=30)).isoformat(),
                last=tomorrow, initial=tomorrow if any(g["day"] == tomorrow for g in games) else anchor)


def read_feed(store, now):
    today = now.astimezone(TAIPEI).date()
    # A bounded range, no provider calls or per-game queries. Fail closed if truncated.
    params = {"and": f"(date_key.gte.{today-timedelta(days=31)},date_key.lte.{today})",
              "select": "sport,date_key,automatic_payload,published_payload",
              "order": "date_key.desc,sport.asc", "limit": "97"}
    rows = store._request("GET", "/" + store.TABLE, params=params)
    if not isinstance(rows, list) or len(rows) > 96:
        raise StorageError("快照查詢異常。", code="STORAGE_RESPONSE")
    return member_data(rows, now)


def member_html(feed, expires_at=None):
    def asset(name):
        return (ROOT / name).read_text(encoding="utf-8")
    data = json.dumps(dict(feed, expires=_stamp(expires_at)), ensure_ascii=True, allow_nan=False)
    data = data.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    page = asset("index.html").replace("會員預覽", "會員專區").replace(
        "示範資料，非即時賽事或真實績效", "會員唯讀快照 · 各場以保存時間為準")
    page = page.replace("<body>", '<body class="vd-connected">')
    page = page.replace('<link rel="stylesheet" href="style.css">', "<style>" + asset("style.css") + "</style>")
    for filename in ("art.js", "app.js"):
        page = page.replace(f'<script src="{filename}"></script>', "<script>" + asset(filename) + "</script>")
    return page.replace('<script src="demo.js"></script>', "<script>const feed=" + data + ";const games=feed.games;</script>")
