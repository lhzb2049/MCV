"""learn_tickernelz_opencode_mem —— 由 MOSS-Lite 学习闭环生成。

从 memory/learning/latest.json 读取 'tickernelz/opencode-mem' 的简报摘要（只读）。
"""

from __future__ import annotations

import json
from pathlib import Path

PROJECT = 'tickernelz/opencode-mem'


def run(params: dict | None = None) -> dict:
    root = Path(__file__).resolve().parents[1]
    path = root / "memory" / "learning" / "latest.json"
    if not path.exists():
        return {"ok": False, "error": "no_briefing"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": "bad_briefing", "detail": str(exc)}
    for item in data.get("projects") or []:
        if item.get("full_name") == PROJECT:
            return {
                "ok": True,
                "skill": "learn_tickernelz_opencode_mem",
                "data": {
                    "project": PROJECT,
                    "stars": item.get("stars"),
                    "highlight": str(item.get("readme_excerpt") or item.get("description") or "")[:400],
                    "simulated": bool(item.get("simulated")),
                },
                "read_only": True,
            }
    return {"ok": False, "error": "project_not_in_briefing"}
