"""模型响应来自离线替身，工作流和数据库为实际实现。"""
from datetime import date
from functools import partial
import json
from unittest.mock import Mock

from tests.app.helpers import ModelFixture, label
from yican.agent import InputError, estimate
from yican.demo import GuestJournal
from yican.meals.calculations import from_label
from yican.workflow import advance, start


class WorkflowTests(ModelFixture):
    def setUp(self):
        super().setUp()
        self.db = GuestJournal()
        self.addCleanup(self.db.close)
        self.day = date.today()
        self.infer = partial(estimate, model=self.model)

    def test_skip_replay(self):
        d = start(self.day, "早餐", estimate=self.infer, caption="粥", photo=None)
        with self.assertRaises(InputError):
            advance("confirm", d, save=self.db.save)
        ready = advance("skip", d)["draft"]
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.db.entries(self.day))
        for status in ("saved", "duplicate"):
            self.assertEqual(advance("confirm", ready, save=self.db.save)["status"], status)
        self.assertEqual(len(self.db.entries(self.day)), 1)

    def test_failed_answer_then_discard(self):
        d = start(self.day, "早餐", estimate=self.infer, caption="粥", photo=None)
        self.message = {"content": "invalid"}
        with self.assertRaises(InputError):
            advance("answer", d, estimate=self.infer, choice="一半")
        self.assertIsNotNone(d["meal"].estimate.question)
        self.assertEqual(advance("discard", d)["draft"], {})
        self.assertFalse(self.db.entries(self.day))

    def test_label_tool(self):
        self.message = {"content": None, "tool_calls": [{
            "id": "a", "type": "function", "function": {"name": "label_calc",
            "arguments": json.dumps({"label": label().model_dump()})}}]}
        d = start(self.day, "早餐", estimate=self.infer, caption="标签 每100克418.4千焦，吃150克", photo=None)
        self.assertIn("营养标签换算", d["meal"].source)

    def test_manual_no_inference(self):
        model = Mock()
        d = start(self.day, "早餐", meal=from_label(label()), estimate=model)
        self.assertEqual(advance("confirm", d, save=self.db.save)["status"], "saved")
        model.assert_not_called()
