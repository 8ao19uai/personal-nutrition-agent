"""离线回归测试。示例克重只用于检验算式与评分行为。"""

import json
import unittest
from pathlib import Path

from r01.evaluate import compare_cases, make_reference, parse_estimate
from r01.food_lookup import find_food, load_foods, match_food
from r01.nutrition_calc import calculate_recipe, nutrition_values, per_100g_to_portion


FOODS = load_foods()["foods"]
RICE = {"name": "白米饭", "state": "cooked", "grams": 100}
OIL = {"name": "菜籽油", "state": "as_is", "grams": 0}


def recipe_reference(grams, ingredients):
    return make_reference({"measured_g": grams, "recipe": ingredients}, FOODS, Path("."))


class NutritionTests(unittest.TestCase):
    def test_table_has_unique_ids_and_valid_nutrients(self):
        self.assertEqual(len({food["fdc_id"] for food in FOODS}), len(FOODS))
        for food in FOODS:
            nutrition_values(food["per_100g"])
            for name in food["aliases"]:
                self.assertIs(find_food(FOODS, name, food["state"]), food)

    def test_grams_and_macros(self):
        values = find_food(FOODS, "蒸白米饭", "cooked")["per_100g"]
        result = per_100g_to_portion(values, 150)
        self.assertEqual(result["kcal"], 195)
        self.assertAlmostEqual(result["protein_g"], 3.54)

    def test_invalid_amounts_and_bounds(self):
        for value in (-1, False, "100", float("nan"), float("inf")):
            with self.subTest(grams=value), self.assertRaises(ValueError):
                calculate_recipe([dict(RICE, grams=value)], FOODS)
        with self.assertRaises(ValueError):
            calculate_recipe([dict(RICE, grams_range=[101, 120])], FOODS)
        with self.assertRaises(ValueError):
            calculate_recipe([dict(RICE, unit="kg")], FOODS)

    def test_weighed_recipe_matches_manual_calculation(self):
        result = calculate_recipe([
            {"name": "番茄", "grams": 100, "state": "raw"},
            {"name": "水煮鸡蛋", "grams": 50, "state": "cooked"},
            dict(OIL, grams=5),
        ], FOODS)
        self.assertAlmostEqual(result["nutrition"]["kcal"], 18 + 77.5 + 44.2)
        self.assertEqual(result["ingredient_total_g"], 155)

    def test_zero_point_estimate_keeps_possible_oil(self):
        ingredients = [dict(RICE, grams_range=[100, 100]), dict(OIL, grams_range=[0, 10])]
        result = calculate_recipe(ingredients, FOODS)
        self.assertEqual(result["nutrition"]["kcal"], 130)
        self.assertEqual(result["ranges"]["kcal"], [130, 218.4])
        self.assertEqual(result["ranges"]["fat_g"], [0.19, 10.19])

    def test_known_zero_oil_and_unknown_are_different(self):
        known = calculate_recipe([RICE, OIL], FOODS)
        self.assertEqual(known["nutrition"]["kcal"], 130)
        unknown = calculate_recipe([RICE, dict(OIL, grams=None)], FOODS)
        self.assertIsNone(unknown["nutrition"])
        self.assertEqual(unknown["matched_subtotal"]["kcal"], 130)
        self.assertEqual(unknown["missing"][0]["code"], "unknown_grams")
        self.assertIsNone(unknown["ingredient_total_g"])

    def test_matching_distinguishes_assumptions_and_missing_entries(self):
        food, code = match_food(FOODS, "西兰花", "cooked")
        self.assertEqual(code, "approximate")
        self.assertIn("水煮", food["assumption"])
        self.assertEqual(match_food(FOODS, "水煮西兰花", "cooked")[1], "exact")
        self.assertEqual(match_food(FOODS, "原味酸奶", "as_is")[1], "needs_detail")
        self.assertEqual(match_food(FOODS, "白米饭", "raw")[1], "state_mismatch")
        self.assertEqual(match_food(FOODS, "花生酱", "as_is")[1], "not_in_table")
        self.assertEqual(match_food(FOODS * 2, "米饭", "cooked")[1], "ambiguous")
        self.assertIsNone(find_food(FOODS, "水煮花椰菜", "cooked"))

    def test_approximation_cannot_become_reference(self):
        broccoli = {"name": "西兰花", "state": "cooked", "grams": 80}
        ref = recipe_reference(80, [broccoli])
        self.assertEqual(ref["source"], "weighed_only")
        self.assertIsNone(ref["nutrition"])

    def test_recipe_weight_conflict_and_rounding(self):
        self.assertEqual(recipe_reference(101, [RICE])["source"], "shared_sr_legacy")
        ref = recipe_reference(300, [RICE])
        self.assertIsNone(ref["nutrition"])
        self.assertTrue(ref["weight_check"]["conflict"])
        self.assertEqual(ref["portion_g"], 300)

    def test_score_reports_ingredient_weight_despite_conflicting_total(self):
        raw = json.dumps({"portion_g": 300, "ingredients": [RICE]})
        estimate = parse_estimate("B", raw, FOODS)
        case = {
            "reference": recipe_reference(300, [dict(RICE, grams=300)]),
            "arms": {"B": {"estimate": estimate}},
        }
        compare_cases([case])
        self.assertEqual(estimate["reported_portion_g"], 300)
        self.assertTrue(estimate["weight_check"]["conflict"])
        self.assertEqual(case["absolute_error"]["B"]["portion_g"], 200)
        self.assertEqual(case["absolute_error"]["B"]["kcal"], 260)

    def test_nonempty_unresolved_ingredients_only_count_as_incomplete(self):
        raw = json.dumps({"ingredients": [RICE], "uncertain_ingredients": ["酱汁"]})
        estimate = parse_estimate("B", raw, FOODS)
        self.assertIsNone(estimate["nutrition"])
        self.assertEqual(estimate["missing"][0]["code"], "unresolved")
        with self.assertRaises(ValueError):
            parse_estimate("B", '{"ingredients":[]}', FOODS)
