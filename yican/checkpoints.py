"""个人版 LangGraph 检查点。只保留最近一次等用户操作的状态，不序列化整个运行环境。"""
from datetime import date
from hashlib import sha256
from time import time
from typing import Literal

from langgraph.checkpoint.base import BaseCheckpointSaver, CheckpointTuple, empty_checkpoint
from pydantic import Field, ValidationError

from yican import trace
from yican.agent import InputError
from yican.meals.models import Checked, Label, Meal, Recipe
from yican.recall import Query, find

TTL = 24 * 3600
STAGES = {"choose": "待选同款", "question": "待回答", "review": "待确认"}
STALE = "草稿已变更、过期或已结束。请刷新后查看最新记录。"


class Reference(Checked):
    key: str
    version: int
    ids: list[str]
    similarity: float | None = None

    @classmethod
    def of(cls, match):
        return cls(key=match.key, version=match.version, ids=sorted(match.refs),
                   similarity=match.similarity)

    def reload(self, book, stored):
        # 不复用旧读数、凭据原文或来源。按当餐日期和本次实称重新读取有效证据。
        if book is None:
            raise InputError(STALE)
        dish = next((d for k, d, v in book.dishes() if (k, v) == (self.key, self.version)), None)
        if dish is None:
            raise InputError(STALE)
        query = (stored.query or Query()).model_copy(update={"selected_id": self.key, "name": dish.name})
        rows = find(book, query, "", stored.day, stored.weight)
        if not rows or rows[0].version != self.version or sorted(rows[0].refs) != self.ids:
            raise InputError(STALE)
        rows[0].similarity = self.similarity
        return rows[0]


class Reply(Checked):
    question: str
    selected: str
    answer_text: str


class Snapshot(Checked):
    schema_version: Literal[1] = 1
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    day: date
    slot: str
    meal: Meal | None = None
    inputs: Label | Recipe | None = None
    weights: tuple[float, float] | None = None
    caption: str = ""
    original_text: str | None = None
    weight: float | None = None
    query: Query | None = None
    allow_memory: bool = True
    semantic: bool = False
    declined: bool = False
    asked: bool = False
    reply: Reply | None = None
    initial_kcal: float | None = None
    fallback: bool = False
    photo_hash: str | None = None
    options: list[Reference] = Field(default_factory=list)
    match: Reference | None = None

    @classmethod
    def capture(cls, draft):
        data = {k: draft[k] for k in cls.model_fields if k in draft and k not in ("match", "options")}
        if draft.get("photo"):
            data["photo_hash"] = sha256(draft["photo"]).hexdigest()
        if draft.get("match"):
            data["match"] = Reference.of(draft["match"])
        data["options"] = [Reference.of(m) for m in draft.get("options", [])]
        return cls.model_validate(data)

    def restore(self, book, revision):
        # 保留模型类型，精细表单可以继续编辑。照片只通过重新上传回到内存。
        draft = {k: v for k, v in self if v is not None and k not in ("schema_version", "match", "options")}
        draft.update(photo=None, revision=revision)
        if self.reply:
            draft["reply"] = self.reply.model_dump()
        if self.inputs:
            draft["weights"] = self.weights
        try:
            if self.match:
                draft["match"] = self.match.reload(book, self)
            if self.options:
                draft["options"] = [m.reload(book, self) for m in self.options]
        except InputError:
            # 不把使用过期参考的估算降级成“未参考记忆”的估算。
            draft.pop("meal", None)
            draft["outdated"] = True
        return draft


def consume(db, draft):
    """必须与记餐处于同一写事务。无版本的普通离线调用沿用原流程。"""
    if "revision" not in draft:
        return
    removed = db.execute("DELETE FROM meal_tasks WHERE id=? AND revision=? AND expires>?",
                         (draft["id"], draft["revision"], time()))
    if not removed.rowcount:
        raise InputError(STALE)


def attach(draft, photo):
    if sha256(photo).hexdigest() != draft.get("photo_hash"):
        raise InputError("与原餐照片不一致，请重新选择原图或放弃草稿。")
    draft["photo"] = photo


