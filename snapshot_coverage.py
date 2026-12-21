"""Aggregate diagnostics only. No identifiers, prices, names or raw provider data."""
from math import isfinite
from time_utils import parse_time, session_day_matches


def coverage(sport, day, rows, *, generated=None):
    # A new run_one snapshot is stamped by save_snapshot; staged and retained
    # versions must instead supply their own per-event capture evidence.
    counts = dict(in_window=0, pregame_models=0, spread=0, total=0)
    if sport == "nba":
        counts["injury"] = dict(reported=0, partial=0, unknown=0)
        counts["rotation"] = dict(shadow_only=0, partial_coverage=0, insufficient_history=0,
                                  missing_evidence=0, outside_support=0, history_read_failed=0,
                                  invalid_evidence=0, unavailable=0)
    for item in rows:
        start = parse_time((item.get("event") or {}).get("kickoff"))
        captured = parse_time(generated or item.get("captured_at"))
        if not start or not session_day_matches(start, day):
            continue
        counts["in_window"] += 1
        if (not item.get("projection") or not captured or captured >= start
                or (not generated and item.get("capture_schema") != 3)):
            continue
        counts["pregame_models"] += 1
        for kind in ("spread", "total"):
            line = (item.get("market") or {}).get(kind + "_line")
            counts[kind] += int(type(line) in (int, float) and isfinite(line)
                                and (kind == "spread" or line > 0))
        if sport == "nba":
            data = (item.get("model_inputs") or {}).get("nba_availability") or {}
            issued, observed = parse_time(data.get("reported_at")), parse_time(data.get("observed_at"))
            status = data.get("status")
            if not (issued and observed and issued <= observed <= captured and status in ("reported", "partial")):
                status = "unknown"
            counts["injury"][status] += 1
            shadow = (item.get("model_inputs") or {}).get("nba_rotation_shadow") or {}
            state = shadow.get("status") if isinstance(shadow, dict) else None
            rotation = counts["rotation"]
            rotation[state if isinstance(state, str) and state in rotation else "unavailable"] += 1
    n = counts["pregame_models"]
    counts["missing"] = dict(model=counts["in_window"] - n, spread=n - counts["spread"],
                             total=n - counts["total"])
    if sport == "nba":
        counts["missing"]["both_team_reports"] = n - counts["injury"]["reported"]
    return counts
