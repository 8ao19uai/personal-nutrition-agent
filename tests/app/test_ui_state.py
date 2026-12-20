"""回归页面重跑、草稿锁定和示例标识，模型响应全由本地构造。"""
import os
from unittest.mock import patch

from yican.examples import YOGURT
from yican.journal import Journal
from tests.app.helpers import PageFixture, click, start_page, switch


class DraftTests(PageFixture):
    def test_rerun_then_discard_unlocks_form(self):
        page = self.app
        page.text_area[0].input("半份午饭")
        self.click("估算这一餐")
        original = page.session_state["draft"]["id"]
        page.run()
        self.assertTrue(page.date_input[0].disabled)
        self.assertTrue(page.segmented_control[0].disabled)
        self.assertEqual(page.session_state["draft"]["id"], original)
        self.click("放弃草稿")
        self.assertFalse(page.date_input[0].disabled)
        self.assertFalse(page.segmented_control[0].disabled)
        self.assertEqual(page.text_area[0].value, "")
        self.assertNotIn("draft", page.session_state)
        self.assertFalse(self.store.entries(self.day))
        self.assertEqual(len(self.requests), 1)

    def test_edit_cancel_and_confirm_use_original_draft(self):
        page = self.app
        switch(page, "精细记录")
        page.text_input[0].input("酸奶")
        for field, value in zip(page.number_input, (100., 150., 418.4, 5., 4., 11.)):
            field.set_value(value)
        self.click("按标签换算")
        original = page.session_state["draft"]["id"]
        self.click("返回修改用量")
        page.number_input[1].set_value(90.)
        self.click("取消修改，返回草稿")
        self.assertFalse(self.store.entries(self.day))
        self.click("确认保存")
        page.run()
        row, = self.store.entries(self.day)
        self.assertEqual(row[0], original)
        self.assertAlmostEqual(row[2].nutrition.kcal, 150)
        self.assertFalse(self.requests)

    @patch.dict(os.environ, MEAL_MODE="demo", DEMO_DASHSCOPE_API_KEY="")
    def test_sample_marker_in_both_views(self):
        page = start_page()
        self.assertIsInstance(page.session_state["guest_db"], Journal)
        click(page, YOGURT)
        click(page, "确认保存")
        self.assertTrue(any(t.value.startswith("示例 · ") for t in page.text))
        switch(page, "历史记录")
        self.assertTrue(any(e.label.startswith("示例 · ") for e in page.expander))
        self.assertFalse(self.store.entries(self.day))
        self.assertFalse(self.requests)
