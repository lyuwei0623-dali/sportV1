"""Member-only projection of the saved NBA report. No live or fuzzy lookups."""
from html import escape
import re

from nba_availability import LINK, latest_link
from nba_reasons import CAUSES
from nba_rotation import MIN_APPEARANCES, identity
from time_utils import parse_time


# Reviewed display aliases only. Never use a translation as a player identifier.
ZH = {
    "cade cunningham": "康寧漢", "jalen duren": "杜倫", "taurean prince": "普林斯",
    "isaac jones": "艾薩克・瓊斯", "ugonna onyenso": "奧尼恩索",
    "jalen williams": "傑倫・威廉斯", "jaylin williams": "傑林・威廉斯",
    "chet holmgren": "霍姆格倫", "alex caruso": "卡魯索", "ajay mitchell": "米契爾",
    "thomas sorber": "索伯", "cason wallace": "華勒斯",
    "shai gilgeous-alexander": "吉爾吉斯－亞歷山大", "isaiah hartenstein": "哈騰史坦",
    "lu dort": "多特", "luguentz dort": "多特", "tobias harris": "哈里斯",
    "ausar thompson": "奧薩爾・湯普森", "amen thompson": "阿門・湯普森",
    "stephen curry": "柯瑞", "jimmy butler iii": "巴特勒", "jimmy butler": "巴特勒",
    "draymond green": "格林", "lebron james": "詹姆斯", "luka doncic": "唐西奇",
    "austin reaves": "里夫斯", "anthony davis": "戴維斯", "kyrie irving": "厄文",
    "nikola jokic": "約基奇", "jamal murray": "莫瑞", "aaron gordon": "戈登",
    "giannis antetokounmpo": "安戴托昆波", "damian lillard": "里拉德",
    "jayson tatum": "塔圖姆", "jaylen brown": "布朗", "derrick white": "懷特",
    "joel embiid": "恩比德", "tyrese maxey": "馬克西", "paul george": "喬治",
    "victor wembanyama": "溫班亞瑪", "deaaron fox": "福克斯",
    "anthony edwards": "愛德華茲", "rudy gobert": "戈貝爾", "julius randle": "藍道",
    "kevin durant": "杜蘭特", "devin booker": "布克", "alperen sengun": "申京",
    "kawhi leonard": "雷納德", "james harden": "哈登", "donovan mitchell": "米契爾",
    "darius garland": "加蘭", "evan mobley": "莫布里", "jalen brunson": "布朗森",
    "karl-anthony towns": "唐斯", "og anunoby": "阿努諾比", "mikal bridges": "布里吉斯",
    "ja morant": "莫蘭特", "jaren jackson jr": "傑克森", "trae young": "楊恩",
    "tyrese haliburton": "哈利伯頓", "pascal siakam": "席亞康", "bam adebayo": "阿德巴約",
    "tyler herro": "赫洛", "lamelo ball": "拉梅洛・鮑爾", "brandon miller": "米勒",
    "paolo banchero": "班凱羅", "franz wagner": "法蘭茲・華格納",
    "scottie barnes": "巴恩斯", "brandon ingram": "英格倫", "zion williamson": "威廉森",
    "domantas sabonis": "沙波尼斯", "zach lavine": "拉文", "demar derozan": "德羅展",
    "cooper flagg": "佛雷格", "kon knueppel": "克努佩爾", "dylan harper": "哈波",
    "lauri markkanen": "馬卡南", "scotty pippen jr": "小皮朋", "josh giddey": "吉迪",
}


def official(data, item, issued, observed):
    url = data.get("source_url")
    original = parse_time(item.get("projection_captured_at") or item.get("captured_at"))
    return (data.get("version") == 1 and data.get("status") in ("partial", "reported")
            and original and observed <= original <= parse_time(item["captured_at"])
            and isinstance(url, str) and LINK.fullmatch(url) and latest_link(url, observed) == (issued, url))


def player_rows(details, usage, team):
    """Reject the whole breakdown on ambiguous names; counts remain usable."""
    reasons = details.get("reasons")
    usage = usage if isinstance(usage, dict) and usage.get("team") == team else {}
    stats = usage.get("players")
    seen, groups = set(), {}
    for raw, status in details["listed"].items():
        if not isinstance(raw, str) or not re.fullmatch(r"[\w. ’'\-]{1,50}, [\w. ’'\-]{1,50}", raw):
            return None
        key = identity(raw)
        if key in seen or not all(c.isalpha() or c in " -" for c in key):
            return None
        seen.add(key)
        last, first = raw.split(", ")
        if not all(any(c.isalpha() for c in part) for part in (last, first)):
            return None
        if status == "Available":
            continue
        person = {"name": escape(f"{first} {last}"), "zh": ZH.get(key, "")}
        cause = reasons.get(raw) if isinstance(reasons, dict) else None
        if isinstance(cause, str) and cause in CAUSES:
            person["reason"] = CAUSES[cause]
        sample = stats.get(raw) if isinstance(stats, dict) else None
        if isinstance(sample, dict):
            n, mins = sample.get("games"), sample.get("minutes")
            if (type(n) is int and MIN_APPEARANCES <= n <= 10
                    and type(mins) in (int, float) and 0 < mins <= 90):
                person.update(games=n, minutes=round(mins, 1))
        groups.setdefault(status, []).append(person)
    for group in groups.values():
        group.sort(key=lambda p: (-p.get("minutes", 0), p["name"]))
    return groups
