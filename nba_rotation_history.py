"""Bounded public final-box sampling for the next NBA automatic model only."""
from datetime import date, datetime, timedelta, timezone
import json
from math import isfinite
import re
from time import monotonic
from urllib.request import Request, urlopen

from nba_rotation import Rotation, SIDES, identity, verified_lists
from time_utils import SESSION_POLICY, parse_time, session_day_matches

SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event="


def _possessions(team):
    stats = {v["name"]: str(v["displayValue"]) for v in team["statistics"]}

    def attempts(key):
        made, attempted = map(int, re.fullmatch(r"(\d+)[-/](\d+)", stats[key]).groups())
        if not 0 <= made <= attempted:
            raise ValueError("invalid attempts")
        return attempted

    fga = attempts("fieldGoalsMade-fieldGoalsAttempted")
    fta = attempts("freeThrowsMade-freeThrowsAttempted")
    orb = int(stats["offensiveRebounds"])
    turnovers = int(stats.get("totalTurnovers", stats.get("turnovers")))
    if min(orb, turnovers) < 0 or fga <= orb:
        raise ValueError("invalid box")
    return fga + .44 * fta - orb + turnovers


def _context(box, scores, payload, comp):
    # Never infer tempo from a final score. Normalize overtime only once.
    team_stats = payload["boxscore"]["teams"]
    possessions = []
    points = {}
    periods = comp["status"].get("period")
    if periods is None:
        lengths = {len(c.get("linescores") or []) for c in comp["competitors"]}
        if lengths == {0}:
            # Both five-player minute sums must support the same duration.
            periods, = {4 + round((sum(m.values()) - 240) / 25) for m in box["minutes"].values()}
        else:
            periods, = lengths
    period = int(periods)
    if not 4 <= period <= 12:
        raise ValueError("invalid periods")
    duration = 48 + 5 * (period - 4)
    for side in SIDES:
        team_id, = [str(c["team"]["id"]) for c in comp["competitors"] if c["homeAway"] == side]
        team, = [t for t in team_stats if str(t["team"]["id"]) == team_id]
        possessions.append(_possessions(team))
        if abs(sum(box["minutes"][side].values()) - duration * 5) > 12:
            raise ValueError("minutes inconsistent")
        players, = [t for t in payload["boxscore"]["players"] if str(t["team"]["id"]) == team_id]
        scored = {}
        for group in players["statistics"]:
            labels = group.get("labels") or []
            if "MIN" not in labels or "PTS" not in labels:
                continue
            for row in group["athletes"]:
                name = identity(row["athlete"]["displayName"])
                if box["minutes"][side].get(name, 0) > 0:
                    try:
                        scored[name] = int(row["stats"][labels.index("PTS")])
                    except (ValueError, TypeError, IndexError):
                        continue
        if sum(scored.values()) == scores[side] and min(scored.values()) >= 0:
            points[side] = scored
    pace = sum(possessions) / 2 * 48 / duration
    if not 60 <= pace <= 150:
        raise ValueError("invalid pace")
    return dict(pace=round(pace, 3), duration=duration, points=points)


def _minutes(team):
    players = {}
    for group in team["statistics"]:
        labels = group.get("labels") or []
        if "MIN" not in labels:
            continue
        index = labels.index("MIN")
        for row in group["athletes"]:
            name = identity(row["athlete"]["displayName"])
            if not name or name in players:
                raise ValueError("ambiguous player")
            if row.get("didNotPlay") is True:
                players[name] = 0
            else:
                raw = str(row["stats"][index])
                if not re.fullmatch(r"\d{1,2}(:[0-5]\d)?", raw):
                    raise ValueError("unknown minutes")
                mins, _, sec = raw.partition(":")
                value = int(mins) + int(sec or 0)/60
                if value > 90:
                    raise ValueError("invalid minutes")
                if value > 0:
                    players[name] = round(value, 2)
                # Rounded zero without an explicit DNP is ambiguous.
    if not 225 <= sum(players.values()) <= 450:
        raise ValueError("incomplete minutes")
    return players


