"""Eye 只读快照：把 MOSS 委派台账汇总成一份 JSON（schema: moss-eye-v1）。

定位：这是「可被拉取」的观测件，不是自动触发器。脚本不判断“什么时候该看”，
只负责在某次运行时把台账/交接的当前状态压成一份结构化快照；人类或 Lead 自己决定何时拉取、
何时在快照上附一句自己的判断（--note）。

约束：
- 对台账**只读**；唯一的写是 `--out` 指定的快照文件（原子写）；
- 不派任务、不改会话状态；不与 MOSS 台账竞争事实源——本文件是派生快照，冲突时以台账为准；
- 零第三方依赖。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = "moss-eye-v1"
TERMINAL = ("completed", "failed", "rejected", "canceled", "expired")


def _parse_time(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _iter_ledger(ledger_dir: Path):
    if not ledger_dir.is_dir():
        return
    for path in sorted(ledger_dir.glob("dlg-*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            yield path, data


def build_snapshot(
    ledger_dir: Path,
    *,
    now: datetime | None = None,
    ttl_seconds: int = 900,
    window_hours: float = 24.0,
    stale_submitted_minutes: float = 60.0,
    observer: str = "eye",
    notes: str = "",
    recommendation: str = "",
) -> dict:
    """从台账生成只读快照。`now` 可注入以便测试。"""

    now = now or datetime.now(timezone.utc)
    delegations: list[dict] = []
    anomalies: list[dict] = []

    for path, data in _iter_ledger(ledger_dir):
        status = str(data.get("status") or "submitted")
        created = _parse_time(data.get("created_at") or data.get("updated_at"))
        if created is not None and now - created > timedelta(hours=float(window_hours)):
            continue
        steps = data.get("steps") or []
        reports = data.get("reports") or []
        lease = data.get("lease_until")
        lease_dt = _parse_time(lease)
        stale = bool(status == "working" and lease_dt is not None and lease_dt < now)
        session_id = str(data.get("session_id") or path.stem)
        item = {
            "session_id": session_id,
            "parent_session": data.get("parent_session") or None,
            "task": str(data.get("task") or "")[:120],
            "status": status,
            "steps_total": len(steps),
            "steps_reported": len(reports),
            "created_at": data.get("created_at"),
            "updated_at": data.get("updated_at"),
            "lease_until": lease,
            "stale": stale,
        }
        delegations.append(item)

        if status in ("failed", "rejected"):
            anomalies.append({
                "kind": "status_failed", "severity": "alert", "ref": session_id,
                "detail": f"status={status}",
            })
        elif status == "working" and stale:
            anomalies.append({
                "kind": "lease_expired", "severity": "alert", "ref": session_id,
                "detail": f"lease_until={lease} 已过期",
            })
        elif status == "expired":
            anomalies.append({
                "kind": "session_expired", "severity": "alert", "ref": session_id,
                "detail": "会话已过期未收口",
            })
        elif status == "input_required":
            anomalies.append({
                "kind": "needs_human", "severity": "warn", "ref": session_id,
                "detail": "有 human_task 等待人类回填",
            })
        elif status == "submitted" and created is not None and now - created > timedelta(
            minutes=float(stale_submitted_minutes)
        ):
            anomalies.append({
                "kind": "submitted_stale", "severity": "warn", "ref": session_id,
                "detail": f"submitted 超过 {stale_submitted_minutes:g} 分钟未派发/未回填",
            })

    severities = {item["severity"] for item in anomalies}
    overall = "alert" if "alert" in severities else ("warn" if "warn" in severities else "ok")
    delegations.sort(key=lambda item: item.get("updated_at") or item.get("created_at") or "", reverse=True)
    return {
        "schema": SCHEMA,
        "ts": now.isoformat(timespec="seconds"),
        "ttl_seconds": int(ttl_seconds),
        "observer": observer,
        "overall": overall,
        "window_hours": float(window_hours),
        "delegations": delegations,
        "anomalies": anomalies,
        "notes": str(notes or "")[:2000],
        "recommendation": str(recommendation or "")[:500],
    }


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="生成 Eye 只读快照（moss-eye-v1）")
    parser.add_argument("--ledger-dir", default=str(Path.cwd() / "memory" / "delegation"))
    parser.add_argument("--out", default=str(Path.cwd() / "memory" / "eye" / "status.json"))
    parser.add_argument("--ttl", type=int, default=900, help="快照建议有效期（秒）")
    parser.add_argument("--window-hours", type=float, default=24.0)
    parser.add_argument("--stale-submitted-minutes", type=float, default=60.0)
    parser.add_argument("--observer", default=os.environ.get("DSH_SESSION_ID") or "eye")
    parser.add_argument("--note", default="")
    parser.add_argument("--recommendation", default="")
    parser.add_argument("--stdout", action="store_true", help="同时打印 JSON 到标准输出")
    parser.add_argument("--now", default="", help="测试用：固定当前时间（ISO8601）")
    args = parser.parse_args(argv)

    now = _parse_time(args.now) if args.now else None
    snapshot = build_snapshot(
        Path(args.ledger_dir),
        now=now,
        ttl_seconds=args.ttl,
        window_hours=args.window_hours,
        stale_submitted_minutes=args.stale_submitted_minutes,
        observer=args.observer,
        notes=args.note,
        recommendation=args.recommendation,
    )
    text = json.dumps(snapshot, ensure_ascii=False, indent=2)
    _atomic_write(Path(args.out), text + "\n")
    if args.stdout:
        print(text)
    else:
        print(
            f"eye 快照已写入 {args.out}：overall={snapshot['overall']} "
            f"delegations={len(snapshot['delegations'])} anomalies={len(snapshot['anomalies'])}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
