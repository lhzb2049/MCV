"""记忆沉淀（Python 内置 sqlite3，零第三方依赖）+ 上下文压缩。

Phase 3 起增加两个能力：
- **去重更新**：新经验与已有 `task_summary` 相似度极高时，更新旧记录而不是新增；
- **垃圾回收**：`gc_memory(max_records)` 合并相似记录并裁掉最旧记录；
  `forget(id)` 供 `moss --forget <id>` 精确清理被污染的记忆。

表结构与 Phase 2 一致：
    experiences(id, task_summary, successful_sop, timestamp)

`summarize_context` 仍然负责长历史压缩（启发式，可选接模型精炼）。
"""

from __future__ import annotations

import difflib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from core.types import Message

SCHEMA = """
CREATE TABLE IF NOT EXISTS experiences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_summary TEXT NOT NULL,
    successful_sop TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    layer TEXT NOT NULL DEFAULT 'L4'
);
CREATE INDEX IF NOT EXISTS idx_experiences_task ON experiences(task_summary);
CREATE TABLE IF NOT EXISTS run_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_summary TEXT NOT NULL,
    total_tokens INTEGER NOT NULL,
    steps INTEGER NOT NULL,
    hitl_denials INTEGER NOT NULL,
    status TEXT NOT NULL,
    timestamp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_run_metrics_task ON run_metrics(task_summary);
CREATE TABLE IF NOT EXISTS usage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    kind TEXT NOT NULL,
    task_summary TEXT NOT NULL,
    provider TEXT NOT NULL,
    skills TEXT NOT NULL,
    llm_calls INTEGER NOT NULL,
    prompt_tokens INTEGER NOT NULL,
    completion_tokens INTEGER NOT NULL,
    elapsed_ms INTEGER NOT NULL,
    status TEXT NOT NULL,
    bypass INTEGER NOT NULL DEFAULT 0,
    experience_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_usage_timestamp ON usage_events(timestamp);
CREATE TABLE IF NOT EXISTS experience_meta (
    experience_id INTEGER PRIMARY KEY,
    payload TEXT NOT NULL
);
"""

MAX_TASK_SUMMARY = 400
MAX_SOP = 2000
DEFAULT_DEDUPE_THRESHOLD = 0.92


def _like(term: str) -> str:
    """构造 LIKE 参数，转义 % _ \\，避免用户输入被当成通配符。"""

    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _keywords(query: str, limit: int = 12) -> list[str]:
    """中英混排的轻量关键词：按标点切分 + 中文 2~4 字滑窗。"""

    raw = (query or "").strip()
    if not raw:
        return []

    tokens = [t for t in re.split(r"[\s,，。;；:：/\\|、]+", raw) if len(t) >= 2]
    words: list[str] = []

    def add(word: str) -> bool:
        if word and word not in words:
            words.append(word)
        return len(words) >= limit

    for token in tokens:
        if add(token):
            break
        if re.search(r"[\u4e00-\u9fff]", token) and len(token) > 2:
            for size in (2, 3, 4):
                for start in range(0, len(token) - size + 1):
                    if add(token[start : start + size]):
                        return words[:limit]
    return words[:limit]


def normalize_task(text: str) -> str:
    """归一化任务文本：去空白/标点、转小写，用于相似度比较。"""

    return re.sub(r"[\s\W_]+", "", (text or "").lower())


def task_similarity(a: str, b: str) -> float:
    """0~1 的相似度（difflib，够用且零依赖）。"""

    left, right = normalize_task(a), normalize_task(b)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    return difflib.SequenceMatcher(None, left, right).ratio()


