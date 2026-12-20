"""演示版双会话。只用构造餐食，不加载真实个人日记或凭据。"""
from datetime import date
import os
import unittest
from unittest.mock import patch

from yican.demo import IDLE_SECONDS, demo_mode, open_guest, reset_guest
from yican.meals.calculations import from_label
from tests.app.helpers import add_label, click, label, picture, start_page, switch


class IsolationTests(unittest.TestCase):
    def test_private_mode_requires_loopback(self):
        with patch.dict(os.environ, MEAL_MODE="local"):
            self.assertFalse(demo_mode("127.0.0.1"))
            for address in ("0.0.0.0", "::", None):
                with self.assertRaises(ValueError):
                    demo_mode(address)
        with patch.dict(os.environ, MEAL_MODE="typo"), self.assertRaises(ValueError):
            demo_mode("127.0.0.1")

    def test_same_identifier_in_different_databases(self):
        with patch("yican.journal.Journal.__init__", side_effect=AssertionError):
            a, _ = open_guest({})
            b, _ = open_guest({})
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        meal = from_label(label())
        day = date.today()
        a.save("same", day, "早餐", meal)
        a.set_targets(day, meal.nutrition)
        self.assertFalse(b.entries(day))
        self.assertIsNone(b.targets(day))
        self.assertFalse(b.update("same", 1, day, "午餐", meal))
        self.assertFalse(b.delete("same", 1))
        b.save("same", day, "晚餐", meal)
        b.delete("same", 1)
        self.assertEqual(a.entries(day)[0][1], "早餐")

    def test_idle_expiry_and_manual_reset(self):
        state = {}
        with patch("yican.demo.monotonic", return_value=10):
            db, _ = open_guest(state)
        visitor = state["visitor"]
        state["draft"] = {"photo": picture()}
        day = date.today()
        db.save("a", day, "早餐", from_label(label()))
        with patch("yican.demo.monotonic", return_value=10 + IDLE_SECONDS):
            fresh, expired = open_guest(state)
        self.assertTrue(expired)
        self.assertNotIn("draft", state)
        self.assertFalse(fresh.entries(day))
        reset_guest(state)
        self.assertEqual(visitor, state["visitor"])
        state["guest_db"].close()

    @patch.dict(os.environ, MEAL_MODE="demo", DEMO_DASHSCOPE_API_KEY="")
    def test_two_pages(self):
        with patch("yican.journal.Journal.__init__", side_effect=AssertionError):
            a, b = start_page(), start_page()
            self.assertNotEqual(a.session_state["visitor"], b.session_state["visitor"])
            add_label(a)
            switch(a, "每日目标")
            a.number_input[0].set_value(1750.)
            click(a, "保存目标")
            switch(b, "每日目标")
            self.assertEqual(b.number_input[0].value, 0)
            switch(b, "历史记录")
            self.assertFalse(b.text_input)
            add_label(b)
            switch(b, "历史记录")
            b.number_input[0].set_value(99.)
            click(b, "保存修改")
            switch(a, "历史记录")
            self.assertAlmostEqual(a.number_input[0].value, 150.)
            b.checkbox[0].check().run()
            click(b, "删除")
            a.run()
            self.assertAlmostEqual(a.number_input[0].value, 150.)
            click(a, "清空本次体验")
            switch(a, "历史记录")
            self.assertFalse(a.text_input)
            switch(a, "每日目标")
            self.assertEqual(a.number_input[0].value, 0)

    @patch.dict(os.environ, MEAL_MODE="demo", DEMO_DASHSCOPE_API_KEY="")
    def test_no_shared_image_or_local_key(self):
        with patch("yican.agent.estimator.read_config", side_effect=AssertionError):
            page = start_page()
            self.assertFalse(page.file_uploader)
            self.assertNotIn("估算这一餐", [b.label for b in page.button])
            self.assertNotIn("draft", page.session_state)
            add_label(page)
            self.assertEqual(len(page.session_state["guest_db"].entries(page.date_input[0].value)), 1)
