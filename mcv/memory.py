"""会话记忆库：事件是唯一真相，遗忘是设计。

借鉴 dsh-brain-framework（1luoyun/dsh-brain-framework）的记忆模型，**独立实现**、零第三方依赖：

* **唯一真相** = `memory/events.jsonl`（只追加）；事实 / 程序 / 关联都是**派生视图**，读时算，坏了可重建；
* **遗忘是设计**：条目按时间衰减（默认 λ=0.05/天），强度跌破阈值就休眠（不再参与检索）；
* **事故与教训永不遗忘**（`kind=accident` / `kind=lesson` 不衰减、不休眠）；
* 读三层：**事件**（events）/ **事实**（facts，重复事件合并）/ **程序**（procedures，做法与 SOP）；
* 动手前简报 `brief`：把禁令、同类事故、相关教训、程序摆到面前——
  核心不是「怎么找到」，而是「**找到之后该不该信**」（相关度 × 强度）。

数据格式（一行一条 JSON）：

```json
{"id":"evt-1a2b3c4d","kind":"accident","title":"改配置把服务弄挂了",
 "detail":"改了端口没同步网关","weight":90,"client":"host","tags":["deploy"],
 "ts":"2026-12-18T10:00:00+08:00","last_used":"","uses":0,"status":"active"}
```
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .retrieval.retrieve import tokenize

EVENTS_REL = "memory/events.jsonl"

# 遗忘是设计，但事故与教训不参与遗忘——它们正是最该被记住的。
NEVER_FORGET_KINDS = ("accident", "lesson")
KINDS = ("accident", "correction", "decision", "learn", "done")

DEFAULT_LAMBDA = 0.05          # 每天衰减比例（指数衰减）
SLEEP_THRESHOLD = 0.2         # 强度低于此值即休眠
DEFAULT_WEIGHT = 80


class MemoryError(ValueError):
    code = "memory_error"


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_ts(value: Any) -> float:
    text = str(value or "").strip()
    if not text:
        return time.time()
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return time.time()


def _event_id(kind: str, title: str, ts: str) -> str:
    digest = hashlib.sha256("{0}|{1}|{2}".format(kind, title, ts).encode("utf-8")).hexdigest()
    return "evt-" + digest[:12]


class MemoryStore:
    """事件追加 + 派生视图的最小记忆库（纯标准库，文件即真相）。"""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.path = self.root / EVENTS_REL

    # ------------------------------------------------------------ 写
    def append(
        self,
        *,
        kind: str,
        title: str,
        detail: str = "",
        weight: int = DEFAULT_WEIGHT,
        client: str = "",
        tags: Iterable[str] = (),
        ts: str = "",
    ) -> dict[str, Any]:
        """追加一条事件（只追加，不改旧行）。"""

        kind_text = str(kind or "").strip().lower()
        if kind_text not in KINDS:
            raise MemoryError("kind 必须是 {0} 之一".format(" / ".join(KINDS)))
        title_text = " ".join(str(title or "").split())
        if not title_text:
            raise MemoryError("title 不能为空")
        try:
            weight_int = int(weight)
        except (TypeError, ValueError) as exc:
            raise MemoryError("weight 必须是整数") from exc
        if not 0 <= weight_int <= 100:
            raise MemoryError("weight 必须在 0..100 之间")
        stamp = str(ts or "").strip() or _now_iso()
        event = {
            "id": _event_id(kind_text, title_text, stamp),
            "kind": kind_text,
            "title": title_text,
            "detail": " ".join(str(detail or "").splitlines()).strip(),
            "weight": weight_int,
            "client": " ".join(str(client or "").split()).strip(),
            "tags": [str(tag).strip() for tag in tags if str(tag).strip()],
            "ts": stamp,
            "last_used": "",
            "uses": 0,
            "status": "active",
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        needs_newline = False
        if self.path.is_file() and self.path.stat().st_size > 0:
            with self.path.open("rb") as handle:
                handle.seek(-1, os.SEEK_END)
                needs_newline = handle.read(1) not in {b"\n", b"\r"}
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            if needs_newline:
                handle.write("\n")
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event

    # ------------------------------------------------------------ 读
    def _rows(self) -> list[dict[str, Any]]:
        """文件里的全部行（含休眠标记）。"""
        rows: list[dict[str, Any]] = []
        if not self.path.is_file():
            return rows
        for index, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                data = dict(data)
                data.setdefault("line", index)
                rows.append(data)
        return rows

    def tombstones(self) -> list[dict[str, Any]]:
        """显式休眠标记（只追加，不物理删事件）。"""
        return [row for row in self._rows() if str(row.get("type") or "") == "forget"]

    def events(self) -> list[dict[str, Any]]:
        return [row for row in self._rows() if str(row.get("kind") or "") in KINDS]

    def strength(self, event: dict[str, Any], *, now: float | None = None,
                 lam: float = DEFAULT_LAMBDA) -> float:
        """当前强度：重要性 × 时间衰减；事故与教训不衰减。"""

        try:
            weight = float(event.get("weight", DEFAULT_WEIGHT))
        except (TypeError, ValueError):
            weight = float(DEFAULT_WEIGHT)
        base = max(0.0, min(weight, 100.0)) / 100.0
        kind = str(event.get("kind") or "").strip().lower()
        if kind in NEVER_FORGET_KINDS:
            return base
        current = time.time() if now is None else float(now)
        age_days = max(0.0, (current - _parse_ts(event.get("ts"))) / 86400.0)
        return base * math.exp(-float(lam) * age_days)

    def is_sleeping(self, event: dict[str, Any], *, now: float | None = None,
                    lam: float = DEFAULT_LAMBDA) -> bool:
        """是否已休眠（强度跌破阈值且不属于永不遗忘类）。"""

        kind = str(event.get("kind") or "").strip().lower()
        if kind in NEVER_FORGET_KINDS:
            return False
        event_id = str(event.get("id") or "")
        for marker in self.tombstones():
            if str(marker.get("target") or "") == event_id:
                return True
        return self.strength(event, now=now, lam=lam) < SLEEP_THRESHOLD

    def _score(self, event: dict[str, Any], query_tokens: list[str]) -> float:
        """相关度（词频命中）× 强度——先看找不找得到，再看该不该信。"""

        if not query_tokens:
            return 0.0
        text = " ".join(
            [
                str(event.get("title") or ""),
                str(event.get("detail") or ""),
                " ".join(str(tag) for tag in event.get("tags") or []),
            ]
        ).lower()
        tokens = tokenize(text)
        if not tokens:
            return 0.0
        hits = 0.0
        for token in query_tokens:
            hits += float(tokens.count(token))
        if hits <= 0:
            return 0.0
        return hits * self.strength(event)

    def recall(self, query: str, *, top_k: int = 5, include_sleeping: bool = False,
               lam: float = DEFAULT_LAMBDA) -> dict[str, Any]:
        """检索：事件层 + 派生的事实层与程序层。"""

        text = " ".join(str(query or "").split())
        query_tokens = tokenize(text)
        hits: list[dict[str, Any]] = []
        for event in self.events():
            sleeping = self.is_sleeping(event, lam=lam)
            if sleeping and not include_sleeping:
                continue
            score = self._score(event, query_tokens)
            if score <= 0:
                continue
            hits.append({
                "id": str(event.get("id") or ""),
                "kind": str(event.get("kind") or ""),
                "title": str(event.get("title") or ""),
                "detail": str(event.get("detail") or ""),
                "weight": event.get("weight"),
                "client": str(event.get("client") or ""),
                "tags": list(event.get("tags") or []),
                "ts": str(event.get("ts") or ""),
                "status": "sleeping" if sleeping else "active",
                "strength": round(self.strength(event, lam=lam), 4),
                "score": round(score, 4),
            })
        hits.sort(key=lambda item: item["score"], reverse=True)
        limit = max(int(top_k), 0)
        return {
            "query": text,
            "hits": hits[:limit],
            "facts": self.facts(lam=lam),
            "procedures": self.procedures(),
            "total": len(hits),
            "reason": "" if hits else "no_match",
        }

    def facts(self, *, lam: float = DEFAULT_LAMBDA) -> list[dict[str, Any]]:
        """派生视图：把同一件事的多次事件合并成一条事实（不删原始事件）。"""

        merged: dict[str, dict[str, Any]] = {}
        for event in self.events():
            key = str(event.get("kind") or "") + "|" + " ".join(str(event.get("title") or "").split()).lower()
            row = merged.setdefault(
                key,
                {
                    "key": key,
                    "kind": str(event.get("kind") or ""),
                    "title": str(event.get("title") or ""),
                    "occurrences": 0,
                    "strength": 0.0,
                    "last_ts": "",
                    "sleeping": False,
                },
            )
            row["occurrences"] += 1
            row["strength"] = max(float(row["strength"]), self.strength(event, lam=lam))
            row["sleeping"] = row["sleeping"] or self.is_sleeping(event, lam=lam)
            if str(event.get("ts") or "") > str(row["last_ts"]):
                row["last_ts"] = str(event.get("ts") or "")
        facts = list(merged.values())
        facts.sort(key=lambda item: (item["occurrences"], item["strength"]), reverse=True)
        return facts

    def procedures(self) -> list[dict[str, Any]]:
        """派生视图：做法 / SOP（done 与 decision 类事件）。"""

        out: list[dict[str, Any]] = []
        for event in self.events():
            kind = str(event.get("kind") or "").strip().lower()
            if kind not in {"done", "decision", "learn"}:
                continue
            out.append({
                "id": str(event.get("id") or ""),
                "kind": kind,
                "title": str(event.get("title") or ""),
                "detail": str(event.get("detail") or ""),
                "ts": str(event.get("ts") or ""),
            })
        return out

    def brief(self, about: str, *, top_k: int = 5, lam: float = DEFAULT_LAMBDA) -> dict[str, Any]:
        """动手前简报：禁令 / 同类事故 / 相关教训 / 程序 / 风险。"""

        text = " ".join(str(about or "").split())
        recalled = self.recall(text, top_k=max(int(top_k) * 2, 5), lam=lam)
        hits = recalled["hits"]

        def pick(kinds: set[str]) -> list[dict[str, Any]]:
            return [
                {
                    "id": item["id"],
                    "kind": item["kind"],
                    "title": item["title"],
                    "detail": item["detail"],
                    "strength": item["strength"],
                    "score": item["score"],
                }
                for item in hits
                if item["kind"] in kinds
            ][:top_k]

        prohibitions = pick({"correction"})
        incidents = pick({"accident"})
        lessons = pick({"learn"})
        steps = pick({"done", "decision"})
        risks = [
            {
                "title": item["title"],
                "detail": item["detail"],
                "strength": item["strength"],
                "why": "同类事故 / 纠正记录命中当前意图",
            }
            for item in (incidents + prohibitions)
            if item["strength"] >= 0.5
        ][:top_k]
        return {
            "about": text,
            "prohibitions": prohibitions,
            "incidents": incidents,
            "lessons": lessons,
            "steps": steps,
            "risks": risks,
            "matched": len(hits),
            "note": "先查再动手：没命中不等于没风险，命中也不等于该信——看 strength 与 evidence。",
        }

    # ------------------------------------------------------------ 维护
    def _append_raw(self, entry: dict[str, Any]) -> dict[str, Any]:
        """内部只追加写入（用于休眠标记）。"""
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

    def forget(self, event_id: str) -> dict[str, Any]:
        """显式休眠一条事件（不物理删除）。"""

        target = str(event_id or "").strip()
        if not target:
            raise MemoryError("event id 不能为空")
        rows = self.events()
        hit = next((row for row in rows if str(row.get("id")) == target), None)
        if hit is None:
            raise MemoryError("找不到事件：{0}".format(target))
        kind = str(hit.get("kind") or "").strip().lower()
        if kind in NEVER_FORGET_KINDS:
            raise MemoryError("事故与教训不可遗忘（{0}）".format(kind))
        already = any(str(marker.get("target") or "") == target for marker in self.tombstones())
        if not already:
            self._append_raw(
                {
                    "type": "forget",
                    "target": target,
                    "kind": "forget",
                    "title": str(hit.get("title") or ""),
                    "ts": _now_iso(),
                }
            )
        return {
            "ok": True,
            "id": target,
            "status": "sleeping",
            "note": "事件仍是唯一真相；休眠只追加一条标记，不参与检索，可再 remember 一条同题事件唤醒。",
        }

    def consolidate(self) -> dict[str, Any]:
        """把重复事件合并成事实视图（不删原始事件）。"""

        facts = self.facts()
        return {
            "ok": True,
            "facts": facts,
            "events": len(self.events()),
            "note": "事实是派生视图；events.jsonl 始终是唯一真相，删掉也能整体重建。",
        }

    def stats(self) -> dict[str, Any]:
        rows = self.events()
        by_kind: dict[str, int] = {}
        sleeping = 0
        for event in rows:
            kind = str(event.get("kind") or "").strip().lower()
            by_kind[kind] = by_kind.get(kind, 0) + 1
            if self.is_sleeping(event):
                sleeping += 1
        return {
            "ok": True,
            "events": len(rows),
            "by_kind": by_kind,
            "sleeping": sleeping,
            "facts": len(self.facts()),
            "path": EVENTS_REL,
            "never_forget_kinds": list(NEVER_FORGET_KINDS),
            "lambda": DEFAULT_LAMBDA,
        }


__all__ = [
    "DEFAULT_LAMBDA",
    "EVENTS_REL",
    "KINDS",
    "NEVER_FORGET_KINDS",
    "SLEEP_THRESHOLD",
    "MemoryError",
    "MemoryStore",
]
