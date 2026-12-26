"""NBA rotation research. All outputs are prospective shadows, never member picks."""
from collections import Counter, defaultdict
from datetime import timedelta
from math import isfinite
from statistics import mean
import unicodedata

from forecasting import basketball_projection
from nba_availability import LINK, latest_link
from time_utils import parse_time

SIDES = ("home", "away")
UNCERTAIN = ("Doubtful", "Questionable", "Probable")
MIN_APPEARANCES = 5
MIN_GAMES = 20


def identity(name):
    # No surname-only matches, initials expansion or automatic suffix stripping.
    if not isinstance(name, str):
        return ""
    if name.count(",") == 1:
        last, first = name.split(",")
        name = first.strip() + " " + last.strip()
    raw = unicodedata.normalize("NFKD", name.casefold())
    return " ".join("".join(c for c in raw if not unicodedata.combining(c)
                            and c not in ".'’").split())


def verified_lists(data, captured, kickoff):
    issued, seen = (parse_time(data.get(k)) for k in ("reported_at", "observed_at"))
    url = str(data.get("source_url", ""))
    if (not all((issued, seen, captured, kickoff)) or not issued <= seen <= captured < kickoff
            or data.get("version") != 1 or data.get("used_for_probability") is not False
            or data.get("status") != "reported" or not LINK.fullmatch(url)
            or latest_link(url, seen) != (issued, url)):
        return None
    result = {}
    for side in SIDES:
        info = (data.get("sides") or {}).get(side) or {}
        listed = info.get("listed")
        if info.get("status") != "reported" or not isinstance(listed, dict) or not listed:
            return None
        people = {identity(k): v for k, v in listed.items()}
        if (not all(people) or len(people) != len(listed)
                or any(v not in (*UNCERTAIN, "Out", "Available") for v in people.values())
                or info.get("out_count") != sum(v == "Out" for v in people.values())
                or info.get("uncertain_count") != sum(v in UNCERTAIN for v in people.values())):
            return None
        result[side] = people
    return result


def season(stamp):
    return stamp.year + (stamp.month >= 7)


