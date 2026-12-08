"""代码健康度扫描（Phase 5+）：语法检查 + 顶层导入可解析性。

只读：不导入、不执行被扫描的模块，只用 `ast` 与 `importlib.util.find_spec`。
用于 Meta-Agent 的主动巡检与自愈建议（`moss --heal`）。
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path
from typing import Any

SCAN_DIRS = ("core", "skills", "adapters")
PROJECT_PREFIXES = {"core", "skills", "adapters", "tests", "tools", "agents", "dsh_plugin"}


def _available(name: str) -> bool:
    if not name or name.startswith("_") or name in PROJECT_PREFIXES:
        return True
    if name in getattr(sys, "stdlib_module_names", set()):
        return True
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _top_level_imports(tree: ast.AST) -> list[str]:
    names: list[str] = []
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.Import):
            names.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                continue  # 相对导入属于项目内部
            if node.module:
                names.append(node.module.split(".")[0])
    return names


def scan_code_health(root: str | Path) -> dict[str, Any]:
    root_path = Path(root)
    scanned = 0
    syntax_errors: list[dict[str, Any]] = []
    missing_imports: list[dict[str, Any]] = []

    for dirname in SCAN_DIRS:
        directory = root_path / dirname
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.py")):
            scanned += 1
            rel = path.relative_to(root_path).as_posix()
            try:
                source = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                syntax_errors.append({"file": rel, "line": 0, "message": f"读取失败：{exc}"})
                continue
            try:
                tree = ast.parse(source, filename=rel)
            except SyntaxError as exc:
                syntax_errors.append(
                    {"file": rel, "line": int(exc.lineno or 0), "message": str(exc.msg or exc)}
                )
                continue

            seen: set[str] = set()
            for module in _top_level_imports(tree):
                if module in seen:
                    continue
                seen.add(module)
                if not _available(module):
                    missing_imports.append({"file": rel, "module": module})

    return {
        "ok": not syntax_errors and not missing_imports,
        "root": str(root_path),
        "scanned": scanned,
        "syntax_errors": syntax_errors,
        "missing_imports": missing_imports,
    }
