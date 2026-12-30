"""一餐只接受能完整换算的配方，保留食材匹配依据。"""
import unittest
from unittest.mock import patch

from yican.foods import FOODS, lookup
from yican.meals.calculations import from_recipe
from yican.meals.models import Ingredient, Recipe


class FoodTests(unittest.TestCase):
    def test_all_exact_aliases(self):
        self.assertEqual(len({food["fdc_id"] for food in FOODS}), 15)
        for food in FOODS:
            for alias in food["aliases"]:
                with self.subTest(alias=alias):
                    found, note = lookup(f" （{alias}） ", food["state"])
                    self.assertIs(found, food)
                    self.assertEqual(note, "")

    def test_peeled_egg_only_for_boiled_edible_weight(self):
        for name in ("去壳水煮蛋", "去壳水煮鸡蛋", "水煮蛋（去壳）", "水煮鸡蛋(去壳)"):
            with self.subTest(name=name):
                found, note = lookup(name, "cooked")
                self.assertEqual((found["fdc_id"], note), ("173424", ""))
        for name, state in (("带壳水煮蛋", "cooked"), ("水煮蛋（含壳）", "cooked"),
                            ("未去壳水煮蛋", "cooked"), ("去壳卤蛋", "cooked"),
                            ("去壳鸡蛋", "cooked"), ("去壳水煮蛋", "raw"),
                            ("去壳水煮蛋", "as_is")):
            with self.subTest(name=name, state=state), self.assertRaises(ValueError):
                lookup(name, state)

    def test_approximation_is_visible(self):
        item = Ingredient(name="西兰花", state="cooked", grams=80)
        meal = from_recipe(Recipe(name="配菜", percent=100, items=[item]))
        self.assertIn("暂按无盐水煮", meal.notes[0])
        self.assertEqual(lookup("水煮西兰花", "cooked")[1], "")
        self.assertEqual(lookup("西兰花", "raw")[1], "")

    def test_incomplete_recipe_never_returns_subtotal(self):
        rice = Ingredient(name="白米饭", state="cooked", grams=100)
        for name, state in [("原味酸奶", "as_is"), ("白米饭", "raw"), ("花生酱", "as_is")]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                other = Ingredient(name=name, state=state, grams=20)
                from_recipe(Recipe(name="组合", percent=100, items=[rice, other]))

    def test_ambiguous_alias_rejected(self):
        with patch("yican.foods.FOODS", FOODS * 2), self.assertRaises(ValueError):
            lookup("米饭", "cooked")

    def test_weighed_portion(self):
        items = [Ingredient(name=name, grams=g, state=state) for name, g, state in (
            ("番茄", 100, "raw"), ("水煮鸡蛋", 50, "cooked"), ("菜籽油", 5, "as_is"))]
        meal = from_recipe(Recipe(name="番茄鸡蛋", items=items, percent=75))
        self.assertAlmostEqual(meal.nutrition.kcal, (18 + 77.5 + 44.2) * 0.75)
        self.assertEqual(len(meal.notes), 4)
