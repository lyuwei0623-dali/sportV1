"""Emit synthetic fixtures only. Does not load credentials or use the network."""
import json
import random
from datetime import date, datetime, timedelta

from forecasting import basketball_projection, score_projection, baseball_projection, probability_recommendations
from models import Event, EventAnalysis, Market
from time_utils import SESSION_POLICY
from v4_pipeline import preview_results

GAMES = [
    ("NBA", "GSW", "LAL", "08:30", 117, 111, 3.5, 224.5),
    ("NBA", "BOS", "NYK", "09:00", 109, 115, -8.5, 227.5),
    ("NBA", "PHX", "DEN", "10:00", 111, 119, -5, 232),
    ("NBA", "DAL", "MIA", "11:30", 115, 113, 4, 225),
    ("英超", "ARS", "MCI", "16:00", 1.2, 1.8, -.25, 2.75),
    ("西甲", "RMA", "BAR", "17:30", 1.65, 1.9, -.75, 3.25),
    ("德甲", "BVB", "BAY", "18:00", 1.1, 2.4, -1, 3.5),
    ("義甲", "INT", "MIL", "19:00", 1.6, 1.2, .5, 2.25),
    ("法甲", "LYO", "PSG", "20:00", 1.0, 2.2, -1.25, 3),
    ("歐冠", "BAY", "ARS", "21:30", 1.4, 1.6, -.5, 2.5),
    ("MLB", "NYY", "LAD", "22:00", 4.1, 5.3, -1.5, 8.5),
    ("MLB", "SD", "SF", "22:30", 4.5, 3.9, 1.5, 9),
]
ANCHOR = date(2026, 12, 15)


def demo():
    rng = random.Random(441)
    rows = []
    for offset in range(-30, 2):
        day = ANCHOR + timedelta(days=offset)
        for i, (league, away, home, time, a, h, line, total) in enumerate(GAMES):
            if offset < 0 and i not in (0, 1, 4, 10) and (i + offset) % 5:
                continue
            if offset == 1 and i % 2 == 0:
                continue
            sport = league.lower() if league in ("MLB", "NBA") else "football"
            kickoff = datetime.fromisoformat(f"{day}T{time}:00+08:00")
            captured = kickoff.replace(hour=0, minute=0) - timedelta(hours=12)
            stamp = captured.isoformat()
            eid = f"demo-{day}-{i}"
            event = Event(eid, sport, kickoff.isoformat(), home, away, league)
            project = {"nba": basketball_projection, "mlb": baseball_projection, "football": score_projection}[sport]
            projection = project(h, a, "示範")
            market = None if i == 8 else Market("示範盤", stamp, line, total)
            picks = probability_recommendations(projection, market, sport=sport)
            item = EventAnalysis(event, projection, market, picks).as_dict()
            item.update(captured_at=stamp, capture_schema=3)
            final = None
            outcomes = {}
            if offset < 0:
                spread = {"nba": 12, "mlb": 2.6, "football": 1.35}[sport]
                x, y = (max(0, round(rng.gauss(n, spread))) for n in (a, h))
                if x == y and sport != "football":
                    y += 1
                result = {eid: dict(status="final", home_score=y, away_score=x)}
                snap = dict(date_key=(day - timedelta(days=1)).isoformat(), sport=sport,
                            date_policy=SESSION_POLICY, events=[item])
                scored, count = preview_results(snap, result, kickoff + timedelta(hours=4))
                assert count == 1
                outcomes = scored["events"][0]["settlement"]["picks"]
                final = [x, y]
            rows.append(dict(id=eid, day=day.isoformat(), league=league, a=away, h=home, t=time,
                             score=[a, h], correct=projection.score.split(":")[::-1],
                             chance=round(projection.score_probability*100, 1),
                             odds=[round(p*100, 1) for p in (projection.away_win, projection.draw or 0, projection.home_win)],
                             final=final, picks=[[p.side, p.market_line, round(p.model_probability*100, 1),
                             outcomes.get(p.market_type, {}).get("outcome"), p.state] for p in picks]))
    return rows


if __name__ == "__main__":
    print("const games = " + json.dumps(demo(), ensure_ascii=False, separators=(",", ":")) + ";")
