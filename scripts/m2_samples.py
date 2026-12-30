"""M2 的校准与留出样本。任何模型请求前一次性校验整批输入。"""
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
import re
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, StrictBool, model_validator

from yican.agent import prepare_photo
from yican.meals.models import Checked, Number, Positive, Text
from yican.memory import Dish, Evidence
from yican.recall import Query


class Calibration(Checked):
    code: Text
    dish: Dish
    facts: list[Evidence] = Field(min_length=1)
    revoked: bool = False


class Truth(Checked):
    """只用于评分，整份可食重和各营养素可独立缺失。"""
    expected: Text | None
    portion_g: Positive | None = None
    kcal: Number | None = None
    protein_g: Number | None = None
    fat_g: Number | None = None
    carbs_g: Number | None = None
    basis: Text


class Case(Checked):
    code: Text
    day: date
    caption: str = Field(max_length=1000)
    photo: Text | None = None
    query: Query
    weight: Positive | None = None
    choose: Text | None = None
    scenario: Literal["same", "alias", "different", "new", "changed", "skip", "removed", "other"] = "other"
    truth: Truth

    @property
    def measured(self):
        # 有数字线索的描述不与盲估混算，即使数字只描述了一个部件。
        return (self.weight is not None or self.query.rice_grams is not None
                or bool(re.search(r"\d\s*(克|千克|公斤|千卡|千焦|k?g|kcal|kj)", self.caption + self.query.name, re.I)))


class Trial(Checked):
    synthetic: StrictBool
    calibration: list[Calibration] = Field(min_length=1)
    cases: list[Case] = Field(min_length=1)

    @model_validator(mode="after")
    def split(self):
        ids = [r.code for r in self.calibration + self.cases]
        sources = [e.origin for row in self.calibration for e in row.facts]
        if len(set(ids)) != len(ids) or set(sources).intersection(r.code for r in self.cases):
            raise ValueError("餐次编号重复或与校准凭据重叠")
        latest = max(e.day for row in self.calibration for e in row.facts)
        if latest >= min(r.day for r in self.cases):
            raise ValueError("校准日必须全部早于留出餐")
        active = {r.code for r in self.calibration if not r.revoked}
        for case in self.cases:
            if any(code is not None and code not in active for code in (case.truth.expected, case.choose)):
                raise ValueError("评分目标或预设回答不是有效菜品")
            if case.query.selected_id:
                raise ValueError("评测不能通过内部编号绕过检索")
            if not (case.caption or case.photo or case.query.name):
                raise ValueError("缺少餐食描述或照片")
            if case.scenario in ("new", "different", "removed") and case.truth.expected is not None:
                raise ValueError("无可用历史的对照餐应将 expected 留为 null")
            if not self.synthetic and case.day > datetime.now(ZoneInfo("Asia/Shanghai")).date():
                raise ValueError("实测不能使用未来餐次")
            case.query.current(case.weight)
            case.query.check_context(case.caption)
        return self


def photos_for(trial, folder):
    """只从样本旁边的 m2-photos 读取文件。三组复用同一份去元数据后的字节。"""
    root = Path(folder) / "m2-photos"
    photos, seen = {}, set()
    for case in trial.cases:
        if not case.photo:
            continue
        path = root / case.photo
        if (root.is_symlink() or path.name != case.photo or path.is_symlink()
                or path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}
                or not path.is_file() or path.stat().st_size > 10 * 1024 * 1024):
            raise ValueError(f"{case.code} 的照片须为 m2-photos 内 10 MB 以内的普通图片文件名")
        cleaned = prepare_photo(path.read_bytes())
        digest = sha256(cleaned).hexdigest()
        if digest in seen:
            raise ValueError(f"{case.code} 与前一测试餐使用相同照片")
        seen.add(digest)
        photos[case.code] = cleaned
    return photos
