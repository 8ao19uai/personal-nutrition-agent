"""先逐餐评分，再按同一组有效餐次比较。缺少独立参考的字段不打分。"""
from statistics import mean

METRICS = {"portion_g": "份量 g", "kcal": "热量 kcal", "protein_g": "蛋白质 g",
           "fat_g": "脂肪 g", "carbs_g": "碳水 g"}


def group_score(rows, targets):
    cited = [r for r in rows if r["references"]]
    known = [r for r in rows if targets[r["code"]].expected is not None]
    wrong = [r for r in cited if targets[r["code"]].expected not in r["references"]]
    absent = [r for r in rows if targets[r["code"]].expected is None]
    other = [r for r in rows if r["scenario"] == "different"]
    return dict(
        complete=[sum(r["failure"] is None for r in rows), len(rows)],
        recall=[sum(targets[r["code"]].expected in r["candidates"] for r in known), len(known)],
        correct=[len(cited)-len(wrong), len(cited)], unused=len(rows)-len(cited),
        wrong_ids=[r["code"] for r in wrong],
        different_shop=[sum(bool(r["references"]) for r in other), len(other)],
        without_history=[sum(bool(r["references"]) for r in absent), len(absent)],
        false_suggestions=[sum(bool(r["candidates"]) for r in absent), len(absent)],
        mean_ms=round(mean(r["ms"] for r in rows), 2),
        **{key: sum(r[key] for r in rows) for key in (
            "questions", "choices", "requests", "tools", "completed_tools", "semantic_queries", "fallbacks")})


def score(cases, rows):
    targets = {c.code: c.truth for c in cases}
    groups = {g: [r for r in rows if r["group"] == g] for g in "ABC" if any(r["group"] == g for r in rows)}
    for r in rows:
        truth = targets[r["code"]]
        r["errors"] = {k: abs(v-getattr(truth, k)) for k, v in r["result"].items()
                       if not r["failure"] and v is not None and getattr(truth, k) is not None}
        r["expected"] = truth.expected
    summary = {g: group_score(items, targets) for g, items in groups.items()}
    for measured, name in [(False, "blind"), (True, "measured")]:
        errors = {g: {r["code"]: r["errors"] for r in items if r["measured"] == measured}
                  for g, items in groups.items()}
        summary[name] = {}
        for metric in METRICS:
            paired = [c.code for c in cases if all(metric in group.get(c.code, {}) for group in errors.values())]
            summary[name][metric] = dict(n=len(paired), **{
                g: mean(group[i][metric] for i in paired) if paired else None for g, group in errors.items()})
    return summary


def _display(value):
    if value is None:
        return "—"
    if isinstance(value, list):
        if len(value) == 2 and all(isinstance(n, int) for n in value):
            return f"{value[0]}/{value[1]}"
        return "、".join(map(_display, value)) or "—"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value).replace("|", "／").replace("\n", " ").replace("<", "＜").replace("[", "［")


def _row(*values):
    return "| " + " | ".join(map(_display, values)) + " |"


def markdown(report):
    groups, summary = report["groups"], report["summary"]
    lines = ["# 一餐 · 记忆对照", "", report["mode"], "",
             "A 关闭记忆，B 使用结构化记忆，C 在 B 上补充本机语义检索。分数均来自本批样本。"
             "同款按预设回答，营养追问统一跳过。没有人工纠正环节。", "",
             f"语义索引预热 {_display(report['index_ms'])} ms。费用（元）"
             + ("未核实" if report["cost_cny"] is None else "0，模拟营养响应") + "。", "",
             _row("指标", *groups), _row(*["---"] * (len(groups)+1))]
    for key, title in [("complete", "完成 / 尝试"), ("recall", "候选命中 / 有历史"),
                       ("correct", "引用正确 / 已引用"), ("unused", "未引用"),
                       ("different_shop", "异店误用 / 异店"), ("without_history", "无历史误用 / 无历史"),
                       ("false_suggestions", "无历史误提示 / 无历史"), ("questions", "追问总数（含同款）"),
                       ("choices", "其中同款询问"), ("requests", "估算请求尝试"),
                       ("tools", "进入换算函数"), ("completed_tools", "换算成功"),
                       ("semantic_queries", "成功语义查询"), ("fallbacks", "检索回退"),
                       ("mean_ms", "单餐平均耗时 ms")]:
        lines.append(_row(title, *(summary[g][key] for g in groups)))
    lines += ["", "## 共同有效餐次的平均绝对误差", "",
              "每项只比较所有组均有效且有独立参考的餐次。— 表示无数据，0/0 表示没有适用餐次。", "",
              _row("输入", "指标", "配对数", *groups), _row(*["---"] * (len(groups)+3))]
    for name, title in [("blind", "盲估"), ("measured", "有用量或标签线索")]:
        for metric, label in METRICS.items():
            d = summary[name][metric]
            lines.append(_row(title, label, d["n"], *(d[g] for g in groups)))
    lines += ["", "## 逐餐核对", "", _row("餐次", "组", "应匹配", "候选", "引用", "克误差",
             "千卡误差", "追问", "ms", "失败原因"), _row(*["---"] * 10)]
    for r in report["rows"]:
        lines.append(_row(r["code"], r["group"], r["expected"], r["candidates"], r["references"],
                          r["errors"].get("portion_g"), r["errors"].get("kcal"), r["questions"],
                          r["ms"], r["failure"]))
    return "\n".join(lines) + "\n"
