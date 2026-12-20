"""M1-04 只使用临时数据库。独立测试日期导航、修改、删除和目标生效范围。"""
from datetime import timedelta

from yican.meals.calculations import from_label
from yican.meals.models import Nutrition
from tests.app.helpers import PageFixture, label


def goal(kcal):
    return Nutrition(kcal=kcal, protein_g=0, fat_g=0, carbs_g=0)


class HistoryTests(PageFixture):
    def setUp(self):
        super().setUp()
        self.before = self.day - timedelta(days=3)
        self.meal = from_label(label())

    def tearDown(self):
        self.assertFalse(self.requests)
        super().tearDown()

    def history(self):
        self.store.save("sample", self.day, "午餐", self.meal)
        self.app.segmented_control[0].set_value("历史记录").run()

    def check_panel(self, kcal, count):
        html = "".join(h.proto.body for h in self.app.get("html"))
        self.assertIn(f"{kcal:.1f}<small>", html)
        self.assertIn(f"{count} 条记录", html)

    def test_navigate_sparse_dates(self):
        self.store.save("earlier", self.before, "早餐", self.meal)
        self.history()
        self.click(f"上一记录日 · {self.before}")
        self.assertEqual(self.app.date_input[0].value, self.before)
        self.assertFalse(self.app.warning)
        self.click(f"下一记录日 · {self.day}")
        self.assertEqual(self.app.date_input[0].value, self.day)
        self.assertFalse(self.app.warning)

    def test_move_meal_and_edit(self):
        self.store.save("other", self.before, "早餐", self.meal)
        self.history()
        self.app.date_input[1].set_value(self.before)
        self.app.selectbox[0].select("晚餐")
        self.app.text_input[0].input("修改后的餐")
        self.app.number_input[0].set_value(245.)
        self.click("保存修改")
        self.assertEqual(self.app.date_input[0].value, self.before)
        self.assertFalse(self.store.entries(self.day))
        self.check_panel(395, 2)
        _, slot, meal, _ = self.store.entries(self.before)[0]
        self.assertEqual(slot, "晚餐")
        self.assertEqual(meal.name, "修改后的餐")
        self.assertAlmostEqual(meal.original.kcal, 150.)
        self.app.date_input[0].set_value(self.day).run()
        self.check_panel(0, 0)

    def test_delete_one_of_two(self):
        self.store.save("other", self.day, "早餐", self.meal)
        self.history()
        self.check_panel(300, 2)
        self.assertTrue(self.app.button(key="deletesample-1").disabled)
        self.app.checkbox(key="checksample-1").check().run()
        self.app.button(key="deletesample-1").click().run()
        self.check_panel(150, 1)
        self.assertFalse(self.app.warning)
        self.assertEqual(self.store.entries(self.day)[0][0], "other")

    def test_stale_edit_does_not_overwrite(self):
        self.history()
        self.store.update("sample", 1, self.day, "加餐", self.meal.edited("新值", goal(321)))
        self.app.number_input[0].set_value(123.)
        self.click("保存修改")
        self.assertIn("其他页面", self.app.warning[0].value)
        self.assertEqual(self.store.entries(self.day)[0][2].nutrition.kcal, 321)
        self.check_panel(321, 1)

    def test_effective_dates(self):
        self.store.set_targets(self.day, goal(2100))
        self.app.date_input[0].set_value(self.before).run()
        self.app.segmented_control[0].set_value("每日目标").run()
        self.assertIn(str(self.day - timedelta(days=1)), self.app.info[0].value)
        self.app.number_input[0].set_value(1800.5)
        self.click("保存目标")
        mid = self.before + timedelta(days=1)
        self.assertEqual(self.store.target_period(mid), (goal(1800.5), self.before, self.day))
        self.app.date_input[0].set_value(mid).run()
        self.assertEqual(self.app.number_input[0].value, 1800.5)
        self.app.number_input[0].set_value(0.)
        self.click("保存目标")
        self.assertEqual(self.store.targets(mid), goal(0))
        self.assertEqual(self.store.targets(self.before), goal(1800.5))
        self.assertEqual(self.store.targets(self.day), goal(2100))
        self.assertIsNone(self.store.targets(self.before - timedelta(days=1)))

    def test_stale_goal_does_not_overwrite(self):
        self.app.segmented_control[0].set_value("每日目标").run()
        self.store.set_targets(self.day, goal(2000))
        self.app.number_input[0].set_value(1700.)
        self.click("保存目标")
        self.assertIn("其他页面", self.app.warning[0].value)
        self.assertEqual(self.store.targets(self.day), goal(2000))
