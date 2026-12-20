"""一餐的输入约束与日记记录结构。读取旧记录不需要加载食材表。"""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


NUTRIENTS = ("kcal", "protein_g", "fat_g", "carbs_g")
LABELS = ("热量", "蛋白质", "脂肪", "碳水")
UNITS = ("千卡", "克", "克", "克")
Number = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False, le=1_000_000)]
Positive = Annotated[Number, Field(gt=0)]
Text = Annotated[str, Field(min_length=1, max_length=300)]


class Checked(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Nutrition(Checked):
    kcal: Number
    protein_g: Number
    fat_g: Number
    carbs_g: Number

    def times(self, factor):
        return Nutrition(**{k: v * factor for k, v in self.model_dump().items()})


class Question(Checked):
    text: Text
    choices: list[Text] = Field(min_length=2, max_length=5)


class Estimate(Checked):
    name: Text
    nutrition: Nutrition
    low: Nutrition
    high: Nutrition
    assumptions: list[Text] = Field(min_length=1, max_length=8)
    question: Question | None = None
    portion_g: Positive | None = None

    @model_validator(mode="after")
    def consistent(self):
        for k, n in self.nutrition.model_dump().items():
            if not getattr(self.low, k) <= n <= getattr(self.high, k):
                raise ValueError("估算值必须在范围内")
        if self.low == self.high:
            raise ValueError("直接估算需要说明不确定范围")
        return self


class Meal(Checked):
    name: Text
    nutrition: Nutrition
    source: Text
    notes: list[str]
    estimate: Estimate | None = None
    # 仅记录标签换算实际使用的克数。旧记录、毫升和份数均不推断为克。
    label_grams: Positive | None = None
    # 保留改动前的依据。人工修改不能反过来变成独立校准证据。
    original: Nutrition | None = None

    def edited(self, name, nutrition):
        old = self.original or self.nutrition
        return Meal(name=name, nutrition=nutrition, source=self.source, notes=self.notes,
                    estimate=self.estimate, label_grams=self.label_grams,
                    original=old if old != nutrition else None)


class Label(Checked):
    name: Text
    unit: Literal["克", "毫升", "份"]
    basis: Positive = Field(description="标签营养对应的数量，如每100克填100")
    amount: Positive = Field(description="实际摄入量，单位与标签相同")
    energy: Number
    energy_unit: Literal["千卡", "千焦"]
    protein_g: Number
    fat_g: Number
    carbs_g: Number


class Ingredient(Checked):
    name: Text
    grams: Positive
    state: Literal["raw", "cooked", "as_is"]


class Recipe(Checked):
    name: Text
    items: list[Ingredient] = Field(min_length=1, max_length=30)
    percent: Annotated[Positive, Field(le=100)] = Field(description="吃下整份配方的百分比，全部为100")
