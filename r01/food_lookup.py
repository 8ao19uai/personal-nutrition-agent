"""加载试跑成分表，按中文名称和食材状态匹配。"""

import json
import unicodedata
from pathlib import Path


DATA_FILE = Path(__file__).parent / "data" / "sr_legacy_pilot.json"


def load_foods():
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


def normalize(name):
    return "".join(unicodedata.normalize("NFKC", name).casefold().split())


def find_food(foods, name, state):
    """生熟和加工状态参与匹配。存在歧义时留给报告说明。"""
    key = normalize(name)
    matches = [
        item
        for item in foods
        if item["state"] == state
        and any(normalize(alias) == key for alias in item["aliases"])
    ]
    return matches[0] if len(matches) == 1 else None
