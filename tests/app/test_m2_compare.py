"""只替换向量搜索和供应商 HTTP。实际运行图、只读快照、候选选择及评分。"""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.evaluate_memory import TrialJournal, evaluate, index, score, seed
from scripts.m2_report import markdown
from scripts.m2_samples import Trial
from tests.app.helpers import picture
from yican.agent import InputError, estimate


def semantic(book, text):
    return {(key, version): .92 for key, dish, version in book.dishes()
            if dish.name == "番茄炒蛋" and ("西红柿" in text or "预检" in text)}


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.trial = Trial.model_validate_json(Path("scripts/m2_abc.json").read_bytes())
        self.search = self.enterContext(patch.object(index, "search", side_effect=semantic))

    def test_three_group_comparison(self):
        report = evaluate(self.trial, abc=True)
        self.assertEqual(len(report["rows"]), 30)
        s = report["summary"]
        for g, recall in zip("ABC", [0, 4, 5]):
            self.assertEqual(s[g]["complete"], [9, 10])
            self.assertEqual(s[g]["recall"], [recall, 5])
            self.assertEqual(s[g]["different_shop"], [0, 2])
            self.assertEqual(s[g]["without_history"], [0, 5])
            self.assertEqual(s[g]["requests"], 10)
        self.assertEqual(s["C"]["semantic_queries"], 10)
        self.assertEqual(s["C"]["correct"], [3, 3])
        self.assertEqual(s["C"]["choices"], 4)
        self.assertEqual(s["blind"]["portion_g"]["n"], 3)
        self.assertIsNone(s["blind"]["protein_g"]["C"])
        self.assertIn("不能衡量模型效果", markdown(report))
        self.assertNotIn("一食堂", markdown(report))
        self.assertEqual(self.search.call_count, 11)  # 一次预热，十次 C 组查询。

    def test_failure_excluded_from_all_paired_errors(self):
        report = evaluate(self.trial, abc=True)
        report["rows"][2]["failure"] = "一侧失败"
        s = score(self.trial.cases, report["rows"])
        self.assertEqual(s["C"]["complete"], [8, 10])
        self.assertEqual(s["blind"]["portion_g"]["n"], 2)
        self.assertEqual(s["blind"]["kcal"], dict(n=0, A=None, B=None, C=None))
        self.assertEqual(s["measured"]["portion_g"]["n"], 1)

    def test_check_and_budget_never_call_model(self):
        with patch("scripts.evaluate_memory.estimate") as call:
            r = evaluate(self.trial, abc=True, check=True)
            self.assertEqual(r["max_calls"], 30)
            self.assertNotIn("rows", r)
            for trial, limit in [(self.trial, 30), (self.trial.model_copy(update={"synthetic": False}), 29)]:
                with self.assertRaises(ValueError):
                    evaluate(trial, abc=True, live=True, limit=limit)
            call.assert_not_called()

    def test_three_group_call_cap_with_fake_provider(self):
        self.trial.synthetic = False
        self.trial.cases = self.trial.cases[:1]
        self.trial.cases[0].truth.basis = "专用单测"
        with patch("scripts.evaluate_memory.read_config", return_value=("fake", "")), \
                patch("scripts.evaluate_memory.estimate", side_effect=InputError("中断")) as call:
            with self.assertRaises(ValueError):
                evaluate(self.trial, live=True, abc=True, limit=2)
            call.assert_not_called()
            report = evaluate(self.trial, live=True, abc=True, limit=3)
            self.assertEqual(call.call_count, 3)
            self.assertIsNone(report["cost_cny"])

    def test_broken_index_before_or_during_trial(self):
        self.trial.cases = self.trial.cases[:1]
        self.search.side_effect = RuntimeError("private")
        with patch("scripts.evaluate_memory.estimate") as call, self.assertRaisesRegex(ValueError, "预检失败"):
            evaluate(self.trial, abc=True)
        call.assert_not_called()
        self.search.side_effect = [{"ready": 1}, RuntimeError("private")]
        report = evaluate(self.trial, abc=True)
        c = report["summary"]["C"]
        self.assertEqual((c["requests"], c["fallbacks"], c["complete"]), (0, 1, [0, 1]))
        self.assertEqual(report["summary"]["blind"]["portion_g"]["n"], 0)
        self.assertNotIn("private", str(report))

    def test_same_photo_no_truth_in_prompt(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        root = folder / "m2-photos"
        root.mkdir()
        (root / "photo.png").write_bytes(picture())
        self.trial.cases = self.trial.cases[:1]
        case = self.trial.cases[0]
        case.photo = "photo.png"
        case.truth.portion_g = 99999
        case.truth.basis = "private truth"
        with patch("scripts.evaluate_memory.estimate", wraps=estimate) as call:
            report = evaluate(self.trial, abc=True, folder=folder)
        self.assertEqual(call.call_count, 3)
        self.assertEqual(len(set(c.args for c in call.call_args_list)), 1)
        self.assertNotIn("99999", str(call.call_args_list))
        self.assertNotIn("private truth", str(call.call_args_list))
        self.assertNotIn("photo.png", str(report))
        self.assertIn("same", report["photo_sha256"])

    def test_estimate_failure_keeps_evidence(self):
        self.trial.cases = self.trial.cases[:1]
        with patch("scripts.evaluate_memory.estimate", side_effect=InputError("模拟服务失败")):
            result = evaluate(self.trial, abc=True)
        b = result["rows"][1]
        self.assertEqual(b["origins"], [["s1", "米饭熟重"]])
        self.assertEqual(b["candidates"], ["chicken"])
        self.assertEqual(b["errors"], {})
        self.assertEqual(result["summary"]["C"]["complete"], [0, 1])

    def test_trial_cannot_write_back(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        db = TrialJournal(folder/"trial.sqlite")
        book, _ = seed(db, self.trial.calibration)
        db.frozen = True
        with self.assertRaises(sqlite3.OperationalError), db.connect() as conn:
            conn.execute("DELETE FROM dishes")
        self.assertEqual(len(book.dishes()), 2)
