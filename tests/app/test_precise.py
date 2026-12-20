"""M1-03 验收。离线操作真实表单与临时数据库。"""
from tests.app.helpers import PageFixture


class PreciseTests(PageFixture):
    def setUp(self):
        super().setUp()
        self.app.segmented_control[0].set_value("精细记录").run()

    def tearDown(self):
        self.assertFalse(self.requests)
        super().tearDown()

    def fill_label(self, unit="克", values=(100, 150, 418.4, 5, 4, 11)):
        self.app.text_input[0].input("样品")
        self.app.selectbox[0].select(unit)
        for field, value in zip(self.app.number_input, values):
            field.set_value(float(value))

    def recipe(self, cooked=False):
        app = self.app
        app.radio[1].set_value("称重与配方").run()
        app.number_input[0].set_value(2).run()
        if cooked:
            app.radio[2].set_value("按成品称重").run()
        app.text_input[0].input("饭和蛋")
        for i, (food, grams) in enumerate([("白米饭 · 熟", 100.), ("水煮蛋 · 熟", 50.)]):
            box = app.selectbox[i]
            box.select_index(box.options.index(food))
            app.number_input[i+1].set_value(grams)
        app.checkbox[0].check()

    def test_revise_label(self):
        self.fill_label()
        self.click("按标签换算")
        old_id = self.app.session_state["draft"]["id"]
        self.assertAlmostEqual(self.app.session_state["draft"]["meal"].nutrition.kcal, 150)
        self.click("返回修改用量")
        self.assertEqual(self.app.number_input[1].value, 150.)
        self.app.number_input[1].set_value(200.)
        self.click("按标签换算")
        self.assertEqual(self.app.session_state["draft"]["id"], old_id)
        self.assertFalse(self.store.entries(self.day))
        self.click("确认保存")
        self.assertEqual(len(self.store.entries(self.day)), 1)
        self.assertAlmostEqual(self.store.entries(self.day)[0][2].nutrition.kcal, 200)

    def test_servings_and_cancel(self):
        self.fill_label("份", (1, .5, 150, 10, 2, 23))
        self.app.selectbox[1].select("千卡")
        self.click("按标签换算")
        self.click("返回修改用量")
        self.assertEqual(self.app.selectbox[0].value, "份")
        self.app.number_input[1].set_value(2.)
        self.click("取消修改，返回草稿")
        self.click("确认保存")
        self.assertEqual(self.store.entries(self.day)[0][2].nutrition.kcal, 75)

    def test_missing_macro(self):
        self.fill_label(values=(100, 200, 150, 5, 0))
        self.app.button[0].click().run()
        self.assertTrue(self.app.error)
        self.assertFalse("draft" in self.app.session_state)

    def test_percent(self):
        self.recipe()
        self.app.number_input[-1].set_value(50.)
        self.click("按配方换算")
        self.click("确认保存")
        meal = self.store.entries(self.day)[0][2]
        self.assertAlmostEqual(meal.nutrition.kcal, 103.75)
        self.assertIn("207.5", meal.notes[-1])

    def test_cooked_weight_and_correction(self):
        self.recipe(cooked=True)
        self.app.number_input[-2].set_value(140.)
        self.app.number_input[-1].set_value(70.)
        self.click("按配方换算")
        self.assertEqual(self.app.session_state["draft"]["meal"].nutrition.kcal, 103.75)
        self.click("返回修改用量")
        self.assertEqual(self.app.number_input[-2].value, 140.)
        self.assertEqual(self.app.number_input[-1].value, 70.)
        self.app.number_input[-1].set_value(35.)
        self.app.checkbox[0].check()
        self.click("按配方换算")
        self.click("确认保存")
        meal = self.store.entries(self.day)[0][2]
        self.assertEqual(meal.nutrition.kcal, 51.875)
        self.assertIn("25%", meal.notes[0])

    def test_invalid_cooked_weight(self):
        self.recipe(cooked=True)
        self.app.number_input[-2].set_value(100.)
        self.app.number_input[-1].set_value(120.)
        self.app.button[0].click().run()
        self.assertIn("不能超过", self.app.error[0].value)
        self.assertFalse(self.store.entries(self.day))

    def test_missing_ingredient(self):
        self.recipe()
        self.app.checkbox[0].uncheck()
        self.app.button[0].click().run()
        self.assertTrue(self.app.error)
        self.assertFalse(self.store.entries(self.day))
