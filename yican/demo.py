"""演示版只在当前 Streamlit 会话内持有日记。外部输入不参与选择数据库。"""
from contextlib import contextmanager
import os
import secrets
import sqlite3
from threading import RLock
from time import monotonic

from yican.journal import Journal

IDLE_SECONDS = 2 * 60 * 60


def demo_mode(address):
    mode = os.environ.get("MEAL_MODE", "local")
    if mode == "demo":
        return True
    if mode == "local" and address in {"127.0.0.1", "localhost", "::1"}:
        return False
    raise ValueError("请检查运行模式和监听地址，个人版仅允许本机访问。")


def behind_proxy():
    return os.environ.get("MEAL_BEHIND_CADDY") == "1"


def request_origin(context):
    # 只在应用端口不对外、且 Caddy 覆盖此头的部署中启用。来源只用于辅助限流。
    if behind_proxy():
        return context.headers.get("X-Meal-Origin")
    return context.ip_address


class GuestJournal(Journal):
    """每个连接有自己的空库。页面重跑可能切换线程，事务按会话串行执行。"""

    def __init__(self):
        self._lock = RLock()
        self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._db.execute("PRAGMA temp_store=MEMORY")
        self._create_tables()

    @contextmanager
    def connect(self):
        with self._lock, self._db:
            yield self._db

    def close(self):
        with self._lock:
            self._db.close()


def open_guest(state):
    """返回本次页面对应的库和过期标志。只在服务端生成随机标识，用于额度计数。"""
    now = monotonic()
    expired = "guest_db" in state and now - state["guest_touch"] >= IDLE_SECONDS
    if expired:
        reset_guest(state)
    if "guest_db" not in state:
        state["guest_db"] = GuestJournal()
        state["visitor"] = secrets.token_hex(24)
    state["guest_touch"] = now
    return state["guest_db"], expired


def reset_guest(state):
    """清除日记、草稿和表单。保留本会话计数标识，清空数据不会获得更多额度。"""
    state["guest_db"].close()
    visitor = state["visitor"]
    state.clear()
    state["visitor"] = visitor
    state["guest_db"] = GuestJournal()
    state["guest_touch"] = monotonic()
