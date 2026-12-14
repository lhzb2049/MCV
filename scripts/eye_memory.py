"""Eye 的记忆与经验摘要（只读）：生成 moss-eye-memory-v1 快照。

定位：与 eye_status.py 一样是「可被拉取」的观测件——不规定何时运行。
数据来源全部只读：`memory/experience.sqlite3`（以 SQLite ro URI 打开）、
`memory/delegation/`、`memory/knowledge_hits.jsonl`、`memory/handoff.md`。
输出：`memory/eye/memory-digest.json`（Eye 可在 notes/recommendation 写自己的判断）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = "moss-eye-memory-v1"
HANDOFF_MAX_BYTES = 4096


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


def _ro(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "select count(*) from sqlite_master where type='table' and name=?", (name,)
    ).fetchone()
    return bool(row and row[0])


def _handoff_digest(path: Path, now: datetime) -> tuple[dict, list[dict]]:
    anomalies: list[dict] = []
    if not path.is_file():
        anomalies.append({"kind": "handoff_missing", "severity": "warn", "ref": str(path), "detail": "交接文件不存在"})
        return {"exists": False, "bytes": 0, "front_matter_blocks": 0, "updated_at": None}, anomalies
    raw = path.read_bytes()
    text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
    fence_lines = [line.strip() for line in text.splitlines() if line.strip() == "---"]
    blocks = len(fence_lines) // 2 if fence_lines and fence_lines[0] == "---" else 0
    if len(fence_lines) >= 4:
        anomalies.append({
            "kind": "handoff_duplicate_frontmatter", "severity": "warn", "ref": str(path),
            "detail": f"发现 {len(fence_lines)} 条 --- 分界（>2），疑似写入时叠了两段 front-matter",
        })
    if len(raw) > HANDOFF_MAX_BYTES:
        anomalies.append({
            "kind": "handoff_too_large", "severity": "warn", "ref": str(path),
            "detail": f"{len(raw)} 字节超过 {HANDOFF_MAX_BYTES} 字节上限",
        })
    updated = None
    match = re.search(r"^updated_at:\s*(.+)$", text, re.M)
    if match:
        updated = match.group(1).strip()
        dt = _parse_time(updated)
        if dt is not None and now - dt > timedelta(days=7):
            anomalies.append({
                "kind": "handoff_stale", "severity": "warn", "ref": str(path),
                "detail": f"updated_at={updated} 超过 7 天",
            })
    return {
        "exists": True, "bytes": len(raw), "front_matter_blocks": blocks, "updated_at": updated,
    }, anomalies


def build_memory_digest(
    *,
    memory_db: Path,
    ledger_dir: Path,
    handoff_path: Path,
    knowledge_hits: Path,
    now: datetime | None = None,
    limit: int = 10,
    recent_days: int = 7,
    observer: str = "eye",
    notes: str = "",
    recommendation: str = "",
) -> dict:
    now = now or datetime.now(timezone.utc)
    anomalies: list[dict] = []
    digest: dict = {
        "schema": SCHEMA,
        "ts": now.isoformat(timespec="seconds"),
        "observer": observer,
        "memory_db": str(memory_db),
    }

    experiences: dict = {"total": 0, "by_layer": {}, "latest": None, "recent": []}
    usage: dict = {"events": 0, "prompt_tokens": 0, "completion_tokens": 0, "by_kind": {}, "by_status": {}, "recent": {"days": recent_days, "events": 0, "prompt_tokens": 0, "completion_tokens": 0}}
    run_metrics: dict = {"total": 0, "by_status": {}}

    if memory_db.is_file():
        try:
            conn = _ro(memory_db)
        except sqlite3.Error as exc:
            anomalies.append({"kind": "memory_db_unreadable", "severity": "alert", "ref": str(memory_db), "detail": str(exc)})
        else:
            try:
                if _table_exists(conn, "experiences"):
                    experiences["total"] = int(conn.execute("select count(*) from experiences").fetchone()[0])
                    experiences["by_layer"] = {
                        str(r[0] or "?"): int(r[1])
                        for r in conn.execute("select layer, count(*) from experiences group by layer order by layer")
                    }
                    row = conn.execute("select max(timestamp) from experiences").fetchone()
                    experiences["latest"] = row[0] if row else None
                    experiences["recent"] = [
                        {
                            "id": r["id"],
                            "task_summary": str(r["task_summary"] or "")[:120],
                            "successful_sop": str(r["successful_sop"] or "")[:200],
                            "layer": r["layer"],
                            "timestamp": r["timestamp"],
                        }
                        for r in conn.execute("select * from experiences order by id desc limit ?", (int(limit),))
                    ]
                if _table_exists(conn, "usage_events"):
                    usage["events"] = int(conn.execute("select count(*) from usage_events").fetchone()[0])
                    row = conn.execute("select coalesce(sum(prompt_tokens),0), coalesce(sum(completion_tokens),0) from usage_events").fetchone()
                    usage["prompt_tokens"], usage["completion_tokens"] = int(row[0]), int(row[1])
                    usage["by_kind"] = {
                        str(r[0] or "?"): int(r[1])
                        for r in conn.execute("select kind, count(*) from usage_events group by kind")
                    }
                    usage["by_status"] = {
                        str(r[0] or "?"): int(r[1])
                        for r in conn.execute("select status, count(*) from usage_events group by status")
                    }
                    since = (now - timedelta(days=int(recent_days))).isoformat(timespec="seconds")
                    row = conn.execute(
                        "select count(*), coalesce(sum(prompt_tokens),0), coalesce(sum(completion_tokens),0) "
                        "from usage_events where timestamp >= ?", (since,),
                    ).fetchone()
                    usage["recent"] = {
                        "days": int(recent_days), "events": int(row[0]),
                        "prompt_tokens": int(row[1]), "completion_tokens": int(row[2]),
                    }
                if _table_exists(conn, "run_metrics"):
                    run_metrics["total"] = int(conn.execute("select count(*) from run_metrics").fetchone()[0])
                    run_metrics["by_status"] = {
                        str(r[0] or "?"): int(r[1])
                        for r in conn.execute("select status, count(*) from run_metrics group by status")
                    }
            except sqlite3.Error as exc:
                anomalies.append({"kind": "memory_db_query_failed", "severity": "warn", "ref": str(memory_db), "detail": str(exc)})
            finally:
                conn.close()
    else:
        anomalies.append({"kind": "memory_db_missing", "severity": "warn", "ref": str(memory_db), "detail": "经验库不存在"})

    delegations = {"total": 0, "by_status": {}}
    if ledger_dir.is_dir():
        counts: dict[str, int] = {}
        for path in ledger_dir.glob("dlg-*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            status = str(data.get("status") or "submitted") if isinstance(data, dict) else "submitted"
            counts[status] = counts.get(status, 0) + 1
        delegations = {"total": sum(counts.values()), "by_status": dict(sorted(counts.items()))}

    knowledge = {"hits_lines": 0, "unique_ids": 0, "last_at": None}
    if knowledge_hits.is_file():
        lines = [line for line in knowledge_hits.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
        ids: set[str] = set()
        last_at = None
        for line in lines:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                for item in obj.get("ids") or []:
                    ids.add(str(item))
                if obj.get("at"):
                    last_at = str(obj.get("at"))
        knowledge = {"hits_lines": len(lines), "unique_ids": len(ids), "last_at": last_at}

    handoff, handoff_anoms = _handoff_digest(handoff_path, now)
    anomalies.extend(handoff_anoms)

    digest.update({
        "experiences": experiences,
        "usage": usage,
        "run_metrics": run_metrics,
        "delegations": delegations,
        "knowledge": knowledge,
        "handoff": handoff,
        "anomalies": anomalies,
        "notes": str(notes or "")[:2000],
        "recommendation": str(recommendation or "")[:500],
    })
    return digest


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
    cwd = Path.cwd()
    parser = argparse.ArgumentParser(description="生成 Eye 记忆与经验摘要（moss-eye-memory-v1，只读）")
    parser.add_argument("--memory-db", default=str(cwd / "memory" / "experience.sqlite3"))
    parser.add_argument("--ledger-dir", default=str(cwd / "memory" / "delegation"))
    parser.add_argument("--handoff", default=str(cwd / "memory" / "handoff.md"))
    parser.add_argument("--knowledge-hits", default=str(cwd / "memory" / "knowledge_hits.jsonl"))
    parser.add_argument("--out", default=str(cwd / "memory" / "eye" / "memory-digest.json"))
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--recent-days", type=int, default=7)
    parser.add_argument("--observer", default=os.environ.get("DSH_SESSION_ID") or "eye")
    parser.add_argument("--note", default="")
    parser.add_argument("--recommendation", default="")
    parser.add_argument("--stdout", action="store_true")
    parser.add_argument("--now", default="")
    args = parser.parse_args(argv)

    digest = build_memory_digest(
        memory_db=Path(args.memory_db),
        ledger_dir=Path(args.ledger_dir),
        handoff_path=Path(args.handoff),
        knowledge_hits=Path(args.knowledge_hits),
        now=_parse_time(args.now) if args.now else None,
        limit=args.limit,
        recent_days=args.recent_days,
        observer=args.observer,
        notes=args.note,
        recommendation=args.recommendation,
    )
    text = json.dumps(digest, ensure_ascii=False, indent=2)
    _atomic_write(Path(args.out), text + "\n")
    if args.stdout:
        print(text)
    else:
        print(
            f"eye 记忆摘要已写入 {args.out}：experiences={digest['experiences']['total']} "
            f"usage={digest['usage']['events']} delegations={digest['delegations']['total']} "
            f"anomalies={len(digest['anomalies'])}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
