"""github_explorer 技能：按关键词搜索 GitHub Stars 最高的仓库并抓取 README 摘要。

- 只用标准库 urllib（无需 requests）；
- 可选 `GITHUB_TOKEN` / params.token，提高限额；
- 网络不可用或 403 限流时返回结构化错误，不抛异常；
- `offline=True`（或 `MOSS_OFFLINE=1`）返回**明确标注的模拟数据**，供离线演示。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
UA = "MOSS-Lite/0.1 (+github-explorer)"
DEFAULT_LIMIT = 5
README_CHARS = 1500


def _fixtures(keyword: str) -> list[dict]:
    """离线演示数据：全部标记 simulated，避免被误当成真实项目。"""

    items = [
        {
            "full_name": "demo/agent-memory-kit",
            "stars": 18420,
            "description": "（离线演示数据）面向多 Agent 的长期记忆与压缩工具包",
            "language": "Python",
            "topics": ["llm", "agent", "memory"],
            "readme_excerpt": "# Agent Memory Kit\n\n用分层摘要与向量检索管理 Agent 长期记忆；支持按会话写入、按任务召回。",
        },
        {
            "full_name": "demo/tool-router",
            "stars": 12380,
            "description": "（离线演示数据）按任务复杂度动态路由工具与模型",
            "language": "TypeScript",
            "topics": ["agent", "routing", "cost"],
            "readme_excerpt": "# Tool Router\n\n根据 token 预算与任务复杂度选择工具池，内置成本熔断与缓存命中统计。",
        },
        {
            "full_name": "demo/prompt-forge",
            "stars": 9670,
            "description": "（离线演示数据）可测试的 Prompt 模板与回归基准",
            "language": "Python",
            "topics": ["prompt", "evaluation"],
            "readme_excerpt": "# Prompt Forge\n\n把 Prompt 当代码管理：版本化、A/B 对比、失败用例回归。",
        },
        {
            "full_name": "demo/agent-debate",
            "stars": 8420,
            "description": "（离线演示数据）多 Agent 辩论与仲裁协议",
            "language": "Go",
            "topics": ["multi-agent", "debate"],
            "readme_excerpt": "# Agent Debate\n\n提议者/审查者/裁判三角色，支持最多 N 轮反驳与人工裁决出口。",
        },
        {
            "full_name": "demo/skill-hotplug",
            "stars": 7150,
            "description": "（离线演示数据）运行期技能热插拔与依赖自愈",
            "language": "Rust",
            "topics": ["plugin", "hot-reload"],
            "readme_excerpt": "# Skill Hotplug\n\nManifest 驱动的技能注册表，文件变更后无需重启即可加载新能力。",
        },
    ]
    for index, item in enumerate(items, 1):
        item.update({"rank": index, "url": f"https://github.com/{item['full_name']}", "simulated": True})
    return items


def _headers(token: str | None) -> dict[str, str]:
    headers = {
        "User-Agent": UA,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _get_json(url: str, token: str | None, timeout: float) -> dict:
    request = urllib.request.Request(url, headers=_headers(token))
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 固定 GitHub 域名
        return json.loads(response.read().decode("utf-8", errors="replace"))


def _get_readme(full_name: str, token: str | None, timeout: float) -> str:
    request = urllib.request.Request(
        f"{API}/repos/{full_name}/readme",
        headers={**_headers(token), "Accept": "application/vnd.github.raw"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        raw = response.read(README_CHARS * 2)
    return raw.decode("utf-8", errors="replace")[:README_CHARS]


def _search_live(keyword: str, limit: int, token: str | None, timeout: float) -> list[dict]:
    query = urllib.parse.quote(f"{keyword} stars:>50")
    url = f"{API}/search/repositories?q={query}&sort=stars&order=desc&per_page={limit}"
    data = _get_json(url, token, timeout)
    items: list[dict] = []
    for rank, repo in enumerate((data.get("items") or [])[:limit], 1):
        full_name = str(repo.get("full_name") or "")
        excerpt = ""
        try:
            excerpt = _get_readme(full_name, token, timeout)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
            excerpt = str(repo.get("description") or "")[:README_CHARS]
        items.append(
            {
                "rank": rank,
                "full_name": full_name,
                "stars": int(repo.get("stargazers_count") or 0),
                "url": str(repo.get("html_url") or ""),
                "description": str(repo.get("description") or ""),
                "language": str(repo.get("language") or ""),
                "topics": list(repo.get("topics") or [])[:8],
                "readme_excerpt": excerpt,
                "simulated": False,
            }
        )
    return items


def run(params: dict | None = None) -> dict:
    params = params or {}
    keyword = str(params.get("keyword") or params.get("query") or "").strip()
    if not keyword:
        return {"ok": False, "error": "missing_keyword"}
    try:
        limit = max(1, min(10, int(params.get("limit") or DEFAULT_LIMIT)))
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    timeout = float(params.get("timeout") or 10)
    token = str(params.get("token") or os.getenv("GITHUB_TOKEN") or "") or None
    offline = bool(params.get("offline")) or os.getenv("MOSS_OFFLINE") == "1"

    if offline:
        return {
            "ok": True,
            "skill": "github_explorer",
            "keyword": keyword,
            "source": "fixture",
            "simulated": True,
            "items": _fixtures(keyword)[:limit],
            "warning": "离线模拟数据：网络不可用或显式离线，结果不代表真实仓库",
        }

    try:
        items = _search_live(keyword, limit, token, timeout)
        return {
            "ok": True,
            "skill": "github_explorer",
            "keyword": keyword,
            "source": "github",
            "simulated": False,
            "items": items,
        }
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "skill": "github_explorer",
            "error": "rate_limited" if exc.code in (403, 429) else "http_error",
            "status": exc.code,
            "detail": "GitHub API 限流或拒绝访问（可设置 GITHUB_TOKEN）",
        }
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {
            "ok": False,
            "skill": "github_explorer",
            "error": "network_error",
            "detail": str(exc),
        }
    except json.JSONDecodeError as exc:
        return {"ok": False, "skill": "github_explorer", "error": "bad_response", "detail": str(exc)}
