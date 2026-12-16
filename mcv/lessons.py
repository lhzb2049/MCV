"""lessons.jsonl：一行一条、只追加的轻量经验。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .board import now_iso


class LessonError(ValueError):
    code = "lesson_error"


class LessonStore:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.path = self.root / "lessons.jsonl"

    def entries(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        if not self.path.is_file():
            return rows
        for index, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                entry = dict(entry)
                entry.setdefault("line", index)
                rows.append(entry)
        return rows

    def add(
        self,
        *,
        gate: str,
        result: str,
        cause: str = "",
        fix: str = "",
        scope: str = "",
        lesson_type: str = "lesson",
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        gate = " ".join(str(gate).splitlines()).strip()
        result = str(result).strip().lower()
        cause = " ".join(str(cause).splitlines()).strip()
        fix = " ".join(str(fix).splitlines()).strip()
        if not gate:
            raise LessonError("lesson.gate 不能为空")
        if result not in {"pass", "fail", "sop"}:
            raise LessonError("lesson.result 必须是 pass / fail / sop")
        if not cause and not fix:
            raise LessonError("lesson 至少需要 cause 或 fix 之一（一句话，不存聊天全文）")
        entry: dict[str, Any] = {
            "type": lesson_type or "lesson",
            "gate": gate,
            "result": result,
            "cause": cause,
            "fix": fix,
            "scope": " ".join(str(scope).splitlines()).strip(),
            "ts": now_iso(),
        }
        if tags:
            entry["tags"] = [str(tag).strip() for tag in tags if str(tag).strip()]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        needs_newline = False
        if self.path.is_file() and self.path.stat().st_size > 0:
            with self.path.open("rb") as handle:
                handle.seek(-1, os.SEEK_END)
                needs_newline = handle.read(1) not in {b"\n", b"\r"}
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            if needs_newline:
                handle.write("\n")
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry


__all__ = ["LessonError", "LessonStore"]
