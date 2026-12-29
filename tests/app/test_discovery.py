"""候选与证据分层。所有日记均在测试专用目录。"""
from datetime import date, timedelta
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tests.app.helpers import label
from yican.agent import InputError
from yican.demo import GuestJournal
from yican.discovery import clues_for, history, proposals_for
from yican.journal import Journal
from yican.meals.calculations import from_label
from yican.memory import Dish, FoodBook
from yican.workflow import advance, start

DAY = date(2026, 1, 2)
DISH = Dish(name="鸡腿饭", place="一食堂三号窗口", spec="标准份", method="卤制")


class DiscoveryCase(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.db = Journal(Path(self.folder)/"local.db")
        self.book = FoodBook(self.db)

    def meal(self, text="今天在一食堂三号窗口吃了标准份卤制鸡腿饭", day=DAY, **fields):
        meal = from_label(label(name="鸡腿饭"))
        return start(day, "午餐", meal=meal, caption=text, **fields)

    def save(self, draft):
        return advance("confirm", draft, book=self.book, save=self.db.save)


class ExtractionTests(DiscoveryCase):
    def test_clues(self):
        d = self.meal()
        self.assertEqual(clues_for(d).model_dump(), DISH.model_dump(exclude={"aliases"}))
        self.assertFalse(clues_for(self.meal("一食堂或二食堂")).place)
        self.assertFalse(clues_for(self.meal("不是一食堂")).place)

    def test_no_weight_inference(self):
        for text in ("米饭 200 克", "估计米饭熟重200克", "没称米饭200克", "上次实称米饭 200 克"):
            self.assertFalse(proposals_for(self.meal(text)))
        self.assertEqual(proposals_for(self.meal("今天特意称了一下，这个窗口一份米饭是 200 克"))[0].value, 200)
        d = self.meal("米饭实称 200 克")
        self.assertEqual(proposals_for(d)[0].value, 200)
        self.save(d)
        self.assertFalse(self.book.dishes())
        self.assertEqual(len(history(self.book)[0].proposals), 1)

    def test_label_needs_confirmation(self):
        self.assertFalse(proposals_for(self.meal(inputs=label(unit="毫升"))))
        fields = proposals_for(self.meal(inputs=label()))
        self.assertEqual([f.value for f in fields], [100,5,4,11])
        self.assertFalse(proposals_for(self.meal()))


class TrackingTests(DiscoveryCase):
    def test_confirm_replay_and_private_input(self):
        draft = self.meal("一食堂，私人测试文字", photo=b"private")
        self.assertFalse(history(self.book))
        self.assertEqual(self.save(draft)["discovery"], "candidate")
        self.assertEqual(self.save(draft)["status"], "duplicate")
        rows = history(FoodBook(Journal(self.db.path)))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].clues.place, "一食堂")
        self.assertNotIn("私人测试文字", str(rows))
        self.assertNotIn("private", str(rows))

    def test_discard_sample_and_guest(self):
        advance("discard", self.meal(), book=self.book)
        self.save(self.meal(sample=True))
        self.save(self.meal(collect=False))
        self.assertEqual(history(self.book), [])
        guest = GuestJournal()
        self.addCleanup(guest.close)
        advance("confirm", self.meal(), save=guest.save)
        with guest.connect() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='observations'").fetchone())

    def test_exact_only(self):
        key = self.book.put(DISH)
        for text in ("鸡腿饭", "二食堂三号窗口标准份卤制鸡腿饭", "一食堂三号窗口标准份油炸鸡腿饭"):
            self.assertEqual(self.save(self.meal(text))["discovery"], "candidate")
        for delta in (0,1):
            self.assertEqual(self.save(self.meal(day=DAY+timedelta(days=delta)))["discovery"], "linked")
        self.assertEqual([r.day for r in history(self.book) if r.dish_id == key], [DAY+timedelta(days=1),DAY])
        self.assertFalse(self.book.facts(key))

    def test_edit_and_delete(self):
        key = self.book.put(DISH)
        d = self.meal()
        self.save(d)
        self.db.update(d["id"], 1, DAY, "晚餐", d["meal"].edited("面条", d["meal"].nutrition))
        row, = history(self.book)
        self.assertEqual((row.slot, row.clues.name, row.dish_id), ("晚餐", "面条", None))
        self.db.delete(d["id"], 2)
        self.assertFalse(history(self.book))

    def test_rollback(self):
        with patch("yican.recall.track", side_effect=sqlite3.OperationalError()):
            with self.assertRaises(InputError):
                self.save(self.meal())
        self.assertFalse(self.db.entries(DAY))
