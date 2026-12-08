"""http_fetch 技能：只读 GET（无外网时返回结构化错误，不会拖垮流程）。"""

from __future__ import annotations

from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

MAX_BYTES = 200_000


def run(params: dict | None = None) -> dict:
    params = params or {}
    url = str(params.get("url") or "").strip()
    if not url:
        return {"ok": False, "error": "missing_url"}

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return {"ok": False, "error": "bad_scheme", "detail": "只允许 http/https"}

    limit = int(params.get("max_bytes") or MAX_BYTES)
    limit = max(1024, min(limit, MAX_BYTES))

    request = Request(url, headers={"User-Agent": "MOSS-Lite/0.1 (+readonly)"}, method="GET")
    try:
        with urlopen(request, timeout=10) as response:  # noqa: S310 - 仅允许 http/https
            raw = response.read(limit)
            charset = response.headers.get_content_charset() or "utf-8"
            return {
                "ok": True,
                "skill": "http_fetch",
                "url": url,
                "status": response.status,
                "headers": dict(response.headers.items()),
                "truncated": len(raw) >= limit,
                "body": raw.decode(charset, errors="replace"),
            }
    except HTTPError as exc:
        return {"ok": False, "error": "http_error", "status": exc.code, "detail": str(exc)}
    except URLError as exc:
        return {"ok": False, "error": "network_error", "detail": str(exc.reason)}
    except TimeoutError:
        return {"ok": False, "error": "timeout"}
    except Exception as exc:  # 兜底，保证技能永不抛出
        return {"ok": False, "error": "fetch_exception", "detail": repr(exc)}
