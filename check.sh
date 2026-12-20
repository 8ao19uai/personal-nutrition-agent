#!/usr/bin/env bash
# 只使用已有环境，不启动应用、不安装依赖。首次准备方式见 README。
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
    echo "缺少 .venv，请先按 README 的「统一离线检查」准备 Python 3.12 和依赖。" >&2
    exit 2
fi

# 不继承个人模型配置、演示密钥、代理或追踪设置。PATH 供可选的 Caddy 使用。
exec env -i PATH="$PATH" LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    .venv/bin/python -B -s -m check "$@"