def _box(item, payload, observed):
    event = item["event"]
    header = payload["header"]
    comp, = header["competitions"]
    start = parse_time(event["kickoff"])
    if (str(header["id"]) != event["event_id"][4:] or parse_time(comp["date"]) != start
            or str(event["metadata"]["home_team_id"]) == str(event["metadata"]["away_team_id"])
            or not start < observed or comp["status"]["type"]["name"] != "STATUS_FINAL"):
        return None
    box = dict(id=event["event_id"], kickoff=event["kickoff"], observed=observed.isoformat(), minutes={})
    scores = {}
    for side in SIDES:
        team_id = str(event["metadata"][side+"_team_id"])
        competitor, = [r for r in comp["competitors"] if r["homeAway"] == side]
        if (not team_id.isdigit() or str(competitor["team"]["id"]) != team_id
                or not re.fullmatch(r"[1-9]\d{0,2}", str(competitor["score"]))):
            return None
        stats, = [r for r in payload["boxscore"]["players"] if str(r["team"]["id"]) == team_id]
        box[side] = event[side]
        box["minutes"][side] = _minutes(stats)
        scores[side] = int(competitor["score"])
    if scores["home"] == scores["away"]:
        return None
    final = item.get("settlement")
    if final and (final.get("status") != "final" or final.get("unsupported_rules")
                  or any(final.get(s+"_score") != scores[s] for s in SIDES)):
        return None
    box["scores"] = scores
    try:
        box["context"] = _context(box, scores, payload, comp)
    except (KeyError, TypeError, IndexError, AttributeError, ValueError, ArithmeticError):
        pass  # Missing tempo must not discard minutes or turn into zero possessions.
    inputs, p = item.get("model_inputs") or {}, item.get("projection") or {}
    original = parse_time(item.get("projection_captured_at") or item.get("captured_at"))
    captured = parse_time(item.get("captured_at"))
    if (item.get("capture_schema") != 3 or item.get("manual_calibration") or not original
            or not captured or not original <= captured < start
            or not all(type(p.get(s+"_expected")) in (float, int) and isfinite(p[s+"_expected"])
                       and p[s+"_expected"] > 0 for s in SIDES)):
        return box
    # A jump in successive pregame records flags an unobserved game.
    counts = {}
    for side in SIDES:
        team = str(event["metadata"][side+"_team_id"])
        profile = (inputs.get("teams") or {}).get(team) or {}
        n = profile.get("games")
        if not profile.get("previous_season") and type(n) in (int, float) and 0 <= n <= 100 and n == int(n):
            counts[side] = int(n)
    box["games_before"] = counts
    from nba_context import paired_result
    pair = paired_result(inputs.get("nba_v41"), scores, original)
    if pair:
        box["v41_pair"] = pair
    listed = verified_lists(inputs.get("nba_availability") or {}, original, start)
    if not listed:
        return box
    margin = scores["home"] - scores["away"]
    box.update(captured=original.isoformat(), listed=listed,
               residual=margin - (p["home_expected"] - p["away_expected"]))
    shadow = inputs.get("nba_rotation_shadow") or {}
    frozen = parse_time(shadow.get("cutoff"))
    if (shadow.get("version") == 1 and shadow.get("status") == "shadow_only"
            and shadow.get("decision") == "PASS" and frozen
            and frozen <= parse_time(inputs["nba_availability"]["observed_at"]) <= original
            and all(type(x.get("home_win")) in (int, float) and 0 <= x["home_win"] <= 1
                    for x in (p, shadow))):
        box["brier"] = [(x["home_win"] - int(margin > 0))**2 for x in (p, shadow)]
    return box


def _fetch(event_id):
    req = Request(SUMMARY + event_id[4:], headers={"User-Agent": "VidaliSports/1.0"})
    with urlopen(req, timeout=2) as resp:
        body = resp.read(3_000_001)
    if len(body) > 3_000_000:
        raise ValueError("oversized")
    return json.loads(body)

def collect(store, day, *, clock=lambda: datetime.now(timezone.utc), fetch=_fetch):
    """Read only the research slices and up to five earlier automatic slates."""
    def read(days, fields):
        return store._request("GET", "/" + store.TABLE, params={
            "select": "date_key," + fields, "sport": "eq.nba",
            "and": f"(date_key.gte.{day-timedelta(days=days)},date_key.lt.{day})",
            "order": "date_key.desc", "limit": str(days)})

    history = [box for row in read(60, "batch:automatic_payload->nba_rotation_batch")
               for box in (row.get("batch") or [])]
    seen = {b["id"] for b in history}
    pending = []
    for row in read(5, "automatic_payload"):
        snap = row.get("automatic_payload") or {}
        if (snap.get("sport") != "nba" or snap.get("date_policy") != SESSION_POLICY
                or snap.get("date_key") != row["date_key"] or snap.get("release_type")):
            continue
        for item in snap.get("events", []):
            e = item["event"]
            key = e["event_id"]
            start = parse_time(e.get("kickoff"))
            if (key not in seen and re.fullmatch(r"nba:\d+", key) and e.get("sport") == "nba"
                    and e.get("metadata", {}).get("source") == "espn" and e.get("home") != e.get("away")
                    and start and session_day_matches(start, date.fromisoformat(row["date_key"]))
                    and start < clock() - timedelta(hours=4)):
                pending.append(item)
                seen.add(key)
    batch = []
    deadline = monotonic() + 8
    for item in pending[:15]:
        if monotonic() >= deadline:
            break
        try:
            payload = fetch(item["event"]["event_id"])
        except (OSError, ValueError):
            break  # including rate limits, no retry storm
        try:
            box = _box(item, payload, clock())
        except (KeyError, TypeError, IndexError, AttributeError, ValueError, ArithmeticError):
            continue
        if box:
            batch.append(box)
    return Rotation(history + batch, clock()), batch
