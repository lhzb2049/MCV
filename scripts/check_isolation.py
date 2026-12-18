#!/usr/bin/env python3
"""MCV 运行态隔离自检：跑全量测试前后，仓库内运行态文件哈希不变。

单独运行本脚本会自己跑一遍全量测试（兼容旧用法）；``scripts/verify.py`` 则
复用 1/4 阶段那次全量测试的快照，不重复执行测试套件。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcv.util import utf8_stdio  # noqa: E402

RUNTIME_GLOBS = [
    "evidence/**/*",
    "blackboard/tasks/**/*",
    "handoff/T-*.json",
    "memory/**/*",
    "mcv/retrieval/evidence_store/**/*",
    "mcv/retrieval/cache/**/*",
    "blackboard/STATE.md",
    "blackboard/FACTS.jsonl",
    "lessons.jsonl",
]


def snapshot() -> dict[str, tuple[int, str]]:
    result: dict[str, tuple[int, str]] = {}
    for pattern in RUNTIME_GLOBS:
        for path in ROOT.glob(pattern):
            if not path.is_file():
                continue
            result[path.relative_to(ROOT).as_posix()] = (
                path.stat().st_size,
                hashlib.md5(path.read_bytes()).hexdigest(),
            )
    return result


def compare_snapshots(
    before: dict[str, tuple[int, str]], after: dict[str, tuple[int, str]]
) -> list[str]:
    """返回面向人的差异列表；空列表表示运行态文件哈希未变。"""

    changed = sorted(key for key in before if key in after and before[key] != after[key])
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    if not (changed or added or removed):
        return []
    lines = ["隔离失败：测试改写了仓库 MCV 运行态文件"]
    for key in changed[:20]:
        lines.append(f" - 改写 {key}")
    for key in added[:20]:
        lines.append(f" - 新增 {key}")
    for key in removed[:20]:
        lines.append(f" - 删除 {key}")
    return lines


def main() -> int:
    utf8_stdio()
    before = snapshot()
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"],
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
    lines = compare_snapshots(before, snapshot())
    if lines:
        print("\n".join(lines))
        return 1
    print("MCV 隔离自检通过（全量测试，运行态文件哈希未变）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
