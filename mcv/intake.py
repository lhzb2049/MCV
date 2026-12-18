"""未命中 → intake：搜不到教训时，留一条待办，而不是死路。

借鉴 MisakaNet 的约定：检索没命中时返回 `no_match` **加一条可直接调用的 intake**，
让这次落空变成下一条教训的原料。

MCV 里的 intake 就是 `lessons.jsonl` 里 `type=intake` / `level=E0` 的一条记录；
它可以被复核后晋级成正式教训（见 `mcv/lessons.py` 的 promote）。
"""

from __future__ import annotations

from typing import Any


def build_intake(
    query: str,
    *,
    cause: str = "",
    domain: str = "",
    hint: str = "",
    source: str = "",
) -> dict[str, Any]:
    """构造一条 intake 草案（还没写盘）。"""

    return {
        "type": "intake",
        "level": "E0",
        "query": " ".join(str(query or "").split()),
        "cause": " ".join(str(cause or "").splitlines()).strip(),
        "domain": " ".join(str(domain or "").split()).strip(),
        "hint": " ".join(str(hint or "").splitlines()).strip(),
        "source": " ".join(str(source or "").split()).strip(),
        "result": "intake",
    }


__all__ = ["build_intake"]
