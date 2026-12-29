"""可选页面联调。需本机模型和本地套接字，不在通用离线回归中自动运行。"""
from tests.app.helpers import PageFixture, switch
from tests.app.test_memory import DISH, RICE
from yican.memory import FoodBook
from yican.semantic import index


class RealIndexPage(PageFixture):
    def test_real_index_and_simulated_estimate(self):
        self.addCleanup(index.clear)
        book = FoodBook(self.store)
        dish = DISH.model_copy(update={"name": "番茄炒蛋", "aliases": [], "method": "炒"})
        key = book.put(dish)
        book.record(key, 1, RICE.model_copy(update={"field": "整份可食重"}))
        text = "一食堂的西红柿炒鸡蛋"
        switch(self.app, "个人食物库")
        next(t for t in self.app.text_input if t.label == "试查描述").input(text)
        next(c for c in self.app.checkbox if "试查时" in c.label).check()
        self.click("查找同款")
        self.assertTrue(any("语义相似度" in c.value for c in self.app.caption))
        self.click("重建本机语义索引")
        self.assertTrue(any("重建索引" in s.value for s in self.app.success))
        switch(self.app, "普通记录")
        next(c for c in self.app.checkbox if "相似说法" in c.label).check()
        self.app.text_area[0].input(text)
        self.click("估算这一餐")
        self.assertTrue(any("语义相似度" in c.value for c in self.app.caption))
        self.assertFalse(self.requests)
        self.click("选这份并估算")
        self.assertIn("整份可食重参考", str(self.requests))
        self.click("确认保存")
        self.assertEqual(len(self.store.entries(self.day)), 1)
        self.assertEqual(len(book.facts(key)), 1)
