"""百炼请求只接收照片和普通描述，称重与标签留在本地。"""

import base64
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


MODEL = "qwen3.7-flash-2026-07-15"
BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
REQUEST_SETTINGS = {
    "enable_thinking": False,
    "temperature": 0,
    "max_completion_tokens": 1000,
}
IMAGE_MAX_PIXELS = 1024 * 1024
COMMON_PROMPT = (
    "请估算照片里这份可食食物。使用千卡和克，说明重要假设。"
    "不要问用户，也不要根据图片编造称重数据。请只输出一个 JSON 对象。"
)
PROMPTS = {
    "A": (
        COMMON_PROMPT
        + '字段为 portion_g（整份估算克重，可为 null）、assumptions（字符串数组）、'
        'nutrition（对象，字段 kcal、protein_g、fat_g、carbs_g）、'
        'ranges（相同四个字段，每个值为 [下限, 上限]，范围包含估算值）。'
        '直接给出营养估算值。'
    ),
    "B": (
        COMMON_PROMPT
        + '字段为 portion_g（整份估算克重，可为 null）、assumptions（字符串数组）、'
        'ingredients（数组，每项含 name、state、grams、grams_range）。'
        'name 使用中文常用名，保留有依据的做法与品种。按装盘可食状态估计各项，'
        '使各项克数合计与整份估重一致，不重复计入配料。'
        'state 选 raw（生）、cooked（熟）、as_is（成品或油）、unknown（状态不明）。'
        'grams 为该食材的估计克重，grams_range 为 [下限, 上限]。'
        '无法估计的克数或范围写 null。若点估计为零但上限为正，保留该范围。'
        'uncertain_ingredients 是字符串数组，只列出未纳入 ingredients 且可能显著影响结果的成分。'
        '无需计算营养值。'
    ),
}


class ModelError(Exception):
    def __init__(self, message, *, retryable=False):
        super().__init__(message)
        self.retryable = retryable


def validate_base_url(base_url):
    if not re.fullmatch(
        r"https://(?:dashscope\.aliyuncs\.com|[a-zA-Z0-9-]+\.cn-beijing\.maas\.aliyuncs\.com)"
        r"/compatible-mode/v1",
        base_url,
    ):
        raise ValueError("接入地址须为百炼北京按量付费的兼容 API 地址")
    return base_url


def make_payload(arm, photo, caption):
    mime = "image/png" if photo.suffix.lower() == ".png" else "image/jpeg"
    encoded = base64.b64encode(photo.read_bytes()).decode("ascii")
    return {
        "model": MODEL,
        **REQUEST_SETTINGS,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": PROMPTS[arm]},
            {"role": "user", "content": [
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{encoded}"},
                    "max_pixels": IMAGE_MAX_PIXELS,
                },
                {"type": "text", "text": caption or "请估算照片中的这一份食物。"},
            ]},
        ],
    }


def request_estimate(arm, photo, caption, api_key, base_url):
    request = Request(
        f"{validate_base_url(base_url)}/chat/completions",
        data=json.dumps(make_payload(arm, photo, caption), ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=45) as response:
            payload = json.load(response)
    except HTTPError as exc:
        retryable = exc.code in (408, 429) or 500 <= exc.code < 600
        raise ModelError(f"百炼返回 HTTP {exc.code}", retryable=retryable) from None
    except (URLError, TimeoutError) as exc:
        raise ModelError(f"百炼连接失败（{type(exc).__name__}）", retryable=True) from None
    except (ValueError, UnicodeError):
        raise ModelError("百炼返回无法解码的响应", retryable=True) from None

    try:
        raw = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ModelError("百炼响应缺少内容", retryable=True) from None
    return {"raw": raw, "usage": payload.get("usage"), "reported_model": payload.get("model")}
