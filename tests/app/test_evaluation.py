"""M2-04 对照实验只使用构造输入、固定回复和临时库。"""
from pathlib import Path
import unittest
from unittest.mock import patch

from pydantic import ValidationError
from scripts.evaluate_memory import Trial, evaluate, score


def fixture():
    path = Path(__file__).resolve().parents[2] / "scripts" / "m2_fixture.json"
    return Trial.model_validate_json(path.read_bytes())


class EvaluationTests(unittest.TestCase):
    def test_offline_pairs(self):
        trial = fixture()
        result = evaluate(trial)
        self.assertEqual(result["cost_cny"], 0)
        self.assertEqual(len(result["rows"]), 2*len(trial.cases))
        for row in result["rows"]:
            if row["group"] == "A":
                self.assertFalse(row["references"])
            if row["code"] == "bad-response":
                self.assertTrue(row["failure"])
                self.assertFalse(row["errors"])
        b = result["summary"]["B"]
        self.assertEqual(b["recall"], [4, 4])
        self.assertEqual(b["correct"], [2, 2])
        self.assertEqual(b["wrong_ids"], [])
        self.assertEqual(b["complete"], [7, 8])
        self.assertEqual(result["summary"]["blind"]["portion_g"], {"n":2,"A":40.,"B":40.})
        self.assertIsNone(result["summary"]["blind"]["protein_g"]["A"])
        self.assertEqual(result["summary"]["measured"]["portion_g"]["n"], 1)
        # 单边缺结果，配对误差必须去除此餐，完整率必须保留。
        result["rows"][0].update(result={}, failure="构造失败")
        summary = score(trial.cases, result["rows"])
        self.assertEqual(summary["blind"]["portion_g"]["n"], 1)
        self.assertEqual(summary["A"]["complete"], [6,8])

    def test_split(self):
        for change in ({"day":"2026-01-01"}, {"code":"s1"}, {"code":"alias"}):
            data = fixture().model_dump()
            data["cases"][0].update(change)
            with self.assertRaises(ValidationError):
                Trial.model_validate(data)

    def test_live_guard(self):
        with patch("scripts.evaluate_memory.estimate") as call:
            with self.assertRaises(ValueError):
                evaluate(fixture(), live=True, limit=100)
            with self.assertRaises(ValueError):
                evaluate(fixture().model_copy(update={"synthetic": False}), live=True, limit=1)
            call.assert_not_called()

    def test_answer_not_sent(self):
        trial = fixture()
        trial.cases[0].truth.portion_g = 98765
        trial.cases[0].truth.basis = "不应发送"
        trial.cases = trial.cases[:1]
        from yican.agent import estimate
        with patch("scripts.evaluate_memory.estimate", wraps=estimate) as call:
            report = evaluate(trial)
        self.assertEqual(len(call.call_args_list), 2)
        first, second = call.call_args_list
        self.assertEqual(first.args, second.args)
        self.assertNotIn("reference", first.kwargs)
        self.assertIn("米饭熟重", second.kwargs["reference"])
        self.assertNotIn("98765", str(call.call_args_list))
        self.assertNotIn("不应发送", str(call.call_args_list))
        self.assertEqual(report["rows"][1]["origins"], [["s1", "米饭熟重"]])
