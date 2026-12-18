"""MCV 检索薄层（纯标准库）。

原则：检索是工具，不是固定流水线。
- 默认只返回摘要 + 证据指针，不把大段资料灌进上下文；
- 每条命中都有 provenance（来源、路径/URL、sha256、时间），external 永远标记 untrusted；
- 失败返回空列表 + reason，不抛异常阻塞主流程；
- 检索结果不自动写 FACTS；只有门禁绿证据才能由 Blackboard.promote_fact 提升。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SCOPES = {"internal", "skills", "external", "all"}
EVIDENCE_DIR = "mcv/retrieval/evidence_store"
MAX_TOP_K = 50


# ------------------------------------------------------------------ tokens
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")


# 分层推进的轮次：internal=1 / skills=2 / external=3（对应 max_retrieval_rounds）。
LAYER_ROUNDS = {"internal": 1, "skills": 2, "external": 3}


def tokenize(text: str) -> list[str]:
    text = (text or "").lower()
    tokens: list[str] = [m.group(0) for m in _WORD_RE.finditer(text) if len(m.group(0)) >= 1]
    for match in _CJK_RE.finditer(text):
        run = match.group(0)
        tokens.extend(list(run))
        tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


def _bm25(query_tokens: list[str], docs: list[list[str]]) -> list[float]:
    if not docs or not query_tokens:
        return [0.0] * len(docs)
    n = len(docs)
    avgdl = sum(len(doc) for doc in docs) / n or 1.0
    df: Counter[str] = Counter()
    for doc in docs:
        for token in set(doc):
            df[token] += 1
    qcount = Counter(query_tokens)
    k1, b = 1.5, 0.75
    scores: list[float] = []
    for doc in docs:
        tf = Counter(doc)
        length = len(doc) or 1
        score = 0.0
        for token, qtf in qcount.items():
            freq = tf.get(token, 0)
            if not freq:
                continue
            idf = math.log(1.0 + (n - df[token] + 0.5) / (df[token] + 0.5))
            denom = freq + k1 * (1.0 - b + b * length / avgdl)
            score += idf * (freq * (k1 + 1.0) / denom) * (1.0 + math.log(qtf))
        scores.append(score)
    return scores


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _one_line(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _clip(text: str, limit: int) -> tuple[str, bool]:
    if limit <= 0:
        return "", bool(text)
    if len(text) <= limit:
        return text, False
    if limit == 1:
        return "…", True
    return text[: limit - 1] + "…", True


def _snippet(text: str, query: str, limit: int) -> tuple[str, bool]:
    flat = _one_line(text)
    if len(flat) <= limit:
        return flat, False
    if limit <= 1:
        return "…", True
    lowered = flat.lower()
    positions: list[int] = []
    for token in tokenize(query):
        if len(token) < 2 and not token.isascii():
            continue
        idx = lowered.find(token.lower())
        if idx >= 0:
            positions.append(idx)
    start = 0
    if positions:
        start = max(0, min(positions) - max(0, limit // 5))
        start = min(start, max(0, len(flat) - (limit - 1)))
    return flat[start : start + limit - 1] + "…", True


def _empty(query: str, scope: str, reason: str, started: float, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "query": query,
        "scope": scope,
        "hits": [],
        "truncated": False,
        "cost": {"tokens_est": 0, "latency_ms": int((time.perf_counter() - started) * 1000)},
        "reason": reason,
        "citations": {"required": False, "total": 0, "uncited": 0},
        "rounds": {"limit": 0, "used": 0, "skipped": []},
    }
    result.update(extra)
    return result


def _finalize(
    hits: list[dict[str, Any]],
    *,
    top_k: int,
    max_chars_per_hit: int,
    max_total_chars: int,
    allow_full_ref: bool,
) -> tuple[list[dict[str, Any]], bool]:
    """Sort by score, apply dedupe/top_k/per-hit/total budgets."""

    hits = sorted(hits, key=lambda hit: float(hit.get("score", 0.0)), reverse=True)
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    truncated = False
    remaining = max_total_chars
    for hit in hits:
        ref = str(hit.get("ref", ""))
        if not ref or ref in seen:
            continue
        seen.add(ref)
        if len(out) >= top_k:
            break
        if hit.get("_truncated"):
            truncated = True
        summary = str(hit.get("summary", ""))
        if len(summary) > max_chars_per_hit:
            summary = summary[: max(0, max_chars_per_hit - 1)] + ("…" if max_chars_per_hit > 1 else "")
            truncated = True
        if remaining <= 0 or max_chars_per_hit <= 0:
            truncated = True
            break
        if len(summary) > remaining:
            if remaining <= 1:
                truncated = True
                break
            summary = summary[: remaining - 1] + "…"
            truncated = True
        remaining -= len(summary)
        item = dict(hit)
        item["summary"] = summary
        item["full_ref"] = item.get("ref") if allow_full_ref else None
        item.pop("_text", None)
        item.pop("_truncated", None)
        out.append(item)
    return out, truncated


# ------------------------------------------------------------- local sources
def _file_docs(root: Path) -> list[dict[str, Any]]:
    """Build internal docs (lessons/facts/contracts/tasks/toolbox index)."""

    docs: list[dict[str, Any]] = []

    def add(
        *,
        kind: str,
        ref: str,
        path: str,
        text: str,
        summary: str,
        sha: str,
        extra_prov: dict[str, Any] | None = None,
    ) -> None:
        prov = {"source": "internal", "path": path, "sha256": sha}
        if extra_prov:
            prov.update(extra_prov)
        docs.append(
            {
                "kind": kind,
                "ref": ref,
                "summary": summary,
                "text": text,
                "provenance": prov,
                "score": 0.0,
            }
        )

    def jsonl_docs(rel: str, kind: str, summary_fn: Callable[[dict[str, Any], str], str]) -> None:
        file_path = root / rel
        if not file_path.is_file():
            return
        try:
            raw_text = file_path.read_text(encoding="utf-8")
        except OSError:
            return
        file_sha = _sha(raw_text)
        for lineno, line in enumerate(raw_text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                data = None
            if isinstance(data, dict):
                summary = summary_fn(data, line)
                text = json.dumps(data, ensure_ascii=False) + " " + line
            else:
                summary = line.strip()
                text = line
            add(
                kind=kind,
                ref=f"{rel}#L{lineno}",
                path=rel,
                text=text,
                summary=summary,
                sha=file_sha,
                extra_prov={"line": lineno},
            )

    def lesson_summary(data: dict[str, Any], raw: str) -> str:
        gate = _one_line(str(data.get("gate", "")))
        result = str(data.get("result", ""))
        cause = _one_line(str(data.get("cause", "")))
        fix = _one_line(str(data.get("fix", "")))
        parts = []
        if gate:
            parts.append(f"gate: {gate}")
        if result:
            parts.append(f"result: {result}")
        if cause:
            parts.append(f"cause: {cause}")
        if fix:
            parts.append(f"fix: {fix}")
        if not parts:
            for key in ("title", "summary", "text", "note"):
                if data.get(key):
                    parts.append(_one_line(str(data[key])))
        return " | ".join(parts) or raw.strip()

    def fact_summary(data: dict[str, Any], raw: str) -> str:
        return _one_line(str(data.get("fact") or data.get("text") or raw))

    jsonl_docs("lessons.jsonl", "lesson", lesson_summary)
    jsonl_docs("blackboard/FACTS.jsonl", "fact", fact_summary)

    contracts_dir = root / "contracts"
    if contracts_dir.is_dir():
        for file_path in sorted(contracts_dir.glob("*.md")):
            if "TEMPLATE" in file_path.stem.upper() or file_path.stem.upper().startswith("CR-"):
                continue
            rel = file_path.relative_to(root).as_posix()
            try:
                raw_text = file_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            add(
                kind="contract",
                ref=rel,
                path=rel,
                text=raw_text,
                summary=raw_text,
                sha=_sha(raw_text),
            )

    tasks_dir = root / "blackboard" / "tasks"
    if tasks_dir.is_dir():
        for file_path in sorted(tasks_dir.glob("*.json")):
            if file_path.name.endswith(".tmp"):
                continue
            rel = file_path.relative_to(root).as_posix()
            try:
                raw_text = file_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            add(
                kind="evidence",
                ref=rel,
                path=rel,
                text=raw_text,
                summary=raw_text,
                sha=_sha(raw_text),
            )

    toolbox_index = root / "toolbox" / "INDEX.md"
    if toolbox_index.is_file():
        rel = "toolbox/INDEX.md"
        try:
            raw_text = toolbox_index.read_text(encoding="utf-8", errors="replace")
        except OSError:
            raw_text = ""
        if raw_text.strip():
            add(
                kind="skill_index",
                ref=rel,
                path=rel,
                text=raw_text,
                summary=raw_text,
                sha=_sha(raw_text),
            )
    return docs


# ------------------------------------------------------------------ skills
def _split_role(value: str) -> list[str]:
    if not value or value.strip() in {"-", "（空）", "(空)", "none", "无"}:
        return []
    parts = re.split(r"[,，;；]", value)
    return [part.strip() for part in parts if part.strip()]


def _nonempty(value: str) -> bool:
    return bool(value) and value.strip() not in {"-", "（空）", "(空)", "none", "无"}


def _toolbox_skills(root: Path) -> list[dict[str, Any]]:
    index = root / "toolbox" / "INDEX.md"
    if not index.is_file():
        return []
    try:
        raw_text = index.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    index_sha = _sha(raw_text)
    parsed: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    in_fence = False
    for lineno, raw in enumerate(raw_text.splitlines(), 1):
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
            current = {
                "name": name,
                "line": lineno,
                "fields": {},
            }
            parsed.append(current)
            continue
        if current is None:
            continue
        field_match = re.match(r"^[-*]\s+([A-Za-z_]+)\s*:\s*(.*)$", raw.strip())
        if not field_match:
            continue
        key = field_match.group(1).strip().lower()
        value = field_match.group(2).strip()
        if key in {"summary", "full", "entry", "support", "check", "avoid", "tags"}:
            current["fields"][key] = value
    # 只有包含真实摘要 / 全文 / 入口字段的小节才算候选，纯说明标题不进入索引。
    parsed = [
        item
        for item in parsed
        if any(item["fields"].get(key, "").strip() for key in ("summary", "full", "entry"))
    ]
    hits: list[dict[str, Any]] = []
    for item in parsed:
        name = item["name"]
        fields = item["fields"]
        summary_field = fields.get("summary", "")
        full_field = fields.get("full", "").strip()
        full_ref = ""
        full_text = ""
        if full_field:
            candidate = full_field.strip("` ")
            target = (root / candidate).resolve()
            try:
                target.relative_to(root.resolve())
                inside = True
            except ValueError:
                inside = False
            if inside and target.is_file():
                full_ref = target.relative_to(root.resolve()).as_posix()
                try:
                    full_text = target.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    full_text = ""
        if not full_ref:
            for candidate in (
                f"toolbox/{name}/SKILL.md",
                f"toolbox/{name}.md",
            ):
                candidate_path = root / candidate
                if candidate_path.is_file():
                    full_ref = candidate
                    try:
                        full_text = candidate_path.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        full_text = ""
                    break
        ref = full_ref or f"toolbox/INDEX.md#L{item['line']}"
        role_entry = fields.get("entry", "")
        hit: dict[str, Any] = {
            "kind": "skill",
            "name": name,
            "ref": ref,
            "summary": summary_field or _one_line(full_text)[:200] or name,
            "score": 0.0,
            "provenance": {
                "source": "toolbox",
                "path": full_ref or "toolbox/INDEX.md",
                "sha256": _sha(full_text) if full_text else index_sha,
            },
            "entry": role_entry if _nonempty(role_entry) else "",
            "support": _split_role(fields.get("support", "")),
            "check": _split_role(fields.get("check", "")),
            "avoid": _split_role(fields.get("avoid", "")),
        }
        if _nonempty(summary_field):
            hit["summary"] = summary_field
        search_text = " ".join(
            [
                name,
                summary_field,
                " ".join(fields.values()),
                full_text,
            ]
        )
        hit["_text"] = search_text
        hits.append(hit)
    return hits


def _skill_hits(root: Path, query: str) -> list[dict[str, Any]]:
    tool_hits = _toolbox_skills(root)
    docs = [tokenize(hit.get("_text", "")) for hit in tool_hits]
    scores = _bm25(tokenize(query), docs)
    out: list[dict[str, Any]] = []
    for hit, score in zip(tool_hits, scores):
        if score <= 0:
            continue
        item = dict(hit)
        item["score"] = round(float(score), 6)
        out.append(item)
    return out


# ---------------------------------------------------------------- external
def _external_hits(
    root: Path,
    query: str,
    source: str | None,
    max_chars_per_hit: int,
    fetcher: Callable[[str], Any] | None,
    allow_external: bool,
    contract: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], str]:
    """外部检索是可选层：模块不可用就降级为明确原因，不影响内部检索。"""

    try:
        from .external import external_hits
    except ImportError as exc:  # pragma: no cover - 取决于安装形态
        return [], f"external retrieval unavailable: {exc}"
    return external_hits(
        root, query, source, max_chars_per_hit, fetcher, allow_external, contract
    )


def _citation_for_hit(hit: dict[str, Any]) -> dict[str, Any] | None:
    """给命中配一条可核验的引用（文件 ref 或外部 URL + sha）。"""

    prov = hit.get("provenance") or {}
    url = str(prov.get("url") or "")
    if url:
        return {
            "kind": "url",
            "url": url,
            "sha256": str(prov.get("sha256") or ""),
            "retrieved_at": str(prov.get("retrieved_at") or ""),
        }
    ref = str(hit.get("ref") or "")
    if ref:
        return {"kind": "file", "ref": ref, "sha256": str(prov.get("sha256") or "")}
    return None


# ------------------------------------------------------------------ public
def retrieve(
    root: str | Path,
    query: str,
    scope: str = "internal",
    top_k: int = 5,
    max_chars_per_hit: int = 1200,
    max_total_chars: int = 6000,
    allow_full_ref: bool = True,
    source: str | None = None,
    allow_external: bool = False,
    contract: dict[str, Any] | None = None,
    fetcher: Callable[[str], Any] | None = None,
    require_citations: bool = False,
    max_rounds: int | None = None,
) -> dict[str, Any]:
    """On-demand retrieval. Always returns a dict; expected failures are in `reason`."""

    started = time.perf_counter()
    query = "" if query is None else str(query)
    root_path = Path(root).resolve()
    if not query.strip():
        return _empty(query, str(scope), "query is empty", started)
    if scope not in SCOPES:
        return _empty(query, str(scope), f"invalid scope: {scope!r}", started)
    try:
        top_k_int = max(1, min(int(top_k), MAX_TOP_K))
        per_hit = int(max_chars_per_hit)
        total_chars = int(max_total_chars)
    except (TypeError, ValueError):
        return _empty(query, scope, "budgets/top_k must be integers", started)
    if per_hit <= 0 or total_chars <= 0:
        return _empty(query, scope, "max_chars_per_hit and max_total_chars must be positive", started)
    if contract is not None and not isinstance(contract, dict):
        if hasattr(contract, "to_dict"):
            contract = contract.to_dict()
        else:
            return _empty(query, scope, "contract policy must be a dict", started)
    rounds_limit = 3
    if max_rounds is not None:
        try:
            rounds_limit = max(1, min(int(max_rounds), max(LAYER_ROUNDS.values())))
        except (TypeError, ValueError):
            return _empty(query, scope, "max_rounds must be an integer", started)

    try:
        query_tokens = tokenize(query)
        context_refs: list[str] = []
        if contract:
            raw_refs = contract.get("context_refs")
            if isinstance(raw_refs, list):
                context_refs = [str(item).strip() for item in raw_refs if str(item).strip()]
        if context_refs:
            # 合同声明的取材关键词并入查询：context_refs 从「纯声明」变成真实检索输入。
            query_tokens = query_tokens + tokenize(" ".join(context_refs))
        hits: list[dict[str, Any]] = []
        reasons: list[str] = []

        wanted_layers = {
            "internal": ["internal"],
            "skills": ["skills"],
            "external": ["external"],
            "all": ["internal", "skills", "external"],
        }[scope]
        allowed_layers = [layer for layer in wanted_layers if LAYER_ROUNDS[layer] <= rounds_limit]
        rounds_skipped = [layer for layer in wanted_layers if layer not in allowed_layers]
        if rounds_skipped:
            reasons.append(
                "max_retrieval_rounds={0} 限制了检索轮次，跳过：{1}".format(
                    rounds_limit, ",".join(rounds_skipped)
                )
            )

        if "internal" in allowed_layers:
            docs = _file_docs(root_path)
            docs_tokens = [
                tokenize(str(doc.get("text", "")) + " " + str(doc.get("kind", "")))
                for doc in docs
            ]
            scores = _bm25(query_tokens, docs_tokens)
            for doc, score in zip(docs, scores):
                if score <= 0:
                    continue
                snippet, was_clipped = _snippet(str(doc.get("summary", "")), query, per_hit)
                hits.append(
                    {
                        "kind": doc["kind"],
                        "ref": doc["ref"],
                        "summary": snippet,
                        "score": round(float(score), 6),
                        "provenance": doc["provenance"],
                        "_truncated": was_clipped,
                    }
                )

        if "skills" in allowed_layers:
            for hit in _skill_hits(root_path, query):
                item = dict(hit)
                item["summary"] = _one_line(str(item.get("summary", "")))
                hits.append(item)

        if "external" in allowed_layers:
            ext_hits: list[dict[str, Any]] = []
            ext_reason = ""
            if scope == "external" or source:
                ext_hits, ext_reason = _external_hits(
                    root_path,
                    query,
                    source,
                    per_hit,
                    fetcher,
                    allow_external,
                    contract,
                )
                if ext_reason:
                    reasons.append(ext_reason)
                for hit in ext_hits:
                    hit["summary"] = _one_line(str(hit.get("summary", "")))
                    hits.append(hit)

        final_hits, truncated = _finalize(
            hits,
            top_k=top_k_int,
            max_chars_per_hit=per_hit,
            max_total_chars=total_chars,
            allow_full_ref=allow_full_ref,
        )
        uncited = 0
        for hit in final_hits:
            citation = _citation_for_hit(hit)
            hit["citation"] = citation
            if citation is None:
                uncited += 1
                if require_citations:
                    hit["uncited"] = True
        if require_citations and uncited:
            reasons.append(f"{uncited} 条命中没有可核验引用（require_citations=true）")
        if not final_hits and not reasons:
            reasons.append(f"no matches in scope={scope}")
        result: dict[str, Any] = {
            "query": query,
            "scope": scope,
            "hits": final_hits,
            "truncated": truncated,
            "cost": {
                "tokens_est": int(math.ceil(sum(len(h.get("summary", "")) for h in final_hits) / 4)),
                "latency_ms": int((time.perf_counter() - started) * 1000),
            },
            "reason": "; ".join(reasons),
            "citations": {
                "required": bool(require_citations),
                "total": len(final_hits),
                "uncited": uncited,
            },
            "rounds": {
                "limit": rounds_limit,
                "used": len(allowed_layers),
                "skipped": rounds_skipped,
            },
        }
        if context_refs:
            result["query_expanded_with"] = context_refs
        return result
    except Exception as exc:  # noqa: BLE001 - retrieval must never block the workflow
        return _empty(query, scope, f"retrieval internal error: {type(exc).__name__}: {exc}", started)


# ----------------------------------------------------------------- readback
def read_full(root: str | Path, ref: str, max_chars: int | None = None) -> str:
    """Read full text behind an internal ref/full_ref or external evidence chunk."""

    if not ref or not isinstance(ref, str):
        raise ValueError("ref 不能为空")
    root_path = Path(root).resolve()
    path_part, _, anchor = ref.strip().partition("#")
    if path_part.startswith(("http://", "https://", "file://")):
        raise ValueError("read_full 只接受仓库内相对引用")
    candidate = Path(path_part)
    if candidate.is_absolute():
        raise ValueError("read_full 不接受绝对路径")
    resolved = (root_path / candidate).resolve()
    try:
        rel = resolved.relative_to(root_path).as_posix()
    except ValueError as exc:
        raise ValueError("ref 越出仓库根目录（path escape）") from exc
    if not resolved.is_file():
        raise FileNotFoundError(f"ref 指向的文件不存在：{path_part}")
    if anchor.startswith("L"):
        match = re.match(r"^L(\d+)(?:-L?(\d+))?$", anchor)
        if not match:
            raise ValueError(f"非法行号锚点：{anchor}")
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) else start
        if start < 1 or end < start:
            raise ValueError(f"非法行号范围：{anchor}")
        lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
        text = "\n".join(lines[start - 1 : end])
    elif anchor.startswith("chunk-"):
        if not rel.startswith(EVIDENCE_DIR + "/"):
            raise ValueError("chunk 锚点只能用于检索证据文件")
        try:
            payload = json.loads(resolved.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError("证据文件不是合法 JSON") from exc
        try:
            index = int(anchor.split("-", 1)[1])
        except (IndexError, ValueError) as exc:
            raise ValueError(f"非法 chunk 锚点：{anchor}") from exc
        if index < 1:
            raise ValueError(f"非法 chunk 锚点：{anchor}")
        chunk_size = int(payload.get("chunk_size") or 0)
        full_text = str(payload.get("text", ""))
        if chunk_size <= 0:
            raise ValueError("证据缺少 chunk_size")
        text = full_text[(index - 1) * chunk_size : index * chunk_size]
    elif anchor:
        raise ValueError(f"不支持的锚点：{anchor}")
    else:
        text = resolved.read_text(encoding="utf-8", errors="replace")
    if max_chars is not None:
        limit = int(max_chars)
        if limit < 0:
            raise ValueError("max_chars 不能为负")
        return text[:limit]
    return text


__all__ = ["read_full", "retrieve", "tokenize"]
