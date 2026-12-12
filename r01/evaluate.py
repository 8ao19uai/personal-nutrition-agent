"""处理两组输出，参考证据和误差计算只留在本地。"""

import json
import math
from collections import Counter
from statistics import fmean, median

from .nutrition_calc import (
    NUTRIENTS, calculate_recipe, interval, number, nutrition_values, per_100g_to_portion,
)


def string_list(value, field):
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{field} 需要填写为字符串列表")
    return value


def weight_check(portion_g, recipe):
    """装盘克数可比较。每个读数按最接近的整克记录，最多相差半克。"""
    total = recipe["ingredient_total_g"]
    if portion_g is None or total is None:
        return None
    tolerance = (len(recipe["matched"]) + len(recipe["missing"]) + 1) * 0.5
    return {
        "difference_g": total - portion_g,
        "rounding_tolerance_g": tolerance,
        "conflict": abs(total - portion_g) > tolerance,
    }


def parse_estimate(arm, raw, foods):
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("模型应返回一个 JSON 对象")
    if value.get("portion_g") is not None:
        number(value["portion_g"], "整份重量", positive=True)
    result = {
        "portion_g": value.get("portion_g"),
        "assumptions": string_list(value.get("assumptions", []), "assumptions"),
    }
    if arm == "A":
        nutrients = nutrition_values(value.get("nutrition"))
        ranges = value.get("ranges")
        if not isinstance(ranges, dict):
            raise ValueError("ranges 需要包含四项营养范围")
        return {
            **result,
            "nutrition": nutrients,
            "ranges": {key: interval(ranges.get(key), nutrients[key], key) for key in NUTRIENTS},
        }

    uncertain = string_list(value.get("uncertain_ingredients", []), "uncertain_ingredients")
    calculation = calculate_recipe(value.get("ingredients"), foods, uncertain)
    total = calculation["ingredient_total_g"]
    if not calculation["missing"] and not total:
        raise ValueError("B 组缺少可计算的食材或未知项说明")
    # 评分使用与营养计算一致的重量，同时保留模型自己给出的整份重量。
    result["reported_portion_g"] = result["portion_g"]
    result["weight_check"] = weight_check(result["portion_g"], calculation)
    if total is not None:
        result["portion_g"] = total
    return {**result, **calculation}


def make_reference(sample, foods, evidence_dir):
    measured = number(sample.get("measured_g"), "可食总重量", positive=True)
    label = sample.get("label")
    if label is not None:
        if not isinstance(label, dict):
            raise ValueError("label 字段需要填写为对象")
        if label.get("basis", "100g") != "100g":
            raise ValueError("当前只接受每 100 克标注的营养标签")
        filename = label.get("file")
        if not isinstance(filename, str) or not filename:
            raise ValueError("请填写包装营养标签照片的文件名")
        evidence = (evidence_dir / filename).resolve()
        if not evidence.is_relative_to(evidence_dir.resolve()) or not evidence.is_file():
            raise ValueError(f"找不到包装营养标签照片 {filename}")
        per_100g = dict(label)
        if label.get("kcal") is None:
            per_100g["kcal"] = number(label.get("energy_kj"), "标签能量（千焦）") / 4.184
        elif label.get("energy_kj") is not None:
            raise ValueError("千卡和千焦只需选择一个填写")
        return {
            "source": "package_label",
            "evidence": filename,
            "per_100g": nutrition_values(per_100g),
            "portion_g": measured,
            "nutrition": per_100g_to_portion(per_100g, measured),
        }

    recipe = sample.get("recipe", [])
    if not isinstance(recipe, list):
        raise ValueError("recipe 应为食材列表")
    if recipe:
        if any(isinstance(item, dict) and item.get("grams_range") is not None for item in recipe):
            raise ValueError("参考配方只填实测克重，未知填 null")
        calculation = calculate_recipe(recipe, foods)
        check = weight_check(measured, calculation)
        issues = [item["name"] + "：" + item["reason"] for item in calculation["missing"]]
        if check and check["conflict"]:
            issues.append(f"食材合计与整份称重相差 {check['difference_g']:+g} 克，请核对装盘重量")
        if any(item["match"] == "approximate" for item in calculation["matched"]):
            issues.append("参考配方含近似匹配，请核实做法")
        if not calculation["matched"]:
            issues.append("缺少已称重且非零的食材")
        return {
            "source": "weighed_only" if issues else "shared_sr_legacy",
            "portion_g": measured,
            "nutrition": None if issues else calculation["nutrition"],
            "weight_check": check,
            "issues": issues,
            "recipe": calculation,
        }
    return {"source": "weighed_only", "portion_g": measured, "nutrition": None}


