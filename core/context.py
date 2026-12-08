"""技能结果压缩：控制注入下一轮 LLM 上下文的体积（perf 审计瓶颈 4）。

问题：`Orchestrator` 把技能原始结果整段 `json.dumps` 塞进 tool 消息，生态清单这类
结果单次可达 130KB+（≈34k tokens），既烧预算又挤占上下文。

策略（保守、可回读）：
- 小结果（≤ max_bytes）原样返回，零行为变化；
- 大结果生成压缩视图：保留标量字段、长字符串截断、大数组只留 total + head；
- 完整结果落盘 `memory/context_results/<sha1>.json`，压缩视图带 `_full_ref`；
- 压缩后仍超限时逐级退化为最小摘要，保证上限。

只读：唯一写入是结果缓存（运行期产物，已 gitignore）。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MAX_BYTES = 8000
DEFAULT_HEAD_ITEMS = 5
STRING_LIMIT = 500


def _bytes(text: str) -> int:
    return len(text.encode("utf-8"))


def _clip_text(text: str, limit: int = STRING_LIMIT) -> str:
    return text if len(text) <= limit else text[:limit] + f"…（截断 {len(text) - limit} 字）"


def _compact_value(value: Any, head_items: int) -> Any:
    if isinstance(value, str):
        return _clip_text(value)
    if isinstance(value, list):
        if _bytes(json.dumps(value, ensure_ascii=False)) <= 1200:
            return value
        return {"_total": len(value), "head": value[:head_items]}
    if isinstance(value, dict):
        if _bytes(json.dumps(value, ensure_ascii=False)) <= 1200:
            return value
        keys = list(value.keys())
        head = {key: value[key] for key in keys[:3]}
        return {"_total_keys": len(keys), "keys": keys[:20], "head": _compact_value(head, head_items)}
    return value


def compact_tool_result(
    result: dict[str, Any],
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    head_items: int = DEFAULT_HEAD_ITEMS,
    store_dir: str | Path | None = None,
) -> str:
    """把一次技能结果转成可安全注入上下文的字符串；必要时返回压缩视图。"""

    if not isinstance(result, dict):
        result = {"ok": True, "data": result}
    raw = json.dumps(result, ensure_ascii=False)
    if _bytes(raw) <= max_bytes:
        return raw

    ref = ""
    if store_dir is not None:
        try:
            directory = Path(store_dir)
            directory.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
            path = directory / f"{digest}.json"
            if not path.exists():
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_text(raw, encoding="utf-8")
                tmp.replace(path)
            ref = str(path)
        except OSError:
            ref = ""

    compact: dict[str, Any] = {
        "_compacted": True,
        "_original_bytes": _bytes(raw),
    }
    if ref:
        compact["_full_ref"] = ref
    for key in ("ok", "skill", "error", "note", "read_only"):
        if key in result:
            compact[key] = result[key]
    for key, value in result.items():
        if key in compact:
            continue
        compact[key] = _compact_value(value, head_items)

    text = json.dumps(compact, ensure_ascii=False)
    if _bytes(text) <= max_bytes:
        return text

    # 仍然超限：退化为最小摘要（完整内容在 _full_ref）
    minimal = {
        "_compacted": True,
        "_original_bytes": compact["_original_bytes"],
        "ok": result.get("ok"),
        "skill": result.get("skill"),
        "error": result.get("error", ""),
        "keys": list(result.keys())[:20],
    }
    if ref:
        minimal["_full_ref"] = ref
    return json.dumps(minimal, ensure_ascii=False)
