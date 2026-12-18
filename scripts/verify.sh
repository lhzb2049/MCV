#!/usr/bin/env bash
# MCV 一键只读自检入口（跨平台实现见 scripts/verify.py；本脚本只做定位与解释器选择）。
# 用法：bash scripts/verify.sh [fast]
set -u

cd "$(dirname "$0")/.." || exit 2

PY="${MCV_PYTHON:-}"
if [ -z "$PY" ]; then
  if command -v python >/dev/null 2>&1; then
    PY=python
  elif command -v python3 >/dev/null 2>&1; then
    PY=python3
  else
    echo "找不到 python（可用 MCV_PYTHON 指定解释器）" >&2
    exit 2
  fi
fi

exec "$PY" scripts/verify.py "$@"
