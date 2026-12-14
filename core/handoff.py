"""交接层（L1）：会话会被换掉，但“我干到哪”必须留在文件里。

只做一件事：把「当前进度 / 下一步 / 卡点」写进一个**有上限**的短文件，
开场只读这一份，而不是把整段历史重新灌回上下文。

- 默认路径 `memory/handoff.md`，上限 4KB（超过直接拒绝，不静默截断）；
- 原子写（tmp + replace）；
- 与 SQLite 经验库分工：经验库记“怎么做成的”（L4），交接记“现在到哪了”（L1）。
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 4096


class HandoffStore:
    def __init__(
        self,
        root: str | Path | None = None,
        *,
        path: str | Path | None = None,
        max_bytes: int = MAX_BYTES,
    ) -> None:
        self.root = Path(root) if root else ROOT
        self.path = Path(path) if path else self.root / "memory" / "handoff.md"
        self.max_bytes = int(max_bytes)

    def _split(self, raw: str) -> tuple[dict[str, str], str]:
        if not raw.startswith("---"):
            return {}, raw.strip()
        parts = raw.split("---", 2)
        if len(parts) < 3:
            return {}, raw.strip()
        meta: dict[str, str] = {}
        for line in parts[1].splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                meta[key.strip()] = value.strip()
        return meta, parts[2].strip()

    def read(self) -> str:
        try:
            return self._split(self.path.read_text(encoding="utf-8"))[1]
        except OSError:
            return ""

    def load(self) -> dict[str, Any]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError:
            return {"meta": {}, "body": "", "exists": False}
        meta, body = self._split(raw)
        return {"meta": meta, "body": body, "exists": True}

    def write(self, text: str, *, session: str = "", status: str = "active") -> dict[str, Any]:
        body = (text or "").strip()
        # 调用方可能自带一段 `---` front-matter（例如把整份 handoff 文件内容贴回来）；
        # 若不剥掉，header + body 会叠出两段 front-matter（Eye 摘要会报 handoff_duplicate_frontmatter）。
        if body.startswith("---"):
            _, stripped = self._split(body)
            body = (stripped or "").strip()
        if not body:
            return {"ok": False, "error": "empty", "detail": "交接内容不能为空"}
        updated = datetime.now(timezone.utc).isoformat(timespec="seconds")
        meta = {"updated_at": updated, "status": status or "active"}
        if session:
            meta["session"] = session
        header = "---\n" + "\n".join(f"{key}: {value}" for key, value in meta.items()) + "\n---\n"
        content = header + body
        size = len(content.encode("utf-8"))
        if size > self.max_bytes:
            return {
                "ok": False,
                "error": "too_large",
                "detail": f"交接上限 {self.max_bytes} 字节，当前 {size} 字节；请只写进度/下一步/卡点",
            }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(content + "\n", encoding="utf-8")
        os.replace(tmp, self.path)
        return {"ok": True, "path": str(self.path), "bytes": size, "meta": meta}

    def clear(self) -> dict[str, Any]:
        try:
            self.path.unlink()
        except FileNotFoundError:
            return {"ok": True, "cleared": False}
        return {"ok": True, "cleared": True}