def compare_cases(cases):
    """只有同一参考下两组都有预测时，才计入配对平均误差。"""
    for case in cases:
        reference = case["reference"]
        expected = {"portion_g": reference["portion_g"], **(reference["nutrition"] or {})}
        arms = [case["arms"].get(arm, {}).get("estimate") or {} for arm in ("A", "B")]
        errors = {arm: {} for arm in ("A", "B")}
        for arm, estimate in zip(("A", "B"), arms):
            actual = {"portion_g": estimate.get("portion_g"), **(estimate.get("nutrition") or {})}
            for key, target in expected.items():
                if actual.get(key) is not None:
                    errors[arm][key] = abs(actual[key] - target)
        case["absolute_error"] = errors
        case["range_checks"] = {}
        for arm, estimate in zip(("A", "B"), arms):
            ranges = estimate.get("ranges") or {}
            case["range_checks"][arm] = {
                key: {"covers_reference": low <= expected[key] <= high, "width": high - low}
                for key, (low, high) in ranges.items()
                if key in expected
            }

    return paired_metrics(cases)


def paired_metrics(cases):
    groups = {}
    for case in cases:
        errors = case["absolute_error"]
        group = groups.setdefault(case["reference"]["source"], {})
        for key in errors["A"].keys() & errors["B"].keys():
            group.setdefault(key, []).append(case)

    return {
        group: {
            key: metric_summary(pairs, key)
            for key, pairs in sorted(metrics.items())
        }
        for group, metrics in groups.items()
    }


def metric_summary(pairs, key):
    summary = {"paired_cases": len(pairs)}
    for arm in ("A", "B"):
        summary[f"{arm}_mean_absolute_error"] = fmean(
            case["absolute_error"][arm][key] for case in pairs
        )
        checks = [
            case["range_checks"][arm][key] for case in pairs
            if key in case["range_checks"][arm]
        ]
        if checks:
            summary[f"{arm}_range"] = {
                "count": len(checks),
                "coverage": fmean(item["covers_reference"] for item in checks),
                "median_width": median(item["width"] for item in checks),
            }
    return summary


def summarize_arm(cases, arm):
    """每份样本只计一次成功，重试消耗则逐次累计。"""
    outcomes = Counter()
    missing = Counter()
    matches = Counter()
    attempts = []
    conflicts = []
    for case in cases:
        result = case["arms"].get(arm, {})
        history = result.get("attempts", [])
        attempts.extend(history)
        estimate = result.get("estimate")
        if not history:
            outcomes["not_run"] += 1
        elif not estimate:
            outcomes[history[-1].get("failure_type", "interrupted")] += 1
        elif estimate["nutrition"] is None:
            outcomes["incomplete"] += 1
        else:
            outcomes["complete"] += 1
        if estimate and arm == "B":
            matches.update(item["match"] for item in estimate["matched"])
            missing.update(item["code"] for item in estimate["missing"])
            if (estimate.get("weight_check") or {}).get("conflict"):
                conflicts.append(case["id"])

    summary = {
        "planned": len(cases),
        "complete": outcomes["complete"],
        "complete_rate": outcomes["complete"] / len(cases) if cases else None,
        "outcomes": dict(outcomes),
        "requests": len(attempts),
        "elapsed_seconds": round(math.fsum(a.get("elapsed_seconds", 0) for a in attempts), 3),
        **summarize_usage(attempts),
    }
    if arm == "B":
        items = matches.total() + missing.total()
        summary.update(
            weight_conflicts=conflicts,
            matches=dict(matches),
            missing=dict(missing),
            usable_items=matches.total(),
            total_items=items,
            usable_item_rate=matches.total() / items if items else None,
        )
    return summary


def summarize_usage(attempts):
    """北京短请求按量价。缺少任一次用量或超出短请求档时不给总价。"""
    usages = []
    for attempt in attempts:
        usage = attempt.get("usage")
        if isinstance(usage, dict) and all(
            type(usage.get(field)) is int and usage[field] >= 0
            for field in ("prompt_tokens", "completion_tokens")
        ):
            usages.append(usage)
    inputs = sum(row["prompt_tokens"] for row in usages)
    outputs = sum(row["completion_tokens"] for row in usages)
    cost = None
    if usages and len(usages) == len(attempts) and max(row["prompt_tokens"] for row in usages) <= 32000:
        cost = round((inputs * 0.2 + outputs * 0.8) / 1_000_000, 9)
    return {
        "usage_count": len(usages),
        "reported_input_tokens": inputs,
        "reported_output_tokens": outputs,
        "estimated_cny": cost,
    }
