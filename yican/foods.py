"""一餐的本地食材表。精细记录与 Agent 工具使用相同的名称和生熟状态。"""
import json
from pathlib import Path
import re
import unicodedata


FOODS = json.loads((Path(__file__).parent / "data/sr_legacy.json").read_text(encoding="utf-8"))["foods"]
# 不能由通称猜测脂肪含量、油种或做法。
NEEDS_DETAIL = {"酸奶", "原味酸奶", "无糖酸奶", "食用油", "油", "植物油", "鸡肉", "鸡胸肉"}


def _key(name: str) -> str:
    normalized = unicodedata.normalize("NFKC", name).casefold()
    return re.sub(r"[\s()]+", "", normalized)


def lookup(name: str, state: str) -> tuple[dict, str]:
    """先找精确别名，再找明确允许的近似替代。仅接受唯一且状态相符的食材。"""
    key = _key(name)
    if key not in NEEDS_DETAIL:
        for field in ("aliases", "approximate_aliases"):
            matches = [
                food for food in FOODS
                if food["state"] == state and any(_key(alias) == key for alias in food.get(field, ()))
            ]
            if len(matches) == 1:
                food = matches[0]
                assumption = food["assumption"] if field == "approximate_aliases" else ""
                return food, assumption
            if matches:
                break
    raise ValueError("成分表缺项或状态不符，请改用普通估算")
