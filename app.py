"""維大力體育APP Restart.

Admin actions build and save snapshots.  Member pages only read those saved
snapshots and never call a provider or run a model.
"""
from __future__ import annotations

import hmac
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st

from providers import ProviderError
from service import apply_manual_calibration, manual_calibration_base, build_football_snapshot, build_mlb_snapshot, build_nba_snapshot, save_snapshot, settle_snapshot, fetch_session_results
from storage import StorageError, create_store
from ui import render_snapshot, display_team, _time
from time_utils import filter_snapshot_window, session_label, pregame
from models import utc_now_iso
from settlement_math import parse_manual_line
from auth import verify_password, credential_version
from diagnostics import record, snapshot_health, VERSION
from membership import MemberError, MemberRepository
from membership_ui import login as membership_login, member_management, require_active_member


APP_NAME = "維大力體育"
TZ_TAIPEI = ZoneInfo("Asia/Taipei")
SECRET_NAMES = (
    "APP_ADMIN_PASSWORD", "SUPABASE_URL", "SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY",
    "API_FOOTBALL_KEY", "API_FOOTBALL_INCLUDE_INJURIES", "THE_ODDS_API_KEY", "ODDS_API_KEY", "ODDS_REGIONS", "REQUIRE_SUPABASE",
    "V4_MEMBER_LEGACY_ONLY", "V4_SNAPSHOT_RESCUE", "V4_EARLY_SNAPSHOTS",
)


def _load_secrets() -> None:
    """Make Streamlit Secrets available to provider/storage modules.

    Values are never printed or sent to the browser by this application.
    """

    for name in SECRET_NAMES:
        try:
            value = st.secrets.get(name)
        except FileNotFoundError:
            value = None
        if value not in (None, ""):
            os.environ[name] = str(value)


def _brand() -> None:
    logo, heading = st.columns((1, 8), vertical_alignment="center")
    with logo:
        image = Path(__file__).with_name("logo.png")
        if image.is_file():
            st.image(str(image), width=68)
    with heading:
        st.title(APP_NAME)
        st.caption("保存後才展示｜勝率與過盤率｜會員唯讀快照")
        st.caption(f"程式版本：{VERSION}")
    st.divider()


def _login() -> str:
    return membership_login(st, _brand)


def _taiwan_day():
    return datetime.now(TZ_TAIPEI).date()


def _parse_manual_line(raw: str, label: str, *, allow_split=False) -> float:
    return parse_manual_line(raw, label, allow_split=allow_split)


def _manual_defaults(snapshot: dict | None) -> dict[str, tuple[float, float]]:
    """Reuse the active manual lines when an admin is revising a release."""

    if not snapshot or snapshot.get("release_type") != "manual_calibrated":
        return {}
    values: dict[str, tuple[float, float]] = {}
    for item in snapshot.get("events", []):
        if not item.get("manual_calibration"):
            continue
        event, market = item.get("event", {}), item.get("market", {})
        event_id = event.get("event_id")
        if not event_id or not isinstance(market, dict):
            continue
        try:
            values[str(event_id)] = (float(market["spread_line"]), float(market["total_line"]))
        except (KeyError, TypeError, ValueError):
            continue
    return values


