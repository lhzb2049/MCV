"""file_ops 技能：所有路径都被限制在沙箱目录内。

沙箱位置由 `MOSS_SANDBOX` 环境变量覆盖（测试/多环境用），默认 `memory/sandbox/`。
write / delete 属于高危动作，正常情况下会先被 HITL 拦截；这里仍然做一次越界校验，
保证即使审批被误批，也不会跑到沙箱外面。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sandbox() -> Path:
    configured = os.getenv("MOSS_SANDBOX")
    return Path(configured) if configured else ROOT / "memory" / "sandbox"


def _resolve(rel: str) -> Path:
    raw = (rel or ".").strip().replace("\\", "/")
    base = sandbox().resolve()
    target = (base / raw).resolve()
    if target != base and base not in target.parents:
        raise ValueError(f"路径越界：{raw!r} 不在沙箱 {base} 内")
    return target


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(sandbox().resolve()).as_posix()
    except ValueError:
        return path.name


def run(params: dict | None = None) -> dict:
    params = params or {}
    action = str(params.get("action") or "list").lower()
    base = sandbox()
    base.mkdir(parents=True, exist_ok=True)

    try:
        if action == "list":
            path = _resolve(str(params.get("path") or "."))
            if not path.exists():
                return {"ok": False, "action": "list", "error": "not_found", "path": _rel(path)}
            entries = []
            for item in sorted(path.iterdir()):
                entries.append(
                    {
                        "name": item.name,
                        "dir": item.is_dir(),
                        "bytes": item.stat().st_size if item.is_file() else 0,
                    }
                )
            return {
                "ok": True,
                "action": "list",
                "root": str(base),
                "path": _rel(path),
                "entries": entries,
            }

        if action == "read":
            path = _resolve(str(params.get("path") or "demo.txt"))
            if not path.is_file():
                return {"ok": False, "action": "read", "error": "not_found", "path": _rel(path)}
            text = path.read_text(encoding="utf-8", errors="replace")
            return {
                "ok": True,
                "action": "read",
                "path": _rel(path),
                "bytes": len(text.encode("utf-8")),
                "content": text[:20000],
            }

        if action == "write":
            path = _resolve(str(params.get("path") or "demo.txt"))
            content = str(params.get("content") or "")
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(content, encoding="utf-8")
            tmp.replace(path)
            return {
                "ok": True,
                "action": "write",
                "path": _rel(path),
                "bytes": len(content.encode("utf-8")),
            }

        if action == "delete":
            path = _resolve(str(params.get("path") or "demo.txt"))
            if not path.exists():
                return {"ok": False, "action": "delete", "error": "not_found", "path": _rel(path)}
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
            return {"ok": True, "action": "delete", "path": _rel(path)}

        return {"ok": False, "action": action, "error": "unknown_action"}
    except ValueError as exc:
        return {"ok": False, "action": action, "error": "path_escape", "detail": str(exc)}
