"""小型单实例演示站的调用保护。只保存计数所需的信息，不记录饮食和原始 IP。"""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
import hmac
from ipaddress import ip_address
import os
from pathlib import Path
import secrets
import sqlite3
from threading import BoundedSemaphore
import time
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / ".demo-data" / "quota.sqlite3"
KEY_FILE = ROOT / "deploy" / "secrets" / "dashscope_api_key"
ZONE = ZoneInfo("Asia/Shanghai")
SLOTS = BoundedSemaphore(2)
# 来源只用于短时辅助限流，进程重启后摘要变化。硬上限由全站账本保证。
_SALT = secrets.token_bytes(32)


class Unavailable(Exception):
    """允许展示给访客的固定提示。"""


def demo_key():
    try:
        if "DEMO_DASHSCOPE_API_KEY" in os.environ:
            return os.environ["DEMO_DASHSCOPE_API_KEY"].strip()
        return KEY_FILE.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""


@dataclass(frozen=True)
class Limits:
    minute: int = 2
    visitor: int = 6
    source_minute: int = 6
    day: int = 100
    month: int = 2000

    @classmethod
    def configured(cls):
        # 只允许调低上限，0 可紧急停用。非法值使模型入口关闭。
        day = int(os.environ.get("DEMO_DAILY_LIMIT", cls.day))
        month = int(os.environ.get("DEMO_MONTHLY_LIMIT", cls.month))
        if not 0 <= day <= cls.day or not 0 <= month <= cls.month:
            raise ValueError("invalid limit")
        return cls(day=day, month=month)


def reserve(path, visitor, origin, limits, now=None):
    """先取得写锁，再读取、判断、记一次。并发请求不能同时拿到最后一个名额。"""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        network_id = ip_address(origin).packed if isinstance(origin, str) else b"shared"
    except ValueError:
        network_id = b"shared"
    source = hmac.digest(_SALT, network_id, "sha256")
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        now = time.time() if now is None else now
        midnight = datetime.fromtimestamp(now, ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
        db.execute("CREATE TABLE IF NOT EXISTS calls (at REAL NOT NULL, visitor TEXT, source BLOB)")
        db.execute("DELETE FROM calls WHERE at < ?", (now - 32 * 86400,))
        db.execute("UPDATE calls SET source=NULL WHERE at<=? AND source IS NOT NULL", (now - 60,))
        count_month, count_day, total, recent, network = db.execute("""
            SELECT COUNT(*) FILTER (WHERE at>=?), COUNT(*) FILTER (WHERE at>=?),
                   COUNT(*) FILTER (WHERE visitor=?),
                   COUNT(*) FILTER (WHERE visitor=? AND at>?),
                   COUNT(*) FILTER (WHERE source=? AND at>?)
            FROM calls
        """, (midnight.replace(day=1).timestamp(), midnight.timestamp(),
              visitor, visitor, now - 60, source, now - 60)).fetchone()
        if count_month >= limits.month or count_day >= limits.day:
            raise Unavailable("本站 AI 体验额度已用完。")
        if total >= limits.visitor:
            raise Unavailable("本次会话的 AI 体验额度已用完。")
        if recent >= limits.minute or network >= limits.source_minute:
            raise Unavailable("请求较频繁，请稍等一分钟再试。")
        db.execute("INSERT INTO calls VALUES (?,?,?)", (now, visitor, source))


@contextmanager
def model_access(visitor, origin):
    key = demo_key()
    if not key or not visitor:
        raise Unavailable("当前未开放 AI 估算。")
    if not SLOTS.acquire(blocking=False):
        raise Unavailable("AI 正忙，请稍后再试。")
    try:
        try:
            reserve(STORE, visitor, origin, Limits.configured())
        except (sqlite3.Error, OSError, ValueError, OverflowError):
            raise Unavailable("暂时无法核验 AI 额度。") from None
        # 请求发出后即使超时也可能已经计费，因此失败不自动退回。
        yield key
    finally:
        SLOTS.release()
