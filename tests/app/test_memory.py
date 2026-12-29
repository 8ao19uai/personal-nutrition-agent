from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.app.helpers import PageFixture, label, switch
from yican.agent import InputError
from yican.demo import GuestJournal
from yican.journal import Journal
from yican.meals.calculations import from_label
from yican.memory import Dish, Evidence, FoodBook


DAY = date(2026, 1, 1)
DISH = Dish(name="鸡腿饭", place="一食堂", spec="标准份", method="卤制", aliases=["腿饭"])
RICE = Evidence(field="米饭熟重", value=200, day=DAY, origin="秤单1")


class BookCase(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "journal.db"
        self.db = Journal(path)
        self.book = FoodBook(self.db)
        self.key = self.book.put(DISH)
        self.eid = self.book.record(self.key, 1, RICE)


class BookTests(BookCase):
    def test_duplicate_and_stale(self):
        with self.assertRaises(InputError):
            self.book.put(DISH)
        for version in (1, 2):
            with self.assertRaises(InputError):
                self.book.record(self.key, version, RICE)
        self.assertEqual(self.book.dishes()[0][2], 2)
        self.assertEqual(self.book.facts(self.key), [(self.eid, RICE)])
        self.assertFalse(self.book.facts(self.key, DAY - timedelta(days=1)))

    def test_correction_and_deletion(self):
        new = Evidence(**(RICE.model_dump() | {"value": 240}))
        with self.assertRaises(InputError):
            self.book.record(self.key, 2, new, replace=self.eid)
        eid = self.book.record(self.key, 2, new, replace=self.eid, confirm=True)
        self.assertEqual(self.book.facts(self.key), [(eid, new)])
        self.book.revoke(self.key, 3, eid)
        self.assertFalse(self.book.facts(self.key))
        self.book.delete(self.key, 4)
        self.assertFalse(self.book.dishes())

    def test_disagreement_and_identity(self):
        extra = Evidence(field="米饭熟重", day=DAY, value=250, origin="秤单2")
        with self.assertRaises(InputError):
            self.book.record(self.key, 2, extra)
        self.book.record(self.key, 2, extra, confirm=True)
        self.assertEqual(len(self.book.facts(self.key)), 2)
        self.book.put(DISH.model_copy(update={"place": "二食堂"}), self.key, 3)
        self.assertFalse(self.book.facts(self.key))

    def test_revoke_on_source_change(self):
        meal = from_label(label())
        self.db.save("a", DAY, "午餐", meal)
        self.book.record(self.key, 2, RICE, meal_id="a")
        self.assertEqual(len(self.book.facts(self.key)), 2)
        self.db.update("a", 1, DAY, "午餐", meal)
        self.assertEqual(len(self.book.facts(self.key)), 1)

    def test_guest(self):
        guest = GuestJournal()
        self.addCleanup(guest.close)
        with self.assertRaises(InputError):
            FoodBook(guest)


class LibraryPage(PageFixture):
    def test_add_and_calibrate(self):
        app = self.app
        switch(app, "个人食物库")
        for widget, value in zip(app.text_input, ["鸡腿饭","一食堂","标准份","卤制","腿饭"]):
            widget.input(value)
        self.click("添加菜品")
        app.selectbox[1].set_value("米饭熟重")
        app.number_input[0].set_value(200.)
        next(t for t in app.text_input if t.label=="原始凭据编号").input("秤单1")
        self.click("保存校准")
        book = FoodBook(self.store)
        self.assertEqual(book.facts(book.dishes()[0][0])[0][1].value, 200)
        self.assertFalse(self.requests)