class MemoryStore:
    def __init__(
        self,
        path: str | Path = "memory/experience.sqlite3",
        *,
        dedupe_threshold: float = DEFAULT_DEDUPE_THRESHOLD,
    ) -> None:
        self.path = Path(path)
        self.dedupe_threshold = float(dedupe_threshold)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(experiences)")}
            if "layer" not in columns:
                conn.execute("ALTER TABLE experiences ADD COLUMN layer TEXT NOT NULL DEFAULT 'L4'")

    @contextmanager
    def _connect(self):
        """每次操作新开连接，并在退出时**真正关闭**。

        `with sqlite3.Connection` 只管理事务、不关连接；旧实现会让句柄一直悬着，
        Windows 下文件被锁住（测试临时目录 rmtree 失败，%TEMP% 泄漏）。
        """
        conn = sqlite3.connect(str(self.path), timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ---------------------------------------------------------------- 写入
    def save_experience(
        self,
        task_summary: str,
        successful_sop: str,
        timestamp: str | None = None,
        *,
        dedupe_threshold: float | None = None,
        metadata: dict[str, Any] | None = None,
        layer: str = "L4",
    ) -> int:
        """写入经验；若已有高度相似任务则更新该记录（去重），返回 id。

        metadata 用于极速通道：保存结构化 SOP（步骤 + 实际技能调用参数）。
        """

        threshold = self.dedupe_threshold if dedupe_threshold is None else float(dedupe_threshold)
        summary = (task_summary or "").strip()[:MAX_TASK_SUMMARY]
        sop = (successful_sop or "").strip()[:MAX_SOP]
        ts = timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")
        layer = layer if layer in {"L0", "L1", "L2", "L3", "L4"} else "L4"

        duplicate = self._find_similar(summary, threshold)
        with self._connect() as conn:
            if duplicate is not None:
                experience_id = int(duplicate["id"])
                conn.execute(
                    "UPDATE experiences SET successful_sop = ?, timestamp = ?, layer = ? WHERE id = ?",
                    (sop, ts, layer, experience_id),
                )
            else:
                cursor = conn.execute(
                    "INSERT INTO experiences(task_summary, successful_sop, timestamp, layer) VALUES (?, ?, ?, ?)",
                    (summary, sop, ts, layer),
                )
                experience_id = int(cursor.lastrowid or 0)
            if metadata is not None:
                conn.execute(
                    "INSERT INTO experience_meta(experience_id, payload) VALUES (?, ?)"
                    " ON CONFLICT(experience_id) DO UPDATE SET payload = excluded.payload",
                    (experience_id, json.dumps(metadata, ensure_ascii=False)),
                )
            conn.commit()
            return experience_id

    def _find_similar(self, summary: str, threshold: float, limit: int = 300) -> dict[str, Any] | None:
        if not summary or threshold <= 0:
            return None
        best: tuple[float, dict[str, Any]] | None = None
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, task_summary, successful_sop, timestamp FROM experiences ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        for row in rows:
            ratio = task_similarity(summary, row["task_summary"])
            if ratio >= threshold and (best is None or ratio > best[0]):
                best = (ratio, dict(row))
        return best[1] if best else None

    # ---------------------------------------------------------------- 检索
    def recall(self, query: str, k: int = 3) -> list[dict[str, Any]]:
        """关键词 LIKE 检索；没有命中就返回空（不硬塞无关经验）。"""

        words = _keywords(query)
        limit = max(1, int(k))
        with self._connect() as conn:
            if not words:
                return [dict(row) for row in conn.execute(
                    "SELECT id, task_summary, successful_sop, timestamp FROM experiences "
                    "ORDER BY id DESC LIMIT ?",
                    (limit,),
                )]
            clause = " OR ".join(
                "(task_summary LIKE ? ESCAPE '\\' OR successful_sop LIKE ? ESCAPE '\\')" for _ in words
            )
            params: list[Any] = []
            for word in words:
                params.extend([_like(word), _like(word)])
            params.append(limit)
            rows = conn.execute(
                f"SELECT id, task_summary, successful_sop, timestamp FROM experiences "
                f"WHERE {clause} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
            return [dict(row) for row in rows]

    def recent(self, limit: int = 5) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, task_summary, successful_sop, timestamp FROM experiences "
                "ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [dict(row) for row in rows]

    def entries(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, task_summary, successful_sop, timestamp FROM experiences ORDER BY id"
            ).fetchall()
            return [dict(row) for row in rows]

    # ------------------------------------------------------------ 运行指标
    def record_run_metrics(
        self,
        task_summary: str,
        total_tokens: int,
        steps: int,
        hitl_denials: int,
        status: str,
        timestamp: str | None = None,
    ) -> int:
        """记录一次运行的 token/步骤/审批拒绝指标，供 Meta-Agent 主动巡检使用。"""

        ts = timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO run_metrics(task_summary, total_tokens, steps, hitl_denials, status, timestamp)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    (task_summary or "").strip()[:MAX_TASK_SUMMARY],
                    max(0, int(total_tokens)),
                    max(0, int(steps)),
                    max(0, int(hitl_denials)),
                    str(status),
                    ts,
                ),
            )
            conn.commit()
            return int(cursor.lastrowid or 0)

    def record_usage(
        self,
        *,
        task_summary: str,
        provider: str,
        skills: list[str],
        llm_calls: int,
        prompt_tokens: int,
        completion_tokens: int,
        elapsed_ms: int,
        status: str,
        bypass: bool = False,
        experience_id: int | None = None,
        kind: str = "run",
        timestamp: str | None = None,
    ) -> int:
        """真实使用埋点：每次 run / delegation 一行，用来做取舍而不是猜。"""

        ts = timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO usage_events(timestamp, kind, task_summary, provider, skills, llm_calls,"
                " prompt_tokens, completion_tokens, elapsed_ms, status, bypass, experience_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ts,
                    str(kind or "run"),
                    (task_summary or "").strip()[:MAX_TASK_SUMMARY],
                    str(provider or "unknown"),
                    json.dumps(sorted({str(item) for item in skills if item}), ensure_ascii=False),
                    max(0, int(llm_calls)),
                    max(0, int(prompt_tokens)),
                    max(0, int(completion_tokens)),
                    max(0, int(elapsed_ms)),
                    str(status or "unknown"),
                    1 if bypass else 0,
                    int(experience_id) if experience_id is not None else None,
                ),
            )
            conn.commit()
            return int(cursor.lastrowid or 0)

    def usage_summary(self, limit: int = 500) -> dict[str, Any]:
        """最近 limit 条埋点的聚合视图。"""

        with self._connect() as conn:
            rows = conn.execute(
                "SELECT kind, provider, skills, llm_calls, prompt_tokens, completion_tokens,"
                " elapsed_ms, status, bypass, timestamp FROM usage_events ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        by_provider: dict[str, int] = {}
        by_status: dict[str, int] = {}
        by_kind: dict[str, int] = {}
        skills: dict[str, int] = {}
        tokens = calls = elapsed = bypass = 0
        for row in rows:
            by_provider[row["provider"]] = by_provider.get(row["provider"], 0) + 1
            by_status[row["status"]] = by_status.get(row["status"], 0) + 1
            by_kind[row["kind"]] = by_kind.get(row["kind"], 0) + 1
            tokens += int(row["prompt_tokens"]) + int(row["completion_tokens"])
            calls += int(row["llm_calls"])
            elapsed += int(row["elapsed_ms"])
            bypass += int(row["bypass"])
            for name in json.loads(row["skills"] or "[]"):
                skills[name] = skills.get(name, 0) + 1
        return {
            "runs": len(rows),
            "by_provider": by_provider,
            "by_status": by_status,
            "by_kind": by_kind,
            "bypass": bypass,
            "tokens": tokens,
            "llm_calls": calls,
            "avg_elapsed_ms": round(elapsed / len(rows), 1) if rows else 0,
            "top_skills": sorted(skills.items(), key=lambda item: item[1], reverse=True)[:10],
            "latest": rows[0]["timestamp"] if rows else None,
        }

    def gc_usage(self, *, keep: int = 2000, days: int = 30) -> dict[str, Any]:
        """裁剪使用埋点：保留「最近 keep 条」与「最近 days 天」的并集。

        日常使用下 usage_events 只增不减，长期会拖慢 `--usage` 聚合。
        保留策略取并集而不是交集：既不会因为跑得多而删掉当天数据，
        也不会因为长期不跑而丢掉最近 keep 条的对照样本。
        只删除，不改写历史；返回真实删除行数，便于人工核对。
        """

        keep = max(0, int(keep))
        days = max(1, int(days))
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        with self._connect() as conn:
            before = int(conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0])
            cursor = conn.execute(
                "DELETE FROM usage_events WHERE id NOT IN ("
                " SELECT id FROM (SELECT id FROM usage_events ORDER BY id DESC LIMIT ?)"
                " UNION SELECT id FROM usage_events WHERE timestamp >= ?)",
                (keep, cutoff),
            )
            deleted = int(cursor.rowcount or 0)
            conn.commit()
        return {
            "deleted": deleted,
            "before": before,
            "remaining": before - deleted,
            "keep": keep,
            "days": days,
            "cutoff": cutoff,
        }

    def recent_run_metrics(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, task_summary, total_tokens, steps, hitl_denials, status, timestamp"
                " FROM run_metrics ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [dict(row) for row in rows]

    # ------------------------------------------------------------ 极速通道
    def get_meta(self, experience_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM experience_meta WHERE experience_id = ?", (int(experience_id),)
            ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row["payload"])
        except json.JSONDecodeError:
            return None
        return payload if isinstance(payload, dict) else None

    def find_exact_experience(self, task: str, *, threshold: float = 0.9) -> dict[str, Any] | None:
        """语义匹配历史成功任务；返回最相似且 ≥ threshold 的一条（含结构化 SOP）。"""

        query = (task or "").strip()
        if not query:
            return None
        best: tuple[float, dict[str, Any]] | None = None
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, task_summary, successful_sop, timestamp FROM experiences ORDER BY id DESC LIMIT 300"
            ).fetchall()
            for row in rows:
                ratio = task_similarity(query, row["task_summary"])
                if ratio >= threshold and (best is None or ratio > best[0]):
                    best = (ratio, dict(row))
            if best is None:
                return None
            ratio, record = best
            record["similarity"] = round(ratio, 4)
            record["meta"] = self.get_meta(int(record["id"]))
            return record

    # ---------------------------------------------------------------- 删除
    def forget(self, experience_id: int) -> bool:
        """按 id 精确删除一条经验；返回是否真的删掉。"""

        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM experiences WHERE id = ?", (int(experience_id),))
            conn.execute("DELETE FROM experience_meta WHERE experience_id = ?", (int(experience_id),))
            conn.commit()
            return cursor.rowcount > 0

    def gc_memory(self, max_records: int = 100, *, dedupe_threshold: float | None = None) -> dict[str, int]:
        """垃圾回收：先合并相似任务（保留最新），再裁掉超过 max_records 的最旧记录。"""

        threshold = self.dedupe_threshold if dedupe_threshold is None else float(dedupe_threshold)
        max_records = max(1, int(max_records))
        with self._connect() as conn:
            rows = [dict(row) for row in conn.execute(
                "SELECT id, task_summary, successful_sop, timestamp FROM experiences ORDER BY id DESC"
            )]
        before = len(rows)

        kept: list[tuple[dict[str, Any], str]] = []
        remove_ids: list[int] = []
        normalized = [normalize_task(row["task_summary"]) for row in rows]
        for index, row in enumerate(rows):  # 从新到旧，旧的相似记录被合并掉
            key = normalized[index]
            duplicate = False
            for _, seen_key in kept:
                if not key or not seen_key:
                    continue
                if key == seen_key:
                    duplicate = True
                    break
                # 长度上界：ratio <= 2*min/(len1+len2)，先做零成本剪枝
                upper = 2.0 * min(len(key), len(seen_key)) / (len(key) + len(seen_key))
                if upper < threshold:
                    continue
                matcher = difflib.SequenceMatcher(None, key, seen_key)
                # quick_ratio 是 ratio 的上界：上界都低于阈值就不可能相似，省掉昂贵计算
                if matcher.quick_ratio() < threshold:
                    continue
                if matcher.ratio() >= threshold:
                    duplicate = True
                    break
            if duplicate:
                remove_ids.append(int(row["id"]))
            else:
                kept.append((row, key))

        deduped = len(remove_ids)
        trimmed = 0
        if len(kept) > max_records:
            trimmed = len(kept) - max_records
            remove_ids.extend(int(row["id"]) for row, _ in kept[max_records:])

        if remove_ids:
            with self._connect() as conn:
                conn.executemany("DELETE FROM experiences WHERE id = ?", [(i,) for i in remove_ids])
                conn.executemany("DELETE FROM experience_meta WHERE experience_id = ?", [(i,) for i in remove_ids])
                conn.commit()

        return {
            "before": before,
            "after": before - len(remove_ids),
            "deduped": deduped,
            "trimmed": trimmed,
            "max_records": max_records,
        }

    # ---------------------------------------------------------------- 统计
    def stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM experiences").fetchone()[0])
        latest = self.recent(1)
        with self._connect() as conn:
            by_layer = {
                str(row[0]): int(row[1])
                for row in conn.execute("SELECT layer, COUNT(*) FROM experiences GROUP BY layer")
            }
        return {
            "path": str(self.path),
            "experiences": total,
            "latest": latest[0]["timestamp"] if latest else None,
            "by_layer": by_layer,
        }


