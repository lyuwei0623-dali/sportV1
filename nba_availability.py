"""Point-in-time NBA availability features. No credentials or raw reports in snapshots."""
from datetime import datetime, timedelta, timezone
import re
import subprocess
from http.client import HTTPException
from time import sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from nba_reasons import reason_code
from time_utils import parse_time

INDEX = "https://www.nba.com/players/injury-report"
ET = ZoneInfo("America/New_York")
LINK = re.compile(r"https://ak-static\.cms\.nba\.com/referee/injury/Injury-Report_(\d{4}-\d\d-\d\d_\d\d_\d\d[AP]M)\.pdf")
STATUS = r"Available|Probable|Questionable|Doubtful|Out"
TEAMS = dict(line.split(":", 1) for line in """ATL:Atlanta Hawks
BOS:Boston Celtics
BKN:Brooklyn Nets
CHA:Charlotte Hornets
CHI:Chicago Bulls
CLE:Cleveland Cavaliers
DAL:Dallas Mavericks
DEN:Denver Nuggets
DET:Detroit Pistons
GSW:Golden State Warriors
HOU:Houston Rockets
IND:Indiana Pacers
LAC:LA Clippers
LAL:Los Angeles Lakers
MEM:Memphis Grizzlies
MIA:Miami Heat
MIL:Milwaukee Bucks
MIN:Minnesota Timberwolves
NOP:New Orleans Pelicans
NYK:New York Knicks
OKC:Oklahoma City Thunder
ORL:Orlando Magic
PHI:Philadelphia 76ers
PHX:Phoenix Suns
POR:Portland Trail Blazers
SAC:Sacramento Kings
SAS:San Antonio Spurs
TOR:Toronto Raptors
UTA:Utah Jazz
WAS:Washington Wizards""".splitlines())


def latest_link(html, as_of):
    candidates = []
    for match in LINK.finditer(html.replace(r"\/", "/")):
        try:
            stamp = datetime.strptime(match[1], "%Y-%m-%d_%I_%M%p").replace(tzinfo=ET)
        except ValueError:
            continue
        if timedelta(0) <= as_of - stamp <= timedelta(hours=24):
            candidates.append((stamp, match[0]))
    return max(candidates, default=None)


class ReportRows(dict):
    """Keep the established name → status map separate from optional causes."""
    def __init__(self):
        super().__init__()
        self.reasons = {}


def parse_report(body, stamp):
    # pdftotext -layout keeps a blank Team column on continuation rows.
    headers = re.findall(r"Injury Report:\s*(\d\d/\d\d/\d\d\s+\d{1,2}:\d\d\s+[AP]M)", body)
    if not headers or any(datetime.strptime(s, "%m/%d/%y %I:%M %p") != stamp.replace(tzinfo=None) for s in headers):
        raise ValueError("report timestamp mismatch")
    rows = ReportRows()
    day = match = team = None
    for raw in body.splitlines():
        line = " ".join(raw.split()).replace("Los Angeles Clippers", "LA Clippers")
        date = re.match(r"(\d{2}/\d{2}/\d{4})\b", line)
        if date:
            day = datetime.strptime(date[1], "%m/%d/%Y").date().isoformat()
            team = match = None
        game = re.search(r"\b([A-Z]{2,3})@([A-Z]{2,3})\b", line)
        if game:
            team = None
            match = (day, TEAMS.get(game[1]), TEAMS.get(game[2]))
            line = line[game.end():].strip()
        if not match or not all(match):
            continue
        for name in TEAMS.values():
            if line == name or line.startswith(name + " "):
                team = name if name in match[1:] else None
                line = line[len(name):].strip()
                break
        if team is None:
            continue
        key = (*match, team)
        if "NOT YET SUBMITTED" in line.upper():
            rows[key] = None
            continue
        player = re.match(r"^([^,]{1,50}, [^,]{1,50}?) (" + STATUS + r")(?: |$)", line)
        if player:
            entries = rows.setdefault(key, {})
            if entries is not None:
                if player[1] in entries and entries[player[1]] != player[2]:
                    rows[key] = None
                else:
                    entries[player[1]] = player[2]
                    # Never append a continuation, footer, or another player's row.
                    # Only store a recognized category, not free-form PDF text.
                    cause = reason_code(line[player.end():].strip())
                    key_person = (*key, player[1])
                    if rows.reasons.setdefault(key_person, cause) != cause:
                        rows.reasons[key_person] = None
    return rows


def _read(url, limit):
    for attempt in range(2):
        try:
            with urlopen(Request(url, headers={"User-Agent": "VidaliSports/1.0"}), timeout=5) as stream:
                data = stream.read(limit + 1)
            break
        except HTTPError as exc:
            if attempt or exc.code not in {408, 500, 502, 503, 504} or (exc.headers or {}).get("Retry-After"):
                raise
        except (OSError, EOFError, HTTPException):
            if attempt:
                raise
        sleep(.35)
    if len(data) > limit:
        raise ValueError("oversized")
    return data


def fetch_report():
    try:
        cutoff = datetime.now(timezone.utc)
        link = latest_link(_read(INDEX, 8_000_000).decode(), cutoff)
        if link is None:
            return None
        stamp, url = link
        pdf = _read(url, 3_000_000)
        if not pdf.startswith(b"%PDF-"):
            return None
        body = subprocess.run(["pdftotext", "-layout", "-", "-"], input=pdf,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=6, check=True).stdout.decode()
        return stamp, datetime.now(timezone.utc), url, parse_report(body, stamp)
    except (OSError, ValueError, subprocess.SubprocessError, EOFError, HTTPException):
        return None


def matchup_features(event, report):
    features = {"version": 1, "status": "unknown", "used_for_probability": False}
    kickoff = parse_time(event.kickoff)
    if report is None or kickoff is None:
        return features
    issued, observed, url, rows = report
    if not issued <= observed < kickoff:
        return features
    key = (kickoff.astimezone(ET).date().isoformat(), event.away, event.home)
    sides = {}
    for side, team in (("home", event.home), ("away", event.away)):
        players = rows.get((*key, team))
        sides[side] = {
            "listed": players, "status": "reported" if players else "unknown",
            "out_count": sum(v == "Out" for v in players.values()) if players else None,
            "uncertain_count": sum(v in ("Questionable", "Doubtful", "Probable")
                                   for v in players.values()) if players else None,
        }
        if players:
            reasons = getattr(rows, "reasons", {})
            sides[side]["reasons"] = {
                name: reasons[(*key, team, name)] for name in players
                if reasons.get((*key, team, name)) and players[name] != "Available"
            }
    count = sum(s["status"] == "reported" for s in sides.values())
    features.update(status=("unknown", "partial", "reported")[count], sides=sides,
                    source_url=url, reported_at=issued.isoformat(), observed_at=observed.isoformat())
    return features
