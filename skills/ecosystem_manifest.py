"""ecosystem_manifest 技能：只读盘点本机已安装的外部生态（改编自连接器市场的组织方式）。

Phase 4 的 `EcosystemRequired: workbuddy` 目前是硬编码；本技能回答一个更基础的问题：
**这台机器上到底装了哪些生态、各自有多少能力、有没有 MCP/凭据入口**，从而让
"需要外部生态" 的任务可以按清单路由，而不是拍脑袋。

扫描对象（全部只读，不需要网络）：
    ~/.workbuddy/connectors-marketplace-sources/**/connectors/<name>/skills/*
    ~/.workbuddy/plugins/cache/workbuddy-builtin/<pkg>/<version>/**
    ~/.codex/.tmp/plugins/plugins/<name>/skills/*（含 .codex-plugin / .mcp.json 标记）
    <dsh-root>/profiles/<profile>/node_modules/<pkg>/package.json（含 dsh.bundle 的）
    <dsh-root>/.dsh-pack/skills/<profile>/<skill>/SKILL.md

参数：
    home       用户目录，默认 USERPROFILE/HOME
    dsh_root   DSH 安装根，默认 D:/.dsh（不存在则跳过）
    limit      每个生态最多列多少条，默认 40
    include    只保留名字包含该子串的条目

返回 catalog（按生态分组）+ entries + Markdown 报告；不做安装、不读凭据内容。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MAX_SKILL_DEPTH = 4


def _user_home(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    return Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or "~").expanduser()


def _count_skills(base: Path, depth: int = 4) -> int:
    """统计 base 下深度 <= depth 的 SKILL.md 数量（scandir 迭代，避免逐层 Path 构造）。"""
    if not base.is_dir():
        return 0
    count = 0
    stack = [(str(base), 0)]
    while stack:
        current, level = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.is_file(follow_symlinks=False) and entry.name == "SKILL.md":
                        count += 1
                    elif level < depth and entry.is_dir(follow_symlinks=False):
                        stack.append((entry.path, level + 1))
        except OSError:
            continue
    return count


CACHE_VERSION = 1


def _signature(home: Path, dsh_root: Path) -> list[int]:
    """用四个根目录的 mtime 做缓存签名：装/删插件会改变它。"""
    roots = [
        home / ".workbuddy",
        home / ".codex" / ".tmp" / "plugins",
        dsh_root / "profiles",
        dsh_root / ".dsh-pack",
    ]
    sig: list[int] = []
    for root in roots:
        try:
            sig.append(int(root.stat().st_mtime_ns))
        except OSError:
            sig.append(0)
    return sig


def _load_cache(path: Path, signature: list[int], ttl_s: float) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("version") != CACHE_VERSION:
        return None
    if data.get("signature") != signature:
        return None
    age = time.time() - float(data.get("ts") or 0)
    if age < 0 or age > ttl_s:
        return None
    return data


def _save_cache(path: Path, signature: list[int], payload: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"version": CACHE_VERSION, "ts": time.time(), "signature": signature, **payload}
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _entry(ecosystem: str, name: str, path: Path, *, version: str = "", skills: int = 0,
           manifest: str = "", mcp: bool = False, kind: str = "") -> dict[str, Any]:
    return {
        "ecosystem": ecosystem,
        "name": name,
        "version": version,
        "kind": kind,
        "skills": skills,
        "manifest": manifest,
        "has_mcp": mcp,
        "path": str(path),
    }


def _scan_workbuddy(home: Path, deadline: float) -> tuple[list[dict[str, Any]], bool]:
    entries: list[dict[str, Any]] = []
    truncated = False
    connectors_root = home / ".workbuddy" / "connectors-marketplace-sources"
    if connectors_root.is_dir():
        for connector in sorted(connectors_root.glob("*/connectors/*")):
            if time.monotonic() > deadline:
                truncated = True
                break
            if not connector.is_dir():
                continue
            skills = _count_skills(connector / "skills")
            entries.append(
                _entry(
                    "workbuddy",
                    connector.name,
                    connector,
                    skills=skills,
                    kind="connector",
                    manifest="ai.workbuddy" if (connector / "ai.workbuddy").exists() else "",
                    mcp=(connector / ".mcp.json").exists(),
                )
            )

    builtin_root = home / ".workbuddy" / "plugins" / "cache" / "workbuddy-builtin"
    if builtin_root.is_dir():
        for package in sorted(builtin_root.iterdir()):
            if not package.is_dir():
                continue
            versions = [item for item in package.iterdir() if item.is_dir()]
            version = versions[0].name if versions else ""
            base = versions[0] if versions else package
            entries.append(
                _entry(
                    "workbuddy",
                    package.name,
                    package,
                    version=version,
                    skills=_count_skills(base),
                    kind="builtin",
                    mcp=(base / ".mcp.json").exists(),
                )
            )
    entries.sort(key=lambda item: (-item["skills"], item["name"]))
    return entries, truncated


def _scan_codex(home: Path, deadline: float) -> tuple[list[dict[str, Any]], bool]:
    entries: list[dict[str, Any]] = []
    truncated = False
    plugins_root = home / ".codex" / ".tmp" / "plugins" / "plugins"
    if not plugins_root.is_dir():
        return entries, truncated
    for plugin in sorted(plugins_root.iterdir()):
        if time.monotonic() > deadline:
            truncated = True
            break
        if not plugin.is_dir():
            continue
        manifest_dir = plugin / ".codex-plugin"
        manifest = ""
        if manifest_dir.is_dir():
            names = sorted(item.name for item in manifest_dir.glob("*.json"))
            manifest = names[0] if names else ".codex-plugin"
        entries.append(
            _entry(
                "codex",
                plugin.name,
                plugin,
                skills=_count_skills(plugin / "skills"),
                kind="plugin",
                manifest=manifest,
                mcp=(plugin / ".mcp.json").exists(),
            )
        )
    entries.sort(key=lambda item: (-item["skills"], item["name"]))
    return entries, truncated


def _scan_dsh(dsh_root: Path, deadline: float) -> tuple[list[dict[str, Any]], bool]:
    entries: list[dict[str, Any]] = []
    truncated = False
    profiles = dsh_root / "profiles"
    if profiles.is_dir():
        for profile in sorted(profiles.iterdir()):
            modules = profile / "node_modules"
            if not modules.is_dir():
                continue
            for package in sorted(modules.iterdir()):
                if time.monotonic() > deadline:
                    truncated = True
                    break
                package_json = package / "package.json"
                if not package_json.exists():
                    continue
                try:
                    data = json.loads(package_json.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                dsh_meta = data.get("dsh") if isinstance(data, dict) else None
                if not dsh_meta and not (package / "SKILL.md").exists():
                    continue
                entries.append(
                    _entry(
                        "dsh",
                        str(data.get("name") or package.name),
                        package,
                        version=str(data.get("version") or ""),
                        skills=1 if (package / "SKILL.md").exists() else 0,
                        kind="plugin" if dsh_meta else "skill",
                        manifest="package.json" if dsh_meta else "SKILL.md",
                    )
                )

    pack = dsh_root / ".dsh-pack" / "skills"
    if pack.is_dir():
        for profile in sorted(pack.iterdir()):
            if not profile.is_dir():
                continue
            skills = _count_skills(profile)
            entries.append(
                _entry("dsh", f"skill-pack:{profile.name}", profile, skills=skills, kind="skill-pack")
            )
    entries.sort(key=lambda item: (-item["skills"], item["name"]))
    return entries, truncated


def run(params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    home = _user_home(params.get("home"))
    dsh_root = Path(
        str(params.get("dsh_root") or os.getenv("DSH_HOME") or (Path.home() / ".dsh"))
    )
    try:
        limit = max(1, min(int(params.get("limit") or 40), 500))
    except (TypeError, ValueError):
        limit = 40
    include = str(params.get("include") or "").strip().lower()
    include_paths = bool(params.get("include_paths", False))
    try:
        budget_s = max(0.2, min(float(params.get("time_budget_s") or 3.0), 60.0))
    except (TypeError, ValueError):
        budget_s = 3.0
    cache_enabled = bool(params.get("cache", True))
    refresh = bool(params.get("refresh", False))
    try:
        ttl_s = max(10.0, min(float(params.get("cache_ttl_s") or 300.0), 86400.0))
    except (TypeError, ValueError):
        ttl_s = 300.0
    cache_path = Path(str(params.get("cache_dir") or ROOT / "memory" / "ecosystem_cache.json"))
    signature = _signature(home, dsh_root)

    entries: list[dict[str, Any]] = []
    warnings: list[str] = []
    truncated = False
    cached = False
    if cache_enabled and not refresh:
        hit = _load_cache(cache_path, signature, ttl_s)
        if hit is not None:
            entries = list(hit.get("entries") or [])
            warnings = list(hit.get("warnings") or [])
            truncated = bool(hit.get("truncated"))
            cached = True

    if not cached:
        deadline = time.monotonic() + budget_s
        if home.is_dir():
            workbuddy, cut1 = _scan_workbuddy(home, deadline)
            codex, cut2 = _scan_codex(home, deadline)
            entries.extend(workbuddy)
            entries.extend(codex)
            truncated = truncated or cut1 or cut2
        else:
            warnings.append(f"用户目录不存在：{home}")
        if dsh_root.is_dir():
            dsh_entries, cut3 = _scan_dsh(dsh_root, deadline)
            entries.extend(dsh_entries)
            truncated = truncated or cut3
        else:
            warnings.append(f"DSH 根目录不存在（已跳过）：{dsh_root}")
        if cache_enabled:
            _save_cache(
                cache_path,
                signature,
                {"entries": entries, "warnings": warnings, "truncated": truncated},
            )

    if include:
        entries = [item for item in entries if include in item["name"].lower()]

    total_entries = len(entries)
    by_ecosystem: dict[str, dict[str, Any]] = {}
    for item in entries:
        bucket = by_ecosystem.setdefault(
            item["ecosystem"], {"count": 0, "skills": 0, "with_mcp": 0}
        )
        bucket["count"] += 1
        bucket["skills"] += item["skills"]
        bucket["with_mcp"] += 1 if item["has_mcp"] else 0

    top = sorted(entries, key=lambda item: (-item["skills"], item["name"]))[:15]

    # 输出按生态截断，但 catalog 用全量统计，避免"上限把规模写小"
    capped: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    if include_paths:
        for ecosystem in by_ecosystem:
            by_ecosystem[ecosystem]["paths"] = []
    for item in entries:
        used = counts.get(item["ecosystem"], 0)
        if used >= limit:
            continue
        counts[item["ecosystem"]] = used + 1
        capped.append(item)
        if include_paths:
            by_ecosystem[item["ecosystem"]]["paths"].append(item["path"])
    entries = capped

    report = [f"# 本机外部生态清单（{home}）", ""]
    if cached:
        report.append(f"> 来自缓存（{cache_path}，TTL {int(ttl_s)}s）；需要重扫传 refresh=true。")
        report.append("")
    if not entries:
        report.append("未发现可识别的外部生态。")
    for ecosystem, bucket in sorted(by_ecosystem.items()):
        report.append(
            f"- {ecosystem}：{bucket['count']} 个条目，合计 {bucket['skills']} 个技能，"
            f"{bucket['with_mcp']} 个带 MCP 入口"
        )
    if top:
        report += ["", "## 技能数 Top", "| 生态 | 名称 | 技能数 | 类型 |", "| --- | --- | --- | --- |"]
        for item in top:
            report.append(f"| {item['ecosystem']} | {item['name']} | {item['skills']} | {item['kind']} |")
    if warnings:
        report += ["", "## 跳过/告警", *[f"- {line}" for line in warnings]]
    if truncated:
        report += ["", "> ⚠ 扫描超出时间预算，清单不完整（truncated=true）。"]
    report += ["", "只读清单：不安装、不调用、不读取任何凭据内容。"]

    return {
        "ok": True,
        "home": str(home),
        "dsh_root": str(dsh_root),
        "total_entries": total_entries,
        "catalog": by_ecosystem,
        "entries": entries,
        "top": top,
        "warnings": warnings,
        "truncated": truncated,
        "time_budget_s": budget_s,
        "cached": cached,
        "cache_path": str(cache_path),
        "report": "\n".join(report),
        "read_only": True,
        "note": "只读盘点：仅枚举目录/清单与技能数，不读取凭据、不安装插件；唯一写入是 memory/ 下的缓存 JSON。",
    }
