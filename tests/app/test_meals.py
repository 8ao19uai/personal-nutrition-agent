"""餐食模型和换算的业务约束。"""
import unittest

from yican.foods import FOODS
from yican.meals.calculations import from_label, from_recipe
from yican.meals.models import Ingredient, Recipe
from tests.app.helpers import label


class TestMeals(unittest.TestCase):
    def test_units(self):
        for unit, basis, amount in [("克", 100, 150), ("份", 1, 1.5), ("毫升", 100, 150)]:
            m = from_label(label(unit=unit, basis=basis, amount=amount))
            self.assertAlmostEqual(m.nutrition.kcal, 150)
            self.assertEqual(m.nutrition.protein_g, 7.5)
        self.assertEqual(from_label(label(energy=100, energy_unit="千卡")).nutrition.kcal, 150)

    def test_full_local_table(self):
        for food in FOODS:
            with self.subTest(fdc_id=food["fdc_id"]):
                item = Ingredient(name=food["aliases"][0], grams=100, state=food["state"])
                dish = from_recipe(Recipe(name="核对", items=[item], percent=100))
                self.assertEqual(dish.nutrition.model_dump(), food["per_100g"])

    def test_bad_numbers(self):
        for amount in [-5, 0, float("nan"), float("inf"), True, "100"]:
            with self.assertRaises(ValueError):
                label(amount=amount)

    def test_recipe(self):
        rice = Ingredient(name="白米饭", grams=100, state="cooked")
        egg = Ingredient(name="水煮蛋", grams=50, state="cooked")
        half = from_recipe(Recipe(name="组合", items=[rice, egg], percent=50))
        self.assertAlmostEqual(half.nutrition.kcal, 103.75)
        self.assertIn("168932", half.notes[0])
        for bad in ("未知菜", "生大米"):
            with self.assertRaises(ValueError):
                from_recipe(Recipe(name="试验", items=[rice, Ingredient(name=bad, grams=1, state="cooked")],
                                   percent=100))
