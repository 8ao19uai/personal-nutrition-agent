#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
    uv venv --python 3.12 .venv
elif ! .venv/bin/python -B -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'; then
    echo "已有 .venv 未使用 Python 3.12。请先移走旧环境，再重新运行。" >&2
    exit 2
fi
if ! cmp -s requirements.txt .venv/installed.txt; then
    uv pip sync --python .venv/bin/python requirements.txt
    cp requirements.txt .venv/installed.txt
fi
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
exec .venv/bin/python -m streamlit run app.py "$@"
