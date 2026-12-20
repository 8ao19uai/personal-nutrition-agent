"""一餐个人版配置。访客密钥只由 quota 读取。"""
import os
from pathlib import Path
import re


MODEL = "qwen3.7-flash-2026-07-15"
BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def read_config(path: Path = ENV_FILE) -> tuple[str, str]:
    """只读取两个百炼字段。文件中的非空值优先，缺项由环境变量补足。"""
    fields = ("DASHSCOPE_API_KEY", "DASHSCOPE_BASE_URL")
    settings = {name: os.environ.get(name, "") for name in fields}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            name = name.strip()
            if name in fields:
                settings[name] = value.strip().strip("'\"") or os.environ.get(name, "")

    url = (settings["DASHSCOPE_BASE_URL"] or BASE_URL).rstrip("/")
    # 只允许百炼北京兼容接口，避免把个人凭据发送到其他站点。
    if not re.fullmatch(
        r"https://(?:dashscope\.aliyuncs\.com|[a-zA-Z0-9-]+\.cn-beijing\.maas\.aliyuncs\.com)"
        r"/compatible-mode/v1", url,
    ):
        raise ValueError("接入地址须为百炼北京按量付费的兼容 API 地址")
    return settings["DASHSCOPE_API_KEY"], url
