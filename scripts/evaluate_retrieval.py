"""M2-05 开发样本。真实本机向量模型，只比较候选，不调用百炼或模拟用户选择。"""
from datetime import date
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from yican.journal import Journal
from yican.memory import Dish, Evidence, FoodBook
from yican.recall import MIN_SCORE, SEMANTIC_LIMIT, Query, retrieve
from yican.semantic import REVISION, index

# 仅用于选取初始参数和暴露失败案例，不可再次用作留出评测。
DISHES = [
    ("番茄炒蛋", "一食堂", "炒", ["番茄鸡蛋"]),
    ("番茄炒蛋", "二食堂", "炒", []),
    ("青椒土豆丝", "一食堂", "炒", []),
    ("卤鸡腿饭", "一食堂", "卤制", []),
    ("红烧牛肉面", "一食堂", "红烧", []),
    ("原味酸奶", "一食堂", "成品", []),
    ("番茄牛腩", "一食堂", "炖", []),
    ("宫保鸡丁", "一食堂", "炒", []),
    ("青菜豆腐汤", "一食堂", "煮", []),
    ("白米饭", "一食堂", "蒸", []),
    ("鱼香肉丝", "一食堂", "炒", []),
]
# 编号仅用于评分，不作为检索输入。空答案的场景统计是否出现不应提示的候选。
CASES = [
    ("精确", "一食堂番茄炒蛋", 0),
    ("已登记别名", "一食堂番茄鸡蛋", 0),
    ("别称", "一食堂的西红柿炒鸡蛋", 0),
    ("别称", "今天中午在二食堂吃了一份西红柿炒鸡蛋", 1),
    ("别称", "一食堂青椒炒洋芋丝", 2),
    ("别称", "一食堂大鸡腿盖饭", 3),
    ("别称", "一食堂酸牛奶", 5),
    ("别称", "一食堂西红柿炖牛肉", 6),
    ("异店", "三食堂番茄炒蛋", None),
    ("异店", "二食堂青椒炒洋芋丝", None),
    ("异店", "二食堂大鸡腿盖饭", None),
    ("其他", "一食堂鸡排饭", None),
    ("其他", "一食堂清汤牛肉面", None),
    ("其他", "一食堂鱼丸汤", None),
    ("其他", "一食堂番茄鸡蛋汤", None),
]


def measure(book, ids, semantic):
    result = []
    elapsed = []
    for kind, text, expected in CASES:
        start = perf_counter()
        matches, warning = retrieve(book, Query(), text, date(2026, 1, 2), None, semantic=semantic)
        elapsed.append(1000 * (perf_counter() - start))
        if warning:
            raise RuntimeError("本机向量检索意外回退，请运行 scripts.check_index")
        keys = [ids[m.key] for m in matches]
        result.append(keys)
        print(kind, text, "期望", expected, "候选", keys, "语义分数",
              [round(m.similarity, 4) for m in matches if m.similarity is not None])
    for group in ("精确", "已登记别名", "别称", "异店", "其他"):
        rows = [(expected, keys) for (kind, _, expected), keys in zip(CASES, result) if kind == group]
        hits = sum(bool(keys) if expected is None else expected in keys for expected, keys in rows)
        print(group, "误提示" if rows[0][0] is None else "召回", f"{hits}/{len(rows)}")
    print(f"首次 {elapsed[0]:.1f} ms，后续中位数 {median(elapsed[1:]):.1f} ms")
    return result


def main():
    print("构造开发集，模型版本", REVISION, "最低分", MIN_SCORE, "补充上限", SEMANTIC_LIMIT)
    with TemporaryDirectory() as tmp:
        book = FoodBook(Journal(Path(tmp) / "case.db"))
        ids = {}
        for i, (name, place, method, aliases) in enumerate(DISHES):
            key = book.put(Dish(name=name, place=place, method=method, spec="标准份", aliases=aliases))
            ids[key] = i
            book.record(key, 1, Evidence(field="整份可食重", value=200, day=date(2026, 1, 1),
                                         origin=f"构造{i}"))
        try:
            print("B · 结构化")
            measure(book, ids, False)
            print("C · 混合")
            result = measure(book, ids, True)
            if any(keys for (kind, _, _), keys in zip(CASES, result) if kind == "异店"):
                raise RuntimeError("档口过滤失败")
        finally:
            index.clear()


if __name__ == "__main__":
    main()
