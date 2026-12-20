"""Offline, paired replay on a fixed later window. Never writes or promotes a fit."""
from collections import Counter
from datetime import date, timedelta
from math import isfinite
from types import SimpleNamespace

from nba_availability import LINK, latest_link
from nba_shadow import compare, fit, signature
from time_utils import SESSION_POLICY, parse_time, session_day_matches
from v4_pipeline import supported_final


def _sample(snap, item, key):
    event = item.get("event") or {}
    final = item.get("settlement")
    if (event.get("sport") != "nba" or not str(event.get("event_id", "")).startswith("nba:")
            or not event.get("home") or not event.get("away") or event["home"] == event["away"]
            or not session_day_matches(event.get("kickoff"), key)
            or not supported_final("nba", final)):
        return "invalid_or_unfinished"
    data = (item.get("model_inputs") or {}).get("nba_availability") or {}
    observed = parse_time(data.get("observed_at"))
    issued = parse_time(data.get("reported_at"))
    captured = parse_time(item.get("captured_at"))
    # Repricing and manual edits must not move a training observation into the test set.
    original = parse_time(item.get("projection_captured_at") or item.get("captured_at"))
    settled = parse_time(snap.get("settled_at"))
    kickoff = parse_time(event["kickoff"])
    if (item.get("capture_schema") != 3 or not all((issued, observed, original, captured, settled))
            or not issued <= observed <= original <= captured < kickoff < settled):
        return "missing_or_invalid_time"
    url = str(data.get("source_url") or "")
    link = latest_link(url, observed) if LINK.fullmatch(url) else None
    if (not link or link[0] != issued or data.get("version") != 1 or data.get("status") != "reported"
            or data.get("used_for_probability") is not False
            or any(signature((data.get("sides") or {}).get(s) or {}) is None for s in ("home", "away"))):
        return "unverified_or_uncertain_lineups"
    p = item.get("projection") or {}
    if not all(type(p.get(k)) in (float, int) and isfinite(p[k]) and p[k] > 0
               for k in ("home_expected", "away_expected")):
        return "invalid_baseline"
    return observed, settled


def evaluate(snapshots, cutoff, end):
    if not cutoff or not end or not cutoff.tzinfo or not end.tzinfo or not cutoff < end <= cutoff + timedelta(days=14):
        raise ValueError("需指定時區及不超過 14 天的留出期間")
    seen, training, later, excluded = set(), [], [], Counter()
    for snap in snapshots:
        if snap.get("sport") != "nba":
            continue
        if snap.get("date_policy") != SESSION_POLICY or snap.get("release_type") == "manual_calibrated":
            excluded["wrong_version"] += len(snap.get("events", []))
            continue
        key = date.fromisoformat(snap["date_key"])
        past = []
        for item in snap["events"]:
            info = _sample(snap, item, key)
            if isinstance(info, str):
                excluded[info] += 1
                continue
            ident = item["event"]["event_id"]
            if ident in seen:
                raise ValueError("同場多版本，請只提供唯一自動版")
            seen.add(ident)
            observed, settled = info
            if settled < cutoff and cutoff - parse_time(item["event"]["kickoff"]) <= timedelta(days=90):
                past.append(item)
            elif cutoff <= observed < settled < end:
                later.append(item)
            else:
                excluded["outside_or_crossing_window"] += 1
        if past:
            training.append({**snap, "events": past})

    frozen = fit(training, cutoff)
    pairs = []
    for item in later:
        event, p, result = item["event"], item["projection"], item["settlement"]
        shadow = compare(SimpleNamespace(home=event["home"], away=event["away"]),
                         SimpleNamespace(home_expected=p["home_expected"], away_expected=p["away_expected"]),
                         item["model_inputs"]["nba_availability"], frozen)
        if shadow["status"] != "shadow_only":
            excluded["insufficient_history"] += 1
            continue
        actual = result["home_score"] - result["away_score"]
        pairs.append((abs(p["home_expected"] - p["away_expected"] - actual),
                      abs(shadow["home_margin"] - actual)))
    return {"mode": "offline_replay", "decision": "PASS", "cutoff": cutoff.isoformat(),
            "end": end.isoformat(), "training": sum(len(s["events"]) for s in training),
            "candidates": len(later), "pairs": len(pairs), "excluded": dict(excluded),
            "baseline_margin_mae": sum(x for x, _ in pairs) / len(pairs) if pairs else None,
            "shadow_margin_mae": sum(y for _, y in pairs) / len(pairs) if pairs else None}


if __name__ == "__main__":
    import argparse
    import json
    import sys
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--end", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(evaluate((json.loads(line) for line in sys.stdin if line.strip()),
                                  parse_time(args.cutoff), parse_time(args.end)), allow_nan=False))
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError):
        parser.error("請核對時間、資料結構及唯一自動版；未輸出原始資料")
