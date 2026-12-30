"""使用真实 LangGraph 和临时 SQLite。不给外部模型发送任何输入。"""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
from threading import Barrier
from unittest.mock import Mock, patch

from tests.app.helpers import label, model_reply
from tests.app.test_memory import BookCase, DAY, RICE
from tests.app.test_recall import fake
from yican.agent import InputError
from yican.checkpoints import MealSaver, attach
from yican.demo import GuestJournal
from yican.journal import Journal
from yican.meals.calculations import from_label
from yican.meals.models import Estimate
from yican.memory import FoodBook
from yican.recall import Query
from yican.workflow import advance, start


def question(*args, **kwargs):
    meal = fake()
    meal.estimate = Estimate.model_validate(model_reply())
    return meal


class TaskTests(BookCase):
    def setUp(self):
        super().setUp()
        self.saver = MealSaver(self.db)

    def begin(self, name="白粥", **kw):
        return start(DAY, "午餐", book=self.book, saver=self.saver, caption=name,
                     photo=b"raw-photo", estimate=question, query=Query(), **kw)

    def resume(self, draft):
        journal = Journal(self.db.path)
        return MealSaver(journal).resume(draft["id"], draft["revision"], FoodBook(journal))

    def move(self, action, draft, **kw):
        return advance(action, draft, saver=self.saver, book=self.book, **kw)["draft"]

    def test_two_distinct_threads(self):
        a, b = self.begin(), self.begin("蛋糕")
        self.assertEqual(len(self.saver.pending()), 2)
        self.assertEqual(self.resume(a)["caption"], "白粥")
        self.assertEqual(self.resume(b)["caption"], "蛋糕")
        self.assertIsNone(self.saver.get({"configurable": {"thread_id": "unknown"}}))
        other = FoodBook(Journal(self.db.path.with_name("other.db")))
        with self.assertRaises(InputError):
            self.saver.resume(a["id"], 1, other)
        self.move("discard", a)
        with self.assertRaises(InputError):
            self.resume(a)
        self.assertEqual(self.resume(b)["revision"], 1)

    def test_photo_and_failed_answer(self):
        d = self.begin()
        with self.db.connect() as db:
            raw = db.execute("SELECT snapshot FROM meal_tasks").fetchone()[0]
        self.assertNotIn("raw-photo", raw)
        old = self.resume(d)
        request = Mock(side_effect=InputError("mock"))
        with self.assertRaises(InputError):
            self.move("answer", old, other="全部", estimate=request)
        request.assert_not_called()
        with self.assertRaises(InputError):
            attach(old, b"different")
        attach(old, b"raw-photo")
        with self.assertRaisesRegex(InputError, "mock"):
            self.move("answer", old, other="全部", estimate=request)
        self.assertTrue(self.resume(old)["meal"].estimate.question)
        ready = self.move("answer", old, other="全部", estimate=fake)
        self.assertFalse(self.resume(ready)["meal"].estimate.question)
        self.assertEqual(self.resume(ready)["reply"]["answer_text"], "全部")

    def test_concurrent_confirm_only_once(self):
        draft = self.move("skip", self.begin())
        gate = Barrier(2)

        def confirm():
            copy = self.resume(draft)
            gate.wait(timeout=5)
            try:
                return advance("confirm", copy, saver=self.saver, book=self.book)["status"]
            except InputError:
                return "stale"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(confirm) for _ in range(2)]
        outcomes = [r.result() for r in results]
        self.assertEqual(outcomes.count("saved"), 1)
        self.assertTrue(set(outcomes) <= {"saved", "duplicate", "stale"})
        self.assertFalse(self.saver.pending())
        self.assertEqual(len(self.db.entries(DAY)), 1)

    def test_stale_tab_and_replay(self):
        a = self.begin()
        old = self.resume(a)
        b = self.move("skip", a)
        with self.assertRaises(InputError):
            self.move("skip", old)
        self.assertFalse(self.db.entries(DAY))
        self.move("confirm", self.resume(b))
        self.assertFalse(self.saver.pending())
        with self.assertRaises(InputError):
            self.move("confirm", b)
        self.assertEqual(len(self.db.entries(DAY)), 1)
        self.db.delete(b["id"], 1)
        with self.assertRaises(InputError):
            self.move("confirm", b)
        self.assertFalse(self.db.entries(DAY))

    def test_transaction_rollback(self):
        b = self.move("skip", self.begin())
        with patch("yican.recall.track", side_effect=sqlite3.OperationalError()):
            with self.assertRaises(InputError):
                self.move("confirm", b)
        self.assertFalse(self.db.entries(DAY))
        self.move("confirm", self.resume(b))
        self.assertFalse(self.saver.pending())

    def test_manual_edit(self):
        item = label()
        a = start(DAY, "午餐", saver=self.saver, meal=from_label(item), inputs=item, weights=None)
        b = self.resume(a)
        item = label(amount=100)
        c = self.move("manual", dict(b, meal=from_label(item), inputs=item))
        self.assertAlmostEqual(self.resume(c)["meal"].nutrition.kcal, 100)
        with self.assertRaises(InputError):
            self.move("confirm", b)

    def test_revoked_while_waiting(self):
        a = self.begin("鸡腿饭")
        b = self.resume(a)
        self.assertEqual(b["options"][0].key, self.key)
        attach(b, a["photo"])
        c = self.move("choose", b, estimate=fake, choice=self.key)
        self.assertIn(self.eid, self.resume(c)["match"].refs)
        with self.db.connect() as db:
            raw = db.execute("SELECT snapshot FROM meal_tasks").fetchone()[0]
        self.assertNotIn(RICE.origin, raw)
        self.book.revoke(self.key, 2, self.eid)
        expired = self.resume(c)
        self.assertTrue(expired["outdated"])
        self.assertNotIn("meal", expired)
        for draft in (c, expired):
            with self.assertRaises(InputError):
                self.move("confirm", draft)
        self.assertFalse(self.db.entries(DAY))
        self.move("discard", expired)

    def test_already_saved_and_expiry(self):
        a, b = self.begin(), self.begin()
        self.db.save(a["id"], DAY, "午餐", a["meal"])
        with self.assertRaises(InputError):
            self.resume(a)
        with self.db.connect() as db:
            db.execute("UPDATE meal_tasks SET expires=0")
        with self.assertRaises(InputError):
            self.resume(b)
        self.assertFalse(self.saver.pending())

    def test_guest_and_corrupt(self):
        guest = GuestJournal()
        self.addCleanup(guest.close)
        with self.assertRaises(InputError):
            MealSaver(guest)
        d = self.begin()
        with self.db.connect() as db:
            db.execute("UPDATE meal_tasks SET snapshot='{}'")
        with self.assertRaises(InputError):
            self.resume(d)
        self.saver.discard(d["id"], 1)
        self.assertFalse(self.saver.pending())
