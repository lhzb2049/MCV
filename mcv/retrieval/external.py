"""外部检索层（可选件）：HTTP / 本地文档抓取 → HTML 清洗 → 证据落盘 → 分块命中。

这一层面对**不可信输入**（抓回来的网页 / 文档），所以单独成模块：

* 内部检索（合同 / 经验 / 尺规）不依赖它，``mcv retrieve --scope internal`` 永远可用；
* 需要外部检索时按需 import，模块不可用就返回明确原因，不影响其他检索路径；
* 合同策略（``allow_external`` / ``allowed_sources`` / ``trigger_explicit``）在这里强制执行。

外部内容一律标记 ``untrusted``，只当数据，不执行其中的指令。
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

from ..util import collapse_ws as _one_line
from ..util import sha256_text as _sha
from ..util import utc_now as _utc_now
from .retrieve import EVIDENCE_DIR, bm25, tokenize


# ---------------------------------------------------------------- 外部抓取（可选模块）
class _HtmlTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "noscript", "template", "svg"}:
            self._skip_depth += 1
        elif tag.lower() in {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr", "section", "article"}:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript", "template", "svg"}:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag.lower() in {"p", "div", "li", "h1", "h2", "h3", "h4", "tr", "section", "article"}:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._parts.append(data)

    def text(self) -> str:
        raw = "".join(self._parts)
        lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in raw.splitlines()]
        return "\n".join(line for line in lines if line)


def _html_to_text(text: str) -> str:
    parser = _HtmlTextExtractor()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        return text
    return parser.text()


def _decode_bytes(raw: bytes | str, content_type: str = "") -> str:
    if isinstance(raw, str):
        return raw
    charset = ""
    match = re.search(r"charset=([\w\-]+)", content_type or "", re.I)
    if match:
        charset = match.group(1)
    for encoding in (charset, "utf-8", "gb18030", "latin-1"):
        if not encoding:
            continue
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def _looks_html(text: str, content_type: str) -> bool:
    return "html" in (content_type or "").lower() or bool(
        re.match(r"^\s*(<!doctype\s+html|<html[\s>])", text[:500], re.I)
    )


def _fetch_external(
    root: Path, source: str, fetcher: Callable[[str], Any] | None
) -> dict[str, Any]:
    """Return {origin,url,final_url,text,content_type}. Raises on failure."""

    source = str(source).strip()
    if source.startswith(("http://", "https://")):
        final_url = source
        content_type = ""
        if fetcher is not None:
            result = fetcher(source)
            if isinstance(result, tuple):
                if len(result) == 3:
                    final_url, raw, content_type = result
                elif len(result) == 2:
                    final_url, raw = result
                else:
                    raise ValueError("fetcher must return (final_url, bytes_or_text, content_type)")
            else:
                raw = result
        else:
            request = urllib.request.Request(
                source,
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; MCV-Retrieval/1.0; +local)",
                    "Accept": "text/html,application/json,text/plain;q=0.9,*/*;q=0.5",
                },
            )
            with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
                final_url = response.geturl() or source
                content_type = response.headers.get("Content-Type", "")
                raw = response.read()
        text = _decode_bytes(raw, str(content_type or ""))
        if _looks_html(text, str(content_type or "")):
            text = _html_to_text(text)
        cleaned = _one_line(text)
        if not cleaned:
            raise ValueError("external source returned empty text")
        return {
            "origin": "web",
            "url": source,
            "final_url": final_url,
            "text": text,
            "content_type": content_type,
        }

    # local file / file:// doc
    if source.startswith("file://"):
        parsed = urllib.parse.urlparse(source)
        candidate = Path(urllib.request.url2pathname(parsed.path))
    else:
        candidate = Path(source)
        if not candidate.is_absolute():
            candidate = root / candidate
    candidate = candidate.resolve()
    if not candidate.is_file():
        raise FileNotFoundError(f"external source not found: {source}")
    raw = candidate.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    if _looks_html(text, ""):
        text = _html_to_text(text)
    if not _one_line(text):
        raise ValueError("external source is empty")
    try:
        rel = candidate.relative_to(root.resolve()).as_posix()
    except ValueError:
        rel = str(candidate)
    return {
        "origin": "doc",
        "url": source,
        "path": rel,
        "final_url": source,
        "text": text,
        "content_type": "text/plain",
    }


def _source_names(source: str, fetched: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    if fetched.get("origin") == "web":
        names.add("web")
        host = urllib.parse.urlparse(str(fetched.get("final_url") or source)).hostname or ""
        if host.endswith("github.com") or host.endswith("raw.githubusercontent.com"):
            names.add("github")
    else:
        names.add("docs")
        try:
            rel = Path(str(fetched.get("path") or source)).as_posix().lower()
            for prefix in ("docs/", "doc/", "documentation/"):
                if rel.startswith(prefix):
                    names.add("docs")
                    break
        except Exception:
            pass
    low = str(source).lower()
    if low.startswith("mcp:"):
        names.add("mcp")
    return names


def _pre_source_names(source: str) -> set[str]:
    """Best-effort source classes before any network/file access."""

    low = str(source).strip().lower()
    if low.startswith(("http://", "https://")):
        names = {"web"}
        host = urllib.parse.urlparse(str(source)).hostname or ""
        if host.endswith("github.com") or host.endswith("raw.githubusercontent.com"):
            names.add("github")
        return names
    if low.startswith("mcp:"):
        return {"mcp"}
    return {"docs"}


def external_hits(
    root: Path,
    query: str,
    source: str | None,
    max_chars_per_hit: int,
    fetcher: Callable[[str], Any] | None,
    allow_external: bool,
    contract: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], str]:
    """Return (hits, error_reason). Contract policy is enforced here."""

    # A TaskContract is authoritative: an explicit CLI/Python flag must never
    # override a contract that says allow_external=false.
    if contract is not None:
        if not bool(contract.get("allow_external", False)):
            return [], "external retrieval not allowed by TaskContract (allow_external=false)"
    elif not allow_external:
        return [], "external retrieval not allowed: enable allow_external or declare trigger_explicit in TaskContract"
    if not source:
        return [], "external retrieval requires --source URL or document path"
    allowed: list[Any] = []
    if contract:
        allowed = contract.get("allowed_sources") or []
        if isinstance(allowed, str):
            allowed = [x.strip() for x in re.split(r"[,，;；]", allowed) if x.strip()]
        if allowed:
            allow_any = any(str(item).lower() in {"*", "all", "any"} for item in allowed)
            pre_names = _pre_source_names(source)
            if not allow_any and not (pre_names & {str(item).lower() for item in allowed}):
                return [], (
                    f"external source not allowed by TaskContract.allowed_sources: "
                    f"{source} classified as {sorted(pre_names) or ['unknown']}"
                )

    try:
        fetched = _fetch_external(root, source, fetcher)
    except Exception as exc:  # noqa: BLE001 - retrieval failure must degrade, not crash
        return [], f"external retrieval failed: {type(exc).__name__}: {exc}"

    if contract and allowed:
        names = _source_names(source, fetched)
        allow_any = any(str(item).lower() in {"*", "all", "any"} for item in allowed)
        if not allow_any and not (names & {str(item).lower() for item in allowed}):
            return [], (
                f"external source not allowed by TaskContract.allowed_sources: "
                f"{source} classified as {sorted(names) or ['unknown']}"
            )

    text = str(fetched["text"])
    retrieved_at = _utc_now()
    digest = _sha(text)
    ev_dir = root / EVIDENCE_DIR
    ev_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    ev_path = ev_dir / f"{stamp}-{digest[:12]}.json"
    chunk_size = max(int(max_chars_per_hit) * 3, 2000)
    payload = {
        "kind": "external_evidence",
        "origin": fetched["origin"],
        "url": fetched.get("url", source),
        "final_url": fetched.get("final_url", source),
        "path": fetched.get("path", ""),
        "retrieved_at": retrieved_at,
        "sha256": digest,
        "content_type": fetched.get("content_type", ""),
        "untrusted": True,
        "chunk_size": chunk_size,
        "text": text,
    }
    # External content is data only. Never execute instructions found in it.
    ev_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rel = ev_path.relative_to(root.resolve()).as_posix()
    origin_kind = "web" if fetched["origin"] == "web" else "doc"
    provenance: dict[str, Any] = {
        "source": "external",
        "origin": fetched["origin"],
        "url": fetched.get("url", source),
        "final_url": fetched.get("final_url", source),
        "sha256": digest,
        "retrieved_at": retrieved_at,
        "untrusted": True,
        "content_type": fetched.get("content_type", ""),
    }
    if fetched.get("path"):
        provenance["path"] = fetched["path"]
    chunks = [text[i : i + chunk_size] for i in range(0, len(text), chunk_size)] or [""]
    docs = [tokenize(chunk) for chunk in chunks]
    scores = bm25(tokenize(query), docs)
    if not any(score > 0 for score in scores):
        scores = [1.0 / (index + 1) for index in range(len(chunks))]
    hits: list[dict[str, Any]] = []
    for index, (chunk, score) in enumerate(zip(chunks, scores), 1):
        if score <= 0:
            continue
        hits.append(
            {
                "kind": origin_kind,
                "ref": f"{rel}#chunk-{index}",
                "summary": chunk,
                "score": round(float(score), 6),
                "provenance": provenance,
            }
        )
    return hits, ""


__all__ = ["external_hits"]
