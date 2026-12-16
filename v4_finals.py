"""Non-blocking public score cache shared by viewers. No account, store or odds access."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import monotonic

from providers import ESPN_SOCCER_LEAGUES, fetch_final_results
from time_utils import TAIPEI, parse_time
from v4_pipeline import preview_results, supported_final


class ScoreCache:
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="public-results")
        self.lock = Lock()
        self.entries = {}
        self.busy = set()

    def _load(self, key, historical):
        sport, day, league = key
        try:
            values = fetch_final_results(sport, day, public_league=league)
            values = {event_id: result for event_id, result in values.items()
                      if supported_final(sport, result)}
            lifetime = 21600 if historical and values else 300
        except Exception:
            # Leave prior confirmed finals visible; never surface provider responses.
            values, lifetime = {}, 180
        with self.lock:
            previous = self.entries.get(key, (0, {}))[1]
            # Invalid entries are not confirmed finals and must not shadow a later
            # valid result. Keep the first accepted final; do not silently re-grade.
            previous = {event_id: result for event_id, result in previous.items()
                        if supported_final(sport, result)}
            self.entries[key] = (monotonic() + lifetime, {**values, **previous})
            self.busy.discard(key)
            if len(self.entries) > 512:
                del self.entries[next(iter(self.entries))]

    def lookup(self, sport, day, league, historical):
        key = sport, day, league
        with self.lock:
            expiry, results = self.entries.get(key, (0, {}))
            if expiry <= monotonic() and key not in self.busy and len(self.busy) < 24:
                self.busy.add(key)
                self.pool.submit(self._load, key, historical)
            return results


scores = ScoreCache()


def check_finals(snapshot, now, cache=scores):
    """Only overlay finals on an already filtered copy. Never re-grade an existing result."""
    sport = snapshot["sport"]
    batches = {}
    for item in snapshot["events"]:
        event = item["event"]
        start = parse_time(event["kickoff"])
        if not start or start >= now or item.get("settlement") or event.get("sport") != sport:
            continue
        league = event.get("league") if sport == "football" else sport.upper()
        if sport == "football":
            code = ESPN_SOCCER_LEAGUES.get(league)
            if not code or not event["event_id"].startswith(f"football:espn:{code}:"):
                continue  # API-Football ids require the separately authorized maintenance job.
        day = start.astimezone(TAIPEI).date()
        if league not in batches:
            old = (now.astimezone(TAIPEI).date() - day).days > 1
            batches[league] = cache.lookup(sport, day, league, old)
        if event["event_id"] not in batches[league]:
            continue
        # A bad historical record must not block valid games in the same league.
        try:
            one, count = preview_results({**snapshot, "events": [item], "window_archived_events": []},
                                         batches[league], now)
            if count:
                item["settlement"] = one["events"][0]["settlement"]
                item["public_final"] = True
        except (TypeError, ValueError, KeyError, ArithmeticError):
            continue
