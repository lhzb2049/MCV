#!/usr/bin/env python3
"""MCV 一键只读自检（跨平台）：Python 单元测试 + dsh 插件冒烟 + 文档漂移 + 运行态隔离。

用法：python scripts/verify.py [fast]

每个阶段单独捕获 stdout/stderr，再按阶段分组打印——不同阶段、不同流之间不会交错错序
（Windows 上把 unittest 的 stderr 直接汇入管道时，摘要常常跑到下一个阶段标题下面）。
退出码 0 表示全部通过。

自检结果写入 evidence/verify-last.json：它既是「展开清单第 3 步」的完成判据，
也让首检仪式（mcv onboarding）能据此一次性点亮各步彩蛋。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULT_FILE = ROOT / "evidence" / "verify-last.json"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from check_isolation import compare_snapshots, snapshot  # noqa: E402
from mcv.util import utf8_stdio  # noqa: E402


def _failed_test_ids(text: str) -> list[str]:
    """从 unittest 输出里取出失败 / 错误的用例 id（供机器可读结论使用）。"""

    ids: list[str] = []
    for match in re.finditer(r"^(?:FAIL|ERROR):\s+\S+\s+\(([^)]+)\)", text, re.M):
        test_id = match.group(1).strip()
        if test_id and test_id not in ids:
            ids.append(test_id)
    return ids


def _print_summary(
    passed: bool,
    tests: int,
    stages: list[dict[str, object]],
    failed_tests: list[str],
) -> None:
    """打印一行机器可读的门禁结论：``MCV-VERIFY result=... tests=... stages=...``。

    CI 把它写进步骤名，这样在没有仓库日志权限时也能从公开 API 直接读到结论。
    """

    stage_text = ",".join(
        "{0}:{1}".format(item["stage"], "ok" if item["exit_code"] == 0 else "failed")
        for item in stages
    )
    parts = [
        "MCV-VERIFY",
        "result={0}".format("ok" if passed else "failed"),
        "tests={0}".format(tests),
        "stages={0}".format(stage_text),
    ]
    if failed_tests:
        parts.append("failed_ids={0}".format(",".join(failed_tests)))
    print(" ".join(parts), flush=True)


def _stage(label: str, cmd: list[str]) -> tuple[int, str]:
    """跑一个阶段并按阶段分组输出；返回（退出码，合并后的输出）。"""

    print("== {0} ==".format(label), flush=True)
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    except FileNotFoundError as exc:
        print("-- FAIL: {0} — 找不到可执行文件 {1}（{2}）".format(label, cmd[0], exc), flush=True)
        print("", flush=True)
        return 127, ""
    out = (proc.stdout or "").rstrip()
    err = (proc.stderr or "").rstrip()
    if out:
        print(out, flush=True)
    if err:
        print(err, flush=True)
    if proc.returncode == 0:
        print("-- PASS: {0}".format(label), flush=True)
    else:
        print("-- FAIL: {0} (exit {1})".format(label, proc.returncode), flush=True)
    print("", flush=True)
    return proc.returncode, (out + "\n" + err)


def _write_result(passed: bool, tests: int, stages: list[dict[str, object]]) -> None:
    """把自检结果落盘（展开清单第 3 步的完成判据）。"""

    payload = {
        "passed": bool(passed),
        "tests": int(tests),
        "stages": stages,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    try:
        RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
        RESULT_FILE.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        pass


def _onboarding(failed: bool) -> None:
    """首检即任务：首次达成的步骤各点一次彩蛋（已点过不再重复）。"""

    cmd = [sys.executable, "-m", "mcv", "onboarding", "--silent"]
    if failed:
        cmd = [sys.executable, "-m", "mcv", "onboarding", "celebrate", "verify", "--failed", "--silent"]
    try:
        subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
    except OSError:
        pass


def main() -> int:
    utf8_stdio()
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    fail = 0
    stages: list[dict[str, object]] = []
    tests = 0

    before = snapshot()
    code, text = _stage(
        "1/4 Python 单元测试", [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
    )
    after = snapshot()
    unit_code = code
    if code != 0:
        fail = 1
    stages.append({"stage": "unittest", "exit_code": code})
    match = re.search(r"Ran (\d+) tests?", text)
    if match:
        tests = int(match.group(1))
    failed_tests = _failed_test_ids(text)

    if mode == "fast":
        _write_result(fail == 0, tests, stages)
        _print_summary(fail == 0, tests, stages, failed_tests)
        return fail

    node = shutil.which("node")
    if not (ROOT / "dsh-plugin").is_dir():
        # 插件是可选件：没装 dsh-plugin/ 的精简安装不该被硬门禁卡住。
        print("== 2/4 dsh 插件冒烟（Node） ==", flush=True)
        print("-- SKIP: 仓库内没有 dsh-plugin/（插件是可选件）", flush=True)
        print("", flush=True)
        code = 0
    elif not node:
        print("== 2/4 dsh 插件冒烟（Node） ==", flush=True)
        print("-- FAIL: 找不到 node（插件冒烟需要 Node 20+）", flush=True)
        print("", flush=True)
        fail = 1
        code = 127
    else:
        code, _ = _stage("2/4 dsh 插件冒烟（Node）", [node, "dsh-plugin/test/tool_smoke.mjs"])
        if code != 0:
            fail = 1
    stages.append({"stage": "plugin_smoke", "exit_code": code})

    code, _ = _stage("3/4 文档漂移检查", [sys.executable, "scripts/check_docs.py"])
    if code != 0:
        fail = 1
    stages.append({"stage": "docs", "exit_code": code})

    # 隔离自检复用 1/4 阶段快照，不再重跑全量测试；独立运行 check_isolation.py 仍会自跑一遍。
    print("== 4/4 MCV 运行态隔离自检 ==", flush=True)
    if unit_code != 0:
        print("隔离自检用例本身失败：1/4 单元测试未通过，无法判定运行态隔离", flush=True)
        code = 1
    else:
        problems = compare_snapshots(before, after)
        if problems:
            for line in problems:
                print(line, flush=True)
            code = 1
        else:
            print("MCV 隔离自检通过（全量测试，运行态文件哈希未变）", flush=True)
            code = 0
    print(
        "-- PASS: {0}".format("4/4 MCV 运行态隔离自检")
        if code == 0
        else "-- FAIL: {0} (exit {1})".format("4/4 MCV 运行态隔离自检", code),
        flush=True,
    )
    print("", flush=True)
    if code != 0:
        fail = 1
    stages.append({"stage": "isolation", "exit_code": code})

    if fail == 0:
        print("✅ 全部通过", flush=True)
    else:
        print("❌ 有失败项，见上方输出", flush=True)
    _write_result(fail == 0, tests, stages)
    _print_summary(fail == 0, tests, stages, failed_tests)
    _onboarding(fail != 0)
    return fail


if __name__ == "__main__":
    raise SystemExit(main())
