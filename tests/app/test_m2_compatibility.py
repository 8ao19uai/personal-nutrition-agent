"""用 M1 的两张表模拟升级，个人全流程与两个访客共用同一个构造菜名。"""
from datetime import date
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from tests.app.test_memory import DISH, RICE
from tests.app.test_recall import fake
from yican.checkpoints import MealSaver
from yican.demo import GuestJournal
from yican.journal import Journal
from yican.memory import FoodBook
from yican.recall import Query
from yican.workflow import advance, start


DAY = date(2026, 1, 2)


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "old.sqlite3"
        values = dict(kcal=200, protein_g=9, carbs_g=23, fat_g=8)
        old = dict(name="旧餐", nutrition=values, notes=["旧备注"], source="旧标签")
        self.payload = json.dumps(old, ensure_ascii=False)
        db = sqlite3.connect(path)
        with db:
            db.execute("""CREATE TABLE meals(id TEXT PRIMARY KEY,day TEXT NOT NULL,slot TEXT NOT NULL,
                        data TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 1)""")
            db.execute("CREATE TABLE targets(day TEXT PRIMARY KEY,data TEXT NOT NULL)")
            db.execute("INSERT INTO meals VALUES ('original',?,'午餐',?,4)", (DAY.isoformat(), self.payload))
            db.execute("INSERT INTO targets VALUES (?,?)", (DAY.isoformat(), json.dumps(values)))
        db.close()
        self.db = Journal(path)
        self.book = FoodBook(self.db)
        self.saver = MealSaver(self.db)

    def test_old_meal_targets_and_version_survive_reopen(self):
        FoodBook(self.db)
        MealSaver(self.db)
        key, slot, meal, version = self.db.entries(DAY)[0]
        self.assertEqual((key, slot, meal.name, version), ("original", "午餐", "旧餐", 4))
        self.assertEqual(self.db.targets(DAY), meal.nutrition)
        self.assertFalse(self.saver.pending())
        with self.db.connect() as conn:
            self.assertEqual(conn.execute("SELECT data FROM meals").fetchone()[0], self.payload)
            self.assertFalse(conn.execute("SELECT * FROM observations").fetchall())
        self.assertTrue(self.db.update(key, 4, DAY, slot, meal))
        self.assertEqual(self.db.entries(DAY)[0][-1], 5)

    def test_memory_disabled_even_when_index_requested(self):
        key = self.book.put(DISH)
        self.book.record(key, 1, RICE)
        request = Mock(side_effect=fake)
        with patch("yican.workflow.retrieve", side_effect=AssertionError):
            draft = start(DAY, "午餐", caption=DISH.name, query=Query(), weight=None, photo=None,
                          allow_memory=False, semantic=True, estimate=request, book=self.book, saver=self.saver)
        self.assertNotIn("reference", request.call_args.kwargs)
        copy = self.saver.resume(draft["id"], 1, self.book)
        self.assertFalse(copy["allow_memory"])
        advance("confirm", dict(copy, collect=False), saver=self.saver, book=self.book)
        self.assertEqual(len(self.db.entries(DAY)), 2)
        with self.db.connect() as conn:
            for table in ("observations", "meal_refs", "meal_tasks"):
                self.assertFalse(conn.execute(f"SELECT * FROM {table}").fetchall())
        self.assertEqual(len(self.book.facts(key)), 1)

    def test_same_task_id_does_not_cross_guest_boundary(self):
        d = start(DAY, "午餐", caption=DISH.name, photo=None, estimate=fake, book=self.book, saver=self.saver)
        a, b = GuestJournal(), GuestJournal()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.save(d["id"], DAY, "早餐", fake())
        self.assertTrue(a.delete(d["id"], 1))
        self.assertFalse(b.entries(DAY))
        self.assertEqual(self.saver.resume(d["id"], 1, self.book)["caption"], DISH.name)
        for guest in (a, b):
            with guest.connect() as db:
                names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertEqual(names, {"meals", "targets"})
