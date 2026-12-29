"""核对候选的权限与完整性，用临时个人库执行真实事务。"""
from tests.app.test_discovery import DAY, DISH, DiscoveryCase
from tests.app.helpers import label
from yican.agent import InputError
from yican.discovery import decide, history, ignore, link, suggestions, unlink
from yican.memory import Dish
from yican.recall import Query, find
from yican.workflow import start


class ReviewTests(DiscoveryCase):
    def test_pair_before_save(self):
        self.save(self.meal())
        d = self.meal("今天又吃了上次的鸡腿饭")
        choice, = suggestions(self.book, d)
        self.assertFalse(self.book.dishes())
        self.assertEqual(choice.dish, DISH)
        self.assertEqual(self.save(dict(d, same_as=choice))["discovery"], "linked")
        key = self.book.dishes()[0][0]
        self.assertEqual([r.dish_id for r in history(self.book)], [key,key])
        self.assertFalse(self.book.facts(key))

    def test_lost_source_rolls_back(self):
        old = self.meal()
        self.save(old)
        d = self.meal()
        choice, = suggestions(self.book, d)
        self.db.delete(old["id"],1)
        with self.assertRaises(InputError):
            self.save(dict(d, same_as=choice))
        self.assertFalse(self.book.dishes())
        self.assertFalse(self.db.entries(DAY))

    def test_ambiguous_skip_and_group(self):
        self.save(self.meal())
        self.save(self.meal())
        rows = history(self.book)
        self.assertEqual(len(rows),2)
        self.assertTrue(all(r.dish_id is None for r in rows))
        key = link(self.book, rows, DISH)
        self.assertEqual([r.dish_id for r in history(self.book)], [key,key])
        self.assertFalse(self.book.facts(key))
        self.book.delete(key,1)
        self.assertFalse(history(self.book))
        self.assertEqual(len(self.db.entries(DAY)),2)

    def test_inconsistent_own_input(self):
        with self.assertRaisesRegex(InputError, "不一致"):
            start(DAY, "午餐", query=Query(place="一食堂三号窗口"), book=self.book,
                  caption="二食堂三号窗口标准份卤制鸡腿饭", photo=None,
                  estimate=lambda *a, **kw: self.fail("需要在请求前拦截"))
        self.assertFalse(history(self.book))

    def test_different_windows(self):
        key = self.book.put(DISH)
        text = "一食堂二号窗口标准份卤制鸡腿饭"
        d = self.meal(text)
        self.assertFalse(suggestions(self.book,d))
        self.assertFalse(find(self.book,Query(rice_grams=230),text,DAY,None))
        self.save(d)
        with self.assertRaises(InputError):
            link(self.book,history(self.book),DISH,existing=(key,1))
        self.assertIsNone(history(self.book)[0].dish_id)

    def test_ignored_stays_ignored(self):
        self.save(self.meal("鸡腿饭"))
        rows = history(self.book)
        ignore(self.book,rows)
        self.assertFalse(history(self.book))
        self.assertEqual(len(self.db.entries(DAY)),1)
        with self.assertRaises(InputError):
            link(self.book,rows,DISH)
        self.assertFalse(self.book.dishes())

    def test_clarify_decline(self):
        self.save(self.meal("米饭实称 230 克"))
        key = link(self.book,history(self.book),DISH)
        row, = history(self.book)
        self.assertFalse(self.book.facts(key))
        decide(self.book,row,1,accept=False)
        with self.assertRaises(InputError):
            decide(self.book,row,1,accept=True)
        self.assertFalse(self.book.facts(key))
        self.assertEqual(len(self.db.entries(DAY)),1)

    def test_accepted_proposal_and_source_deletion(self):
        self.save(self.meal("米饭实称 230 克"))
        key = link(self.book,history(self.book),DISH)
        row, = history(self.book)
        decide(self.book,row,1,accept=True)
        self.assertEqual([e.value for _,e in self.book.facts(key)], [230])
        with self.assertRaises(InputError):
            decide(self.book,row,2,accept=True)
        self.db.delete(row.meal_id,row.version)
        self.assertFalse(self.book.facts(key))
        self.assertFalse(history(self.book))

    def test_repeated_label(self):
        self.save(self.meal("",inputs=label()))
        self.save(self.meal("",inputs=label()))
        key = link(self.book,history(self.book),DISH)
        for version,row in enumerate(history(self.book),1):
            decide(self.book,row,version,accept=True)
        self.assertEqual(len(self.book.facts(key)),4)
        self.assertTrue(all(f.source == "包装标签" for _,f in self.book.facts(key)))

    def test_unlink_only_one_source(self):
        self.save(self.meal("米饭实称 210 克"))
        self.save(self.meal("米饭实称 230 克"))
        key = link(self.book, history(self.book), DISH)
        for version, row in enumerate(history(self.book), 1):
            decide(self.book, row, version, accept=True)
        latest, earlier = history(self.book)
        with self.assertRaises(InputError):
            unlink(self.book, latest, 2)
        unlink(self.book, latest, 3)
        self.assertEqual([e.value for _, e in self.book.facts(key)], [210])
        self.assertEqual([r.dish_id for r in history(self.book)], [None, key])
        self.assertEqual(len(self.db.entries(DAY)), 2)
        self.assertFalse(history(self.book)[0].proposals)

    def test_change_identity(self):
        self.save(self.meal())
        key = self.book.put(DISH)
        link(self.book,history(self.book),DISH,existing=(key,1))
        other = Dish(**(DISH.model_dump() | {"spec":"小份"}))
        self.book.put(other,key,1)
        self.assertIsNone(history(self.book)[0].dish_id)
