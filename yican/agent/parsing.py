"""区分工具结果和直接估算，核对实称重量，返回待确认的 Meal。"""
import json

from langchain_core.messages import ToolMessage

from yican.config import MODEL
from yican.meals.models import Estimate, Meal
from .errors import InputError


# 与普通估重校验沿用同一容差，避免把微小的舍入差异当成冲突。
WEIGHT_TOLERANCE_G = 0.5


def _tool_meal(messages, weight):
    answer = messages[-1]
    calls = [m for m in messages if isinstance(m, ToolMessage)]
    if len(calls) != 1 or answer.status != "success":
        raise InputError("无法完整换算这一餐，请核对用量和单位，或使用精细记录。")
    meal = Meal.model_validate_json(answer.content)
    if (weight is not None and meal.label_grams is not None
            and abs(meal.label_grams - weight) > WEIGHT_TOLERANCE_G):
        raise InputError(
            f"标签换算用了 {meal.label_grams:g} 克，与实称 {weight:g} 克不一致。"
            "未保存，请核对摄入量或改用精细记录。"
        )
    meal.source = "模型提取 · " + meal.source
    meal.notes.insert(0, "请逐项核对模型提取的数字、单位与食材。")
    return meal


def _direct_meal(answer, has_photo, weight, reply):
    raw = answer.content.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
    data = json.loads(raw)
    if isinstance(data, dict) and "error" in data:
        raise InputError("没能辨认这餐食物，请换一张清晰照片或补充菜名。")
    if isinstance(data, dict) and reply:
        data["question"] = None
    result = Estimate.model_validate(data)
    if result.question:
        options = list(dict.fromkeys(result.question.choices))
        if len(options) < 2:
            result.question = None
        else:
            result.question.choices = options
    if weight is not None:
        if result.portion_g is not None and abs(result.portion_g - weight) > WEIGHT_TOLERANCE_G:
            raise InputError("模型份量与实称总重不一致，请核对描述后重试。")
        result.portion_g = weight
    return Meal(name=result.name, nutrition=result.nutrition, estimate=result,
                source=("照片估算" if has_photo else "文字估算") + " · " + MODEL,
                notes=list(result.assumptions))


def parse_result(messages, *, has_photo, weight, question, reply) -> Meal:
    answer = messages[-1]
    try:
        if isinstance(answer, ToolMessage):
            meal = _tool_meal(messages, weight)
        else:
            meal = _direct_meal(answer, has_photo, weight, reply)
        if weight:
            meal.notes.insert(0, f"用户提供可食总重 {weight:g} 克。")
        if reply:
            meal.notes.append(f"追问 · {question}　回答 · {reply}")
        return meal
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise InputError("返回的营养值、区间或工具结果不完整，未保存。请补充描述再试。") from None