def _manual_calibration_panel(st, store, automatic: dict, sport: str, day: str, sport_label: str) -> None:
    """Publish completed rows without blocking on other unavailable games."""

    automatic = filter_snapshot_window(automatic)
    if not automatic.get("events"):
        return
    active_snapshot, active_label = store.get_member_snapshot(sport, day)
    try:
        automatic = manual_calibration_base(automatic, active_snapshot)
    except ProviderError as exc:
        st.error(str(exc))
        return
    defaults = _manual_defaults(active_snapshot)
    st.divider()
    st.subheader("人工校正盤口並發布")
    st.caption(f"會員目前讀取：{active_label}")
    st.info(
        "只儲存已完整填入「主隊讓分」與「大小總分」的場次。空白、只填一欄、缺模型或已開賽的場次會跳過，"
        "保留原本資料及已發布校正；不是整張賽程都已人工校正。主隊讓分填負數，例如 -0.5；受讓填正數，例如 +0.5。"
    )
    st.caption("獨贏勝率由已保存的球隊／球員模型決定，不需要也不使用賠率或 EV。")
    if sport == "football":
        st.caption("支援足球分盤：-0/0.5 = -0.25、-0.5/1 = -0.75、2/2.5 = 2.25；保存後以等值小數顯示及計算半贏／半輸。")

    raw_lines: dict[str, tuple[str, str]] = {}
    notice_key = f"manual_notice_{sport}_{day}"
    notice = st.session_state.pop(notice_key, None)
    if notice:
        st.success(notice)
    when = utc_now_iso()
    with st.form(f"manual_calibration_{sport}_{day}", clear_on_submit=False):
        for index, item in enumerate(automatic.get("events", []), start=1):
            event = item.get("event", {})
            event_id = str(event.get("event_id", ""))
            home, away = display_team(str(event.get("home", "主隊"))), display_team(str(event.get("away", "客隊")))
            st.markdown(f"**{index}. {away}（客） vs {home}（主）**")
            st.caption(f"開賽（台灣）：{_time(event.get('kickoff', ''))}")
            if not event_id or not item.get("projection"):
                st.warning("本場缺少模型資料，保留原資料並跳過；不影響其他場次儲存。")
                continue
            if not pregame(event.get("kickoff"), when) or item.get("capture_schema") != 3:
                st.caption("本場已開賽、時間未確認或缺少新版賽前紀錄，保留原資料，不開放校正。")
                continue
            market = item.get("market") or {}
            automatic_spread, automatic_total = market.get("spread_line"), market.get("total_line")
            if automatic_spread is not None or automatic_total is not None:
                spread_text = "—" if automatic_spread is None else f"{float(automatic_spread):+g}"
                total_text = "—" if automatic_total is None else f"{float(automatic_total):g}"
                st.caption(f"目前保存線（僅供比對）：主隊讓分 {spread_text}｜大小 {total_text}")
            previous = defaults.get(event_id)
            left, right = st.columns(2)
            with left:
                spread_raw = st.text_input(
                    f"{home} 主隊讓分",
                    value="" if previous is None else f"{previous[0]:+g}",
                    placeholder="例如 -0/0.5 或 -0.5/1" if sport == "football" else "例如 -0.5 或 +0.5",
                    key=f"manual_spread_{sport}_{day}_{event_id}",
                )
            with right:
                total_raw = st.text_input(
                    "大小總分",
                    value="" if previous is None else f"{previous[1]:g}",
                    placeholder="例如 2/2.5 或 2.5/3" if sport == "football" else "例如 2.5",
                    key=f"manual_total_{sport}_{day}_{event_id}",
                )
            raw_lines[event_id] = (spread_raw, total_raw)
        submitted = st.form_submit_button("儲存人工校正並發布會員版", type="primary")

    if not submitted:
        return
    try:
        parsed_lines = {}
        for event_id, raw in raw_lines.items():
            if not raw[0].strip() or not raw[1].strip():
                continue
            pair = (_parse_manual_line(raw[0], "主隊讓分", allow_split=sport == "football"),
                    _parse_manual_line(raw[1], "大小總分", allow_split=sport == "football"))
            if pair != defaults.get(event_id):
                parsed_lines[event_id] = pair
        if not parsed_lines:
            st.info("沒有完整的新校正可儲存：請至少填妥一場兩個盤口，或修改已保存盤口；原資料未更動。")
            return
        manual_snapshot = apply_manual_calibration(automatic, parsed_lines)
        store.save_manual_published(sport, day, manual_snapshot)
    except ValueError as exc:
        st.error(str(exc))
        return
    except (ProviderError, StorageError) as exc:
        st.error(str(exc))
        return
    st.session_state[notice_key] = f"已校正並發布 {len(parsed_lines)} 場；其餘 {len(automatic['events']) - len(parsed_lines)} 場保留原資料。未填完整的盤口尚未保存。"
    st.rerun()


@st.cache_data(ttl=180, max_entries=4, show_spinner=False)
def _v4_feed(endpoint, day_key, _store):
    from v4_members import read_feed
    return read_feed(_store, datetime.now(TZ_TAIPEI))


