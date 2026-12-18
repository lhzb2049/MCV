#!/usr/bin/env python3
"""MCV 文档漂移检查：链接必须存在、必需的 MCV 文件存在、测试数量一致。

用法：python scripts/check_docs.py [--skip-tests]
退出码 1 表示发现漂移。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

DOC_FILES = [
    ROOT / "README.md",
    ROOT / "AGENTS.md",
    *sorted((ROOT / "docs").glob("*.md")),
    ROOT / "dsh-plugin" / "README.md",
    ROOT / "moss" / "INDEX.md",
]

REQUIRED = [
    "mcv/cli.py",
    "mcv/contracts.py",
    "mcv/gate.py",
    "mcv/board.py",
    "mcv/claims.py",
    "mcv/hostenv.py",
    "mcv/intake.py",
    "mcv/lesson_ladder.py",
    "mcv/locking.py",
    "mcv/memory.py",
    "mcv/toolbox.py",
    "mcv/rooting.py",
    "mcv/warden.py",
    "mcv/onboarding.py",
    "mcv/retrieval/retrieve.py",
    "gates/run_gate.py",
    "contracts/TEMPLATE.md",
    "blackboard/STATE.md",
    "handoff/TEMPLATE.json",
    "toolbox/INDEX.md",
    "tests/test_mcv.py",
    "tests/test_mcv_retrieval.py",
    "tests/test_mcv_onboarding.py",
    "tests/test_mcv_claims.py",
    "tests/test_mcv_hostenv.py",
    "tests/test_mcv_memory.py",
    "tests/test_mcv_rooting.py",
    "scripts/verify.py",
    "scripts/verify.sh",
    ".mcv-root",
    "assets/checklist.json",
    "assets/play_cue.ps1",
    "assets/notify.ps1",
    "assets/mcv_deploy.wav",
    "assets/voice/connect-success.mp3",
    "assets/voice/pair-success.mp3",
    "assets/voice/lesson-found.mp3",
    "assets/voice/failure-warning.mp3",
    "dsh-plugin/index.js",
    "docs/CONVENTIONS.md",
    "docs/MEMORY.md",
    "docs/ONBOARDING.md",
    "mcv/retrieval/external.py",
]

LINK_RE = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
# 只校验真实存在的源码/文档路径；contracts/T-XXX.md 等模板占位符不在内。
CODE_PATH_RE = re.compile(
    r"`((?:docs|mcv|gates|tests|scripts|dsh-plugin|moss) "
    r"/[A-Za-z0-9_./*-]+\.(?:md|py|js|mjs|sh|json|cmd|yml|yaml))`".replace(" ", "")
)
COUNT_RE = re.compile(r"(\d+)\+?\s*个(?:离线测试|离线用例|用例)")


def referenced_paths(text: str) -> set[str]:
    refs: set[str] = set()
    for match in LINK_RE.finditer(text):
        target = match.group(1).strip()
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        if target.endswith((".png", ".svg")):
            continue
        refs.add(target)
    refs.update(CODE_PATH_RE.findall(text))
    return refs


def path_exists(ref: str, doc: Path) -> bool:
    rel = ref.split("#", 1)[0].lstrip("./")
    if "*" in rel:
        return bool(list(ROOT.glob(rel)) or list(doc.parent.glob(rel)))
    return (ROOT / rel).exists() or (doc.parent / rel).exists()


def actual_test_count() -> int | None:
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in reversed((proc.stderr + proc.stdout).splitlines()):
        match = re.match(r"Ran (\d+) tests?", line.strip())
        if match:
            return int(match.group(1))
    return None


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def main() -> int:
    _utf8_stdio()
    problems: list[str] = []
    counts: dict[str, set[int]] = {}
    for rel in REQUIRED:
        if not (ROOT / rel).exists():
            problems.append(f"必需文件不存在：{rel}")
    for doc in DOC_FILES:
        if not doc.exists():
            problems.append(f"文档缺失：{doc.relative_to(ROOT).as_posix()}")
            continue
        text = doc.read_text(encoding="utf-8")
        rel_doc = doc.relative_to(ROOT)
        for ref in sorted(referenced_paths(text)):
            if not path_exists(ref, doc):
                problems.append(f"{rel_doc.as_posix()}: 引用不存在 {ref}")
        for match in COUNT_RE.finditer(text):
            value = int(match.group(1))
            if value >= 50:  # 只校验全量测试数量，忽略局部小数字
                counts.setdefault(rel_doc.as_posix(), set()).add(value)

    actual = None if "--skip-tests" in sys.argv else actual_test_count()
    if actual is not None:
        for doc, values in counts.items():
            for value in values:
                if value != actual:
                    problems.append(f"{doc}: 测试数量写的是 {value}，实际 {actual}")
    if problems:
        print("文档漂移：")
        for item in problems:
            print(" -", item)
        return 1
    print(
        f"文档检查通过（{len(DOC_FILES)} 个文件，测试数量 "
        f"{actual if actual is not None else '跳过'}）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
