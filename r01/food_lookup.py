"""加载试跑成分表，按中文名称和食材状态匹配。"""

import json
import re
import unicodedata
from pathlib import Path


DATA_FILE = Path(__file__).parent / "data" / "sr_legacy_pilot.json"


def load_foods():
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


def normalize(name):
    text = unicodedata.normalize("NFKC", name).casefold()
    return re.sub(r"[\s()（）]+", "", text)


# 这些通称不能唯一确定脂肪含量、做法或油种。
NEEDS_DETAIL = {"酸奶", "原味酸奶", "无糖酸奶", "食用油", "油", "植物油", "鸡肉", "鸡胸肉"}


def match_food(foods, name, state):
    """返回条目和匹配依据。只允许小表中明确列出的近似替代。"""
    key = normalize(name)
    if state == "unknown" or key in NEEDS_DETAIL:
        return None, "needs_detail"
    other_state = False
    for field in ("aliases", "approximate_aliases"):
        found = []
        for item in foods:
            if not any(normalize(alias) == key for alias in item.get(field, [])):
                continue
            if item["state"] == state:
                found.append(item)
            else:
                other_state = True
        if len(found) > 1:
            return None, "ambiguous"
        if found:
            return found[0], "exact" if field == "aliases" else "approximate"
    return None, "state_mismatch" if other_state else "not_in_table"


def find_food(foods, name, state):
    food, _ = match_food(foods, name, state)
    return food