def _member_page(store, member_info=None) -> None:
    from storage import SupabaseSnapshotStore
    from v4_workspace import member_cards_enabled

    if isinstance(store, SupabaseSnapshotStore) and member_cards_enabled():
        with st.container(key="v4_member_navigation"):
            st.html(Path(__file__).with_name("v4") / "workspace.css")
            layout = st.radio("會員檢視", ["賽事卡", "歷史快照表格"], horizontal=True,
                              key="member_view_mode")
        if layout == "賽事卡":
            from v4_members import member_html
            st.caption("賽事卡依台灣實際比賽日顯示，提供最近 30 天至明天；更早的資料可切換「歷史快照表格」。")
            try:
                feed = _v4_feed(store.base, _taiwan_day(), store)
            except StorageError as exc:
                _storage_error(exc, "member")
                st.info("賽事卡讀取未完成，可改用上方「歷史快照表格」查詢單日。")
                return
            if member_info is not None:
                # Revalidate after a potentially slow network read, even on a cache hit.
                member_info = require_active_member(st, MemberRepository(store), show_caption=False)
            st.iframe(member_html(feed, (member_info or {}).get("expires_at")),
                      alt="維大力體育 V4.0 賽事卡與戰績")
            return
    st.subheader("歷史快照查詢")
    st.caption("每日台灣時間中午 12:00 開始更新賽事，儲存完成後即可查詢；人工校正版優先顯示。")
    st.caption("選擇查詢日後，顯示隔日台灣時間 00:00～23:59 的賽事。")
    st.caption("排程或資料來源可能延遲，請以所選快照的實際建立時間為準。")
    sport_label = st.radio("賽事類別", ["MLB", "NBA", "歐洲足球"], horizontal=True)
    sport = {"MLB": "mlb", "NBA": "nba", "歐洲足球": "football"}[sport_label]
    selected = st.date_input("查詢日（查看隔日全天賽事）", _taiwan_day())
    st.caption(session_label(selected))
    snapshot, label = store.get_member_snapshot(sport, selected.isoformat())
    if not snapshot:
        st.info("這個日期尚未保存賽前分析。每日排程或管理員完成快照後即可查看；尚無快照不代表當日沒有賽事。")
        return
    st.caption(f"目前顯示：{label}｜會員頁面只讀取已保存內容，不抓取即時盤口、不重算模型。")
    render_snapshot(st, snapshot, label, member_view=True)


