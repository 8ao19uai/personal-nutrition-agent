"""离线回归仅替换向量分数，验证筛选、工作流与页面。真实模型另跑 scripts.check_index。"""
from datetime import timedelta
import os
from unittest.mock import Mock, patch

from tests.app.helpers import PageFixture, start_page, switch
from tests.app.test_memory import BookCase, DAY, DISH, RICE
from tests.app.test_recall import fake
from yican.agent import InputError
from yican.memory import FoodBook
from yican.recall import Query, find, retrieve, search_text
from yican.semantic import LocalIndex, index
from yican.workflow import advance, start


class HybridTests(BookCase):
    def setUp(self):
        super().setUp()
        self.search = self.enterContext(patch.object(index, "search", return_value={(self.key, 2): .92}))

    def begin(self, text="大鸡腿盖饭", query=None, **kwargs):
        return start(DAY, "午餐", caption=text, photo=None, query=query or Query(),
                     semantic=True, book=self.book, estimate=fake, **kwargs)

    def test_never_choose_by_similarity_alone(self):
        query = Query(name="大鸡腿盖饭", place=DISH.place, spec=DISH.spec, method=DISH.method)
        d = self.begin(query=query)
        self.assertNotIn("match", d)
        self.assertEqual(d["options"][0].similarity, .92)
        model = Mock(side_effect=fake)
        chosen = advance("choose", d, choice=self.key, book=self.book, estimate=model)["draft"]
        self.assertIn("200 克", model.call_args.kwargs["reference"])
        self.assertNotIn("0.92", str(model.call_args))
        self.assertNotIn(DISH.place, str(model.call_args))
        advance("confirm", chosen, book=self.book)
        self.assertEqual(len(self.book.facts(self.key)), 1)
        self.assertTrue(any("语义候选" in n for n in chosen["meal"].notes))

    def test_skip(self):
        model = Mock(side_effect=fake)
        d = advance("ignore", self.begin(), estimate=model)["draft"]
        self.assertNotIn("reference", model.call_args.kwargs)
        self.assertNotIn("match", d)
        advance("confirm", d, book=self.book)
        with self.db.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM meal_refs").fetchone()[0], 0)

    def test_context_and_threshold(self):
        for text in ("二食堂的大鸡腿盖饭", "一食堂小份大鸡腿盖饭", "一食堂油炸大鸡腿盖饭"):
            self.assertNotIn("options", self.begin(text))
        for score in (.75, float("nan"), float("inf")):
            self.search.return_value = {(self.key, 2): score}
            self.assertNotIn("options", self.begin())
        self.assertEqual(search_text("今天中午在一食堂吃了一份西红柿炒鸡蛋"), "西红柿炒鸡蛋")
        self.assertFalse(search_text("一食堂或二食堂的鸡腿"))

    def test_soup_is_not_a_stir_fry(self):
        dish = DISH.model_copy(update={"name": "番茄炒蛋", "aliases": ["番茄鸡蛋"], "method": "炒"})
        key = self.book.put(dish)
        self.book.record(key, 1, RICE)
        for scores in (None, {(key, 2): .99}):
            for text in ("番茄鸡蛋汤", "番茄鸡蛋羹"):
                self.assertFalse(find(self.book, Query(), text, DAY, None, scores=scores))
            self.assertTrue(find(self.book, Query(), "番茄鸡蛋搭配一碗汤", DAY, None, scores=scores))

    def test_explicit_broth_conflict(self):
        dish = DISH.model_copy(update={"name": "红烧牛肉面", "aliases": ["牛肉面"], "method": "红烧"})
        key = self.book.put(dish)
        self.book.record(key, 1, RICE)
        for text in ("清汤牛肉面", "清汤牛肉拉面"):
            self.assertFalse(find(self.book, Query(), text, DAY, None, scores={(key, 2): .95}))

    def test_disabled_tools_and_photo_only(self):
        retrieve(self.book, Query(), "鸡腿饭", DAY, None)
        self.begin(allow_memory=False)
        self.begin("")
        self.begin("配方 米饭200克 鸡腿100克")
        self.begin("标签 100 千卡")
        self.begin("大鸡腿盖饭", Query(selected_id=self.key, name=DISH.name))
        self.search.assert_not_called()

    def test_missing_home_stops_before_server(self):
        with patch.dict(os.environ, HOME=""):
            with self.assertRaisesRegex(RuntimeError, "HOME"):
                LocalIndex()._open()

    def test_missing_model_falls_back(self):
        self.search.side_effect = FileNotFoundError("private/path")
        d = self.begin("鸡腿饭")
        self.assertIn("改用", d["recall_notice"])
        self.assertNotIn("private", str(d))
        self.assertEqual(d["options"][0].key, self.key)
        self.assertNotIn("options", self.begin())

    def test_old_index_and_deleted_evidence(self):
        d = self.begin()
        self.book.revoke(self.key, 2, self.eid)
        self.assertNotIn("options", self.begin())
        with self.assertRaises(InputError):
            advance("choose", d, book=self.book, choice=self.key, estimate=fake)
        self.book.record(self.key, 3, RICE)
        self.assertNotIn("options", self.begin())
        self.search.return_value = {(self.key, 4): .92}
        self.assertIn("options", self.begin())
        self.book.delete(self.key, 4)
        self.assertNotIn("options", self.begin())

    def test_future_evidence(self):
        rows, _ = retrieve(self.book, Query(), "盖饭", DAY - timedelta(days=1), None, semantic=True)
        self.assertFalse(rows)

    def test_exact_first_and_cap_after_filter(self):
        scores = {(self.key, 2): .99}
        keys = []
        for i in range(6):
            other = DISH.model_copy(update={"name": f"套餐{i}", "aliases": [],
                                            "place": "二食堂" if not i else "一食堂"})
            key = self.book.put(other)
            keys.append(key)
            self.book.record(key, 1, RICE)
            scores[key, 2] = .99 - .02*i
        rows = find(self.book, Query(), "一食堂鸡腿饭", DAY, None, scores=scores)
        self.assertEqual([r.key for r in rows], [self.key, *keys[1:4]])
        self.assertIsNone(rows[0].similarity)

    def test_independent_evidence_tie_break(self):
        other = self.book.put(DISH.model_copy(update={"place": "二食堂"}))
        self.book.record(other, 1, RICE)
        self.book.record(self.key, 2, RICE.model_copy(update={"origin": "秤单2"}))
        rows = find(self.book, Query(), "鸡肉盖饭", DAY, None,
                    scores={(self.key, 3): .91, (other, 2): .91})
        self.assertEqual([r.key for r in rows], [self.key, other])


