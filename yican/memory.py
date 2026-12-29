"""单人本机个人菜品库。只接受明确的原始证据，引用记录没有写入证据的入口。"""
from datetime import date, datetime
from zoneinfo import ZoneInfo
import json
import sqlite3
from typing import Literal
from unicodedata import normalize
from uuid import uuid4

from pydantic import Field

from yican.agent import InputError
from yican.meals.models import Checked, Text


def norm(text):
    return "".join(normalize("NFKC", text).casefold().split())


class Dish(Checked):
    name: Text
    place: Text
    spec: Text
    method: Text
    aliases: list[Text] = Field(default_factory=list, max_length=15)

    def identity(self):
        return json.dumps([norm(s) for s in (self.name, self.place, self.spec, self.method)])


# 部件熟重和整餐可食重分别管理。标签值表示每 100 克，未登记的营养素保持未知。
UNITS = {"整份可食重": "克", "米饭熟重": "克", "热量": "千卡/100克",
         "蛋白质": "克/100克", "脂肪": "克/100克", "碳水": "克/100克"}


class Evidence(Checked):
    field: Literal["整份可食重", "米饭熟重", "热量", "蛋白质", "脂肪", "碳水"]
    value: float = Field(ge=0, le=100000, allow_inf_nan=False)
    day: date
    origin: Text

    @property
    def source(self):
        return "实称" if UNITS[self.field] == "克" else "包装标签"

    def check(self):
        if self.day > datetime.now(ZoneInfo("Asia/Shanghai")).date() or (self.source == "实称" and not self.value):
            raise InputError("请核对证据日期及实称重量。")
        if self.source == "包装标签" and self.value > (1000 if self.field == "热量" else 100):
            raise InputError("请核对每 100 克的标签数值。")