class Rotation:
    """One fit per batch. Learn availability separately from team margin error."""
    def __init__(self, boxes, cutoff):
        self.cutoff = cutoff
        self.minutes = defaultdict(list)
        self.rates = defaultdict(Counter)
        self.unmatched = Counter()
        self.samples = []
        self.pairs = []
        self.seen = set()
        eligible = []
        for box in boxes:
            start, observed = parse_time(box["kickoff"]), parse_time(box["observed"])
            if (not start or not observed or not cutoff - timedelta(days=60) <= start < observed <= cutoff
                    or season(start) != season(cutoff)):
                continue
            if box["id"] in self.seen:
                raise ValueError("duplicate box")
            self.seen.add(box["id"])
            eligible.append(box)
        # The minutes assigned to a historical game may use only evidence
        # available before that game's original model capture, not its own box.
        self.boxes = sorted(eligible, key=lambda x: parse_time(x["kickoff"]))
        for box in sorted(eligible, key=lambda x: parse_time(x["observed"])):
            self._learn(box)

    def _recent(self, team, player, at):
        history = [n for _, stamp, n in sorted(self.minutes.get((team, player), ())) if stamp < at]
        return history[-10:]

    def _role(self, team, player, at):
        recent = self._recent(team, player, at)
        return mean(recent) if len(recent) >= MIN_APPEARANCES else None

    def usage(self, event, data):
        """Freeze descriptive minutes, independent of the model's DNP support."""
        observed, start = parse_time(data.get("observed_at")), parse_time(event.kickoff)
        if (not observed or not start or not self.cutoff <= observed < start
                or season(start) != season(self.cutoff) or event.event_id in self.seen):
            return {}
        usage = {}
        for side in SIDES:
            team = getattr(event, side)
            listed = data.get("sides", {}).get(side, {}).get("listed") or {}
            people = {}
            for name, status in listed.items():
                if status == "Available":
                    continue
                recent = self._recent(team, identity(name), observed)
                if len(recent) >= MIN_APPEARANCES:
                    people[name] = {"games": len(recent), "minutes": round(mean(recent), 1)}
            if people:
                usage[side] = {"team": team, "players": people}
        return usage

    def _learn(self, box):
        cutoff = parse_time(box.get("captured"))
        observed = parse_time(box["observed"])
        start = parse_time(box["kickoff"])
        if cutoff and cutoff >= start:
            return
        losses = {}
        complete = True
        supported = False
        for side in SIDES:
            team, minutes = box[side], box["minutes"][side]
            if cutoff and box.get("listed"):
                lost = 0
                for player, status in box["listed"][side].items():
                    if status == "Available":
                        continue
                    role = self._role(team, player, cutoff)
                    if player not in minutes:
                        self.unmatched[status] += 1
                        if role is not None:
                            complete = False
                        continue  # not listed in a box is not proof of a DNP
                    played = minutes[player] > 0
                    self.rates[status][played] += 1
                    if role is not None:
                        supported = True
                    if role is not None and not played:
                        lost += role
                losses[side] = lost
            for player, n in minutes.items():
                if n > 0:
                    self.minutes[team, player].append((start, observed, n))
        if supported and complete and losses and "residual" in box:
            self.samples.append((losses["away"] - losses["home"], box["residual"]))
        if "brier" in box:
            self.pairs.append(box["brier"])

    def _slope(self):
        # Same support floor on both sides; no invented points-per-minute.
        if (len(self.samples) < MIN_GAMES or sum(x > 0 for x, _ in self.samples) < 5
                or sum(x < 0 for x, _ in self.samples) < 5):
            return None
        center = mean(x for x, _ in self.samples)
        slope = (sum((x-center)*y for x, y in self.samples) /
                 sum((x-center)**2 for x, _ in self.samples))
        return slope if isfinite(slope) and slope > 0 else None

    def compare(self, event, projection, data):
        result = dict(version=1, decision="PASS", status="missing_evidence",
                      cutoff=self.cutoff.isoformat(), games=len(self.samples), boxes=len(self.seen),
                      prior_pairs=len(self.pairs))
        # Descriptive counts only. No missing box entry becomes a DNP, and no
        # historical rate for Out changes the pregame absence rule.
        result["prior_attendance"] = {
            key: dict(played=self.rates[key][True], dnp=self.rates[key][False],
                      unmatched=self.unmatched[key])
            for key in ("Out", *UNCERTAIN)
        }
        if self.pairs:
            result["prior_brier"] = [mean(col) for col in zip(*self.pairs)]
        observed, start = parse_time(data.get("observed_at")), parse_time(event.kickoff)
        listed = verified_lists(data, observed, start)
        if (not listed or not self.cutoff <= observed or event.event_id in self.seen
                or season(start) != season(self.cutoff)):
            return result
        losses = {}
        covered = Counter()
        missing = Counter()
        for side in SIDES:
            loss = 0
            for player, status in listed[side].items():
                if status == "Available":
                    continue
                role = self._role(getattr(event, side), player, observed)
                if role is None:
                    missing["rotation"] += 1
                    continue
                absent = 1
                if status in UNCERTAIN:
                    counts = self.rates[status]
                    if counts.total() < MIN_GAMES or not counts[True] or not counts[False]:
                        missing["status"] += 1
                        continue
                    absent = counts[False]/counts.total()
                loss += role * absent
                covered[status] += 1
            losses[side] = round(loss, 2)
        result.update(covered=dict(covered), missing=dict(missing),
                      status_samples={key: self.rates[key].total() for key in UNCERTAIN},
                      supported_minutes_at_risk=losses)
        if missing:
            result["status"] = "partial_coverage"
        slope = self._slope()
        if not slope or not covered:
            return result if missing else dict(result, status="insufficient_history")
        delta = slope * (losses["away"] - losses["home"])
        # Do not extrapolate beyond the observed range.
        x = [v for v, _ in self.samples]
        if not min(x) <= losses["away"] - losses["home"] <= max(x):
            return dict(result, status="outside_support")
        home = projection.home_expected + delta / 2
        away = projection.away_expected - delta / 2
        if min(home, away) <= 0:
            return dict(result, status="outside_support")
        shadow = basketball_projection(home, away, "rotation shadow")
        estimate = dict(home_win=shadow.home_win,
                        home_margin=round(shadow.home_expected - shadow.away_expected, 2))
        if missing:
            # Sensitivity for matched players only. Never score as a full prediction.
            return dict(result, matched_only=estimate)
        return dict(result, status="shadow_only", **estimate)
