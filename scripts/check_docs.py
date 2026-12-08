#!/usr/bin/env python3
"""文档漂移检查：链接必须存在、测试数量必须一致。

用法：python scripts/check_docs.py [--skip-tests]
退出码 1 表示发现漂移。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "docs" / "archive"
DOC_FILES = [
    ROOT / "README.md",
    ROOT / "AGENTS.md",
    *sorted((ROOT / "docs").glob("*.md")),
    *sorted(ARCHIVE.glob("*.md")),
    ROOT / "dsh-plugin" / "README.md",
]

LINK_RE = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
CODE_PATH_RE = re.compile(r"`((?:docs|core|skills|tests|agents|scripts|dsh-plugin)/[A-Za-z0-9_./*-]+\.(?:md|py|js|mjs|sh|json))`")
COUNT_RE = re.compile(r"(\d+)\+?\s*个(?:离线测试|离线用例|用例)")
SMOKE_COUNT_RE = re.compile(r"(\d+)\s*个主测试")  # test_smoke.py 方法数（与总数不同）
STALE_NAMES = ["client_smoke.mjs"]  # 已删除但仍可能被引用的文件


def referenced_paths(text: str) -> set[str]:
    refs: set[str] = set()
    for match in LINK_RE.finditer(text):
        target = match.group(1).strip()
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        if target.endswith(".png") or target.endswith(".svg"):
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
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in reversed((proc.stderr + proc.stdout).splitlines()):
        match = re.match(r"Ran (\d+) tests?", line.strip())
        if match:
            return int(match.group(1))
    return None


def _utf8_stdio() -> None:
    """Windows 控制台默认 cp936，中文输出会乱码；统一成 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def main() -> int:
    _utf8_stdio()
    problems: list[str] = []
    counts: dict[str, int] = {}
    smoke_counts: dict[str, int] = {}
    for doc in DOC_FILES:
        if not doc.exists():
            continue
        text = doc.read_text(encoding="utf-8")
        rel_doc = doc.relative_to(ROOT)
        for ref in sorted(referenced_paths(text)):
            if not path_exists(ref, doc):
                problems.append(f"{rel_doc}: 引用不存在 {ref}")
        for stale in STALE_NAMES:
            if stale in text and not (ROOT / "dsh-plugin" / "test" / stale).exists():
                problems.append(f"{rel_doc}: 引用了已删除的 {stale}")
        for match in COUNT_RE.finditer(text):
            value = int(match.group(1))
            if value >= 50:  # 只校验全量测试数量，忽略“8 个用例”这类局部描述
                counts.setdefault(rel_doc.as_posix(), set()).add(value)
        for match in SMOKE_COUNT_RE.finditer(text):
            smoke_counts.setdefault(rel_doc.as_posix(), set()).add(int(match.group(1)))

    actual = None if "--skip-tests" in sys.argv else actual_test_count()
    if actual is not None:
        for doc, values in counts.items():
            for value in values:
                if value != actual:
                    problems.append(f"{doc}: 测试数量写的是 {value}，实际 {actual}")

    # “N 个主测试”专指 tests/test_smoke.py 的方法数（总用例 = 主测试 + negative）
    smoke_file = ROOT / "tests" / "test_smoke.py"
    if smoke_counts and smoke_file.exists():
        smoke_actual = len(re.findall(r"^\s+def test_", smoke_file.read_text(encoding="utf-8"), re.M))
        for doc, values in smoke_counts.items():
            for value in values:
                if value != smoke_actual:
                    problems.append(f"{doc}: 主测试数量写的是 {value}，实际 {smoke_actual}")

    # 归档索引：每个归档文件都必须在 INDEX.md 里出现
    index = ARCHIVE / "INDEX.md"
    if ARCHIVE.is_dir():
        index_text = index.read_text(encoding="utf-8") if index.exists() else ""
        if not index.exists():
            problems.append("docs/archive/INDEX.md 不存在")
        for doc in sorted(ARCHIVE.glob("*.md")):
            if doc.name != "INDEX.md" and doc.name not in index_text:
                problems.append(f"docs/archive/INDEX.md 缺少归档条目 {doc.name}")

    if problems:
        print("文档漂移：")
        for item in problems:
            print(" -", item)
        return 1
    print(
        f"文档检查通过（{len(DOC_FILES)} 个文件，测试数量 {actual if actual is not None else '跳过'}，"
        f"主测试 {smoke_actual if smoke_counts else '未声明'}）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
