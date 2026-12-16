#!/usr/bin/env bash
# MCV 一键只读自检：Python 单元测试 + dsh 插件冒烟 + 文档漂移 + 运行态隔离。
# 用法：bash scripts/verify.sh [fast]
set -u

cd "$(dirname "$0")/.." || exit 2
mode="${1:-all}"
fail=0

echo "== 1/4 Python 单元测试 =="
if python -m unittest discover -s tests; then
  :
else
  fail=1
fi

if [ "$mode" = "fast" ]; then
  exit "$fail"
fi

echo
echo "== 2/4 dsh 插件冒烟（Node） =="
if node dsh-plugin/test/tool_smoke.mjs; then
  :
else
  fail=1
fi

echo
echo "== 3/4 文档漂移检查 =="
if python scripts/check_docs.py; then
  :
else
  fail=1
fi

echo
echo "== 4/4 MCV 运行态隔离自检 =="
if python scripts/check_isolation.py; then
  :
else
  fail=1
fi

echo
if [ "$fail" -eq 0 ]; then
  echo "✅ 全部通过"
  python -m mcv celebrate verify --silent || true
else
  echo "❌ 有失败项，见上方输出"
  python -m mcv celebrate verify --failed --silent || true
fi
exit "$fail"
