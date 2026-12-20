"""标签、完整配方和摄入总量。工具调用与手动填写使用同一套公式。"""
from math import fsum

from yican.foods import lookup
from yican.meals.models import NUTRIENTS, Label, Meal, Nutrition, Recipe


def from_label(label: Label) -> Meal:
    kcal = label.energy / 4.184 if label.energy_unit == "千焦" else label.energy
    base = Nutrition(kcal=kcal, protein_g=label.protein_g, fat_g=label.fat_g, carbs_g=label.carbs_g)
    total = base.times(label.amount / label.basis)
    return Meal(name=label.name, source="营养标签换算", nutrition=total,
                label_grams=label.amount if label.unit == "克" else None, notes=[
        f"每 {label.basis:g} {label.unit}含 {label.energy:g} {label.energy_unit}，"
        f"蛋白质 {label.protein_g:g} 克、脂肪 {label.fat_g:g} 克、碳水 {label.carbs_g:g} 克。",
        f"摄入 {label.amount:g} {label.unit}，按标签数值的 {label.amount / label.basis:g} 倍换算。"
        + ("1 千卡 = 4.184 千焦。" if label.energy_unit == "千焦" else "")])


def from_recipe(recipe: Recipe) -> Meal:
    # Ingredient 已校验克数和状态。每项都要命中，避免把已算出的小计当成整餐。
    portions = []
    notes = []
    for item in recipe.items:
        food, assumption = lookup(item.name, item.state)
        portion = Nutrition(**food["per_100g"]).times(item.grams / 100)
        portions.append(portion)
        notes.append(f"{item.name} {item.grams:g} 克 · 整份中贡献 {portion.kcal:.1f} 千卡"
                     f" · FDC {food['fdc_id']} " + assumption)
    whole = Nutrition(**{k: fsum(getattr(p, k) for p in portions) for k in NUTRIENTS})
    notes.append(f"整份合计 {whole.kcal:.1f} 千卡，按 {recipe.percent:g}% 换算。"
                 "假设食材分布均匀、用油已计入。")
    total = whole.times(recipe.percent / 100)
    return Meal(name=recipe.name, nutrition=total, notes=notes, source="USDA 衍生成分表 · 配方换算")


def totals(meals):
    return {k: sum(getattr(m.nutrition, k) for m in meals) for k in NUTRIENTS}
