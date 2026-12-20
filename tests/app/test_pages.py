"""跨页面操作回归。使用本地模型替身与临时日记。"""
from datetime import timedelta

from tests.app.helpers import PageFixture, picture


class PageTests(PageFixture):
    def test_upload_skip_save_edit_delete(self):
        app = self.app
        app.file_uploader[0].upload("test.png", picture(), "image/png").run()
        app.text_area[0].input("一餐")
        self.click("估算这一餐")
        self.assertFalse(self.requests[0].get("tools"))
        self.assertEqual(self.requests[0]["messages"][-1]["content"][0]["type"], "image_url")
        self.assertFalse(self.store.entries(self.day))
        self.click("跳过，保留当前估算")
        self.click("确认保存")
        app.run()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.store.entries(self.day)), 1)
        app.segmented_control[0].set_value("历史记录").run()
        app.number_input[0].set_value(123.)
        self.click("保存修改")
        m = self.store.entries(self.day)[0][2]
        self.assertEqual(m.nutrition.kcal, 123)
        self.assertEqual(m.original.kcal, 200)
        app.checkbox[0].check().run()
        self.click("删除")
        self.assertFalse(self.store.entries(self.day))

    def test_error_does_not_save(self):
        self.message = {"content": "invalid"}
        self.app.text_area[0].input("一碗饭")
        self.app.button[0].click().run()
        self.assertTrue(self.app.error)
        self.assertFalse(self.app.exception)
        self.assertFalse(self.store.entries(self.day))
        self.assertNotIn("draft", self.app.session_state)

    def test_question_choice(self):
        self.app.text_area[0].input("米饭")
        self.click("估算这一餐")
        self.app.radio[0].set_value("一半")
        self.click("补充并重新估算")
        self.assertIn("一半", self.requests[-1]["messages"][-1]["content"][0]["text"])
        self.click("确认保存")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(len(self.store.entries(self.day)), 1)

    def test_question_freetext(self):
        app = self.app
        app.text_area[0].input("炒饭")
        self.click("估算这一餐")
        app.text_input[0].input("三分之二")
        self.click("补充并重新估算")
        self.assertIn("三分之二", self.requests[-1]["messages"][-1]["content"][0]["text"])
        self.click("放弃草稿")
        self.assertFalse(self.store.entries(self.day))

    def test_label_and_goals(self):
        app = self.app
        app.segmented_control[0].set_value("精细记录").run()
        app.text_input[0].input("换算测试")
        for widget, value in zip(app.number_input, [100, 150, 418.4, 5, 4, 11]):
            widget.set_value(float(value))
        self.click("按标签换算")
        self.click("确认保存")
        self.assertAlmostEqual(self.store.entries(self.day)[0][2].nutrition.kcal, 150)
        app.segmented_control[0].set_value("每日目标").run()
        app.number_input[0].set_value(1500.)
        self.click("保存目标")
        self.assertEqual(self.store.targets(self.day).kcal, 1500)
        app.date_input[0].set_value(self.day - timedelta(days=1)).run()
        self.assertEqual(app.number_input[0].value, 0)
        self.assertFalse(self.requests)

    def test_recipe_form(self):
        app = self.app
        app.segmented_control[0].set_value("精细记录").run()
        app.radio[-1].set_value("称重与配方").run()
        app.text_input[0].input("饭")
        app.selectbox[0].select_index(0)
        app.number_input[1].set_value(100.)
        app.checkbox[0].check()
        self.click("按配方换算")
        self.click("确认保存")
        self.assertEqual(self.store.entries(self.day)[0][2].nutrition.kcal, 130)
        self.assertFalse(self.requests)
