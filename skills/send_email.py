"""send_email 技能：本地 mock 发件箱（不连 SMTP），用于演示高危操作的 HITL 拦截。

真实场景把 `_deliver()` 换成 smtplib / 邮件服务 API 即可，HITL 规则无需改动。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _outbox() -> Path:
    configured = os.getenv("MOSS_OUTBOX")
    return Path(configured) if configured else ROOT / "memory" / "outbox.jsonl"


def _deliver(record: dict) -> None:
    path = _outbox()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def run(params: dict | None = None) -> dict:
    params = params or {}
    to = str(params.get("to") or "").strip()
    if not to:
        return {"ok": False, "error": "missing_recipient"}

    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "to": to,
        "subject": str(params.get("subject") or "(无主题)"),
        "body": str(params.get("body") or ""),
        "transport": "mock-local-outbox",
    }
    try:
        _deliver(record)
    except OSError as exc:
        return {"ok": False, "error": "outbox_write_failed", "detail": str(exc)}

    return {"ok": True, "skill": "send_email", "queued": True, "outbox": str(_outbox()), "to": to}