def _admin_page(store, storage_label: str) -> None:
    st.caption(f"儲存狀態：{storage_label}")
    if hasattr(store, "check_read_access"):
        # No provider calls or snapshot writes before this zero-row read probe.
        store.check_read_access()
        st.caption("資料庫唯讀端點檢查通過；不代表寫入權限或既有快照可見性已驗證。")
    with st.container(key="v4_snapshot_filters", border=True):
        filters, calendar = st.columns((3, 2), vertical_alignment="center")
        with filters:
            sport_label = st.radio("管理項目", ["MLB", "NBA", "歐洲足球"], horizontal=True, key="admin_sport")
        with calendar:
            selected = st.date_input("快照查詢日（抓取隔日全天賽事）", _taiwan_day(), key="admin_day")
        st.caption(session_label(selected))
    sport = {"MLB": "mlb", "NBA": "nba", "歐洲足球": "football"}[sport_label]
    day = selected.isoformat()
    st.info("後台抓取賽程、球隊資料與盤口／賠率。已開賽的預測鎖定；缺線不當實盤。模型目前未完成樣本外校準，顯示估計機率與 PASS，不宣稱已驗證優勢。")
    if st.button(f"建立並保存 {sport_label} 自動快照", type="primary"):
        try:
            with st.spinner("正在建立快照…"):
                builders = {"mlb": build_mlb_snapshot, "nba": build_nba_snapshot, "football": build_football_snapshot}
                snapshot = builders[sport](selected)
                save_snapshot(store, snapshot)
                st.session_state["last_diagnostic"] = record("snapshot",sport=sport,event_count=len(snapshot.events))
            st.success(f"已保存 {len(snapshot.events)} 場 {sport_label} 自動快照。若已有人工發布版，會員仍優先讀取人工版；下方預覽顯示會員目前讀取內容。")
        except ProviderError as exc:
            st.session_state["last_diagnostic"] = record("snapshot",sport=sport,error=exc)
            st.error(str(exc))
        except StorageError as exc:
            st.session_state["last_diagnostic"] = record("storage",sport=sport,error=exc)
            st.error(str(exc))
        except Exception as exc:
            st.session_state["last_diagnostic"] = record("snapshot",sport=sport,error=exc)
            st.error("本次建立未完成；既有快照沒有被覆蓋。請稍後再試或檢查資料來源設定。")
    automatic = store.get_automatic_snapshot(sport, day)
    if automatic:
        automatic = filter_snapshot_window(automatic)
        health = snapshot_health(automatic)
        with st.container(key="v4_snapshot_summary", border=True):
            st.subheader("當日快照概況")
            cards = st.columns(3)
            for card, label, value in zip(cards, ("已保存賽事", "有模型預測", "有盤口資料"),
                                          (len(automatic["events"]),
                                           sum(bool(it.get("projection")) for it in automatic["events"]),
                                           sum(bool(it.get("market")) for it in automatic["events"]))):
                card.metric(label, value)
        with st.expander("資料健康檢查與追蹤"):
            for label,value in health.items():
                st.write(f"{label}：{value}")
            st.caption("會員仍讀保存的快照；不是背景即時更新。新增版本保留首筆及最近29次紀錄，已開賽預測不覆蓋。")
        st.divider()
        st.subheader("會員目前讀取的快照（後台詳版）")
        # Manual calibration is stored separately. Preview the same release
        # members read, not the intentionally unchanged automatic baseline.
        active_snapshot, active_label = store.get_member_snapshot(sport, day)
        if active_snapshot:
            render_snapshot(st, active_snapshot, active_label)
        else:
            st.info("目前沒有會員可讀取的快照，請重新整理確認；不以自動版冒充已發布內容。")
        if active_snapshot and active_snapshot.get("release_type") == "manual_calibrated":
            st.caption("人工校正已另存發布；原始自動版保留作比對，不會被覆寫。未校正場次仍可能顯示模型基準線。")
            if st.checkbox("查看原始自動快照（比對用，不是目前會員版）", key=f"baseline_{sport}_{day}"):
                render_snapshot(st, automatic, "原始自動快照（比對用，非目前會員版）")
        st.caption("不做人工校正時，自動快照已可直接提供會員查詢；之後建立新的自動快照也不會覆蓋已發布的人工校正版。")
        _manual_calibration_panel(st, store, automatic, sport, day, sport_label)
        st.divider()
        st.subheader("賽後回查與命中率")
        st.caption("僅更新已保存快照的賽果與結算，不會重算或改寫原本的賽前預測。延期／未完成賽事不納入命中率。")
        if st.button(f"回查 {sport_label} 最終賽果", key=f"settle_{sport}_{day}"):
            try:
                with st.spinner("正在核對最終賽果…"):
                    results = fetch_session_results(sport, selected)
                    settled_auto, auto_count = settle_snapshot(automatic, results=results)
                    member_snapshot, member_label = store.get_member_snapshot(sport, day)
                    published = None
                    published_count = 0
                    if member_snapshot and member_label in {"人工校正正式推薦", "管理員確認的自動推薦"}:
                        published, published_count = settle_snapshot(filter_snapshot_window(member_snapshot), results=results)
                    if not auto_count and not published_count:
                        st.session_state["last_diagnostic"] = record("settlement", sport=sport, event_count=0)
                        st.info(f"{session_label(selected)}：本次未配對到可結算的完賽比分，快照未變更。"
                                + ("足球僅採相同賽事編號的正規 90 分鐘比分（含補時）。" if sport == "football" else ""))
                    else:
                        store.save_settled_snapshots(sport, day, settled_auto, published)
                        st.session_state["last_diagnostic"] = record("settlement",sport=sport,event_count=max(auto_count,published_count))
                        st.success(f"已回查 {max(auto_count, published_count)} 場已結束賽事；會員端現在可查看綠／紅結算與命中率。")
                        st.rerun()
            except (ProviderError, StorageError) as exc:
                st.session_state["last_diagnostic"] = record("settlement",sport=sport,error=exc)
                st.error(str(exc))
            except Exception as exc:
                st.session_state["last_diagnostic"] = record("settlement",sport=sport,error=exc)
                st.error("本次回查未完成；既有快照沒有被覆蓋。請稍後再試。")
    else:
        st.info("此項目與查詢日沒有自動快照。可切換日期，或使用上方按鈕建立。")
    with st.expander("資料來源與安全規則"):
        st.write("MLB：MLB Stats API（球隊打擊／投球、預定先發）＋ The Odds API（讓分／大小線）。")
        st.write("NBA：ESPN（賽程、球隊得失分與賽季勝率）＋ The Odds API（讓分／大小線）。")
        st.write("足球：API-Football（主客場攻守、近期狀態、傷停）＋ ESPN 公開資料備援（賽程、賽果、積分／進失球）＋ The Odds API（讓分／大小線）。")
        st.write("機率為未校準模型估計。價格僅用於計算估計期望報酬，不是調高機率的工具；機率高不等於值得下注。")
    diagnostic = st.session_state.get("last_diagnostic")
    if diagnostic:
        st.caption(f"追蹤碼：{diagnostic['id']}｜{diagnostic['status']}｜{VERSION}")
        safe_text = "\n".join(f"{k}: {v}" for k,v in diagnostic.items())
        st.download_button("下載安全診斷摘要",safe_text,file_name="vidali-diagnostic.txt",mime="text/plain")
    st.link_button("錯誤回報／修正進度", "https://github.com/lyuwei0623-dali/sportV1/issues")


