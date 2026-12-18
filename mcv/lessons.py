"""lessons.jsonl：一行一条、只追加的轻量经验。"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from .board import now_iso
from .intake import build_intake
from .lesson_ladder import can_promote, level_value, normalize_level, summarize


class LessonError(ValueError):
    code = "lesson_error"


# 一条 lessons.jsonl 里可能出现的条目类型（全部只追加）。
ENTRY_TYPES = ("lesson", "intake", "promotion", "usage")


def _entry_id(payload: dict[str, Any], ts: str) -> str:
    digest = hashlib.sha256(
        "|".join(
            [
                str(payload.get("type") or "lesson"),
                str(payload.get("gate") or ""),
                str(payload.get("cause") or ""),
                str(payload.get("fix") or ""),
                ts,
            ]
        ).encode("utf-8")
    ).hexdigest()
    return "les-" + digest[:12]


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
        level: str = "E1",
        domain: str = "",
    ) -> dict[str, Any]:
        gate = " ".join(str(gate).splitlines()).strip()
        result = str(result).strip().lower()
        cause = " ".join(str(cause).splitlines()).strip()
        fix = " ".join(str(fix).splitlines()).strip()
        if not gate and str(lesson_type or "lesson") != "intake":
            raise LessonError("lesson.gate 不能为空（intake 允许为空）")
        if result not in {"pass", "fail", "sop", "intake"}:
            raise LessonError("lesson.result 必须是 pass / fail / sop / intake")
        if not cause and not fix:
            raise LessonError("lesson 至少需要 cause 或 fix 之一（一句话，不存聊天全文）")
        stamp = now_iso()
        entry: dict[str, Any] = {
            "type": lesson_type or "lesson",
            "gate": gate,
            "result": result,
            "cause": cause,
            "fix": fix,
            "scope": " ".join(str(scope).splitlines()).strip(),
            "level": normalize_level(level),
            "domain": " ".join(str(domain or "").split()).strip(),
            "ts": stamp,
        }
        entry["id"] = _entry_id(entry, stamp)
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


    # ------------------------------------------------- 只追加的内部写入
    def _append(self, entry: dict[str, Any]) -> dict[str, Any]:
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

    def lessons(self) -> list[dict[str, Any]]:
        """真正算「教训」的条目（lesson / intake）。"""
        return [
            row for row in self.entries()
            if str(row.get("type") or "lesson") in {"lesson", "intake"}
        ]

    def promotions(self) -> list[dict[str, Any]]:
        return [row for row in self.entries() if str(row.get("type")) == "promotion"]

    def usages(self) -> list[dict[str, Any]]:
        return [row for row in self.entries() if str(row.get("type")) == "usage"]

    def _related(self, lesson_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        target = str(lesson_id or "").strip()
        promos = [row for row in self.promotions() if str(row.get("lesson") or "") == target]
        usages = [row for row in self.usages() if str(row.get("lesson") or "") == target]
        return promos, usages

    def effective(self, lesson_id: str) -> dict[str, Any]:
        """一条教训的**有效等级**（声明等级 + 晋级记录 + 复用记录）。"""
        target = str(lesson_id or "").strip()
        lesson = next((row for row in self.lessons() if str(row.get("id")) == target), None)
        if lesson is None:
            raise LessonError("找不到教训：{0}".format(target))
        promos, usages = self._related(target)
        return summarize(lesson, promotions=promos, usages=usages)

    # ------------------------------------------------------------- 检索
    def search(
        self,
        query: str,
        *,
        level: str = "",
        domain: str = "",
        top_k: int = 5,
    ) -> dict[str, Any]:
        """检索教训；没命中就按 MisakaNet 的约定给一条**可直接调用的 intake**。"""
        text = " ".join(str(query or "").split())
        min_level = normalize_level(level) if str(level or "").strip() else ""
        tokens = set(re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]", text.lower()))
        hits: list[dict[str, Any]] = []
        for lesson in self.lessons():
            info = self.effective(str(lesson.get("id") or ""))
            if min_level and level_value(info["level"]) < level_value(min_level):
                continue
            if domain and str(lesson.get("domain") or "") != str(domain):
                continue
            body = " ".join(
                [
                    str(lesson.get("gate") or ""),
                    str(lesson.get("cause") or ""),
                    str(lesson.get("fix") or ""),
                    str(lesson.get("scope") or ""),
                    str(lesson.get("domain") or ""),
                ]
            ).lower()
            body_tokens = set(re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]", body))
            overlap = tokens & body_tokens
            if not overlap:
                continue
            hits.append(
                {
                    "id": str(lesson.get("id") or ""),
                    "gate": str(lesson.get("gate") or ""),
                    "result": str(lesson.get("result") or ""),
                    "cause": str(lesson.get("cause") or ""),
                    "fix": str(lesson.get("fix") or ""),
                    "scope": str(lesson.get("scope") or ""),
                    "domain": str(lesson.get("domain") or ""),
                    "level": info["level"],
                    "level_meaning": info["level_meaning"],
                    "reuse_client_count": info["reuse_client_count"],
                    "score": len(overlap),
                    "matched": sorted(overlap),
                }
            )
        hits.sort(key=lambda item: (level_value(item["level"]), item["score"]), reverse=True)
        limit = max(int(top_k), 0)
        selected = hits[:limit]
        no_match = not selected
        return {
            "query": text,
            "hits": selected,
            "total": len(hits),
            "no_match": no_match,
            "intake": (
                build_intake(
                    text,
                    hint="检索未命中：这条落空本身值得记一条 intake（level=E0），复核后晋级。"
                )
                if no_match
                else None
            ),
        }

    # -------------------------------------------------------- 晋级 / 复用
    def promote(self, lesson_id: str, target: str, *, who: str = "", reason: str = "") -> dict[str, Any]:
        """把一条教训升一级（只追加一条 promotion 记录，不改旧行）。"""

        target_id = str(lesson_id or "").strip()
        if not target_id:
            raise LessonError("lesson id 不能为空")
        info = self.effective(target_id)
        promos, usages = self._related(target_id)
        clients = summarize(
            {"id": target_id}, promotions=promos, usages=usages
        )["reuse_clients"]
        ok, reason_text = can_promote(info["level"], target, reuse_clients=clients)
        if not ok:
            raise LessonError("不能晋级：{0}".format(reason_text))
        entry = self._append(
            {
                "type": "promotion",
                "lesson": target_id,
                "level": normalize_level(target),
                "who": " ".join(str(who or "").split()).strip(),
                "reason": " ".join(str(reason or "").splitlines()).strip(),
                "ts": now_iso(),
            }
        )
        return {"ok": True, "entry": entry, "effective": self.effective(target_id)}

    def record_usage(self, lesson_id: str, *, outcome: str, client: str) -> dict[str, Any]:
        """记录一次复用（solved / partial / miss）；不同 client 的复用决定 E4。"""

        target_id = str(lesson_id or "").strip()
        if not target_id:
            raise LessonError("lesson id 不能为空")
        if target_id not in {str(row.get("id")) for row in self.lessons()}:
            raise LessonError("找不到教训：{0}".format(target_id))
        outcome_text = str(outcome or "").strip().lower()
        if outcome_text not in {"solved", "partial", "miss"}:
            raise LessonError("outcome 必须是 solved / partial / miss")
        client_text = " ".join(str(client or "").split()).strip()
        if not client_text:
            raise LessonError("client 不能为空（E4 需要不同 client 的复用记录）")
        entry = self._append(
            {
                "type": "usage",
                "lesson": target_id,
                "outcome": outcome_text,
                "client": client_text,
                "ts": now_iso(),
            }
        )
        return {"ok": True, "entry": entry, "effective": self.effective(target_id)}




def _last_meaningful_line(*texts: str) -> str:
    """从输出尾部里挑一行最有信息量的话（跳过空行与分隔线）。"""
    lines: list[str] = []
    for text in texts:
        for raw in str(text or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            if set(line) <= set(".-=_*# "):
                continue
            lines.append(line)
    return lines[-1][:300] if lines else ""


def suggest_candidates(
    root: str | Path, *, task_id: str = "", limit: int = 10
) -> list[dict[str, Any]]:
    """从 evidence/ 的门禁证据里挑出候选经验（只读，不写盘）。

    用途：让 `lessons.jsonl` 不再「默认永远是空」——机器负责从证据里挖候选，
    人 / agent 确认后再 `mcv lesson add` 落库。
    """

    root_path = Path(root).resolve()
    evidence_dir = root_path / "evidence"
    out: list[dict[str, Any]] = []
    if not evidence_dir.is_dir():
        return out
    for path in sorted(evidence_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or "cmd" not in data or "passed" not in data:
            continue
        if task_id and str(data.get("task_id", "")) != task_id:
            continue
        passed = bool(data.get("passed"))
        cmd = str(data.get("cmd") or "").strip()
        cause = "" if passed else (
            _last_meaningful_line(str(data.get("stderr_tail") or ""), str(data.get("stdout_tail") or ""))
            or "门禁失败（exit {0}）".format(data.get("exit_code"))
        )
        out.append(
            {
                "kind": "pass" if passed else "fail",
                "result": "sop" if passed else "fail",
                "gate": cmd,
                "cause": "" if passed else cause,
                "fix": "门禁当前为绿，可作为回归基线" if passed else "",
                "task_id": str(data.get("task_id") or ""),
                "evidence": path.relative_to(root_path).as_posix(),
                "ts": str(data.get("created_at") or ""),
            }
        )
    out.sort(key=lambda item: str(item.get("ts", "")), reverse=True)
    return out[: max(int(limit), 0)]


__all__ = ["ENTRY_TYPES", "LessonError", "LessonStore", "suggest_candidates"]
