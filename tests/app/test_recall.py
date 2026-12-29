from datetime import timedelta
from unittest.mock import Mock
import sqlite3

from tests.app.helpers import PageFixture, model_reply
from tests.app.test_memory import BookCase, DAY, DISH, RICE
from yican.agent import InputError
from yican.memory import FoodBook, Evidence
from yican.meals.models import Estimate, Meal
from yican.recall import Query, find
from yican.workflow import advance, start


def exact(**kw):
    return Query(**(DISH.model_dump(exclude={"aliases"}) | kw))


def fake(*args, **kwargs):
    result = Estimate.model_validate(model_reply() | {"question": None})
    return Meal(name=result.name, nutrition=result.nutrition, source="模拟", notes=[], estimate=result)


class RecallTests(BookCase):
    def begin(self, query, infer=fake, caption="鸡腿饭", weight=None):
        return start(DAY + timedelta(days=1), "午餐", caption=caption, photo=None, weight=weight,
                     query=query, book=self.book, estimate=infer)

    def test_alias_and_shop(self):
        self.assertEqual(find(self.book, Query(name="腿饭"), "", DAY, None)[0].key, self.key)
        for k, v in [("place","二食堂"),("method","炸"),("spec","小份"),("name","鱼丸")]:
            self.assertFalse(find(self.book, exact(**{k:v}), "", DAY, None))
        self.assertNotIn("match", self.begin(Query(), caption=""))

    def test_ambiguous(self):
        other = self.book.put(DISH.model_copy(update={"place":"二食堂"}))
        self.book.record(other, 1, RICE)
        call = Mock(side_effect=fake)
        d = self.begin(Query(), call)
        call.assert_not_called()
        self.assertEqual(len(d["options"]), 2)
        skipped = advance("ignore", d, estimate=call)["draft"]
        self.assertNotIn("match", skipped)
        self.assertNotIn("reference", call.call_args.kwargs)
        chosen = advance("choose", d, book=self.book, choice=self.key, estimate=call)["draft"]
        self.assertEqual(chosen["match"].key, self.key)
        self.assertIn("reference", call.call_args.kwargs)

    def test_links_without_reinforcement(self):
        self.book = FoodBook(self.db)
        for _ in range(2):
            d = self.begin(exact(rice_pct=50))
            self.assertIn("100 克", d["match"].summary[0])
            for status in ("saved", "duplicate"):
                self.assertEqual(advance("confirm", d, book=self.book)["status"], status)
        with self.db.connect() as db:
            self.assertEqual(db.execute("SELECT evidence_id FROM meal_refs").fetchall(), [(self.eid,)]*2)
        self.assertEqual(len(self.book.facts(self.key)), 1)
        self.book.revoke(self.key, 2, self.eid)
        self.assertNotIn("match", self.begin(exact()))
        self.assertEqual(len(self.db.entries(d["day"])), 2)

    def test_fresh_weight_priority(self):
        estimate = Mock(side_effect=fake)
        d = self.begin(exact(rice_grams=250), estimate)
        self.assertEqual(d["match"].previous, 200)
        self.assertFalse(d["match"].refs)
        self.assertNotIn("reference", estimate.call_args.kwargs)
        self.assertIn("250", estimate.call_args.args[0])

    def test_recheck_and_refuse(self):
        d = self.begin(exact())
        self.book.delete(self.key, 2)
        with self.assertRaises(InputError):
            advance("confirm", d, book=self.book)
        self.assertFalse(self.db.entries(d["day"]))
        result = advance("ignore", d, estimate=fake)
        self.assertNotIn("match", result["draft"])
        self.assertFalse(result["draft"]["meal"].notes)

    def test_failure_falls_back(self):
        self.book.dishes = Mock(side_effect=sqlite3.OperationalError())
        d = self.begin(exact())
        self.assertTrue(d["fallback"])
        self.assertNotIn("match", d)

    def test_label_never_opens_tools(self):
        self.book.record(self.key, 2, Evidence(field="热量", value=250, day=DAY, origin="标签1"))
        d = self.begin(exact())
        self.assertIn("千卡", str(d["match"].summary))
        self.assertNotIn("match", self.begin(exact(), caption="营养标签 100 克 300 千卡"))


class RecallPage(PageFixture):
    def setUp(self):
        super().setUp()
        self.book = FoodBook(self.store)
        self.key = self.book.put(DISH)
        self.book.record(self.key, 1, RICE)
        self.app.run()
        self.app.text_area[0].input("鸡腿饭")

    def test_structured_label_does_not_open_tools(self):
        self.book.record(self.key, 2, Evidence(field="热量", value=250, day=DAY, origin="标签1"))
        self.click("估算这一餐")
        self.click("选这份并估算")
        self.assertIn("250 千卡", self.requests[0]["messages"][-1]["content"][0]["text"])
        self.assertFalse(self.requests[0].get("tools"))

    def test_disabled(self):
        self.app.checkbox[0].uncheck()
        self.click("估算这一餐")
        self.assertNotIn("历史参考", str(self.requests))
        self.assertEqual(len(self.requests), 1)

    def test_preview_and_refuse(self):
        self.click("估算这一餐")
        self.assertFalse(self.requests)
        self.click("选这份并估算")
        content = self.requests[0]["messages"][-1]["content"][0]["text"]
        self.assertIn("米饭熟重参考 200", content)
        self.assertNotIn("一食堂", content)
        self.assertFalse(self.requests[0].get("tools"))
        self.click("不引用记忆，重新估算")
        self.assertNotIn("米饭熟重参考", str(self.requests[1]))
        self.click("确认保存")
        self.assertEqual(len(self.book.facts(self.key)), 1)

    def measured(self):
        self.app.number_input[1].set_value(250.)
        self.click("估算这一餐")
        self.click("选这份并估算")
        self.click("确认保存")
        self.assertEqual(len(self.store.entries(self.day)), 1)
        self.assertEqual(len(self.book.facts(self.key)), 1)

    def test_conflict_decline(self):
        self.measured()
        self.click("仅保存本餐，不更新记忆")
        self.assertEqual(len(self.book.facts(self.key)), 1)
        self.assertEqual(len(self.store.entries(self.day)), 1)

    def test_conflict_accept_then_delete_source(self):
        self.measured()
        self.click("确认新增实称证据")
        self.assertEqual(len(self.book.facts(self.key)), 2)
        self.store.delete(self.store.entries(self.day)[0][0], 1)
        self.assertEqual(len(self.book.facts(self.key)), 1)
