"""从空库开始验证本机日常记餐，无外部请求。"""
import json
from unittest.mock import patch
import os

from tests.app.helpers import PageFixture, add_label, model_reply, picture, start_page, switch
from yican.discovery import history
from yican.memory import FoodBook


class DiscoveryPages(PageFixture):
    def setUp(self):
        super().setUp()
        self.book = FoodBook(self.store)
        self.message = {"content":json.dumps(model_reply() | {"name":"鸡腿饭","question":None})}

    def begin(self, text):
        self.app.text_area[0].input(text)
        self.click("估算这一餐")

    def test_first_save_and_archive(self):
        self.begin("在一食堂三号窗口吃标准份卤制鸡腿饭，米饭实称 200 克")
        self.assertFalse(history(self.book))
        self.click("确认保存")
        self.assertEqual(history(self.book)[0].clues.place, "一食堂三号窗口")
        self.assertEqual(len(self.requests),1)
        self.app = start_page()
        switch(self.app, "个人食物库")
        self.assertEqual(next(t for t in self.app.text_input if t.label=="核对菜名").value, "鸡腿饭")
        self.click("确认建档并关联")
        key = self.book.dishes()[0][0]
        self.assertFalse(self.book.facts(key))
        self.click("确认作为独立凭据")
        self.assertEqual(self.book.facts(key)[0][1].value, 200)
        self.assertEqual(len(self.requests),1)
        switch(self.app,"普通记录")
        self.begin("鸡腿饭")
        self.assertTrue(any("200 克" in t.value for t in self.app.text))
        self.click("选这份并估算")
        self.click("确认保存")
        self.assertEqual(len(self.requests),2)
        self.assertEqual(len(self.book.facts(key)),1)
        self.assertEqual([r.dish_id for r in history(self.book)], [key,key])

    def test_link_without_form(self):
        self.begin("一食堂三号窗口的鸡腿饭")
        self.click("确认保存")
        self.begin("今天又吃了上次的鸡腿饭")
        self.assertIn("一起建档", self.app.selectbox[0].options[0])
        prior, = history(self.book)
        self.app.selectbox[0].set_value(f"{prior.meal_id}-{prior.version}")
        self.click("确认保存")
        self.assertEqual(len(self.book.dishes()),1)
        self.assertEqual(len(self.requests),2)
        switch(self.app,"个人食物库")
        self.assertTrue(any("已关联 2 餐" in c.value for c in self.app.caption))
        self.assertFalse(self.book.facts(self.book.dishes()[0][0]))

    def test_no_key_walkthrough(self):
        # 用精细记录复现 README 中的两餐验收，不依赖模型如何命名。
        add_label(self.app)
        prior, = history(self.book)
        self.assertFalse(self.book.dishes())
        self.app.text_input[0].input("测试餐")
        for widget, val in zip(self.app.number_input, [100., 150., 418.4, 5., 4., 11.]):
            widget.set_value(val)
        self.click("按标签换算")
        choice = next(s for s in self.app.selectbox if "发现相似记录" in s.label)
        choice.set_value(f"{prior.meal_id}-{prior.version}")
        self.click("确认保存")
        switch(self.app, "个人食物库")
        key, _, _ = self.book.dishes()[0]
        self.assertFalse(self.book.facts(key))
        self.assertTrue(any("已关联 2 餐" in c.value for c in self.app.caption))
        self.click("不采纳，保留本餐")
        self.assertFalse(self.book.facts(key))
        self.assertEqual(len(self.store.entries(self.day)), 2)
        self.assertFalse(self.requests)

    def test_label_and_conflict(self):
        add_label(self.app)
        switch(self.app,"个人食物库")
        self.click("确认建档并关联")
        self.click("确认作为独立凭据")
        key = self.book.dishes()[0][0]
        self.assertEqual(len(self.book.facts(key)),4)
        switch(self.app,"精细记录")
        self.app.text_input[0].input("测试餐")
        for widget,val in zip(self.app.number_input,[100.,150.,500.,5.,4.,11.]):
            widget.set_value(val)
        self.click("按标签换算")
        self.assertIn("关联已有菜品", self.app.selectbox[0].options[0])
        self.app.selectbox[0].set_value(f"{key}-{self.book.dishes()[0][2]}")
        self.click("确认保存")
        switch(self.app,"个人食物库")
        self.assertTrue(any("差异" in w.value for w in self.app.warning))
        self.click("不采纳，保留本餐")
        self.assertEqual(len(self.book.facts(key)),4)
        self.assertEqual(len(self.store.entries(self.day)),2)
        self.assertFalse(self.requests)

    def test_ignore_and_opt_out(self):
        self.app.file_uploader[0].upload("test.png",picture(),"image/png").run()
        self.begin("")
        self.app.checkbox[0].uncheck()
        self.click("确认保存")
        self.assertFalse(history(self.book))
        self.begin("鸡腿饭")
        self.click("确认保存")
        switch(self.app,"个人食物库")
        self.click("忽略所选候选，保留日记")
        self.assertFalse(history(self.book))
        self.assertEqual(len(self.store.entries(self.day)),2)

    def test_batch(self):
        add_label(self.app)
        add_label(self.app)
        switch(self.app,"个人食物库")
        self.assertEqual(len(self.app.multiselect[0].value),2)
        self.click("确认建档并关联")
        self.assertEqual(len(self.book.dishes()),1)
        self.assertTrue(all(r.dish_id for r in history(self.book)))

    def test_correct_link(self):
        add_label(self.app)
        switch(self.app, "个人食物库")
        self.click("确认建档并关联")
        self.click("确认作为独立凭据")
        row, = history(self.book)
        picker = next(s for s in self.app.selectbox if s.label == "需要纠正关联的餐次")
        picker.set_value(row.meal_id).run()
        self.click("确认解除本餐关联")
        self.assertFalse(self.book.facts(row.dish_id))
        self.assertIsNone(history(self.book)[0].dish_id)
        self.assertEqual(len(self.store.entries(self.day)), 1)
        self.assertFalse(self.requests)

    def test_guest_unaffected(self):
        with patch.dict(os.environ, MEAL_MODE="demo", DEMO_DASHSCOPE_API_KEY=""):
            page = start_page()
            add_label(page)
            self.assertNotIn("个人食物库",page.segmented_control[0].options)
            self.assertFalse(history(self.book))
