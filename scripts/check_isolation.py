#!/usr/bin/env python3
"""隔离自检：跑一组历史上会写真实 memory 的用例，确认文件内容哈希不变。

背景：verify 曾在「不新增文件」层面看起来干净，但 `memory/` 里的
experience.sqlite3 / knowledge_hits.jsonl / meta_inspection.json 等会被真实改写
（测试没传 settings_path，走了默认仓库路径）。本脚本用内容哈希兜住这类回归。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 曾经直接写默认仓库 memory/ 的用例类；新增同类端到端用例时补进这里
CLASSES = [
    "tests.test_smoke.TestMisakaNetKnowledge",
    "tests.test_smoke.TestMetaInspection",
    "tests.test_smoke.TestLearningBridge",
    "tests.test_smoke.TestCodeHealth",
    "tests.test_smoke.TestDelegationBridge",
    "tests.test_smoke.TestDelegation",
    "tests.test_smoke.TestAutoHandoff",
    "tests.test_smoke.TestUsageTelemetry",
]


def snapshot() -> dict[str, tuple[int, str]]:
    memory = ROOT / "memory"
    result: dict[str, tuple[int, str]] = {}
    if not memory.is_dir():
        return result
    for path in memory.rglob("*"):
        if path.is_file():
            result[path.relative_to(ROOT).as_posix()] = (
                path.stat().st_size,
                hashlib.md5(path.read_bytes()).hexdigest(),
            )
    return result


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def main() -> int:
    _utf8_stdio()
    before = snapshot()
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", *CLASSES, "-q"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        print("隔离自检用例本身失败：", file=sys.stderr)
        print((proc.stdout or "")[-4000:], file=sys.stderr)
        print((proc.stderr or "")[-4000:], file=sys.stderr)
        return 1

    after = snapshot()
    changed = sorted(k for k in before if k in after and before[k] != after[k])
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    if changed or added or removed:
        print("隔离失败：测试改写了真实 memory/")
        for key in changed[:20]:
            print(f" - 改写 {key}")
        for key in added[:20]:
            print(f" - 新增 {key}")
        for key in removed[:20]:
            print(f" - 删除 {key}")
        return 1

    print(f"隔离自检通过（{len(CLASSES)} 个用例类，memory/ 内容哈希未变）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
