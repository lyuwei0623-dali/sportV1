"""V4.1 prospective NBA comparison. No publication, database access or parameter promotion."""
from collections import defaultdict
from math import isfinite, sqrt
from statistics import mean, variance

from forecasting import normal_integer_distribution
from nba_availability import ET
from nba_rotation import MIN_APPEARANCES, MIN_GAMES, SIDES, UNCERTAIN, season, verified_lists
from settlement_math import settle
from time_utils import parse_time

VERSION = "nba-4.1-shadow-1"
PRIOR_SD = (14.5, 18.5)
MIN_CALIBRATION = 60


def _day(stamp):
    return stamp.astimezone(ET).date()


def _team_games(boxes, team):
    games = []
    for box in boxes:
        if team not in (box["home"], box["away"]):
            continue
        side, other = SIDES if team == box["home"] else SIDES[::-1]
        context = box.get("context")
        game = dict(day=_day(parse_time(box["kickoff"])), valid=bool(context),
                    before=box.get("games_before", {}).get(side))
        if context:
            scale = 48 / context["duration"]
            scored = box["scores"][side] * scale
            allowed = box["scores"][other] * scale
            game.update(duration=context["duration"], pace=context["pace"], offense=scored * 100 / context["pace"],
                        defense=allowed * 100 / context["pace"], margin=scored-allowed,
                        total=scored+allowed, minutes=box["minutes"][side],
                        points=context["points"].get(side))
        games.append(game)
    return games


def _form(games):
    return {key: round(mean(g[key] for g in games), 4) for key in ("pace", "offense", "defense")}


def _rest(games, start):
    # Compare this team's own efficiencies under similar rest, not a fixed B2B deduction.
    days = (_day(start) - games[-1]["day"]).days - 1
    offsets = dict(offense=0., defense=0.)
    groups = defaultdict(list)
    for prev, cur in zip(games, games[1:]):
        gap = (cur["day"] - prev["day"]).days - 1
        if (cur["valid"] and 0 <= gap <= 6 and prev["before"] is not None
                and cur["before"] == prev["before"] + 1):
            groups[min(gap, 2)].append(cur)
    matched = groups[min(days, 2)] if 0 <= days <= 6 else []
    pool = [game for group in groups.values() for game in group]
    applied = len(matched) >= 3 and len(pool) - len(matched) >= 3
    if applied:
        for key in offsets:
            difference = mean(g[key] for g in matched) - mean(g[key] for g in pool)
            offsets[key] = round(difference * len(matched) / (len(matched) + 10), 4)
    return dict(days=days, samples=len(matched), applied=applied, **offsets)


def _rotation(games, listed, rates):
    """Replace exposed minutes at teammates' observed scoring rate, never a star penalty."""
    if listed is None:
        return dict(status="unknown", missing=None, adjustment=None)
    exposed = {}
    missing = 0
    for name, status in listed.items():
        if status == "Available":
            continue
        risk = 1.
        if status in UNCERTAIN:
            counts = rates.get(status, {})
            played, dnp = counts.get(True, 0), counts.get(False, 0)
            if not played or not dnp or played + dnp < MIN_GAMES:
                missing += 1
                continue
            risk = dnp / (played + dnp)
        appearances = [g for g in games if g["minutes"].get(name, 0) > 0 and g["points"]
                       and name in g["points"]]
        if len(appearances) < MIN_APPEARANCES:
            missing += 1
            continue
        minutes = sum(g["minutes"][name] for g in appearances)
        points = sum(g["points"][name] for g in appearances)
        # Average exposure across games, not just appearances: don't deduct a
        # full role again when absences are already reflected in recent form.
        regulation_minutes = sum(g["minutes"][name] * 48 / g["duration"] for g in appearances)
        exposed[name] = (risk * regulation_minutes / len(games), points / minutes)
    remaining = [(g["minutes"][name], pts) for g in games if g["points"]
                 for name, pts in g["points"].items() if listed.get(name, "Available") == "Available"]
    if exposed and not remaining:
        return dict(status="unknown", missing=len(exposed)+missing, adjustment=None)
    replacement = sum(p for _, p in remaining) / sum(m for m, _ in remaining) if exposed else 0
    adjustment = sum(minutes * (replacement - rate) for minutes, rate in exposed.values())
    return dict(status="partial" if missing else "complete", missing=missing, covered=len(exposed),
                minutes_at_risk=round(sum(m for m, _ in exposed.values()), 2),
                adjustment=round(adjustment, 3) if exposed or not missing else None)


def _team(rotation, team, start, listed, profile):
    history = _team_games(rotation.boxes, team)
    # Use the consecutive tail only. Don't jump over a failed tempo lookup.
    count = 0
    for game in reversed(history[-10:]):
        if not game["valid"] or game["before"] != profile["games"] - count - 1:
            break
        count += 1
    if count < 5 or history[-1]["day"] >= _day(start):
        return dict(games=count, needed=max(0, 10-count))
    recent = history[-count:]
    short, long = _form(recent[-5:]), _form(recent)
    rest = _rest(history, start)
    lineup = _rotation(recent, listed, rotation.rates)
    pace = (short["pace"] + long["pace"]) / 2
    rates = {}
    for key, stat in (("offense", "for"), ("defense", "against")):
        season_rate = profile[stat] * 100 / long["pace"]
        rates[key] = (2 * season_rate + short[key] + long[key]) / 4 + rest[key]
    return dict(games=count, needed=10-count, last5=short, recent=long, pace=pace,
                rest=rest, rotation=lineup, **rates,
                variance=[variance(g[key] for g in recent) for key in ("margin", "total")])


