"""Research-only lineup comparison; never replaces a member prediction.

Fit from one locally exported NBA snapshot per JSON line. Only labels already
settled before the cutoff count. Missing availability is not a healthy lineup.
"""
from collections import defaultdict
from datetime import timedelta
import json
from math import isfinite
from pathlib import Path

from time_utils import parse_time

ARTIFACT = Path(__file__).with_name("nba_shadow_fit.json")


def signature(side):
    players = side.get("listed") or {}
    if side.get("status") != "reported" or not players or any(
            status not in ("Available", "Out") for status in players.values()):
        return None
    return json.dumps(sorted(p for p, status in players.items() if status == "Out"), ensure_ascii=False)


def fit(snapshots, cutoff):
    # One game counts once. Conflicting versions must be resolved by the exporter.
    seen = set()
    groups = defaultdict(lambda: defaultdict(list))
    for snap in snapshots:
        settled = parse_time(snap.get("settled_at"))
        if snap.get("sport") != "nba" or not settled or settled >= cutoff:
            continue
        for item in snap.get("events", []):
            ev, result = item["event"], item.get("settlement") or {}
            feature = item.get("model_inputs", {}).get("nba_availability") or {}
            projection = item.get("projection") or {}
            times = [parse_time(v) for v in (feature.get("reported_at"), feature.get("observed_at"),
                     item.get("captured_at"), ev.get("kickoff"))]
            if (feature.get("version") != 1 or item.get("capture_schema") != 3 or not all(times)
                    or not times[0] <= times[1] <= times[2] < times[3] < settled
                    or cutoff-times[3] > timedelta(days=90) or result.get("status") != "final"
                    or result.get("unsupported_rules") or not projection):
                continue
            if ev["event_id"] in seen:
                raise ValueError("Duplicate eligible event")
            seen.add(ev["event_id"])
            for side in ("home", "away"):
                key = signature(feature.get("sides", {}).get(side, {}))
                if key is not None:
                    residual = float(result[side+"_score"]) - float(projection[side+"_expected"])
                    if isfinite(residual):
                        groups[ev[side]][key].append(residual)
    estimates = {}
    for team, by_lineup in groups.items():
        for key, values in by_lineup.items():
            other = [v for k, vs in by_lineup.items() if k != key for v in vs]
            # Research support floor, not a calibration or significance claim.
            if len(values) >= 5 and len(other) >= 5:
                overall = (sum(values)+sum(other))/(len(values)+len(other))
                estimates.setdefault(team, {})[key] = {
                    "delta": sum(values)/len(values)-overall,
                    "matches":len(values), "other":len(other)}
    return {"version":1, "cutoff":cutoff.isoformat(), "teams":estimates}


def load_fit():
    try:
        obj = json.loads(ARTIFACT.read_text())
        return obj if isinstance(obj, dict) and obj.get("version") == 1 else {}
    except (OSError, ValueError):
        return {}


def compare(event, projection, availability, artifact):
    cutoff, observed = parse_time(artifact.get("cutoff")), parse_time(availability.get("observed_at"))
    if not cutoff or not observed or not cutoff <= observed <= cutoff + timedelta(days=14):
        return {"status":"no_current_fit"}
    adjusted = {}
    for side in ("home", "away"):
        key = signature(availability.get("sides", {}).get(side, {}))
        row = artifact.get("teams", {}).get(getattr(event,side), {}).get(key) or {}
        delta = row.get("delta")
        if not isinstance(delta,(int,float)) or not isfinite(delta) or min(row.get("matches",0),row.get("other",0)) < 5:
            return {"status":"insufficient_comparable_lineups"}
        adjusted[side] = round(getattr(projection,side+"_expected") + delta, 2)
    return {"status":"shadow_only", "fit_cutoff":artifact["cutoff"], "expected":adjusted,
            "home_margin":round(adjusted["home"]-adjusted["away"],2)}


if __name__ == "__main__":
    import argparse
    import sys
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cutoff", required=True)
    args = parser.parse_args()
    cutoff = parse_time(args.cutoff)
    if not cutoff:
        parser.error("cutoff must include timezone")
    print(json.dumps(fit((json.loads(line) for line in sys.stdin if line.strip()), cutoff), ensure_ascii=False))
