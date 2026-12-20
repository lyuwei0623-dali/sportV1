"""Opt-in second clock for a running Streamlit process. Never depends on a member session."""
import os
from datetime import datetime, timedelta
from threading import Lock, Thread
from time import sleep

from daily_snapshots import run_one
from storage import StorageError, SupabaseSnapshotStore, create_store
from time_utils import TAIPEI

SLOTS = ("12:08", "18:08")
EARLY_SLOTS = {"09:20": "early", "19:25": "schedule"}
SPORTS = ("football", "nba", "mlb")
_lock = Lock()
_thread = None
_state = {}


def due(now):
    if now.tzinfo is None:
        raise ValueError("timezone required")
    local = now.astimezone(TAIPEI)
    available = sorted((*SLOTS, *EARLY_SLOTS)) if os.getenv("V4_EARLY_SNAPSHOTS") == "1" else SLOTS
    slots = [slot for slot in available if slot <= local.strftime("%H:%M")]
    # On a late process start run only the most recent slot. Never backfill yesterday.
    return (local.date(), slots[-1]) if slots else None


def check(now, state, factory=create_store):
    tick = due(now)
    if tick is None:
        return
    attempts = 0
    if state.get("tick") == tick:
        retry = state.get("retry_at")
        if not retry or now < retry:
            return
        attempts = state["preflight_failures"]
    state.clear()
    state["tick"] = tick
    try:
        store, _ = factory()
        if not isinstance(store, SupabaseSnapshotStore):
            raise ValueError("permanent storage required")
        store.check_read_access()
    except StorageError as error:
        # Only preflight is safe to repeat. No provider or write has started.
        state["storage"] = "unavailable"
        if error.code in ("STORAGE_NETWORK", "STORAGE_TIMEOUT", "STORAGE_UPSTREAM") and attempts < 2:
            state["preflight_failures"] = attempts + 1
            state["retry_at"] = now + timedelta(minutes=(3, 10)[attempts])
        return
    except Exception:
        state["storage"] = "unavailable"
        return
    for sport in SPORTS:
        try:
            if os.getenv("V4_EARLY_SNAPSHOTS") == "1":
                from early_snapshots import run_early
                phase = EARLY_SLOTS.get(tick[1], "recover")
                if phase == "early" and now.astimezone(TAIPEI).hour >= 12:
                    phase = "recover"
                report = run_early(store, sport, phase)
            else:
                report = run_one(store, sport, tick[0])
            state[sport] = report["status"]
        except Exception:
            # Continue other sports. No raw HTTP payload, stack trace or secrets.
            state[sport] = "failed"


def _loop():
    state = {}
    while os.environ.get("V4_SNAPSHOT_RESCUE") == "1":
        try:
            check(datetime.now(TAIPEI), state)
            with _lock:
                _state.update(last=dict(state))
        except Exception:
            with _lock:
                _state.update(last={"storage": "unavailable"})
        sleep(45)


def ensure_started():
    global _thread
    if os.environ.get("V4_SNAPSHOT_RESCUE") != "1":
        return
    with _lock:
        if _thread is None or not _thread.is_alive():
            _thread = Thread(target=_loop, daemon=True, name="dali-snapshot-rescue")
            _thread.start()


def status():
    with _lock:
        if os.environ.get("V4_SNAPSHOT_RESCUE") != "1":
            return "未啟用"
        state = _state.get("last", {})
        if state.get("storage"):
            if state.get("retry_at"):
                return "資料庫暫時無法連線；預計 " + state["retry_at"].astimezone(TAIPEI).strftime("%H:%M") + " 重查"
            return "資料庫檢查未完成"
        if not state.get("tick"):
            return "等待檢查"
        day, slot = state["tick"]
        labels = {"saved": "已保存", "existing_preserved": "已有快照", "no_events": "無賽程",
                  "staged": "已補存", "nothing_to_fill": "沒有可補新資料", "published_preserved": "保留發布版"}
        rows = [name + " " + labels.get(state.get(sport), "未完成")
                for sport, name in zip(SPORTS, ("足球", "NBA", "MLB"))]
        return f"{day} {slot} 時段｜" + "、".join(rows)
