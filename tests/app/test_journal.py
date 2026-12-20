"""在临时 SQLite 中验证确认、重读、版本控制和目标。"""
from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest

from yican.journal import Journal
from yican.meals.calculations import from_label, totals
from tests.app.helpers import label


class TestStorage(unittest.TestCase):
    def test_journal(self):
        first = date(2026, 10, 1)
        next_day = first + timedelta(days=1)
        with tempfile.TemporaryDirectory() as d:
            db = Journal(Path(d) / "trial.sqlite")
            m = from_label(label())
            self.assertTrue(db.save("a", first, "午餐", m))
            self.assertFalse(db.save("a", first, "早餐", m))
            second = Journal(db.path)
            self.assertEqual(len(second.entries(first)), 1)
            self.assertFalse(second.entries(next_day))
            second.save("b", first, "加餐", m)
            self.assertAlmostEqual(totals([r[2] for r in second.entries(first)])["kcal"], 300)
            self.assertTrue(db.update("a", 1, next_day, "晚餐", m))
            self.assertFalse(second.update("a", 1, first, "早餐", m))
            self.assertFalse(second.delete("a", 1))
            self.assertTrue(second.delete("a", 2))
            self.assertFalse(db.entries(next_day))
            db.set_targets(first, m.nutrition)
            self.assertEqual(db.targets(next_day), m.nutrition)
            db.set_targets(next_day, m.nutrition.times(2))
            self.assertEqual(db.targets(first), m.nutrition)
            self.assertEqual(db.targets(next_day), m.nutrition.times(2))
