"""M1-02 页面测试。模型响应由本地构造，网络调用数由模拟请求计数。"""
import json

from tests.app.helpers import PageFixture, model_reply


class FollowupTests(PageFixture):
    def start(self, question=None):
        if question:
            self.message = {"content": json.dumps(model_reply() | {"question": question})}
        self.app.text_area[0].input("只吃了一部分米饭")
        self.click("估算这一餐")
        self.assertFalse(self.store.entries(self.day))

    def test_choice_and_note_revise_one_draft(self):
        self.start()
        data = model_reply()
        data["nutrition"]["kcal"] = 165
        self.message = {"content": json.dumps(data)}
        self.app.radio[0].set_value("一半")
        self.app.text_input[0].input("还剩一点菜")
        self.click("补充并重新估算")
        sent = self.requests[1]["messages"][-1]["content"][0]["text"]
        for text in ["米饭", "吃了多少", "一半", "还剩一点菜"]:
            self.assertIn(text, sent)
        self.assertFalse(self.app.radio)
        self.assertFalse(self.store.entries(self.day))
        self.click("确认保存")
        rows = self.store.entries(self.day)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][2].nutrition.kcal, 165)
        self.assertIn("一半，还剩一点菜", rows[0][2].notes[-1])
        self.assertEqual(len(self.requests), 2)

    def test_failure_keeps_original_and_skip_does_not_request(self):
        self.start()
        self.message = {"content": "bad reply"}
        self.app.text_input[0].input("一半")
        self.app.button[0].click().run()
        self.assertIn("原草稿", self.app.error[0].value)
        self.assertFalse(self.store.entries(self.day))
        self.click("跳过，保留当前估算")
        self.click("确认保存")
        meal = self.store.entries(self.day)[0][2]
        self.assertEqual(meal.nutrition.kcal, 200)
        self.assertIn("已跳过", meal.notes[-1])
        self.assertEqual(len(self.requests), 2)

    def test_empty_answer_no_charge(self):
        self.start()
        self.app.button[0].click().run()
        self.assertTrue(self.app.error)
        self.click("放弃草稿")
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.store.entries(self.day))

    def test_question_example_is_not_evidence(self):
        self.start({"text": "是否有标签写着每100克200千卡？", "choices": ["有", "没有", "没有"]})
        self.assertEqual(len(self.app.radio[0].options), 2)
        self.app.radio[0].set_value("没有")
        self.click("补充并重新估算")
        self.assertFalse(self.requests[1].get("tools"))

    def test_approximate_choice_not_a_recipe(self):
        self.message = {"content": json.dumps(model_reply() | {"question": {
            "text": "吃了多少？", "choices": ["一半（约100克）", "全部"]}})}
        self.app.text_area[0].input("一碗200克的饭，吃了一部分")
        self.click("估算这一餐")
        self.app.radio[0].set_value("一半（约100克）")
        self.click("补充并重新估算")
        self.assertFalse(self.requests[1].get("tools"))

    def test_no_meaningful_options_keeps_estimate(self):
        self.start({"text": "吃了多少？", "choices": ["一半", "一半"]})
        self.assertFalse(self.app.radio)
        self.click("确认保存")
        self.assertEqual(len(self.requests), 1)
