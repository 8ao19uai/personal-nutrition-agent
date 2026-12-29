"""本机可选集成检查。只用构造名称，验证真实推理、索引切换、失效及重建。"""
from pathlib import Path
from tempfile import TemporaryDirectory

from yican.journal import Journal
from yican.memory import Dish, FoodBook
from yican.semantic import index


def main():
    with TemporaryDirectory() as folder:
        first = FoodBook(Journal(Path(folder) / "a.sqlite3"))
        second = FoodBook(Journal(Path(folder) / "b.sqlite3"))
        dish = Dish(name="番茄炒蛋", place="一食堂", spec="标准份", method="炒")
        a = first.put(dish)
        b = first.put(dish.model_copy(update={"place": "二食堂"}))
        c = second.put(dish)
        text = "西红柿炒鸡蛋"
        try:
            initial = index.search(first, text)
            assert set(initial) == {(a, 1), (b, 1)}
            assert initial[a, 1] > .75 and initial[a, 1] == initial[b, 1]
            assert set(index.search(second, text)) == {(c, 1)}
            assert index.search(first, text) == initial
            first.delete(a, 1)
            first.put(dish.model_copy(update={"aliases": [text]}), b, 1)
            updated = index.search(first, text)
            assert set(updated) == {(b, 2)} and updated[b, 2] > .99
            path = Path(index.path)
            index.clear()
            assert not path.exists()
            index.rebuild(first)
            assert index.search(first, text) == updated
            first.delete(b, 2)
            assert index.search(first, text) == {}
            print(f"同名异店得分 {initial[a, 1]:.4f}，跨库、变更、删除及重建检查通过。")
        finally:
            index.clear()


if __name__ == "__main__":
    main()
