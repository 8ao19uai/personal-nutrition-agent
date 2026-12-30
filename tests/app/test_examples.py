"""构造输入用于演示。界面输出必须区分手工换算、真实工具代码和模拟的模型决策。"""
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from yican import quota
from yican.examples import LUNCH, PROMPTS, RICE, SAMPLE_NOTE, YOGURT, example_inputs
from tests.app.helpers import ModelFixture, click, start_page, switch


class Examples(ModelFixture):
    def setUp(self):
        super().setUp()
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Path(folder) / "quota.sqlite"
        self.enterContext(patch.object(quota, "STORE", self.store))
        self.enterContext(patch.dict(os.environ, MEAL_MODE="demo", DEMO_DASHSCOPE_API_KEY="",
                                     DEMO_DAILY_LIMIT="100", DEMO_MONTHLY_LIMIT="2000"))
        self.enterContext(patch("yican.agent.estimator.ChatOpenAI", return_value=self.model))

    def test_two_offline_examples_and_confirmation(self):
        page = start_page()
        db = page.session_state["guest_db"]
        day = page.date_input[0].value
        for count, (name, kcal) in enumerate([(YOGURT, 150), (RICE, 207.5)]):
            click(page, name)
            self.assertEqual(len(db.entries(day)), count)
            self.assertTrue(any("没有调用 AI" in c.value for c in page.caption))
            self.assertAlmostEqual(page.session_state["draft"]["meal"].nutrition.kcal, kcal)
            click(page, "确认保存")
        self.assertEqual(len(db.entries(day)), 2)
        self.assertTrue(all(SAMPLE_NOTE in m.notes for _, _, m, _ in db.entries(day)))
        switch(page, "历史记录")
        self.assertTrue(all("示例" in e.label for e in page.expander if "千卡" in e.label))
        self.assertFalse(self.requests)
        self.assertFalse(self.store.exists())

    def test_revise_sample(self):
        page = start_page()
        click(page, YOGURT)
        click(page, "返回修改用量")
        page.number_input[1].set_value(120.)
        click(page, "按标签换算")
        result = page.session_state["draft"]["meal"]
        self.assertEqual(result.nutrition.kcal, 120)
        self.assertIn(SAMPLE_NOTE, result.notes)

    def test_direct_sample_followup(self):
        os.environ["DEMO_DASHSCOPE_API_KEY"] = "fake"
        page = start_page()
        click(page, LUNCH)
        self.assertEqual(page.text_area[0].value, PROMPTS[LUNCH])
        self.assertFalse(self.requests)
        click(page, "估算这一餐")
        self.assertTrue(any("AI 直接估算" in c.value for c in page.caption))
        self.assertFalse(self.requests[0].get("tools"))
        page.radio[0].set_value("一半")
        click(page, "补充并重新估算")
        self.assertIn(SAMPLE_NOTE, page.session_state["draft"]["meal"].notes)
        self.assertEqual(len(self.requests), 2)

    def test_tool_samples(self):
        os.environ["DEMO_DASHSCOPE_API_KEY"] = "fake"
        for name, tool, param in ((YOGURT, "label_calc", "label"), (RICE, "recipe_calc", "recipe")):
            expected, inputs = example_inputs(name)
            page = start_page()
            click(page, name)
            self.assertEqual(page.text_area[0].value, PROMPTS[name])
            self.message = {"content": None, "tool_calls": [{"id": "one", "type": "function",
                            "function": {"name": tool, "arguments": json.dumps({param: inputs.model_dump()})}}]}
            click(page, "估算这一餐")
            self.assertEqual(self.requests[-1]["tools"][0]["function"]["name"], tool)
            self.assertTrue(any(tool in c.value for c in page.caption))
            self.assertEqual(page.session_state["draft"]["meal"].nutrition, expected.nutrition)
            self.assertIn(SAMPLE_NOTE, page.session_state["draft"]["meal"].notes)

    def test_peeled_egg_recipe_from_demo(self):
        # 模拟模型保留“去壳”修饰词，实际执行工具、成分表匹配与保存。
        os.environ["DEMO_DASHSCOPE_API_KEY"] = "fake"
        page = start_page()
        click(page, RICE)
        text = page.text_area[0].value
        self.assertIn("熟白米饭100克", text)
        self.assertIn("水煮蛋50克", text)
        self.assertFalse(self.requests)
        recipe = {"name": RICE, "percent": 100, "items": [
            {"name": "熟白米饭", "grams": 100, "state": "cooked"},
            {"name": "去壳水煮蛋", "grams": 50, "state": "cooked"},
        ]}
        self.message = {"content": None, "tool_calls": [{
            "id": "rice", "type": "function",
            "function": {"name": "recipe_calc", "arguments": json.dumps({"recipe": recipe})},
        }]}
        click(page, "估算这一餐")
        self.assertFalse(page.error)
        meal = page.session_state["draft"]["meal"]
        self.assertIn("配方换算", meal.source)
        self.assertEqual(meal.nutrition.kcal, 207.5)
        self.assertTrue(any("FDC 173424" in note for note in meal.notes))
        self.assertIn(SAMPLE_NOTE, meal.notes)
        db, day = page.session_state["guest_db"], page.date_input[0].value
        self.assertFalse(db.entries(day))
        click(page, "确认保存")
        self.assertEqual(len(db.entries(day)), 1)
        self.assertEqual(len(self.requests), 1)

    def test_offline_available_with_exhausted_limit(self):
        os.environ.update(DEMO_DASHSCOPE_API_KEY="fake", DEMO_DAILY_LIMIT="0")
        page = start_page()
        click(page, LUNCH)
        click(page, "估算这一餐")
        self.assertIn("额度", page.error[0].value)
        switch(page, "精细记录")
        click(page, RICE)
        click(page, "确认保存")
        self.assertFalse(self.requests)
