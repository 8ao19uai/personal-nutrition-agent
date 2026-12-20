#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
# 本机验收专用。不要让演示版继承个人版模型配置。
export MEAL_MODE=demo
unset DASHSCOPE_API_KEY OPENAI_API_KEY
exec ./run.sh --server.address=127.0.0.1 --server.port=8502 --server.disconnectedSessionTTL=60 --client.showErrorDetails=none
