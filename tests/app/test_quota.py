"""用临时账本和离线模型验证真实的请求边界。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from yican import quota
from yican.agent import InputError, estimate
from yican.quota import Limits, Unavailable, model_access, reserve
from tests.app.helpers import ModelFixture, add_label, click, picture, start_page


class QuotaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "quota.sqlite3"
        self.now = datetime(2026, 12, 14, 12, tzinfo=quota.ZONE).timestamp()

    def test_minute_and_lifetime(self):
        for offset in (0, 1, 60, 61, 120, 121):
            reserve(self.path, "a", None, Limits(), self.now + offset)
            if offset == 1:
                with self.assertRaisesRegex(Unavailable, "频繁"):
                    reserve(self.path, "a", None, Limits(), self.now + 59)
        with self.assertRaisesRegex(Unavailable, "会话"):
            reserve(self.path, "a", None, Limits(), self.now + 200)

    def test_origin_across_fresh_sessions(self):
        ip = "192.0.2.123"
        limits = Limits(source_minute=1)
        reserve(self.path, "a", ip, limits, self.now)
        with self.assertRaisesRegex(Unavailable, "频繁"):
            reserve(self.path, "b", ip, limits, self.now)
        self.assertNotIn(ip.encode(), self.path.read_bytes())
        reserve(self.path, "b", ip, limits, self.now + 60)

    def test_day_month_boundaries(self):
        limits = Limits(day=1, month=2)
        base = datetime(2026, 12, 30, 23, 59, 58, tzinfo=quota.ZONE).timestamp()
        reserve(self.path, "a", "x", limits, base)
        with self.assertRaises(Unavailable):
            reserve(self.path, "b", "y", limits, base + 1)
        reserve(self.path, "b", "y", limits, base + 2)
        with self.assertRaises(Unavailable):
            reserve(self.path, "c", "z", limits, base + 3)
        reserve(self.path, "c", "z", limits, base + 86402)
        with self.assertRaisesRegex(Unavailable, "本站"):
            reserve(self.path, "d", "w", Limits(day=100, month=1), base + 86402)

    def test_month_limit_across_days(self):
        reserve(self.path, "a", None, Limits(month=1), self.now)
        with self.assertRaisesRegex(Unavailable, "本站"):
            reserve(self.path, "b", None, Limits(month=1), self.now + 86400)

    def test_concurrent_last_slot(self):
        def attempt(index):
            try:
                reserve(self.path, str(index), f"192.0.2.{index}", Limits(day=1), self.now)
                return 1
            except Unavailable:
                return 0
        with ThreadPoolExecutor(max_workers=8) as worker:
            self.assertEqual(sum(worker.map(attempt, range(16))), 1)

    def test_separate_process_restart(self):
        reserve(self.path, "a", "x", Limits(day=1), self.now)
        code = """
from yican.quota import reserve, Limits, Unavailable
from pathlib import Path
import sys
try:
    reserve(Path(sys.argv[1]), "fresh", "y", Limits(day=1), float(sys.argv[2]))
except Unavailable:
    sys.exit(0)
sys.exit(1)
"""
        subprocess.run([sys.executable, "-c", code, str(self.path), str(self.now)], check=True)

    def test_concurrency_and_release(self):
        with patch.object(quota, "STORE", self.path), patch.object(quota, "demo_key", return_value="fake"):
            with model_access("one", None), model_access("two", None):
                with self.assertRaisesRegex(Unavailable, "正忙"):
                    with model_access("three", None):
                        self.fail()
            with model_access("three", None):
                pass


class BudgetPages(ModelFixture):
    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "meter.sqlite"
        self.enterContext(patch.object(quota, "STORE", self.path))
        self.enterContext(patch.dict(os.environ, MEAL_MODE="demo", DEMO_DASHSCOPE_API_KEY="demo-test",
                                     DEMO_DAILY_LIMIT="100", DEMO_MONTHLY_LIMIT="2000"))
        self.enterContext(patch("yican.agent.estimator.read_config", side_effect=AssertionError))
        self.chat = self.enterContext(patch("yican.agent.estimator.ChatOpenAI", return_value=self.model))

    def test_charge_followup_and_refresh(self):
        os.environ["DEMO_DAILY_LIMIT"] = "2"
        a = start_page()
        a.file_uploader[0].upload("food.png", picture(), "image/png").run()
        a.text_area[0].input("午餐")
        click(a, "估算这一餐")
        self.assertEqual(self.chat.call_args.kwargs["api_key"], "demo-test")
        self.assertFalse(a.get("imgs"))
        a.radio[0].set_value("一半")
        click(a, "补充并重新估算")
        click(a, "确认保存")
        b = start_page()
        b.text_area[0].input("另一餐")
        click(b, "估算这一餐")
        self.assertIn("额度", b.error[0].value)
        add_label(b)
        self.assertEqual(len(b.session_state["guest_db"].entries(b.date_input[0].value)), 1)
        self.assertEqual(len(self.requests), 2)
        self.assertNotIn(b"demo-test", self.path.read_bytes())
        self.assertNotIn("午餐".encode(), self.path.read_bytes())

    def test_denied_followup_preserves_draft_and_skip_is_free(self):
        os.environ["DEMO_MONTHLY_LIMIT"] = "1"
        a = start_page()
        a.text_area[0].input("午餐")
        click(a, "估算这一餐")
        a.radio[0].set_value("一半")
        click(a, "补充并重新估算")
        self.assertIn("原草稿", a.error[0].value)
        click(a, "跳过，保留当前估算")
        click(a, "确认保存")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(a.session_state["guest_db"].entries(a.date_input[0].value)), 1)

    def test_fail_closed(self):
        for limit in ("bad", "0", "-1", "101"):
            with patch.dict(os.environ, DEMO_DAILY_LIMIT=limit), self.assertRaises(InputError):
                estimate("餐食", visitor="a")
        self.path.write_bytes(b"corrupt")
        with self.assertRaisesRegex(InputError, "核验"):
            estimate("餐食", visitor="a")
        self.chat.assert_not_called()

    def test_error_redaction_and_failed_request_counts(self):
        os.environ["DEMO_DAILY_LIMIT"] = "1"
        self.chat.side_effect = ValueError("private-content")
        with self.assertRaises(InputError) as caught:
            estimate("餐食", visitor="a")
        self.assertNotIn("private-content", str(caught.exception))
        with self.assertRaisesRegex(InputError, "额度"):
            estimate("餐食", visitor="b")
        self.chat.assert_called_once()
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM calls").fetchone()[0], 1)
