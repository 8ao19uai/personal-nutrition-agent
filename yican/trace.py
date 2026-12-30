"""单次记餐的本机排错信息。只有固定事件和受限数字能进入追踪表。"""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import re
import sqlite3
from time import perf_counter, time

LABELS = {
    "start": "开始估算", "manual": "精细换算", "resume": "继续草稿", "rechecked": "已恢复",
    "outdated": "参考已变更", "discard": "放弃", "discarded": "草稿已移除",
    "lookup": "检索个人库", "disabled": "未使用记忆", "priority": "优先核对标签或配方",
    "semantic": "已查语义索引", "semantic_fallback": "语义检索回退",
    "fallback": "个人库不可用", "candidates": "候选数", "exact": "唯一同款",
    "choose": "选择同款", "clarify": "等待选择同款", "ignore": "不用记忆",
    "resolve": "处理选择", "infer": "请求估算", "reference": "引用凭据",
    "answer": "补充回答", "skip": "跳过追问", "preview": "核对草稿",
    "question": "等待回答", "review": "等待确认", "confirm": "确认保存",
    "write": "写入日记", "saved": "保存成功", "duplicate": "已记过，未重复写入",
    "none": "工具未开放", "label_calc": "开放 label_calc", "recipe_calc": "开放 recipe_calc",
    "declined": "模型未选择工具", "direct": "直接估算", "arguments": "工具参数校验失败",
    "calculate": "执行换算", "calculated": "换算成功", "calculation_error": "工具执行失败",
    "result_error": "营养结果校验失败", "auth": "鉴权失败", "service": "模型服务或调用异常",
    "storage": "数据库操作失败", "rejected": "操作未通过",
}
# 图和工具在同一操作上下文内共享事件列表，不共享不同请求的追踪。
_current = ContextVar("meal_trace", default=None)
LIFETIME = 24 * 3600


def event(code, *, count=None, refs=()):
    active = _current.get()
    if active is None or code not in LABELS:
        return
    start, steps = active
    entry = {"code": code, "ms": round((perf_counter() - start) * 1000)}
    if type(count) is int:
        entry["count"] = count
    if code == "reference":
        entry["ids"] = [k[:8] for k in refs if re.fullmatch("[0-9a-f]{32}", k)]
    steps.append(entry)


def recorded(code):
    active = _current.get()
    return bool(active and any(step["code"] == code for step in active[1]))


def prepare(journal):
    try:
        with journal.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS task_runs(
                seq INTEGER PRIMARY KEY, task TEXT NOT NULL, at REAL NOT NULL, steps TEXT NOT NULL)""")
            db.execute("DELETE FROM task_runs WHERE at<=?", (time() - LIFETIME,))
    except sqlite3.Error:
        pass  # 排错记录不可用时，仍可继续记餐。


@contextmanager
def collect():
    """离线评测可在内存里读本次动作的事件，无需写入个人日记。"""
    steps = []
    token = _current.set((perf_counter(), steps))
    try:
        yield steps
    finally:
        _current.reset(token)


@contextmanager
def capture(saver, key, action):
    if saver is None or not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        yield
        return
    try:
        with collect() as steps:
            event(action)
            try:
                yield
            except Exception as exc:
                event("storage" if isinstance(exc, sqlite3.Error) else "rejected")
                raise
    finally:
        try:
            with saver.journal.connect() as db:
                db.execute("INSERT INTO task_runs(task,at,steps) VALUES(?,?,?)",
                           (key, time(), json.dumps(steps)))
                db.execute("DELETE FROM task_runs WHERE seq <= (SELECT max(seq)-100 FROM task_runs)")
        except sqlite3.Error:
            pass  # 不用日志异常覆盖已经成功的记餐或原始业务错误。


def recent(saver, key=None):
    """当前任务或最近一次操作所属的任务，按提交顺序返回。"""
    try:
        with saver.journal.connect() as db:
            rows = db.execute("""SELECT task,steps FROM task_runs WHERE at>? AND
                task=COALESCE(?,(SELECT task FROM task_runs ORDER BY seq DESC LIMIT 1))
                ORDER BY seq""", (time() - LIFETIME, key)).fetchall()
        result = []
        for task, payload in rows:
            steps = json.loads(payload)
            if not isinstance(steps, list) or not re.fullmatch("[0-9a-f]{32}", task):
                continue
            if all(isinstance(e, dict) and e.get("code") in LABELS and type(e.get("ms")) is int
                   and type(e.get("count", 0)) is int and isinstance(e.get("ids", []), list)
                   and all(re.fullmatch("[0-9a-f]{8}", i) for i in e.get("ids", []))
                   for e in steps):
                result.append((task, steps))
        return result
    except (sqlite3.Error, TypeError, ValueError):
        return []