class FoodBook:
    def __init__(self, journal):
        if not hasattr(journal, "path"):
            raise InputError("访客模式不能访问个人食物库。")
        self.journal = journal
        with journal.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS dishes(
                    id TEXT PRIMARY KEY, identity TEXT NOT NULL UNIQUE, data TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE IF NOT EXISTS evidence(
                    id TEXT PRIMARY KEY, dish TEXT NOT NULL, field TEXT NOT NULL,
                    origin TEXT NOT NULL, data TEXT NOT NULL, meal_id TEXT,
                    active INTEGER NOT NULL DEFAULT 1, UNIQUE(dish,field,origin));
                CREATE INDEX IF NOT EXISTS evidence_meal ON evidence(meal_id);
                CREATE TABLE IF NOT EXISTS meal_refs(
                    meal_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
                    PRIMARY KEY(meal_id,evidence_id));
                CREATE TABLE IF NOT EXISTS observations(
                    meal_id TEXT PRIMARY KEY, clues TEXT NOT NULL, dish_id TEXT, proposals TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS observations_dish ON observations(dish_id);
                CREATE TRIGGER IF NOT EXISTS forget_observation AFTER DELETE ON meals BEGIN
                    DELETE FROM observations WHERE meal_id=old.id;
                END;
                CREATE TRIGGER IF NOT EXISTS revise_observation AFTER UPDATE ON meals BEGIN
                    UPDATE observations SET proposals='[]' WHERE meal_id=old.id;
                    UPDATE observations SET dish_id=NULL, clues=json_object('name',json_extract(new.data,'$.name'))
                    WHERE meal_id=old.id AND json_extract(old.data,'$.name')<>json_extract(new.data,'$.name');
                END;
                CREATE TRIGGER IF NOT EXISTS forget_dish AFTER DELETE ON dishes BEGIN
                    DELETE FROM observations WHERE dish_id=old.id;
                END;
                CREATE TRIGGER IF NOT EXISTS changed_identity AFTER UPDATE OF identity ON dishes
                WHEN old.identity<>new.identity BEGIN
                    UPDATE observations SET dish_id=NULL WHERE dish_id=old.id;
                END;
                CREATE TRIGGER IF NOT EXISTS invalidate_meal AFTER UPDATE ON meals BEGIN
                    UPDATE evidence SET active=0 WHERE meal_id=old.id;
                END;
                CREATE TRIGGER IF NOT EXISTS remove_meal AFTER DELETE ON meals BEGIN
                    DELETE FROM evidence WHERE meal_id=old.id;
                    DELETE FROM meal_refs WHERE meal_id=old.id;
                END;
            """)

    def dishes(self):
        with self.journal.connect() as db:
            return [(key, Dish.model_validate_json(data), version) for key, data, version
                    in db.execute("SELECT id,data,version FROM dishes ORDER BY rowid DESC")]

    def put(self, dish: Dish, key=None, version=None):
        try:
            with self.journal.connect() as db:
                if key is None:
                    key = uuid4().hex
                    db.execute("INSERT INTO dishes(id,identity,data) VALUES(?,?,?)",
                               (key, dish.identity(), dish.model_dump_json()))
                else:
                    self._touch(db, key, version)
                    old = db.execute("SELECT identity FROM dishes WHERE id=?", (key,)).fetchone()[0]
                    if old != dish.identity():
                        # 禁止把原档口的证据带给新身份。
                        db.execute("UPDATE evidence SET active=0 WHERE dish=?", (key,))
                    db.execute("UPDATE dishes SET identity=?,data=? WHERE id=?",
                               (dish.identity(), dish.model_dump_json(), key))
                return key
        except sqlite3.IntegrityError:
            raise InputError("该菜品已存在，请直接选择并校准。") from None

    @staticmethod
    def _touch(db, key, version):
        result = db.execute("UPDATE dishes SET version=version+1 WHERE id=? AND version=?", (key, version))
        if not result.rowcount:
            raise InputError("菜品已变更，请刷新后重新核对。")

    def delete(self, key, version):
        with self.journal.connect() as db:
            self._touch(db, key, version)
            db.execute("DELETE FROM evidence WHERE dish=?", (key,))
            db.execute("DELETE FROM dishes WHERE id=?", (key,))

    def facts(self, key, day=None, db=None):
        if db is None:
            with self.journal.connect() as conn:
                return self.facts(key, day, conn)
        rows = db.execute("SELECT id,data FROM evidence WHERE dish=? AND active=1 ORDER BY rowid DESC", (key,))
        facts = [(i, Evidence.model_validate_json(data)) for i, data in rows]
        return [(i, e) for i, e in facts if day is None or e.day <= day]

    def record(self, key, version, fact: Evidence, *, confirm=False, replace=None, meal_id=None):
        fact.check()
        with self.journal.connect() as db:
            self._touch(db, key, version)
            return self._insert(db, key, fact, confirm=confirm, replace=replace, meal_id=meal_id)

    def _insert(self, db, key, fact, *, confirm, replace=None, meal_id=None):
        """调用方在同一事务中检查菜品版本。一张标签可一次核对多个属性。"""
        others = [(i, e) for i, e in self.facts(key, db=db) if e.field == fact.field]
        if replace and replace not in dict(others):
            raise InputError("原证据已失效，请重新核对。")
        if not confirm and (replace or any(e.value != fact.value for _, e in others)):
            raise InputError("与已有证据不同，请单独确认后再校准。")
        origin = norm(fact.origin)
        if replace:
            previous = db.execute("SELECT origin,meal_id FROM evidence WHERE id=?", (replace,)).fetchone()
            origin, meal_id = previous
            if fact.origin != dict(others)[replace].origin:
                raise InputError("更正时请保留原始凭据编号。")
            db.execute("DELETE FROM evidence WHERE id=?", (replace,))
        if meal_id:
            origin = "meal:" + meal_id
            meal = db.execute("SELECT day,version FROM meals WHERE id=?", (meal_id,)).fetchone()
            if meal != (fact.day.isoformat(), 1):
                raise InputError("原餐已更改或删除，无法登记实称。")
        eid = uuid4().hex
        try:
            db.execute("INSERT INTO evidence(id,dish,field,origin,data,meal_id) VALUES(?,?,?,?,?,?)",
                       (eid, key, fact.field, origin, fact.model_dump_json(), meal_id))
        except sqlite3.IntegrityError:
            raise InputError("同一原始凭据不能重复计入，请更正已有证据。") from None
        return eid

    def revoke(self, key, version, eid):
        with self.journal.connect() as db:
            self._touch(db, key, version)
            if not db.execute("DELETE FROM evidence WHERE id=? AND dish=?", (eid, key)).rowcount:
                raise InputError("证据已删除。")
