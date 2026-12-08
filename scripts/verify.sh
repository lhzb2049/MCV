#!/usr/bin/env bash
# 一键只读自检：Python 单元测试 + dsh 插件冒烟。
# 不写业务文件（测试全部落在系统临时目录），可反复运行。
#
#   bash scripts/verify.sh          # 全量
#   bash scripts/verify.sh fast     # 只跑 Python 单测
set -u

cd "$(dirname "$0")/.." || exit 2
mode="${1:-all}"
fail=0

echo "== 1/3 Python 单元测试 =="
if python -m unittest discover -s tests; then
  :
else
  fail=1
fi

if [ "$mode" = "fast" ]; then
  exit "$fail"
fi

echo
echo "== 2/3 dsh 插件冒烟（Node） =="
if node dsh-plugin/test/tool_smoke.mjs; then
  :
else
  fail=1
fi

echo
echo "== 3/3 文档漂移检查 =="
if python scripts/check_docs.py; then
  :
else
  fail=1
fi

echo
if [ "$fail" -eq 0 ]; then
  echo "✅ 全部通过"
else
  echo "❌ 有失败项，见上方输出"
fi
exit "$fail"
