"""MisakaNet 经验整合（Phase 5+）。

把 MisakaNet 公共经验库中**与本仓直接相关**的失败教训，固化为可检索、可核对的
本地知识快照：

    agents/knowledge/misakanet.json   # 条目数据（随仓库分发，只读）
    docs/MISAKANET.md                 # 人读版：每条教训在本仓如何落地

设计取舍：
- **离线快照，而非在线检索**：在线检索由 dsh 的 misakanet MCP 提供；本模块只保证
  「已经过人工筛选并对照代码标注落地状态」的条目在运行期可用、可测试。
- **只读**：不写任何文件，因此不需要 HITL；写入知识库属于源码变更，走正常评审。
- **可核对**：每条都带 source（教训 id / URL）与 applied（status + where + how），
  `status=applied` 的路径必须真实存在（测试会校验），避免"抄了但没落地"。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "agents" / "knowledge" / "misakanet.json"


def resolve_memory_dir() -> Path:
    """解析 memory 根目录：MOSS_MEMORY_DIR > settings.paths.memory > ROOT/memory。"""

    env = os.getenv("MOSS_MEMORY_DIR")
    if env:
        return Path(env)
    rel = "memory"
    try:
        data = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
        rel = str((data.get("paths") or {}).get("memory") or rel)
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    base = Path(rel)
    return base if base.is_absolute() else ROOT / base

STATUS_ORDER = {"applied": 0, "compliant": 1, "partial": 2, "reference": 3, "not_applicable": 4}
STATUS_LABEL = {
    "applied": "已落地",
    "compliant": "已符合",
    "partial": "部分落地",
    "reference": "参考规则",
    "not_applicable": "不适用",
}
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


class KnowledgeError(RuntimeError):
    """知识快照缺失或损坏。"""


@dataclass(frozen=True)
class KnowledgeEntry:
    id: str
    title: str
    domain: str
    severity: str
    evidence: str
    trigger: str
    root_cause: str
    fix: str
    verify: str
    lesson: str
    url: str
    status: str
    where: tuple[str, ...]
    how: str
    tags: tuple[str, ...]

    @property
    def status_label(self) -> str:
        return STATUS_LABEL.get(self.status, self.status)

    def haystack(self) -> str:
        parts = [
            self.id, self.title, self.domain, self.severity, self.evidence,
            self.trigger, self.root_cause, self.fix, self.verify, self.how,
            " ".join(self.tags), " ".join(self.where),
        ]
        return "\n".join(parts).casefold()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "domain": self.domain,
            "severity": self.severity,
            "evidence": self.evidence,
            "trigger": self.trigger,
            "root_cause": self.root_cause,
            "fix": self.fix,
            "verify": self.verify,
            "source": {"lesson": self.lesson, "url": self.url},
            "applied": {"status": self.status, "label": self.status_label,
                        "where": list(self.where), "how": self.how},
            "tags": list(self.tags),
        }


class KnowledgeBase:
    """加载 MisakaNet 经验快照，提供关键词/领域检索与 Markdown 渲染。"""

    def __init__(self, path: str | Path = DEFAULT_PATH, *, memory_dir: str | Path | None = None) -> None:
        self.path = Path(path)
        # 命中埋点目录：memory_dir 参数 > MOSS_MEMORY_DIR > settings.paths.memory > 仓库 memory/
        base = Path(memory_dir) if memory_dir else resolve_memory_dir()
        self.hits_path = base / "knowledge_hits.jsonl"
        self.version = 0
        self.synced_at = ""
        self.note = ""
        self.families: list[dict[str, Any]] = []
        self.entries: list[KnowledgeEntry] = []
        self._load()

    # ------------------------------------------------------------------ 加载
    def _load(self) -> None:
        if not self.path.exists():
            raise KnowledgeError(f"找不到 MisakaNet 知识快照：{self.path}")
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise KnowledgeError(f"知识快照解析失败：{exc}") from exc
        if not isinstance(raw, dict) or not isinstance(raw.get("entries"), list):
            raise KnowledgeError("知识快照格式不正确：缺少 entries 数组")

        self.version = int(raw.get("version") or 0)
        self.synced_at = str(raw.get("synced_at") or "")
        self.note = str(raw.get("note") or "")
        self.families = list(raw.get("families") or [])

        entries: list[KnowledgeEntry] = []
        for item in raw["entries"]:
            if not isinstance(item, dict):
                continue
            source = item.get("source") or {}
            applied = item.get("applied") or {}
            status = str(applied.get("status") or "reference")
            if status not in STATUS_ORDER:
                status = "reference"
            entries.append(
                KnowledgeEntry(
                    id=str(item.get("id") or ""),
                    title=str(item.get("title") or ""),
                    domain=str(item.get("domain") or ""),
                    severity=str(item.get("severity") or "medium"),
                    evidence=str(item.get("evidence") or "E0"),
                    trigger=str(item.get("trigger") or ""),
                    root_cause=str(item.get("root_cause") or ""),
                    fix=str(item.get("fix") or ""),
                    verify=str(item.get("verify") or ""),
                    lesson=str(source.get("lesson") or ""),
                    url=str(source.get("url") or ""),
                    status=status,
                    where=tuple(str(x) for x in (applied.get("where") or [])),
                    how=str(applied.get("how") or ""),
                    tags=tuple(str(x) for x in (item.get("tags") or [])),
                )
            )
        self.entries = sorted(
            entries,
            key=lambda e: (STATUS_ORDER[e.status], SEVERITY_ORDER.get(e.severity, 1), e.id),
        )

    # ------------------------------------------------------------------ 检索
    def get(self, entry_id: str) -> KnowledgeEntry | None:
        return next((e for e in self.entries if e.id == entry_id), None)

    def stats(self) -> dict[str, Any]:
        """快照新鲜度与覆盖统计（给 --knowledge --stats 与巡检用）。"""
        by_status: dict[str, int] = {}
        by_severity: dict[str, int] = {}
        for entry in self.entries:
            by_status[entry.status] = by_status.get(entry.status, 0) + 1
            by_severity[entry.severity] = by_severity.get(entry.severity, 0) + 1
        age_days = None
        if self.synced_at:
            try:
                synced = datetime.fromisoformat(self.synced_at)
                age_days = max(0, (datetime.now(timezone.utc) - synced).days)
            except ValueError:
                age_days = None
        return {
            "path": str(self.path),
            "version": self.version,
            "synced_at": self.synced_at,
            "age_days": age_days,
            "entries": len(self.entries),
            "families": len(self.families),
            "by_status": by_status,
            "by_severity": by_severity,
        }

    @staticmethod
    def _tokens(keyword: str) -> list[str]:
        tokens = [t for t in (keyword or "").casefold().split() if t]
        # 中文整句没有空格：补 2-gram，避免“中文编码”这类检索恒零命中
        for run in re.findall(r"[\u4e00-\u9fff]+", (keyword or "").casefold()):
            if len(run) == 1:
                tokens.append(run)
            else:
                tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
        return list(dict.fromkeys(tokens))

    def search(
        self,
        keyword: str = "",
        *,
        domain: str | None = None,
        status: str | None = None,
        limit: int = 10,
    ) -> list[KnowledgeEntry]:
        """加权检索：先整词全命中，再 CJK 2-gram 兜底（OR），最后加域/严重级/标签权重。"""
        base_tokens = [t for t in (keyword or "").casefold().split() if t]
        bigrams = [t for t in self._tokens(keyword) if t not in base_tokens]
        domain_key = (domain or "").casefold()

        def collect(tokens: list[str], require_all: bool) -> list[tuple[float, KnowledgeEntry]]:
            found: list[tuple[float, KnowledgeEntry]] = []
            for entry in self.entries:
                if domain and entry.domain.casefold() != domain_key:
                    continue
                if status and entry.status != status:
                    continue
                hay = entry.haystack()
                score = 0.0
                matched = 0
                for token in tokens:
                    if token in hay:
                        score += hay.count(token)
                        matched += 1
                    elif require_all:
                        score = -1.0
                        break
                if tokens and (score <= 0 or (require_all and matched != len(tokens))):
                    continue
                if tokens:
                    if domain_key and entry.domain.casefold() == domain_key:
                        score += 3
                    if entry.severity == "high":
                        score += 1
                    if any(token in tag.casefold() for tag in entry.tags for token in tokens):
                        score += 1
                    if entry.status == "applied":
                        score += 0.5
                found.append((score, entry))
            return found

        hits = collect(base_tokens, True) if base_tokens else collect([], False)
        cjk_only = bool(base_tokens) and all(
            re.fullmatch(r"[\u4e00-\u9fff]+", token) for token in base_tokens
        )
        if cjk_only and not hits and bigrams:
            hits = collect(bigrams, False)
        if base_tokens:
            hits.sort(key=lambda pair: (-pair[0], STATUS_ORDER[pair[1].status], pair[1].id))
        return [entry for _, entry in hits[: max(1, int(limit))]]

    def record_hits(self, keyword: str, entries: list[KnowledgeEntry], *, source: str = "cli") -> int:
        """命中埋点：追加到 memory/knowledge_hits.jsonl（有上限，失败不影响检索）。"""
        path = self.hits_path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            lines = []
            if path.exists():
                try:
                    lines = path.read_text(encoding="utf-8").splitlines()[-400:]
                except OSError:
                    lines = []
            record = {
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "source": source,
                "keyword": (keyword or "")[:80],
                "ids": [entry.id for entry in entries][:20],
            }
            lines.append(json.dumps(record, ensure_ascii=False))
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return len(entries)
        except OSError:
            return 0

    # ------------------------------------------------------------------ 渲染
    def render(self, entries: list[KnowledgeEntry] | None = None, *, detail: bool = False) -> str:
        items = self.entries if entries is None else entries
        stats = self.stats()
        counts = " / ".join(
            f"{STATUS_LABEL.get(k, k)} {v}" for k, v in sorted(stats["by_status"].items(),
                                                              key=lambda kv: STATUS_ORDER.get(kv[0], 9))
        )
        lines = [
            f"[MisakaNet 经验整合] 快照 {stats['synced_at'][:10] or '未知'} · "
            f"{stats['entries']} 条（{counts}）",
        ]
        if not items:
            lines.append("没有匹配的经验条目。")
            return "\n".join(lines)
        for entry in items:
            lines.append("")
            lines.append(f"- [{entry.status_label}] {entry.id}  ({entry.domain}/{entry.evidence})")
            lines.append(f"  {entry.title}")
            if entry.where:
                lines.append(f"  落地：{', '.join(entry.where)}")
            lines.append(f"  → {entry.fix}")
            if detail:
                lines.append(f"  根因：{entry.root_cause}")
                lines.append(f"  验证：{entry.verify}")
                if entry.url:
                    lines.append(f"  来源：{entry.url}")
        return "\n".join(lines)
