"""V4 native workspace chrome. Role verification stays in app.py."""
import os
from pathlib import Path


def member_cards_enabled():
    """The production default is V4; a dedicated opt-out remains for rollback."""
    return os.getenv("V4_MEMBER_LEGACY_ONLY", "").strip() != "1"


def admin_navigation(st):
    sections = {
        "管理快照": ("快照工作台", "依運動與查詢日建立快照、人工校正、查看發布版本及回查賽果。"),
        "會員畫面預覽": ("會員畫面預覽", "以會員端的版面讀取已保存的快照，不修改資料。"),
        "會員管理": ("會員權限工作台", "開通 8 碼新帳號、管理有效期限與綁定，舊帳號繼續使用。"),
        "V4 驗收": ("資料與排程監控", "核對已保存場次、模型及盤口覆蓋，也可單獨查詢供應商額度。"),
    }
    with st.container(key="v4_admin_navigation"):
        st.html(Path(__file__).with_name("v4") / "workspace.css")
        st.html("""<header class="vd-admin-hero">
          <span class="vd-admin-mark" aria-hidden="true">V</span>
          <div><p>VIDALI SPORTS · V4.0</p><h1>維大力體育管理中心</h1></div>
          <span class="vd-admin-role">管理員專區</span>
        </header>""")
        page = st.radio("功能", list(sections), horizontal=True, key="v4_admin_page")
    title, help_text = sections[page]
    st.header(title)
    st.caption(help_text)
    return page
