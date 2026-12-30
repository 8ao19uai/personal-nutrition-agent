"""仅开放只读换算，工具参数由 Pydantic 校验。"""
import re

from langchain.tools import tool

from yican.trace import event
from yican.meals.calculations import from_label, from_recipe
from yican.meals.models import Label, Recipe


def _calculate(function, data):
    # 只有通过 LangChain 的参数校验才会进入函数体。
    event("calculate")
    try:
        output = function(data).model_dump_json()
    except Exception:
        event("calculation_error")
        raise
    event("calculated")
    return output


@tool(return_direct=True)
def label_calc(label: Label) -> str:
    """仅当用户明确给出完整同款营养标签与同单位摄入量时换算，禁止猜测标签值。"""
    return _calculate(from_label, label)


@tool(return_direct=True)
def recipe_calc(recipe: Recipe) -> str:
    """按用户提供的完整配方和各项可食克重查表计算。状态 raw 生、cooked 熟、as_is 成品或油。禁止视觉猜重后调用。"""
    return _calculate(from_recipe, recipe)


def available_tools(text):
    """照片不能证明用量。只在文字有数量证据时开放相应的只读工具。"""
    tools = []
    if re.search(r"\d", text) and re.search(r"标签|千卡|千焦|kcal|kJ", text, re.I):
        tools.append(label_calc)
    weights = re.findall(r"\d+(?:\.\d+)?\s*(?:克|g)", text, re.I)
    if weights and (len(weights) >= 2 or "配方" in text) and not tools:
        tools.append(recipe_calc)
    return tools
