#!/usr/bin/env bash
# 一键只读自检：Python 单元测试 + dsh 插件冒烟 + 文档/技能漂移 + 隔离自检。
# 不改写仓库文件（临时数据落在系统临时目录；memory/ 内容哈希前后不变），可反复运行。
#
#   bash scripts/verify.sh          # 全量
#   bash scripts/verify.sh fast     # 只跑 Python 单测
set -u

cd "$(dirname "$0")/.." || exit 2
mode="${1:-all}"
fail=0

echo "== 1/4 Python 单元测试 =="
temp_before=$(python -c "import glob,os,tempfile;print(len(glob.glob(os.path.join(tempfile.gettempdir(),'moss-test-*'))))")
if python -m unittest discover -s tests; then
  :
else
  fail=1
fi
temp_after=$(python -c "import glob,os,tempfile;print(len(glob.glob(os.path.join(tempfile.gettempdir(),'moss-test-*'))))")
if [ "${temp_after:-0}" -gt "${temp_before:-0}" ]; then
  echo "临时目录泄漏：moss-test-* ${temp_before} -> ${temp_after}" >&2
  fail=1
else
  echo "临时目录自清：moss-test-* ${temp_before} -> ${temp_after}"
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
echo "== 3/4 文档与技能检查 =="
if python scripts/check_docs.py; then
  :
else
  fail=1
fi
if python scripts/check_skills.py; then
  :
else
  fail=1
fi

echo
echo "== 4/4 隔离自检（memory 内容哈希） =="
if python scripts/check_isolation.py; then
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
