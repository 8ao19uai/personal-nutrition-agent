"""样本隔离与照片预检。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pydantic import ValidationError

from scripts.m2_samples import Trial, photos_for
from tests.app.helpers import picture
from tests.app.test_evaluation import fixture


class Samples(unittest.TestCase):
    def test_unknown_or_invalid_choice(self):
        for edit in ({"choose": "revoked"}, {"query": {"selected_id": "chicken"}},
                     {"scenario": "new"}, {"caption": "", "query": {}}):
            data = fixture().model_dump()
            data["cases"][0].update(edit)
            with self.assertRaises(ValidationError):
                Trial.model_validate(data)

    def test_duplicate_or_unsafe_photo_blocked(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        photos = folder / "m2-photos"
        photos.mkdir()
        (photos / "a.png").write_bytes(picture())
        (photos / "copy.png").write_bytes(picture())
        (photos / "link.png").symlink_to(photos / "a.png")
        trial = fixture()
        trial.cases[0].photo = "a.png"
        self.assertTrue(photos_for(trial, folder)["same"].startswith(b"\xff\xd8"))
        for name in ("../a.png", "copy.png", "link.png", "missing.png", "/etc/passwd"):
            trial.cases[1].photo = name
            with self.assertRaises(ValueError):
                photos_for(trial, folder)

    def test_measured_separation(self):
        case = fixture().cases[0]
        self.assertFalse(case.measured)
        case.caption = "米饭 100 g"
        self.assertTrue(case.measured)
        case.caption = "标签每份 90 千卡"
        self.assertTrue(case.measured)

    def test_template_and_development_cases_parse(self):
        for name in ("m2_template", "m2_abc"):
            trial = Trial.model_validate_json((Path("scripts") / f"{name}.json").read_bytes())
            self.assertTrue(trial.synthetic)
