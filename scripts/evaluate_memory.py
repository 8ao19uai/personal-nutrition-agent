"""M2-04。默认用固定响应验证 A/B 流程。真实请求必须显式指定独立数据与上限。"""
import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter

import httpx
from langchain_openai import ChatOpenAI
from pydantic import Field, ValidationError, model_validator

from yican.agent import InputError, estimate
from yican.config import MODEL
from yican.journal import Journal
from yican.meals.models import Checked, Number, Positive, Text
from yican.memory import Dish, Evidence, FoodBook
from yican.recall import Query
from yican.workflow import advance, question_of, start


class Calibration(Checked):
    code: Text
    dish: Dish
    facts: list[Evidence] = Field(min_length=1)
    revoked: bool = False


class Truth(Checked):
    """仅评分使用。缺失值为 None，保留真实的 0。"""
    expected: Text | None
    portion_g: Positive | None = None
    kcal: Number | None = None
    protein_g: Number | None = None
    fat_g: Number | None = None
    carbs_g: Number | None = None
    basis: Text


class Case(Checked):
    code: Text
    day: date
    caption: Text
    query: Query
    weight: Positive | None = None
    choose: Text | None = None  # 预先固定的候选回答，留空表示跳过
    truth: Truth


class Trial(Checked):
    synthetic: bool
    calibration: list[Calibration] = Field(min_length=1)
    cases: list[Case] = Field(min_length=1)

    @model_validator(mode="after")
    def split(self):
        ids = [r.code for r in self.calibration + self.cases]
        sources = [e.origin for row in self.calibration for e in row.facts]
        if len(set(ids)) != len(ids) or set(sources).intersection(r.code for r in self.cases):
            raise ValueError("餐次编号重复或与校准凭据重叠")
        if max(e.day for row in self.calibration for e in row.facts) >= min(r.day for r in self.cases):
            raise ValueError("校准日必须全部早于留出餐")
        active = {r.code for r in self.calibration if not r.revoked}
        for case in self.cases:
            if case.truth.expected is not None and case.truth.expected not in active:
                raise ValueError("评分目标不是有效菜品")
            case.query.current(case.weight)
        return self


def seed(db, rows):
    book = FoodBook(db)
    keys = {}
    for row in rows:
        key = book.put(row.dish)
        keys[row.code] = key
        for version, fact in enumerate(row.facts, 1):
            book.record(key, version, fact, confirm=True)
        if row.revoked:
            book.delete(key, len(row.facts)+1)
    return book, keys


def fixture_response(broken):
    # 与历史和评分答案无关。两组使用相同响应，仅用于检查流程和评分公式。
    n = {"kcal": 500, "protein_g": 25, "fat_g": 16, "carbs_g": 64}
    result = dict(name="构造餐", portion_g=350, nutrition=n, assumptions=["离线固定输出"],
                  low={k: v*.8 for k, v in n.items()}, high={k: v*1.2 for k, v in n.items()},
                  question=None)
    content = "invalid" if broken else json.dumps(result)
    return httpx.Response(200, json={
        "id": "mock", "object": "chat.completion", "created": 1, "model": "offline",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                     "finish_reason": "stop"}]})


def run_one(case, group, book, keys, model):
    # 测试答案只在 score 中使用。两组均保留同一份本次输入和实称。
    row = dict(code=case.code, group=group, candidates=[], references=[], origins=[],
               questions=0, requests=0, tools=0, result={}, failure=None,
               measured=case.weight is not None or case.query.rice_grams is not None)
    lookup = {v: k for k, v in keys.items()}

    def infer(*args, **kwargs):
        row["requests"] += 1
        return estimate(*args, model=model, **kwargs)

    began = perf_counter()
    try:
        d = start(case.day, "午餐", caption=case.caption, photo=None, weight=case.weight,
                  query=case.query, book=book, estimate=infer, allow_memory=group == "B")
        if d.get("options"):
            row["questions"] += 1
            row["candidates"] = [lookup[c.key] for c in d["options"]]
            action = "choose" if case.choose in row["candidates"] else "ignore"
            d = advance(action, d, estimate=infer, book=book, choice=keys.get(case.choose, ""))["draft"]
        if question_of(d):
            row["questions"] += 1
            d = advance("skip", d)["draft"]
        meal = d["meal"]
        match = d.get("match")
        if match:
            code = lookup[match.key]
            if not row["candidates"]:
                row["candidates"] = [code]
            if match.refs:
                row["references"] = [code]
                row["origins"] = [[e.origin, e.field] for e in match.refs.values()]
        row["tools"] = int(meal.source.startswith("模型提取"))
        grams = meal.estimate.portion_g if meal.estimate else meal.label_grams
        row["result"] = dict(portion_g=grams, **meal.nutrition.model_dump())
    except InputError as exc:
        row["failure"] = str(exc)
    row["ms"] = round((perf_counter()-began)*1000, 2)
    return row


