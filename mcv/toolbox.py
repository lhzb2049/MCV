"""toolbox/INDEX.md 的毕业机制：机器出候选，人 / agent 拍板落库。

尺规索引（toolbox）以前永远是空的——因为没有「谁决定一条经验能不能毕业」的入口。
本模块把这件事拆成两半：

* **机器**：从 `lessons.jsonl` 统计复用次数 / 通过率 / 是否带修复动作，给出候选与阈值；
* **人 / agent**：确认后调用 `mcv toolbox graduate` 写入 `toolbox/INDEX.md`。

阈值只做默认值，可以按项目改；毕业与否仍然是协商出来的，不是机器说了算。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .lessons import LessonStore

THRESHOLDS = {
    "min_occurrences": 3,
    "min_pass_ratio": 0.6,
    "require_fix": True,
}

INDEX_REL = "toolbox/INDEX.md"


def _read_index(root: Path) -> str:
    path = root / INDEX_REL
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def list_entries(root: str | Path) -> list[dict[str, Any]]:
    """列出已经毕业（已写入索引）的尺规。"""

    root_path = Path(root).resolve()
    text = _read_index(root_path)
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    in_fence = False
    for lineno, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        heading = re.match(r"^##\s+(.+?)\s*$", stripped)
        if heading:
            name = heading.group(1).strip()
            if name.lower() in {"index", "toolbox index", "模板", "template", "登记格式", "format"}:
                current = None
                continue
            current = {"name": name, "line": lineno, "fields": {}}
            entries.append(current)
            continue
        if current is None:
            continue
        field = re.match(r"^[-*]\s+([A-Za-z_]+)\s*:\s*(.*)$", stripped)
        if field:
            current["fields"][field.group(1).strip().lower()] = field.group(2).strip()
    return entries


def candidates(root: str | Path, *, thresholds: dict[str, Any] | None = None) -> dict[str, Any]:
    """从 lessons.jsonl 统计候选尺规（只读，不写盘）。"""

    root_path = Path(root).resolve()
    limits = dict(THRESHOLDS)
    limits.update(thresholds or {})
    lessons = LessonStore(root_path).entries()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for entry in lessons:
        key = str(entry.get("scope") or entry.get("gate") or "").strip()
        if not key:
            continue
        grouped.setdefault(key, []).append(entry)

    graduated = {str(item["name"]).strip().lower() for item in list_entries(root_path)}
    out: list[dict[str, Any]] = []
    for key, rows in sorted(grouped.items()):
        total = len(rows)
        good = sum(1 for row in rows if str(row.get("result", "")).lower() in {"pass", "sop"})
        ratio = round(good / total, 4) if total else 0.0
        has_fix = any(str(row.get("fix") or "").strip() for row in rows)
        has_cause = any(str(row.get("cause") or "").strip() for row in rows)
        reasons: list[str] = []
        if total < int(limits["min_occurrences"]):
            reasons.append(f"出现次数 {total} < {limits['min_occurrences']}")
        if ratio < float(limits["min_pass_ratio"]):
            reasons.append(f"通过率 {ratio} < {limits['min_pass_ratio']}")
        if limits.get("require_fix") and not has_fix:
            reasons.append("缺少修复动作（fix）")
        latest = rows[-1]
        out.append(
            {
                "name": key,
                "occurrences": total,
                "pass_ratio": ratio,
                "has_fix": has_fix,
                "has_cause": has_cause,
                "eligible": not reasons,
                "blocked_by": reasons,
                "graduated": key.lower() in graduated,
                "suggested_summary": str(latest.get("fix") or latest.get("cause") or "").strip()[:200],
                "suggested_entry": str(latest.get("gate") or "").strip()[:200],
            }
        )
    return {"ok": True, "candidates": out, "thresholds": limits, "lessons": len(lessons)}


def _section_block(
    name: str,
    summary: str,
    full: str,
    entry: str,
    support: str,
    check: str,
    avoid: str,
) -> str:
    lines = [f"## {name}", f"- summary: {summary}"]
    if full:
        lines.append(f"- full: {full}")
    if entry:
        lines.append(f"- entry: {entry}")
    if support:
        lines.append(f"- support: {support}")
    if check:
        lines.append(f"- check: {check}")
    if avoid:
        lines.append(f"- avoid: {avoid}")
    return "\n".join(lines)


def graduate(
    root: str | Path,
    name: str,
    summary: str,
    *,
    full: str = "",
    entry: str = "",
    support: str = "",
    check: str = "",
    avoid: str = "",
) -> dict[str, Any]:
    """把一条尺规写进 toolbox/INDEX.md（同名则替换）。

    这是显式动作：机器只给候选，落库由人 / agent 决定。
    """

    root_path = Path(root).resolve()
    title = " ".join(str(name).split()).strip()
    if not title:
        raise ValueError("name 不能为空")
    if not str(summary).strip():
        raise ValueError("summary 不能为空")
    path = root_path / INDEX_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    text = _read_index(root_path)
    block = _section_block(title, summary.strip(), full, entry, support, check, avoid)
    pattern = re.compile(r"^##\s+" + re.escape(title) + r"\s*$.*?(?=^##\s+|\Z)", re.M | re.S)
    if pattern.search(text):
        new_text = pattern.sub(lambda _m: block + "\n\n", text, count=1)
        replaced = True
    else:
        base = text.rstrip()
        new_text = (base + "\n\n" + block + "\n") if base else (block + "\n")
        replaced = False
    path.write_text(new_text, encoding="utf-8")
    return {
        "ok": True,
        "path": INDEX_REL,
        "name": title,
        "replaced": replaced,
        "block": block,
    }


__all__ = ["INDEX_REL", "THRESHOLDS", "candidates", "graduate", "list_entries"]