class SemanticPages(PageFixture):
    def setUp(self):
        super().setUp()
        self.book = FoodBook(self.store)
        self.key = self.book.put(DISH)
        self.book.record(self.key, 1, RICE)
        self.search = self.enterContext(patch.object(index, "search", return_value={(self.key, 2): .89}))
        self.app.run()

    def test_preview_no_request(self):
        switch(self.app, "个人食物库")
        next(t for t in self.app.text_input if t.label == "试查描述").input("大鸡腿盖饭")
        next(c for c in self.app.checkbox if c.label == "试查时加入语义候选").check()
        self.click("查找同款")
        self.assertTrue(any("语义相似度 0.89" in c.value for c in self.app.caption))
        with patch.object(index, "rebuild") as rebuild:
            self.click("重建本机语义索引")
            rebuild.assert_called_once()
        self.assertFalse(self.requests)
        self.assertFalse(self.store.entries(self.day))

    def test_confirm_before_model(self):
        self.app.text_area[0].input("大鸡腿盖饭")
        next(c for c in self.app.checkbox if "相似说法" in c.label).check()
        self.click("估算这一餐")
        self.assertFalse(self.requests)
        self.assertTrue(any("语义相似度" in c.value for c in self.app.caption))
        self.click("选这份并估算")
        self.assertIn("米饭熟重参考", str(self.requests[0]))

    def test_guest_has_no_search(self):
        with patch.dict(os.environ, MEAL_MODE="demo", DEMO_DASHSCOPE_API_KEY=""):
            page = start_page()
            self.assertNotIn("个人食物库", page.segmented_control[0].options)
            self.assertFalse(any("相似说法" in c.label for c in page.checkbox))
            self.search.assert_not_called()
