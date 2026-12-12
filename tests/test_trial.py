"""用临时样本和模拟 HTTP 响应验证命令行，不访问真实账号或模型。"""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from r01 import model_client, run
from r01.evaluate import make_reference
from r01.food_lookup import load_foods


class TrialTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.samples = self.root / "samples"
        self.manifest = self.samples / "pilot.json"
        self.photos = self.samples / "photos"
        self.evidence = self.samples / "evidence"
        self.photos.mkdir(parents=True)
        self.evidence.mkdir()
        self.rows = json.loads((run.SAMPLES / "pilot.template.json").read_text(encoding="utf-8"))
        for row in self.rows:
            # 仅模拟文件签名，测试不会把文件发送到真实网络。
            (self.photos / row["image"]).write_bytes(b"\xff\xd8\xff" + row["id"].encode())
            row["notes"] = "PRIVATE_NOTE"
            if "label" in row:
                (self.evidence / row["label"]["file"]).write_bytes(b"PRIVATE_LABEL")
                row["label"].update(energy_kj=418.4, protein_g=4, fat_g=4, carbs_g=12)
                row["measured_g"] = 125
            else:
                for item in row["recipe"]:
                    item["grams"] = 0 if item["state"] == "as_is" else 50
                row["measured_g"] = sum(item["grams"] for item in row["recipe"])
        (self.root / ".env").write_text("DASHSCOPE_API_KEY=offline-test-only\n")
        self.requests = []

    def fake_request(self, request, timeout):
        payload = json.loads(request.data)
        self.requests.append(payload)
        arm = "A" if payload["messages"][0]["content"] == model_client.PROMPTS["A"] else "B"
        nutrients = {"kcal": 130, "protein_g": 3, "fat_g": 1, "carbs_g": 24}
        if arm == "A":
            answer = {
                "portion_g": 100, "nutrition": nutrients,
                "ranges": {key: [0, 2 * value] for key, value in nutrients.items()},
            }
        else:
            answer = {"portion_g": 100, "ingredients": [
                {"name": "米饭", "state": "cooked", "grams": 100, "grams_range": [80, 120]}
            ]}
        envelope = {
            "choices": [{"message": {"content": json.dumps(answer)}}],
            "usage": {"prompt_tokens": 2000, "completion_tokens": 1000},
            "model": model_client.MODEL,
        }
        return io.BytesIO(json.dumps(envelope).encode())

    def invoke(self, *args, reply=None):
        self.manifest.write_text(json.dumps(self.rows), encoding="utf-8")
        log = io.StringIO()
        with (
            patch.object(run, "ROOT", self.root),
            patch.object(run, "SAMPLES", self.samples),
            patch.dict(os.environ, {}, clear=True),
            patch("sys.argv", ["run", *args]),
            patch.object(model_client, "urlopen", side_effect=reply or self.fake_request),
            redirect_stdout(log), redirect_stderr(log),
        ):
            status = run.main()
        self.assertNotIn("offline-test-only", log.getvalue())
        files = list((self.root / "results").glob("*.json"))
        report = json.loads(files[0].read_text()) if files else None
        return status, log.getvalue(), report

    def test_preflight_is_local(self):
        status, log, report = self.invoke("--check")
        self.assertEqual(status, 0, log)
        self.assertEqual(self.requests, [])
        self.assertIsNone(report)

    def test_same_photo_renamed_is_rejected(self):
        (self.photos / "04.jpg").write_bytes((self.photos / "01.jpg").read_bytes())
        status, log, report = self.invoke("--run")
        self.assertNotEqual(status, 0)
        self.assertIn("照片内容", log)
        self.assertFalse(self.requests)
        self.assertIsNone(report)

    def test_label_units_and_conversion(self):
        row = self.rows[1]
        foods = load_foods()["foods"]
        ref = make_reference(row, foods, self.evidence)
        self.assertAlmostEqual(ref["nutrition"]["kcal"], 125)
        row["label"]["kcal"] = 85
        with self.assertRaises(ValueError):
            make_reference(row, foods, self.evidence)
        row["label"].update(kcal=None, basis="100ml")
        with self.assertRaises(ValueError):
            make_reference(row, foods, self.evidence)

    def test_caption_does_not_expose_measurements(self):
        self.rows[0]["caption"] = "实测 130 克"
        status, log, _ = self.invoke("--run")
        self.assertEqual(status, 1)
        self.assertIn("参考字段", log)
        self.assertFalse(self.requests)

    def test_both_arms_see_the_same_photo_and_caption(self):
        status, log, report = self.invoke("--run")
        self.assertEqual(status, 0, log)
        self.assertEqual(len(self.requests), 8)
        for index, row in enumerate(self.rows):
            first, second = self.requests[index * 2:index * 2 + 2]
            self.assertEqual(first["messages"][1], second["messages"][1])
            self.assertEqual(first["messages"][1]["content"][1]["text"], row["caption"])
        payload = json.dumps(self.requests)
        for marker in ("measured_g", "PRIVATE_NOTE", "PRIVATE_LABEL", "energy_kj", "02-label.jpg"):
            self.assertNotIn(marker, payload)
        self.assertNotIn("offline-test-only", json.dumps(report))
        self.assertTrue(report["meets_proposed_pair_count"])
        self.assertEqual(report["summary"]["A"]["estimated_cny"], 0.0048)
        scores = report["paired_metrics_by_reference"]
        self.assertEqual(scores["shared_sr_legacy"]["kcal"]["paired_cases"], 3)
        self.assertEqual(scores["package_label"]["kcal"]["paired_cases"], 1)
        self.assertEqual(scores["package_label"]["kcal"]["A_range"]["coverage"], 1)
        self.assertEqual(report["paired_metrics_by_kind"]["mixed"]["shared_sr_legacy"]["kcal"]["paired_cases"], 2)

    def test_image_only_uses_neutral_prompt_without_extra_calls(self):
        self.rows[3]["caption"] = "SECRET_CAPTION"
        status, log, report = self.invoke("--run", "--image-only")
        self.assertEqual(status, 0, log)
        self.assertEqual(len(self.requests), 8)
        self.assertNotIn("SECRET_CAPTION", json.dumps(self.requests))
        self.assertTrue(all(case["input_mode"] == "photo_only" for case in report["cases"]))

    def test_incomplete_estimates_reduce_coverage_and_do_not_score_as_zero(self):
        def missing_ingredient(request, timeout):
            response = self.fake_request(request, timeout)
            if len(self.requests) == 4:
                return io.BytesIO(response.read().replace(b"cooked", b"unknown"))
            return response

        status, log, report = self.invoke("--run", reply=missing_ingredient)
        self.assertEqual(status, 0, log)
        self.assertEqual(report["summary"]["B"]["complete_rate"], 0.75)
        self.assertEqual(report["summary"]["B"]["usable_item_rate"], 0.75)
        self.assertEqual(report["summary"]["B"]["missing"], {"needs_detail": 1})
        self.assertNotIn("kcal", report["paired_metrics_by_reference"]["package_label"])
        self.assertFalse(report["meets_proposed_pair_count"])

    def test_global_retry_budget(self):
        def broken(request, timeout):
            return io.BytesIO(b'{"choices":[{"message":{"content":"bad json"}}]}')

        status, _, report = self.invoke("--run", reply=broken)
        self.assertEqual(status, 1)
        self.assertEqual(report["status"], "partial_failure")
        self.assertEqual(report["call_attempts"], 10)
        self.assertIsNone(report["summary"]["A"]["estimated_cny"])
        self.assertEqual(report["summary"]["B"]["outcomes"]["invalid_response"], 4)

    def test_auth_failure_stops_remaining_calls(self):
        error = HTTPError("https://example.invalid", 401, "unauthorized", {}, None)
        status, _, report = self.invoke("--run", reply=error)
        self.assertEqual(status, 1)
        self.assertEqual(report["call_attempts"], 1)
        self.assertEqual(report["summary"]["B"]["outcomes"]["not_run"], 4)
        self.assertFalse(report["nutrition_pairs"])

    def test_changed_input_stops_before_second_arm(self):
        def change_photo(request, timeout):
            (self.photos / "01.jpg").write_bytes(b"changed")
            return self.fake_request(request, timeout)

        status, _, report = self.invoke("--run", reply=change_photo)
        self.assertEqual(status, 1)
        self.assertEqual(report["status"], "input_error")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(report["summary"]["B"]["outcomes"]["not_run"], 4)