def _storage_error(exc, role):
    report = record("storage", error=exc)
    st.session_state["last_diagnostic"] = report
    st.error("資料庫操作未完成：" + str(exc))
    st.caption(f"診斷分類：{report.get('code', 'MEMBERSHIP_UNAVAILABLE')}｜追蹤碼：{report['id']}｜{VERSION}")
    if role == "admin":
        safe_text = "\n".join(f"{k}: {v}" for k, v in report.items())
        st.download_button("下載安全診斷摘要", safe_text, file_name="vidali-diagnostic.txt", mime="text/plain", key="storage_error_report")
        st.link_button("錯誤回報／修正進度", "https://github.com/lyuwei0623-dali/sportV1/issues/2")
    st.caption("為保護已保存內容，APP 不會自動改用可能在重新部署後遺失的暫存資料庫。")


@st.fragment(run_every="30s")
def _guarded_member_page(store):
    try:
        info = require_active_member(st, MemberRepository(store))
        _member_page(store, info)
    except (StorageError, MemberError) as exc:
        _storage_error(exc, "member")
    except Exception as exc:
        report = record("render", error=exc)
        st.error(f"頁面暫時無法完成，已保留既有資料。追蹤碼：{report['id']}")


def main() -> None:
    st.set_page_config(page_title=APP_NAME, page_icon="⚾", layout="wide")
    _load_secrets()
    from snapshot_rescue import ensure_started
    ensure_started()
    role = _login()
    store = None
    try:
        store, storage_label = create_store()
        if role == "admin":
            from v4_workspace import admin_navigation
            page = admin_navigation(st)
            if page == "管理快照":
                _admin_page(store, storage_label)
            elif page == "會員管理":
                member_management(st, MemberRepository(store))
            elif page == "V4 驗收":
                from v4_acceptance import render as render_acceptance
                render_acceptance(st, store)
            else:
                _member_page(store)
        else:
            _guarded_member_page(store)
    except (StorageError, MemberError) as exc:
        _storage_error(exc, role)
    except Exception as exc:
        report = record("render",error=exc)
        st.error(f"頁面暫時無法完成，已保留既有資料。追蹤碼：{report['id']}")
    if st.session_state.get("role") and st.button("登出"):
        if st.session_state.get("role") == "member" and store is not None:
            try:
                MemberRepository(store).logout(st.session_state.get("member_session"))
            except (MemberError, StorageError):
                pass  # Local session is cleared even when the database is unavailable.
        st.session_state.clear()
        st.rerun()


if __name__ == "__main__":
    main()

