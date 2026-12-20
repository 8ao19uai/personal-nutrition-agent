"""P2 行为对照。构造输入和 HTTP 响应，实际执行 Agent、工具、页面和 SQLite。"""
from datetime import date
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from yican.agent.tools import available_tools
from yican.config import read_config
from yican.examples import PROMPTS, RICE, example_inputs
from yican.journal import Journal
from yican.meals.calculations import from_label, from_recipe
from tests.app.helpers import PageFixture, label, model_reply


class CurrentRules(unittest.TestCase):
    def test_ambiguous_words_and_priority(self):
        # 记录 P1 的实际筛选行为。否定词仍可能开放工具，后续改策略时单独评审。
        for text, names in [
            ("只有一份饭300克", []),
            ("没有标签，只知道一份约300克", ["label_calc"]),
            ("配方不清楚，整份300克", ["recipe_calc"]),
            ("配方：米饭100克、鸡蛋50克，约200千卡", ["label_calc"]),
        ]:
            with self.subTest(text=text):
                self.assertEqual([tool.name for tool in available_tools(text)], names)

    def test_local_config_precedence_and_url_check(self):
        # P3 抽配置时要保留文件优先、环境变量补缺以及接入地址检查。
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "DASHSCOPE_API_KEY": "test-env",
            "DASHSCOPE_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1/",
        }):
            path = Path(folder) / ".env"
            self.assertEqual(read_config(path), ("test-env", "https://dashscope.aliyuncs.com/compatible-mode/v1"))
            path.write_text("DASHSCOPE_API_KEY=test-file\n")
            self.assertEqual(read_config(path)[0], "test-file")
            path.write_text("DASHSCOPE_BASE_URL=https://example.invalid/v1\n")
            with self.assertRaises(ValueError):
                read_config(path)


class ToolFlow(PageFixture):
    def submit_recipe(self, args):
        # 模拟的是模型发出的函数参数。是否真的执行换算，另用 wraps 转发并记录。
        self.message = {"content": None, "tool_calls": [{
            "id": "rice", "type": "function",
            "function": {"name": "recipe_calc", "arguments": json.dumps({"recipe": args})},
        }]}
        self.submit_sample()

    def submit_sample(self):
        self.app.text_area[0].input(PROMPTS[RICE])
        next(b for b in self.app.button if b.label == "估算这一餐").click().run()
        self.assertFalse(self.app.exception)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual([t["function"]["name"] for t in self.requests[0]["tools"]], ["recipe_calc"])
        self.assertFalse(self.store.entries(self.day))

    def assert_rejected(self):
        self.assertTrue(self.app.error)
        self.assertNotIn("draft", self.app.session_state)
        self.assertNotIn("确认保存", [b.label for b in self.app.button])

    def test_model_can_decline_offered_tool(self):
        self.message = {"content": json.dumps(model_reply() | {"question": None})}
        with patch("yican.agent.tools.from_recipe", wraps=from_recipe) as calculate:
            self.submit_sample()
            calculate.assert_not_called()
        self.assertIsNotNone(self.app.session_state["draft"]["meal"].estimate)
        self.click("放弃草稿")
        self.assertFalse(self.store.entries(self.day))

    def test_missing_grams_stops_before_calculation(self):
        _, recipe = example_inputs(RICE)
        args = recipe.model_dump()
        del args["items"][1]["grams"]
        with patch("yican.agent.tools.from_recipe", wraps=from_recipe) as calculate:
            self.submit_recipe(args)
            calculate.assert_not_called()
        self.assert_rejected()

    def test_unmatched_name_reaches_calculation_but_no_draft(self):
        # M1.5-08 的一种候选失败路径。线上当次实际入参未知。
        _, recipe = example_inputs(RICE)
        args = recipe.model_dump()
        args["items"][1]["name"] = "去壳水煮蛋"
        with patch("yican.agent.tools.from_recipe", wraps=from_recipe) as calculate:
            self.submit_recipe(args)
            calculate.assert_called_once()
        self.assert_rejected()

    def test_matched_name_confirm_then_replay(self):
        _, recipe = example_inputs(RICE)
        self.submit_recipe(recipe.model_dump())
        draft = self.app.session_state["draft"]
        self.assertIn("配方换算", draft["meal"].source)
        self.assertEqual(draft["meal"].nutrition.kcal, 207.5)
        self.app.run()
        self.assertEqual(self.app.session_state["draft"]["id"], draft["id"])
        self.assertFalse(self.store.entries(self.day))
        self.click("确认保存")
        self.assertFalse(self.store.save(draft["id"], draft["day"], draft["slot"], draft["meal"]))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.store.entries(self.day)), 1)


class JournalFlow(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.journal = Journal(Path(folder) / "test.sqlite3")
        self.day = date(2026, 12, 18)
        self.meal = from_label(label())

    def test_rollback_keeps_saved_meal(self):
        self.assertTrue(self.journal.save("first", self.day, "早餐", self.meal))
        # 在同一个事务内先删除、再模拟异常。新连接应仍读到原来的记录。
        with self.assertRaisesRegex(RuntimeError, "中断"):
            with self.journal.connect() as db:
                self.assertEqual(db.execute("DELETE FROM meals WHERE id=?", ("first",)).rowcount, 1)
                raise RuntimeError("中断")
        rows = Journal(self.journal.path).entries(self.day)
        self.assertEqual(rows, [("first", "早餐", self.meal, 1)])

    def test_legacy_json_can_be_read_and_edited(self):
        # 旧日记没有 label_grams。直接写入旧格式可验证读库时不会猜测历史称重。
        data = self.meal.model_dump_json(exclude={"label_grams"})
        with self.journal.connect() as db:
            db.execute("INSERT INTO meals(id,day,slot,data) VALUES(?,?,?,?)",
                       ("old", self.day.isoformat(), "早餐", data))
        key, slot, meal, version = self.journal.entries(self.day)[0]
        self.assertIsNone(meal.label_grams)
        updated = meal.edited("修改后", meal.nutrition.times(2))
        self.assertTrue(self.journal.update(key, version, self.day, slot, updated))
        _, _, stored, revision = self.journal.entries(self.day)[0]
        # 千焦转千卡会有极小浮点误差。数值近似比较，数据库版本必须完全相等。
        self.assertAlmostEqual(stored.original.kcal, 150)
        self.assertAlmostEqual(stored.nutrition.kcal, 300)
        self.assertEqual(revision, 2)
        self.assertFalse(self.journal.delete(key, version))
