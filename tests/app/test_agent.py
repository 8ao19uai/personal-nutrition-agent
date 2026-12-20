"""图像处理、工具开放、模型返回和配置异常。"""
import json
import unittest
from unittest.mock import patch

from yican.agent import InputError, estimate, prepare_photo
from yican.agent.tools import available_tools
from tests.app.helpers import ModelFixture, label, model_reply, picture


class ImageTests(unittest.TestCase):
    def test_image(self):
        with self.assertRaises(InputError):
            prepare_photo(b"invalid")
        self.assertTrue(prepare_photo(picture()).startswith(b"\xff\xd8"))


class AgentTests(ModelFixture):
    def test_tool_call(self):
        self.message = {"content": None, "tool_calls": [{"id": "one", "type": "function", "function": {
            "name": "label_calc", "arguments": json.dumps({"label": label().model_dump()})}}]}
        result = estimate("标签每100克418.4千焦、蛋白质5克、脂肪4克、碳水11克，吃了150克", model=self.model)
        self.assertAlmostEqual(result.nutrition.kcal, 150)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual({t["function"]["name"] for t in self.requests[0]["tools"]},
                         {"label_calc"})

    def test_evidence_gate(self):
        for text in ("", "一份番茄鸡蛋", "整份饭300克"):
            self.assertEqual(available_tools(text), [])
        self.assertEqual([t.name for t in available_tools("配方：熟白米饭100克，水煮蛋50克")], ["recipe_calc"])

    def test_invalid_response(self):
        invalid = model_reply()
        invalid["high"]["kcal"] = 45
        for content in ["bad", "{}", json.dumps(invalid)]:
            self.message = {"content": content}
            with self.assertRaises(InputError):
                estimate("饭", model=self.model)
        with self.assertRaises(InputError):
            estimate("饭", weight=300, model=self.model)

    def test_no_key(self):
        with patch("yican.agent.estimator.read_config", return_value=("", "")), self.assertRaises(InputError):
            estimate("饭")