def score(cases, rows):
    targets = {c.code: c.truth for c in cases}
    summary = {}
    for r in rows:
        truth = targets[r["code"]]
        r["errors"] = {k: abs(v-getattr(truth, k)) for k, v in r["result"].items()
                       if v is not None and getattr(truth, k) is not None}
    for g in ("A", "B"):
        group = [r for r in rows if r["group"] == g]
        cited = [r for r in group if r["references"]]
        known = [r for r in group if targets[r["code"]].expected is not None]
        summary[g] = dict(
            complete=[sum(r["failure"] is None for r in group), len(group)],
            recall=[sum(targets[r["code"]].expected in r["candidates"] for r in known), len(known)],
            correct=[sum(targets[r["code"]].expected in r["references"] for r in cited), len(cited)],
            unused=len(group)-len(cited),
            wrong_ids=[r["code"] for r in cited if targets[r["code"]].expected not in r["references"]],
            questions=sum(r["questions"] for r in group), requests=sum(r["requests"] for r in group),
            completed_tools=sum(r["tools"] for r in group), mean_ms=round(mean(r["ms"] for r in group), 2))
    # 提供实称的测试餐与盲估分开。每个指标只比较双方均有有效结果的餐次。
    for measured, name in [(False,"blind"), (True,"measured")]:
        groups = {g: {r["code"]: r["errors"] for r in rows if r["group"] == g
                      and r["measured"] == measured} for g in ("A","B")}
        summary[name] = {}
        for metric in ("portion_g", "kcal", "protein_g", "fat_g", "carbs_g"):
            paired = [c.code for c in cases if all(metric in groups[g].get(c.code, {}) for g in groups)]
            summary[name][metric] = dict(n=len(paired), **{
                g: mean(groups[g][i][metric] for i in paired) if paired else None for g in groups})
    return summary


def evaluate(trial, live=False, limit=0):
    if live and "替换为" in trial.model_dump_json():
        raise ValueError("请先填写样本模板")
    if live and (trial.synthetic or 2*len(trial.cases) > limit):
        raise ValueError("实测须使用独立实物样本，并显式允许两组的请求次数")
    rows = []
    # 每一餐每一组从相同校准集单独建库。全程不触碰个人库，不将输出回写。
    for case in trial.cases:
        for group in ("A", "B"):
            with TemporaryDirectory() as folder:
                db = Journal(Path(folder)/"trial.sqlite")
                book, keys = seed(db, trial.calibration)
                if live:
                    row = run_one(case, group, book, keys, None)
                else:
                    broken = trial.synthetic and case.code == "bad-response"
                    with httpx.Client(transport=httpx.MockTransport(lambda _: fixture_response(broken))) as client:
                        model = ChatOpenAI(api_key="offline", base_url="https://mock.invalid/v1",
                                           model="offline", http_client=client, max_retries=0,
                                           use_responses_api=False)
                        row = run_one(case, group, book, keys, model)
                rows.append(row)
    return dict(mode="真实模型" if live else "固定模拟响应，不能衡量模型效果",
                synthetic=trial.synthetic, model=MODEL if live else "offline",
                cost_cny=None if live else 0, summary=score(trial.cases, rows), rows=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(__file__).with_name("m2_fixture.json"))
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--max-calls", type=int, default=0)
    args = parser.parse_args()
    data = args.data.read_bytes()
    try:
        trial = Trial.model_validate_json(data)
        report = evaluate(trial, args.live, args.max_calls)
    except ValidationError as exc:
        parser.error(str([(e["loc"], e["type"]) for e in exc.errors()]))
    except (InputError, ValueError) as exc:
        parser.error(str(exc))
    report["input_sha256"] = sha256(data).hexdigest()
    report["runner_sha256"] = sha256(Path(__file__).read_bytes()).hexdigest()
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
