"""Conservative translations of NBA report categories; not medical diagnoses."""
import re

CAUSES = {
    "rest": "輪休", "personal": "個人因素", "suspension": "禁賽",
    "two_way": "G 聯盟雙向合約", "assignment": "下放 G 聯盟",
    "league": "G 聯盟", "health": "傷病", "illness": "生病",
    "protocol": "腦震盪保護程序", "management": "傷勢管理",
}
AREAS = {"ankle": "腳踝", "knee": "膝部", "hamstring": "大腿後側",
         "shoulder": "肩部", "wrist": "手腕", "foot": "腳部", "calf": "小腿",
         "hip": "髖部", "elbow": "手肘", "groin": "鼠蹊部", "low back": "下背部",
         "lower back": "下背部", "back": "背部", "achilles": "阿基里斯腱",
         "quadriceps": "股四頭肌", "hand": "手部", "thumb": "拇指"}
CAUSES.update({prefix + area: side + label + "傷勢"
               for area, label in AREAS.items()
               for prefix, side in (("left ", "左"), ("right ", "右"), ("", ""))})


def reason_code(text):
    text = text.casefold()
    for prefix, code in (("g league - two-way", "two_way"), ("g league - on assignment", "assignment"),
                         ("g league", "league"), ("rest", "rest"), ("personal", "personal"),
                         ("suspension", "suspension"), ("concussion protocol", "protocol")):
        if re.match(re.escape(prefix) + r"(?:\b|$)", text):
            return code
    if not text.startswith("injury/illness"):
        return None
    detail = text.partition("-")[2].strip()
    if detail.startswith("illness"):
        return "illness"
    if detail.startswith("concussion protocol"):
        return "protocol"
    if detail.startswith("injury management"):
        return "management"
    match = re.match(r"(?:(?:left|right) )?(?:" + "|".join(AREAS) + r")\b", detail)
    return match[0] if match else "health"
