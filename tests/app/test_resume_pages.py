"""用不同 Streamlit 会话连接同一个临时个人日记，复现刷新与多标签页。"""
from datetime import timedelta
import os
from unittest.mock import patch

from tests.app.helpers import PageFixture, click, picture, start_page, switch
from tests.app.test_memory import DISH, RICE
from yican.checkpoints import MealSaver
from yican.memory import FoodBook


class ResumePages(PageFixture):
    def begin(self, text="白粥"):
        self.app.text_area[0].input(text)
        self.click("估算这一餐")

    def recover(self):
        count = len(self.requests)
        self.app = start_page()
        self.click("继续这餐")
        self.assertEqual(len(self.requests), count)

    def test_question_then_review_then_save(self):
        day = self.day - timedelta(days=1)
        self.app.date_input[0].set_value(day).run()
        self.begin()
        key = self.app.session_state["draft"]["id"]
        self.recover()
        self.assertEqual(self.app.date_input[0].value, day)
        self.app.radio[0].set_value("一半")
        self.click("补充并重新估算")
        self.recover()
        self.assertEqual(key, self.app.session_state["draft"]["id"])
        self.assertFalse(self.store.entries(day))
        self.click("确认保存")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(len(self.store.entries(day)), 1)
        self.assertFalse(MealSaver(self.store).pending())

    def test_freetext_without_radio_survives_refresh(self):
        self.begin()
        self.recover()
        self.app.text_input[0].input("三分之二")
        self.click("补充并重新估算")
        self.recover()
        reply = self.app.session_state["draft"]["reply"]
        self.assertEqual((reply["selected"], reply["answer_text"]), ("", "三分之二"))
        self.assertEqual(len(self.requests), 2)
        self.click("放弃草稿")

    def test_reupload_or_skip(self):
        self.app.file_uploader[0].upload("photo.png", picture(), "image/png").run()
        self.begin("")
        self.recover()
        self.assertIsNone(self.app.session_state["draft"]["photo"])
        self.app.file_uploader[0].upload("same.png", picture(), "image/png").run()
        self.app.radio[0].set_value("全部")
        self.click("补充并重新估算")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[1]["messages"][-1]["content"][0]["type"], "image_url")
        self.click("放弃草稿")
        self.assertFalse(MealSaver(self.store).pending())

    def test_stale_browser_and_photo_skip(self):
        self.app.file_uploader[0].upload("test.png", picture(), "image/png").run()
        self.begin("")
        self.recover()
        other = self.app
        self.recover()
        self.click("跳过，保留当前估算")
        click(other, "跳过，保留当前估算")
        self.assertTrue(any("过期" in t.value for t in other.warning))
        self.recover()
        self.click("确认保存")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.store.entries(self.day)), 1)

    def test_candidates_and_revocation(self):
        book = FoodBook(self.store)
        key = book.put(DISH)
        book.record(key, 1, RICE)
        self.app.run()
        self.begin("鸡腿饭")
        self.recover()
        self.assertFalse(self.requests)
        self.click("选这份并估算")
        self.assertIn("米饭熟重参考", str(self.requests[0]))
        book.revoke(key, 2, book.facts(key)[0][0])
        self.recover()
        self.assertNotIn("确认保存", [b.label for b in self.app.button])
        self.click("不引用旧记忆，重新估算")
        self.assertEqual(len(self.requests), 2)
        self.assertNotIn("米饭熟重参考", str(self.requests[1]))
        self.click("跳过，保留当前估算")
        self.click("确认保存")

    def test_manual_edit(self):
        switch(self.app, "精细记录")
        self.app.text_input[0].input("酸奶")
        for widget, val in zip(self.app.number_input, [100., 150., 418.4, 5., 4., 11.]):
            widget.set_value(val)
        self.click("按标签换算")
        self.recover()
        self.click("返回修改用量")
        self.app.number_input[1].set_value(100.)
        self.click("按标签换算")
        self.recover()
        self.click("确认保存")
        self.assertAlmostEqual(self.store.entries(self.day)[0][2].nutrition.kcal, 100)
        self.assertFalse(self.requests)

    def test_discard_from_list_and_guest(self):
        self.begin()
        with patch.dict(os.environ, MEAL_MODE="demo", DEMO_DASHSCOPE_API_KEY=""):
            guest = start_page()
            self.assertNotIn("继续这餐", [b.label for b in guest.button])
            self.assertIsNone(guest.session_state["task_saver"])
        self.app = start_page()
        next(c for c in self.app.checkbox if c.label == "放弃这份未完成记录").check().run()
        self.click("确认删除草稿")
        self.assertFalse(MealSaver(self.store).pending())
        self.assertFalse(self.store.entries(self.day))
