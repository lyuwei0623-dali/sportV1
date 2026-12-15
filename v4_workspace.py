"""V4 native workspace chrome. Role verification stays in app.py."""
import os
from html import escape
from pathlib import Path


def brand_bar(st, badge):
    st.html(Path(__file__).with_name("v4") / "brand.css")
    st.html(f"""<div class="vd-brandbar">
      <div class="vd-brand"><svg width="48" viewBox="0 0 56 46" aria-hidden="true">
      <path fill="#ffe9b0" d="M1 5H14L22 25 38 5H54L21 44Z"/>
      <path fill="#c98d39" d="M19 5H32L23 16Z M35 34L51 15 45 34Z"/></svg>
      <div>維大力體育<small>DALI SPORTS</small></div></div>
      <span>{escape(badge)}</span></div>""")


def member_cards_enabled():
    """The production default is V4; a dedicated opt-out remains for rollback."""
    return os.getenv("V4_MEMBER_LEGACY_ONLY", "").strip() != "1"


def schedule_board(st, automatic, sport_label):
    """Only summarize saved automatic data; never query providers from layout code."""
    from ui import display_team, _time
    from models import utc_now_iso
    from time_utils import pregame
    st.subheader(f"{sport_label} · 賽程概況")
    if not automatic:
        st.html('<div class="vd-blank">尚未收錄快照<br><small>切換查詢日或建立快照。沒有快照不代表沒有比賽。</small></div>')
        return
    rows = automatic.get("events", [])
    count = sum(bool(row.get("projection")) for row in rows)
    totals = (("已收錄", len(rows)), ("已有模型", count), ("缺模型", len(rows) - count))
    metrics = "".join(f"<div>{label}<strong>{n}</strong></div>" for label,n in totals)
    now = utc_now_iso()
    fixtures = []
    for row in rows:
        event = row.get("event", {})
        kickoff = str(event.get("kickoff") or "")
        teams = " vs ".join(escape(display_team(str(event.get(side) or "待定"))) for side in ("away","home"))
        market = row.get("market") or {}
        if not row.get("projection"):
            state = "待補模型" if pregame(kickoff, now) else "無賽前模型"
        elif all(market.get(k) is not None for k in ("spread_line","total_line")):
            state = "已有雙盤"
        else:
            state = "已有模型"
        color = "ok" if row.get("projection") else "wait"
        fixtures.append(f'<div class="vd-fixture"><time>{escape(_time(kickoff))}</time>'
                        f'<span>{teams}</span><b class="{color}">{state}</b></div>')
    st.html(f'<div class="vd-stats">{metrics}</div><div class="vd-fixtures">{"".join(fixtures)}</div>')
    stamp = automatic.get("last_staged_at") or automatic.get("generated_at") or ""
    st.caption(f"自動版　{_time(str(stamp))}（台灣） · 會員以發布版為準")


def admin_navigation(st):
    sections = {
        "管理快照": ("快照工作台", "依運動與查詢日建立快照、人工校正、查看發布版本及回查賽果。"),
        "會員畫面預覽": ("會員畫面預覽", "以會員端的版面讀取已保存的快照，不修改資料。"),
        "會員管理": ("會員權限工作台", "開通 8 碼新帳號、管理有效期限與綁定，舊帳號繼續使用。"),
        "V4 驗收": ("資料與排程監控", "核對已保存場次、模型及盤口覆蓋，也可單獨查詢供應商額度。"),
    }
    with st.container(key="v4_admin_navigation"):
        brand_bar(st, "V4.0　管理員")
        st.html('<h1 class="vd-title" aria-label="維大力體育管理中心">管理中心</h1>')
        page = st.radio("功能", list(sections), horizontal=True, key="v4_admin_page", label_visibility="collapsed")
    title, help_text = sections[page]
    if page != "管理快照":
        st.header(title)
        st.caption(help_text)
    return page
