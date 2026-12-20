"""Admin preflight: only read snapshots, never access member tables or persist results."""
from datetime import datetime, timedelta
import os

from providers import API_FOOTBALL_URL, HTTP_TIMEOUT
from storage import SupabaseSnapshotStore
from time_utils import TAIPEI
from v4_jobs import _odds
from v4_members import member_html, read_feed
from v4_pipeline import quota_summary
from urllib.request import Request, urlopen


def coverage(feed, day):
    """Use the same filtered member release as the rendered cards."""
    result = []
    for label in ("NBA", "MLB", "歐洲足球"):
        games = [g for g in feed["games"] if g["day"] == day.isoformat() and
                 (g["league"] if g["league"] in ("NBA", "MLB") else "歐洲足球") == label]
        modeled = [g for g in games if g["verified"] and g["score"]]
        result.append({
            "類別": label, "快照場數": str(len(games)) if games else "無資料",
            "賽前模型": len(modeled),
            "缺有效模型": len(games) - len(modeled) if games else "—",
            "缺讓分": sum(g["picks"][1][4] != "market_line" for g in modeled) if modeled else "—",
            "缺大小": sum(g["picks"][2][4] != "market_line" for g in modeled) if modeled else "—",
            "傷停未齊": sum(len(g["injuries"]) < 2 for g in modeled) if modeled and label == "NBA" else "—",
            "已開賽待確認": sum(g["started"] and g["final"] is None for g in games) if games else "—",
            "保存時已開賽且缺模型": sum(not g["score"] and g["late"] for g in games),
            "賽前缺模型": sum(not g["score"] and (g["verified"] or g.get("schedule_seen_pregame")) for g in games),
            "實際雙盤": sum(all(p[4] == "market_line" for p in g["picks"][1:]) for g in games),
            "人工校正": sum(g["manual"] for g in games),
            "已核對比分": sum(g["final"] is not None for g in games),
        })
    return result


def balance(source):
    """Explicit admin request, status endpoint only. No raw body or errors in the UI."""
    if source == "odds":
        key = os.getenv("THE_ODDS_API_KEY") or os.getenv("ODDS_API_KEY")
    elif source == "football":
        key = os.getenv("API_FOOTBALL_KEY")
    else:
        raise ValueError("unknown service")
    if not key:
        return "此環境未設定"
    try:
        if source == "odds":
            n, _ = _odds(key)
        else:
            request = Request(API_FOOTBALL_URL + "/status", headers={"x-apisports-key": key})
            with urlopen(request, timeout=HTTP_TIMEOUT) as response:
                n = quota_summary(dict(response.headers)).get("x-ratelimit-requests-remaining")
        if n is not None:
            return f"剩餘 {n} " + ("點" if source == "odds" else "次／日")
    except Exception:
        pass
    return "無法確認餘額"


def render(st, store):
    if st.session_state.get("role") != "admin" or not isinstance(store, SupabaseSnapshotStore):
        st.error("僅限管理員使用永久資料庫驗收。")
        return
    st.subheader("V4.0 排程與資料檢查")
    from snapshot_rescue import status
    st.caption("原排程台灣時間 12:00，12:23、20:43 補查。APP 備援休眠時不保證執行。")
    st.caption("分段抓取（本程序設定）：" +
               ("啟用：前一晚 19:17 存賽程，09:13 先算，12:00 起補漏。"
                if os.getenv("V4_EARLY_SNAPSHOTS") == "1" else "未啟用；不代表 GitHub Actions 設定。"))
    slots = "09:20／12:08／18:08／19:25" if os.getenv("V4_EARLY_SNAPSHOTS") == "1" else "12:08／18:08"
    st.caption(f"APP 備援（{slots}）：" + status())
    st.caption("此處核對資料庫已存結果，不含會員賽事卡的暫存比分。不重算、不發布。")
    now = datetime.now(TAIPEI)
    today = now.date()
    selected = st.date_input("實際比賽日（台灣）", today + timedelta(days=1),
                             min_value=today - timedelta(days=30), max_value=today + timedelta(days=1))
    st.caption(f"對應查詢日 {selected - timedelta(days=1)}。無資料不代表沒有比賽；沒有時間證據的舊資料不歸因。")
    if st.button("驗收快照與會員畫面"):
        feed = read_feed(store, now)
        rows = coverage(feed, selected)
        st.table(rows)
        st.caption("缺讓分／大小、NBA 傷停未齊以有賽前模型的場次計算。— 表示無樣本或不適用。已開賽待確認含進行中、延期或未取得終場，不代表漏結算。")
        if any(r["保存時已開賽且缺模型"] for r in rows):
            st.warning("部分場次在保存時已開賽。請核對排程啟動時間，不補造賽前預測。")
        feed["initial"] = selected.isoformat()
        st.iframe(member_html(feed), height=840)
    st.caption("以下只查 Streamlit 環境的供應商狀態，不抓盤口。查詢可能計入用量，不代表 Actions 使用相同帳戶。")
    if st.button("查詢 The Odds API 餘額"):
        st.info(balance("odds"))
    if st.button("查詢 API-Football 餘額"):
        st.info(balance("football"))