class MealSaver(BaseCheckpointSaver):
    """同步、单层、仅保留最新版本。只用于本项目每次页面操作执行到出口的图。"""
    def __init__(self, journal):
        super().__init__()
        if not hasattr(journal, "path"):
            raise InputError("访客不保存任务。")
        self.journal = journal
        with journal.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS meal_tasks(
                id TEXT PRIMARY KEY, revision INTEGER NOT NULL, checkpoint TEXT NOT NULL,
                day TEXT NOT NULL, slot TEXT NOT NULL, stage TEXT NOT NULL,
                expires REAL NOT NULL, snapshot TEXT NOT NULL)""")
            db.execute("""DELETE FROM meal_tasks WHERE expires<=?
                          OR id IN (SELECT id FROM meals)""", (time(),))

        trace.prepare(journal)

    def pending(self):
        with self.journal.connect() as db:
            return db.execute("""SELECT id,revision,day,slot,stage FROM meal_tasks
                              WHERE expires>? AND id NOT IN (SELECT id FROM meals)
                              ORDER BY expires DESC""", (time(),)).fetchall()

    def get_tuple(self, config):
        options = config["configurable"]
        key = options["thread_id"]
        with self.journal.connect() as db:
            row = db.execute("""SELECT checkpoint,revision,stage,snapshot FROM meal_tasks
                              WHERE id=? AND expires>? AND NOT EXISTS(SELECT 1 FROM meals WHERE id=?)""",
                             (key, time(), key)).fetchone()
        if not row or options.get("checkpoint_id") not in (None, row[0]):
            return None
        checkpoint_id, revision, stage, payload = row
        try:
            stored = Snapshot.model_validate_json(payload)
        except ValidationError:
            raise InputError("草稿损坏或版本不兼容，请删除该草稿后重试。") from None
        question = stored.meal and stored.meal.estimate and stored.meal.estimate.question
        expected = "choose" if stored.options else "question" if question else "review"
        if stored.id != key or stage != expected or bool(stored.meal) == bool(stored.options):
            raise InputError("草稿状态异常，请删除该草稿后重试。")
        point = empty_checkpoint()
        point.update(id=checkpoint_id, channel_versions={"draft": revision, "status": revision},
                     channel_values={"draft": stored, "status": stage})
        return CheckpointTuple({"configurable": {"thread_id": key, "checkpoint_ns": "",
                                "checkpoint_id": checkpoint_id}}, point, {"step": revision})

    def resume(self, key, revision, book):
        if book and book.journal.path != self.journal.path:
            raise InputError(STALE)
        point = self.get({"configurable": {"thread_id": key}})
        if not point or point["channel_versions"]["draft"] != revision:
            raise InputError(STALE)
        return point["channel_values"]["draft"].restore(book, revision)

    def check(self, draft):
        with self.journal.connect() as db:
            row = db.execute("SELECT revision FROM meal_tasks WHERE id=? AND expires>? AND id NOT IN (SELECT id FROM meals)",
                             (draft["id"], time())).fetchone()
            if not row or row[0] != draft["revision"]:
                raise InputError(STALE)

    def discard(self, key, revision):
        with self.journal.connect() as db:
            consume(db, {"id": key, "revision": revision})

    def put(self, config, checkpoint, metadata, new_versions):
        values = checkpoint["channel_values"]
        stage = values.get("status")
        if stage not in STAGES:
            return config  # 错误和未完成步骤不得覆盖上个有效版本。
        draft = values["draft"]
        stored = Snapshot.capture(draft)
        if stored.id != config["configurable"]["thread_id"]:
            raise InputError(STALE)
        revision = draft.get("revision", 0)
        with self.journal.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM meals WHERE id=?", (stored.id,)).fetchone():
                raise InputError(STALE)
            if revision:
                consume(db, draft)
            result = db.execute("""INSERT INTO meal_tasks VALUES(?,?,?,?,?,?,?,?)
                                ON CONFLICT(id) DO NOTHING""",
                                (stored.id, revision + 1, checkpoint["id"], stored.day.isoformat(),
                                 stored.slot, stage, time() + TTL, stored.model_dump_json()))
            if not result.rowcount:
                raise InputError(STALE)
        return {"configurable": {"thread_id": stored.id, "checkpoint_ns": "",
                                 "checkpoint_id": checkpoint["id"]}}

    def put_writes(self, config, writes, task_id, task_path=""):
        # 禁止持久化节点的中间输入、异常和原图。失败时重用上次完整的等待点。
        pass
