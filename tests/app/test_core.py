"""M1-01 独立验收。用临时日记、模拟照片和模型消息，真实执行工具与保存流程。"""
from datetime import timedelta
import json

from yican.journal import Journal
from yican.meals.calculations import totals
from yican.meals.models import Meal
from tests.app.helpers import PageFixture, label, model_reply, picture


class CoreFlow(PageFixture):
    def submit(self, caption="", weight=None):
        app = self.app
        app.file_uploader[0].upload("dish.png", picture(), "image/png").run()
        app.text_area[0].input(caption)
        if weight is not None:
            app.number_input[0].set_value(weight)
        app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0]["messages"][-1]["content"][0]["type"], "image_url")
        self.assertFalse(self.store.entries(self.day))

    def confirm(self, expected):
        app = self.app
        self.assertFalse(app.error)
        draft = app.session_state["draft"]
        next(b for b in app.button if b.label == "确认保存").click().run()
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(len(self.requests), 1)
        db = Journal(self.store.path)
        self.assertFalse(db.save(draft["id"], self.day, draft["slot"], draft["meal"]))
        rows = db.entries(self.day)
        self.assertEqual(len(rows), 1)
        self.assertFalse(db.entries(self.day - timedelta(days=1)))
        summary = totals([r[2] for r in rows])
        html = "".join(h.proto.body for h in app.get("html"))
        self.assertIn("1 条记录", html)
        for key, value in expected.items():
            self.assertAlmostEqual(summary[key], value)
            self.assertIn(f"{value:.1f}<small>" if key == "kcal" else f"<strong>{value:.1f}</strong>", html)
        return rows[0][2]

    def request_label(self, **kwargs):
        self.message = {"content": None, "tool_calls": [{"id": "once", "type": "function",
                        "function": {"name": "label_calc",
                                     "arguments": json.dumps({"label": label(**kwargs).model_dump()})}}]}

    def test_photo_only(self):
        data = model_reply()
        data["question"] = None
        self.message = {"content": json.dumps(data)}
        self.submit()
        self.assertFalse(self.requests[0].get("tools"))
        meal = self.confirm(data["nutrition"])
        self.assertIn("照片估算", meal.source)
        self.assertEqual(meal.estimate.low.kcal, 160)
        self.assertEqual(meal.estimate.high.kcal, 240)
        self.assertEqual(meal.notes, ["用油未知"])

    def test_photo_label_and_weight(self):
        self.request_label()
        self.submit("酸奶标签每100克418.4千焦，蛋白质5克、脂肪4克、碳水11克。", 150.)
        self.assertEqual([t["function"]["name"] for t in self.requests[0]["tools"]], ["label_calc"])
        meal = self.confirm(dict(kcal=150, protein_g=7.5, fat_g=6, carbs_g=16.5))
        self.assertIn("营养标签换算", meal.source)
        self.assertIsNone(meal.estimate)
        self.assertEqual(meal.label_grams, 150)
        legacy = Meal.model_validate(meal.model_dump(exclude={"label_grams"}))
        self.assertIsNone(legacy.label_grams)

    def test_do_not_convert_ml_to_grams(self):
        self.request_label(unit="毫升", amount=150.)
        self.submit("饮品标签每100毫升418.4千焦，蛋白质5克、脂肪4克、碳水11克。喝了150毫升。", 160.)
        meal = self.confirm(dict(kcal=150, protein_g=7.5, fat_g=6, carbs_g=16.5))
        self.assertIsNone(meal.label_grams)


    def test_label_grams_conflict_prevents_confirmation(self):
        self.request_label(amount=300)
        self.submit("酸奶标签每100克418.4千焦，蛋白质5克、脂肪4克、碳水11克。", 150.)
        self.assertFalse("draft" in self.app.session_state)
        self.assertIn("300", self.app.error[0].value)
        self.assertIn("150", self.app.error[0].value)
        self.assertNotIn("确认保存", [b.label for b in self.app.button])