def _probabilities(margin, total, sd, lines):
    diff = normal_integer_distribution(margin, sd[0], no_zero=True)
    result = {"moneyline": sum(p for n, p in diff.items() if n > 0)}
    for market, line in lines.items():
        dist = diff if market == "spread" else normal_integer_distribution(total, sd[1])
        adjustment = line if market == "spread" else -line
        result[market] = sum(p for n, p in dist.items()
                             if settle(n, adjustment) in ("won", "half_won"))
    return result


def forecast(rotation, event, profiles, source, baseline, market, captured):
    """Freeze home win, home cover and over on the same original real lines for both models."""
    start = parse_time(event.kickoff)
    result = dict(version=VERSION, decision="PASS", status="missing_evidence", captured=captured,
                  cutoff=rotation.cutoff.isoformat())
    stamp = parse_time(captured)
    if (not start or not stamp or not rotation.cutoff <= stamp < start
            or season(start) != season(rotation.cutoff) or event.event_id in rotation.seen
            or event.home == event.away):
        return result
    listed = verified_lists(source, stamp, start)
    if listed and parse_time(source["observed_at"]) < rotation.cutoff:
        listed = None
    teams = {}
    for side in SIDES:
        profile = profiles[int(event.metadata[side+"_team_id"])]
        if profile.get("previous_season") or profile.get("season") != season(start):
            return result
        teams[side] = _team(rotation, getattr(event, side), start, listed and listed[side], profile)
    result["teams"] = teams
    if any("pace" not in t for t in teams.values()):
        return dict(result, status="warming_up")
    pace = mean(t["pace"] for t in teams.values())
    points = {}
    for side, other, court in (("home", "away", 1.8), ("away", "home", -.4)):
        team = teams[side]
        efficiency = .58 * team["offense"] + .42 * teams[other]["defense"]
        change = team["rotation"]["adjustment"]
        points[side] = efficiency * pace / 100 + court + (change if change is not None else 0)
    # Shrink the teams' observed game variance towards the prior, not the last two results.
    raw_sd = [sqrt((20 * prior**2 + sum((t["games"]-1)*t["variance"][i] for t in teams.values()))
                   / (20 + sum(t["games"]-1 for t in teams.values()))) for i, prior in enumerate(PRIOR_SD)]
    full = all(t["games"] == 10 and t["rotation"]["status"] == "complete"
               and t["rest"]["applied"] for t in teams.values())
    history = [b["v41_pair"]["errors"] for b in rotation.boxes
               if b.get("v41_pair", {}).get("version") == VERSION]
    raw = [points["home"] - points["away"], sum(points.values())]
    center, sd = raw[:], raw_sd[:]
    if full and len(history) >= MIN_CALIBRATION:
        # Only earlier *raw* standardized errors; never refit on today's outcomes.
        for i, errors in enumerate(zip(*history)):
            center[i] += mean(errors) * raw_sd[i]
            sd[i] *= sqrt(variance(errors))
    lines = {kind: getattr(market, kind+"_line") for kind in ("spread", "total")
             if market and getattr(market, kind+"_line") is not None}
    base = _probabilities(baseline.home_expected - baseline.away_expected,
                          baseline.home_expected + baseline.away_expected, PRIOR_SD, lines)
    candidate = _probabilities(*center, sd, lines)
    result.update(status="shadow_only" if full else "partial_coverage", pace=pace,
                  calibration_games=len(history), adjusted=full and len(history) >= MIN_CALIBRATION,
                  raw=raw, raw_sd=raw_sd, sd=sd, home_expected=(center[1]+center[0])/2,
                  away_expected=(center[1]-center[0])/2, lines=lines, baseline=base, candidate=candidate)
    return result


def paired_result(shadow, scores, original):
    """Pair only complete frozen candidates; a push isn't a hit in the unconditional forecast."""
    if not isinstance(shadow, dict) or shadow.get("status") != "shadow_only":
        return None
    try:
        if (shadow["version"] != VERSION or shadow["decision"] != "PASS"
                or not parse_time(shadow["cutoff"]) <= parse_time(shadow["captured"]) <= original):
            return None
        margin, total = scores["home"] - scores["away"], sum(scores.values())
        errors = [(value - shadow["raw"][i]) / shadow["raw_sd"][i]
                  for i, value in enumerate((margin, total))]
        if not all(isfinite(e) for e in errors):
            return None
        outcomes = {"moneyline": int(margin > 0)}
        for key in ("spread", "total"):
            if key in shadow["lines"]:
                line = shadow["lines"][key]
                grade = settle(margin, line) if key == "spread" else settle(total, -line)
                outcomes[key] = int(grade in ("won", "half_won"))
        markets = {}
        for key, outcome in outcomes.items():
            values = [shadow[k][key] for k in ("baseline", "candidate")]
            if not all(type(v) in (int, float) and 0 <= v <= 1 for v in values):
                return None
            markets[key] = [*values, outcome]
        return dict(version=VERSION, errors=errors, markets=markets)
    except (KeyError, TypeError, IndexError, ValueError, ArithmeticError):
        return None


def comparison(boxes):
    pairs = [b["v41_pair"]["markets"] for b in boxes if b.get("v41_pair", {}).get("version") == VERSION]
    report = {}
    for key in ("moneyline", "spread", "total"):
        rows = [p[key] for p in pairs if key in p]
        if rows:
            report[key] = dict(n=len(rows), brier=[round(mean((r[i]-r[2])**2 for r in rows), 5)
                                                   for i in (0, 1)])
    return report