def summarize_context(messages: Iterable[Message], max_chars: int = 800, llm: Any | None = None) -> str:
    """把历史消息压缩成可塞回 Prompt 的短文本。

    llm 不为空时先尝试让模型做一次精炼；失败则退回启发式压缩，
    保证「压缩」这一步永远可用（不能因为压缩失败而阻塞主流程）。
    """

    msgs = list(messages)
    if not msgs:
        return ""

    if llm is not None:
        try:  # pragma: no cover - 需要真实模型
            raw = llm.complete(
                [
                    Message(
                        "system",
                        "你是上下文压缩器。用不超过 200 字的中文保留：任务目标、已完成的步骤、"
                        "关键数据、未决问题。只输出压缩结果。",
                    ),
                    Message("user", "\n".join(f"[{m.role}] {m.content}" for m in msgs)),
                ],
                model="summarizer",
            )
            text = (raw or "").strip()
            if text:
                return text[: max_chars * 2]
        except Exception:
            pass

    lines: list[str] = []
    for msg in msgs:
        text = " ".join((msg.content or "").split())
        if not text:
            continue
        label = msg.role + (f"/{msg.name}" if msg.name else "")
        if len(text) > 220:
            text = text[:220] + "…"
        lines.append(f"- {label}: {text}")
    joined = "\n".join(lines)
    if len(joined) <= max_chars:
        return joined
    head = int(max_chars * 0.35)
    tail = max_chars - head - 40
    return f"{joined[:head]}\n…（已压缩 {len(msgs)} 条历史）…\n{joined[-tail:]}"
