"""模型 HTTP 使用替身。运行真实页面、LangChain 参数校验、工具和数据库。"""
import json
import os
from unittest.mock import patch

from tests.app.helpers import PageFixture, model_reply, start_page
from tests.app.test_memory import DISH, RICE as FACT
from yican import trace
from yican.checkpoints import MealSaver
from yican.examples import PROMPTS, RICE, example_inputs
from yican.memory import FoodBook


class TraceTests(PageFixture):
    def submit(self, text):
        self.app.text_area[0].input(text)
        next(b for b in self.app.button if b.label == "估算这一餐").click().run()
        self.assertFalse(self.app.exception)
        return self.codes()

    def codes(self):
        return [step["code"] for _, steps in trace.recent(self.app.session_state["task_saver"])
                for step in steps]

    def recipe(self, **edits):
        _, recipe = example_inputs(RICE)
        args = recipe.model_dump()
        args["items"][1].update(edits)
        self.message = {"content": None, "tool_calls": [{
            "id": "secret-call", "type": "function",
            "function": {"name": "recipe_calc", "arguments": json.dumps({"recipe": args})},
        }]}
        return self.submit(PROMPTS[RICE])

    def test_unavailable_vs_declined(self):
        first = self.submit("隐私白粥")
        self.assertIn("none", first)
        self.assertNotIn("declined", first)
        self.click("放弃草稿")
        second = self.submit(PROMPTS[RICE])
        self.assertIn("recipe_calc", second)
        self.assertIn("declined", second)
        self.assertNotIn("none", second)
        self.assertNotIn("calculate", second)

    def test_tool_validation(self):
        codes = self.recipe(grams=None)
        self.assertIn("arguments", codes)
        self.assertNotIn("calculate", codes)
        self.assertTrue(self.app.error)

    def test_tool_failure(self):
        codes = self.recipe(name="未覆盖食材")
        self.assertIn("calculation_error", codes)
        self.assertNotIn("arguments", codes)
        self.assertTrue(self.app.error)

    def test_tool_success_and_confirm(self):
        self.assertIn("calculated", self.recipe())
        self.click("确认保存")
        self.assertEqual(self.codes()[-3:], ["confirm", "write", "saved"])
        self.assertTrue(any("本机执行追踪" in x.label for x in self.app.expander))
        self.assertEqual(len(self.store.entries(self.day)), 1)

    def test_bad_result_redaction(self):
        self.message = {"content": "sk-fake-secret"}
        self.assertIn("result_error", self.submit("绝密描述"))
        self.assertTrue(self.app.error)
        with self.store.connect() as db:
            raw = str(db.execute("SELECT * FROM task_runs").fetchall())
        for token in ("sk-fake-secret", "绝密描述", "prompt", "api_key"):
            self.assertNotIn(token, raw)

    def test_reference_and_resume(self):
        book = FoodBook(self.store)
        key = book.put(DISH)
        book.record(key, 1, FACT)
        eid = book.facts(key)[0][0]
        self.app.run()
        self.assertIn("clarify", self.submit("鸡腿饭"))
        self.app = start_page()
        self.click("继续这餐")
        self.click("选这份并估算")
        self.assertIn("rechecked", self.codes())
        self.assertIn("reference", self.codes())
        data = trace.recent(self.app.session_state["task_saver"])
        steps = [step for _, row in data for step in row]
        self.assertEqual([e["count"] for e in steps if "count" in e], [1])
        self.assertEqual([e["ids"] for e in steps if "ids" in e], [[eid[:8]]])
        self.assertNotIn(eid, str(data))
        self.assertNotIn(FACT.origin, str(data))
        self.assertNotIn("鸡腿饭", str(data))
        self.assertTrue(all(e["ms"] >= 0 for e in steps))

    def test_limit_expiry_and_guest(self):
        self.submit("白粥")
        saver = self.app.session_state["task_saver"]
        key = self.app.session_state["draft"]["id"]
        with patch.dict(os.environ, MEAL_MODE="demo", DEMO_DASHSCOPE_API_KEY=""):
            guest = start_page()
            self.assertFalse(any("本机执行追踪" in x.label for x in guest.expander))
        with self.store.connect() as db:
            db.executemany("INSERT INTO task_runs(task,at,steps) VALUES(?,0,'[]')", [(key,)] * 101)
        with trace.capture(saver, key, "resume"):
            trace.event("sk-fake-secret")
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM task_runs").fetchone()[0], 100)
        self.assertEqual(self.codes(), ["resume"])
        MealSaver(self.store)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM task_runs").fetchone()[0], 1)

    def test_corrupt_trace_does_not_render_unknown_data(self):
        self.submit("测试餐")
        with self.store.connect() as db:
            db.execute("UPDATE task_runs SET steps=?", (json.dumps([{"code": "private", "ms": 1}]),))
        self.app.run()
        self.assertFalse(self.app.exception)
        self.assertFalse(any("本机执行追踪" in x.label for x in self.app.expander))
        self.click("跳过，保留当前估算")
        self.click("确认保存")

    def test_log_failure_does_not_repeat_or_block_save(self):
        self.message = {"content": json.dumps(model_reply() | {"question": None})}
        self.submit("白粥")
        with self.store.connect() as db:
            db.execute("CREATE TRIGGER blocked BEFORE INSERT ON task_runs BEGIN SELECT RAISE(ABORT, 'no'); END")
        self.click("确认保存")
        self.assertEqual(len(self.store.entries(self.day)), 1)
        self.assertFalse(MealSaver(self.store).pending())
