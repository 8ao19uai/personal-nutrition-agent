"""营养计算只使用克数和每 100 克的营养数据。"""

import math

from .food_lookup import find_food


NUTRIENTS = ("kcal", "protein_g", "fat_g", "carbs_g")
STATES = ("raw", "cooked", "as_is")


def number(value, field, *, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{field} 需要填写有限的数字")
    if value < 0 or (positive and value == 0):
        requirement = "大于 0" if positive else "大于等于 0"
        raise ValueError(f"{field} 必须{requirement}")
    return value


def interval(value, center, field):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"{field} 需要两个数字作为下限和上限")
    low, high = (number(bound, field) for bound in value)
    if not low <= center <= high:
        raise ValueError(f"{field} 的范围需要包含估算值")
    return low, high


def nutrition_values(values):
    if not isinstance(values, dict):
        raise ValueError("营养数据需要按字段填写")
    return {key: number(values.get(key), key) for key in NUTRIENTS}


def per_100g_to_portion(values, grams):
    # 例如 150 克相当于 1.5 份「每 100 克」。
    factor = number(grams, "克数") / 100
    return {key: value * factor for key, value in nutrition_values(values).items()}


def calculate_recipe(ingredients, foods, unknowns=()):
    """保留每项命中和缺失；小计与整餐估算使用不同字段。"""
    if not isinstance(ingredients, list):
        raise ValueError("食材需要填写为列表")

    matched = []
    missing = [{"name": name, "reason": "食材或份量无法确认"} for name in unknowns]
    for item in ingredients:
        if not isinstance(item, dict):
            raise ValueError("每项食材需要名称、状态和克数")
        name, state, grams = item.get("name"), item.get("state"), item.get("grams")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("食材名称不能为空")
        if state not in (*STATES, "unknown"):
            raise ValueError(f"{name} 的状态应为 raw、cooked、as_is 或 unknown")
        if grams is not None:
            number(grams, f"{name}的克数")
        bounds = item.get("grams_range")
        if bounds is not None:
            bounds = interval(bounds, number(grams, f"{name}的克数"), f"{name}的克数范围")
        if grams == 0:
            continue
        food = find_food(foods, name, state)
        if grams is None or food is None:
            reason = "克数未知" if grams is None else "成分表无唯一匹配"
            missing.append({"name": name, "state": state, "reason": reason})
            continue
        matched.append({
            "name": name,
            "state": state,
            "grams": grams,
            "grams_range": bounds,
            "fdc_id": food["fdc_id"],
            "description": food["description"],
            "source_url": food["source_url"],
            "per_100g": food["per_100g"],
            "nutrition": per_100g_to_portion(food["per_100g"], grams),
        })

    subtotal = None
    ranges = None
    if matched:
        subtotal = {
            key: math.fsum(item["nutrition"][key] for item in matched) for key in NUTRIENTS
        }
    complete = bool(matched) and not missing
    if complete and all(item["grams_range"] is not None for item in matched):
        # 同时取各食材的低端和高端，给出在当前食材假设下的情景范围。
        ranges = {
            key: [
                math.fsum(
                    item["per_100g"][key] * item["grams_range"][endpoint] / 100
                    for item in matched
                )
                for endpoint in (0, 1)
            ]
            for key in NUTRIENTS
        }
    return {
        "nutrition": subtotal if complete else None,
        "ranges": ranges,
        "matched_subtotal": subtotal,
        "matched": matched,
        "missing": missing,
    }
