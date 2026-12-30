"""公开构造样本，无个人照片、实验数据或预填的模型回复。"""
from yican.meals.calculations import from_label, from_recipe
from yican.meals.models import Ingredient, Label, Recipe

YOGURT = "酸奶标签"
LUNCH = "食堂午餐"
RICE = "米饭配鸡蛋"
PROMPTS = {
    LUNCH: "食堂午餐有一碗白米饭、一份番茄炒蛋和一小碟青菜，米饭只吃了一部分。",
    YOGURT: "原味酸奶标签每100克含100千卡、蛋白质5克、脂肪4克、碳水11克，我吃了150克。",
    RICE: "完整配方是熟白米饭100克、水煮蛋50克，均为可食熟重，没有额外用油，整份吃完了。",
}
SAMPLE_NOTE = "构造示例 · 仅用于体验，不代表真实饮食或实验结果。"


def example_inputs(name):
    if name == YOGURT:
        label = Label(name="原味酸奶", unit="克", basis=100, amount=150, energy=100,
                      energy_unit="千卡", protein_g=5, fat_g=4, carbs_g=11)
        return from_label(label), label
    if name == RICE:
        recipe = Recipe(name=RICE, percent=100, items=[
            Ingredient(name="白米饭", grams=100, state="cooked"),
            Ingredient(name="水煮蛋", grams=50, state="cooked"),
        ])
        return from_recipe(recipe), recipe
    raise ValueError("未知示例")


def mark_example(meal):
    if SAMPLE_NOTE not in meal.notes:
        meal.notes.insert(0, SAMPLE_NOTE)
    return meal
