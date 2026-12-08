#!/usr/bin/env python3
"""MOSS 的「外部大脑」轻命令：平时只用 MisakaNet 检索与记忆，不启动多 Agent 编排。

    python scripts/moss_brain.py knowledge [关键词] [--domain D] [--limit N]
    python scripts/moss_brain.py recall <关键词> [--k N]
    python scripts/moss_brain.py remember --task "..." --sop "..." [--layer L1] [--meta-json '{...}']
    python scripts/moss_brain.py stats
    python scripts/moss_brain.py handoff [--write TEXT|@文件] [--clear]

安装为 DSH skill 后，复杂任务才走 `moss(delegate=true)`；日常用本脚本即可。
`MOSS_HOME` 可指向仓库根目录（默认取脚本上一级）；`MOSS_MEMORY_DIR` 可覆盖 memory 根。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(os.getenv("MOSS_HOME") or Path(__file__).resolve().parents[1])
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def _settings() -> dict:
    try:
        return json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _memory_dir() -> Path:
    env = os.getenv("MOSS_MEMORY_DIR")
    if env:
        return Path(env)
    rel = str(((_settings().get("paths") or {}).get("memory")) or "memory")
    base = Path(rel)
    return base if base.is_absolute() else ROOT / base


def _db_path() -> Path:
    env = os.getenv("MOSS_MEMORY_DB")
    if env:
        return Path(env)
    rel = str(((_settings().get("paths") or {}).get("experience_db")) or "memory/experience.sqlite3")
    base = Path(rel)
    return base if base.is_absolute() else ROOT / base


def _knowledge(args) -> int:
    from core.knowledge import KnowledgeBase, KnowledgeError

    try:
        kb = KnowledgeBase(memory_dir=_memory_dir())
    except KnowledgeError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1
    keyword = (args.keyword or "").strip()
    hits = kb.search(keyword, domain=args.domain, limit=args.limit)
    if not keyword and not hits:
        print("（快照为空）")
        return 0
    if keyword:
        kb.record_hits(keyword, hits, source="brain")
    for entry in hits:
        print(f"- [{entry.status}] {entry.id}: {entry.title}")
        if args.detail:
            print(f"  触发：{entry.trigger}")
            print(f"  修复：{entry.fix}")
            print(f"  落地：{', '.join(entry.where) or '（无）'}")
    print(f"\n共 {len(hits)} 条（来源：{kb.path.name}）")
    return 0


def _recall(args) -> int:
    from core.memory import MemoryStore

    store = MemoryStore(_db_path())
    rows = store.recall(args.keyword, k=args.k)
    for row in rows:
        print(f"- [{row.get('layer', 'L4')}] {row.get('task_summary', '')}")
        print(f"  SOP：{str(row.get('successful_sop', ''))[:300]}")
    print(f"\n共 {len(rows)} 条（{_db_path()}）")
    return 0


def _remember(args) -> int:
    from core.memory import MemoryStore

    meta: dict = {}
    if args.meta_json:
        try:
            meta = json.loads(args.meta_json)
        except json.JSONDecodeError as exc:
            print(f"[错误] meta-json 不是合法 JSON：{exc}", file=sys.stderr)
            return 1
    store = MemoryStore(_db_path())
    experience_id = store.save_experience(
        task_summary=args.task,
        successful_sop=args.sop,
        metadata=meta or None,
        layer=args.layer,
    )
    print(json.dumps({"ok": True, "experience_id": experience_id, "layer": args.layer}, ensure_ascii=False))
    return 0


def _stats(args) -> int:
    from core.memory import MemoryStore

    store = MemoryStore(_db_path())
    print(json.dumps({"memory": store.stats(), "db": str(_db_path()), "memory_dir": str(_memory_dir())},
                     ensure_ascii=False, indent=2))
    return 0


def _handoff(args) -> int:
    from core.handoff import HandoffStore

    store = HandoffStore(ROOT, path=_memory_dir() / "handoff.md")
    if args.clear:
        print(json.dumps(store.clear(), ensure_ascii=False))
        return 0
    if args.write:
        text = args.write
        if text.startswith("@"):
            text = Path(text[1:]).read_text(encoding="utf-8")
        result = store.write(text)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("ok") else 1
    print(store.read() or "（暂无交接）")
    return 0


def main() -> int:
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="MOSS 外部大脑：MisakaNet 检索 + 记忆")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("knowledge", help="检索 MisakaNet 经验快照")
    p.add_argument("keyword", nargs="?", default="")
    p.add_argument("--domain", default=None)
    p.add_argument("--limit", type=int, default=5)
    p.add_argument("--detail", action="store_true")
    p.set_defaults(func=_knowledge)

    p = sub.add_parser("recall", help="按关键词检索历史经验")
    p.add_argument("keyword")
    p.add_argument("--k", type=int, default=3)
    p.set_defaults(func=_recall)

    p = sub.add_parser("remember", help="写入一条成功经验（SOP）")
    p.add_argument("--task", required=True)
    p.add_argument("--sop", required=True)
    p.add_argument("--layer", default="L4", choices=["L0", "L1", "L2", "L3", "L4"])
    p.add_argument("--meta-json", default="")
    p.set_defaults(func=_remember)

    p = sub.add_parser("stats", help="记忆库统计")
    p.set_defaults(func=_stats)

    p = sub.add_parser("handoff", help="读写/清空 L1 交接")
    p.add_argument("--write", default="")
    p.add_argument("--clear", action="store_true")
    p.set_defaults(func=_handoff)

    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
