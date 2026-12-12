"""处理两组输出，参考证据和误差计算只留在本地。"""

import json

from .nutrition_calc import (
    NUTRIENTS, calculate_recipe, interval, number, nutrition_values, per_100g_to_portion,
)


def string_list(value, field):
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{field} 需要填写为字符串列表")
    return value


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
    if result["portion_g"] is None and calculation["nutrition"] is not None:
        result["portion_g"] = sum(item["grams"] for item in calculation["matched"])
    return {**result, **calculation}


def make_reference(sample, foods, evidence_dir):
    measured = number(sample.get("measured_g"), "可食总重量", positive=True)
    label = sample.get("label")
    if label is not None:
        if not isinstance(label, dict):
            raise ValueError("label 字段需要填写为对象")
        filename = label.get("file")
        if not isinstance(filename, str) or not filename:
            raise ValueError("请填写包装营养标签照片的文件名")
        evidence = (evidence_dir / filename).resolve()
        if not evidence.is_relative_to(evidence_dir.resolve()) or not evidence.is_file():
            raise ValueError(f"找不到包装营养标签照片 {filename}")
        per_100g = dict(label)
        if label.get("kcal") is None:
            per_100g["kcal"] = number(label.get("energy_kj"), "标签能量（千焦）") / 4.184
        return {
            "source": "package_label",
            "evidence": filename,
            "portion_g": measured,
            "nutrition": per_100g_to_portion(per_100g, measured),
        }

    recipe = sample.get("recipe", [])
    if recipe:
        calculation = calculate_recipe(recipe, foods)
        return {
            "source": "shared_sr_legacy" if calculation["nutrition"] is not None else "weighed_only",
            "portion_g": measured,
            "nutrition": calculation["nutrition"],
            "recipe": calculation,
        }
    return {"source": "weighed_only", "portion_g": measured, "nutrition": None}


def compare_cases(cases):
    """只有同一参考下两组都有预测时，才计入配对平均误差。"""
    groups = {}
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

        group = groups.setdefault(reference["source"], {})
        for key in errors["A"].keys() & errors["B"].keys():
            group.setdefault(key, []).append([errors["A"][key], errors["B"][key]])

    return {
        group: {
            key: {
                "paired_cases": len(pairs),
                "A_mean_absolute_error": sum(pair[0] for pair in pairs) / len(pairs),
                "B_mean_absolute_error": sum(pair[1] for pair in pairs) / len(pairs),
            }
            for key, pairs in sorted(metrics.items())
        }
        for group, metrics in groups.items()
    }
