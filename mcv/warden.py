"""AT Field：把 write_scope 变成确定性的路径边界检查（fail-closed）。

宿主沙箱仍是第一道边界；本模块是交付前/门禁后的第二道确定性检查。
发现越界时返回 path_denied 并写 scope 证据，绝不修改工作区文件。
"""

from __future__ import annotations

import fnmatch
import json
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from . import claims
from .contracts import TaskContract
from .gate import _unique_evidence_path

SYSTEM_PREFIXES = (
    "evidence/",
    "blackboard/",
    "handoff/",
    "mcv/retrieval/evidence_store/",
    "mcv/retrieval/cache/",
)

# 根标记与工作区启动器属于 MCV 自身骨架，不是任务产物（AT Field 不应误判越界）。
SYSTEM_FILES = (
    ".mcv-root",
    "mcv.cmd",
    "moss.cmd",
    "bin/mcv",
    "bin/moss",
)


def _norm(path: str) -> str:
    text = str(path).replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    return text


def matches_scope(rel_path: str, scope: Iterable[str]) -> bool:
    rel = _norm(rel_path)
    for raw in scope:
        pattern = _norm(str(raw))
        if not pattern:
            continue
        if pattern in {"*", "**", "."}:
            return True
        if pattern.endswith("/"):
            if rel.startswith(pattern):
                return True
            continue
        if pattern.endswith("/**"):
            base = pattern[:-3].rstrip("/")
            if rel == base or rel.startswith(base + "/"):
                return True
        if fnmatch.fnmatchcase(rel, pattern):
            return True
    return False


def is_system_path(rel_path: str, task_id: str) -> bool:
    rel = _norm(rel_path)
    if any(rel.startswith(prefix) for prefix in SYSTEM_PREFIXES):
        return True
    if rel in SYSTEM_FILES:
        return True
    return rel == f"contracts/{task_id}.md"


def git_changed_paths(root: str | Path) -> list[str]:
    """Return working tree + untracked paths relative to root (POSIX)."""

    proc = subprocess.run(
        [
            "git",
            "-c",
            "core.quotepath=false",
            "status",
            "--porcelain",
            "--untracked-files=all",
        ],
        cwd=str(Path(root).resolve()),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        detail = (proc.stderr or "git status 失败").strip()[-500:]
        raise RuntimeError("git status 失败：{0}".format(detail))
    paths: list[str] = []
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        changed = line[3:].strip()
        if " -> " in changed:
            changed = changed.split(" -> ", 1)[1]
        changed = changed.strip('"').replace("\\", "/")
        if changed and changed not in paths:
            paths.append(changed)
    return paths


def _normalize_candidate(root: Path, raw: str | Path) -> tuple[str, bool]:
    """Return (relative posix path, inside_root)."""

    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        return candidate.resolve().relative_to(root.resolve()).as_posix(), True
    except ValueError:
        return _norm(str(raw)), False


def check_scope(
    root: str | Path,
    contract: TaskContract,
    paths: Iterable[str | Path] | None = None,
    *,
    write_evidence: bool = True,
) -> dict[str, Any]:
    root_path = Path(root).resolve()
    task_id = contract.task_id
    checked: list[str] = []
    skipped: list[str] = []
    violations: list[str] = []
    error = ""

    if paths is None:
        try:
            candidates = git_changed_paths(root_path)
        except Exception as exc:  # noqa: BLE001 - report as deterministic failure
            return {
                "ok": False,
                "error": "scope_check_unavailable",
                "reason": (
                    f"无法获取 git 变更列表：{exc}；"
                    "当前 root 可能不是 git 仓库：用 --path 显式指定路径，或先 git init"
                ),
                "task_id": task_id,
                "checked": 0,
                "skipped_system": [],
                "violations": [],
                "evidence": "",
                "allowed_scope": list(contract.write_scope),
                "read_scope_missing": [],
                "risk_hints": claims.risk_hints(contract),
            }
    else:
        candidates = [str(p) for p in paths]

    for raw in candidates:
        rel, inside = _normalize_candidate(root_path, raw)
        if not rel or rel in {".", "./"}:
            continue
        if inside and is_system_path(rel, task_id):
            if rel not in skipped:
                skipped.append(rel)
            continue
        if rel not in checked:
            checked.append(rel)
        if (not inside) or (not matches_scope(rel, contract.write_scope)):
            if rel not in violations:
                violations.append(rel)

    ok = not violations and not error
    result: dict[str, Any] = {
        "ok": ok,
        "error": "" if ok else "path_denied",
        "task_id": task_id,
        "checked": len(checked),
        "skipped_system": skipped,
        "violations": violations,
        "evidence": "",
        "allowed_scope": list(contract.write_scope),
        "read_scope_missing": claims.check_read_scope(root_path, list(contract.read_scope))["missing"],
        "risk_hints": claims.risk_hints(contract),
    }
    if violations and write_evidence:
        ev_dir = root_path / "evidence"
        ev_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = _unique_evidence_path(ev_dir, f"{task_id}", f"{stamp}-scope")
        payload = {
            "task_id": task_id,
            "kind": "scope_denial",
            "passed": False,
            "exit_code": 126,
            "error": "path_denied",
            "violations": violations,
            "checked": checked,
            "allowed_scope": list(contract.write_scope),
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result["evidence"] = path.relative_to(root_path).as_posix()
    return result


__all__ = [
    "SYSTEM_PREFIXES",
    "check_scope",
    "git_changed_paths",
    "is_system_path",
    "matches_scope",
]
