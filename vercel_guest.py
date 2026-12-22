"""Keyless Vercel preview with the actual V4 guest renderer; no account or DB access."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

import streamlit as st

from providers import fetch_espn_football_events, fetch_mlb_events, fetch_nba_events
from service import fetch_session_events
from v4_members import dashboard_assets, guest_data, member_data, taipei_now


SOURCES = {"nba": ("NBA", fetch_nba_events), "mlb": ("MLB", fetch_mlb_events),
           "football": ("歐洲足球", fetch_espn_football_events)}


def fetch_row(sport, key):
    try:
        events = fetch_session_events(SOURCES[sport][1], key)
        payload = {"sport": sport, "date_key": key.isoformat(),
                   "events": [{"event": asdict(e)} for e in events]}
        return dict(sport=sport, date_key=key.isoformat(), automatic_payload=payload)
    except Exception:
        return None


@st.cache_data(ttl=300, max_entries=2, show_spinner=False)
def schedules(day):
    key = day - timedelta(days=1)
    with ThreadPoolExecutor(max_workers=3) as pool:
        tasks = {s: pool.submit(fetch_row, s, key) for s in SOURCES}
        return {s: task.result() for s, task in tasks.items()}


def main():
    st.set_page_config(page_title="維大力體育｜賽程測試", page_icon="🏆", layout="wide")
    st.html(Path(__file__).with_name("v4") / "workspace.css")
    now = taipei_now()
    st.caption("測試站・僅公開賽程｜不連正式會員及歷史快照，不提供預測或結算。")
    which = st.radio("台灣比賽日", ["今天", "明天"], horizontal=True)
    day = now.date() + timedelta(days=int(which == "明天"))
    with st.spinner("正在核對公開賽程…"):
        results = schedules(day)
    failed = [SOURCES[k][0] for k, row in results.items() if row is None]
    if failed:
        st.warning("、".join(failed) + " 暫時無法取得，不能判定為沒有比賽。")
    feed = member_data([row for row in results.values() if row], now)
    feed["initial"] = day.isoformat()
    feed["first"] = feed["last"] = day.isoformat()
    with st.container(key="v4_member_navigation"):
        assets = dashboard_assets()
        assets["html"] = assets["html"].replace("每日 12:00 排程更新", "公開賽程測試")
        dashboard = st.components.v2.component("dali.schedule", **assets)
        dashboard(key="vd_schedule", data=dict(guest_data(feed), scheduleOnly=True))


if __name__ == "__main__":
    main()
