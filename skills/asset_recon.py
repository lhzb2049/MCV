"""asset_recon 技能：开工前对目标项目自有的代码库做只读资产盘点。

为什么需要它（2026-12-12 的教训）：
    在 goldbach 短窗多数命题上，我们先从零手写了约 1500 行
    Farey 剖分 / 有限 Parseval / 区间局部化，四天之后才发现目标仓库
    `goldbach-proofs` 里已经迁移了一整套 1126 文件的解析数论 Lean 库
    （lixiang90/AnalyticNumberTheory-Lean），含
    `WeightedFareySieve.weighted_farey_large_sieve`（加权 Farey 大筛）、
    `SieveMethods/PrimePairSelberg|UpperBound|MainTerm`（素数对筛）、
    `GallagherCore.gallagher_L2_interval`（Gallagher L^2 短区间不等式）。
    既有技能 `ecosystem_manifest` 只扫本机安装的生态，不扫目标项目自己的
    公开仓库，所以这一环是空的。

本技能回答三个问题（全部只读、离线、不联网）：
    1. 这个仓库有多大、代码集中在哪些目录？
    2. 我们关心的关键词，已经命中了多少文件、在哪些目录？
    3. 最近谁在提交什么（别人正在这块地上干什么）？

刻意不做的事：
    - 不改仓库、不写文件、不联网、不读凭据；
    - 不判断「这些命中是否真的可复用」——那是 Agent 的活，这里只给证据。

参数：
    root        仓库根目录（必填）
    keywords    关键词列表，或逗号分隔字符串（可空）
    exts        只统计这些扩展名，默认 [".lean"]
    topk        每个关键词最多列多少条样例，默认 8
    recent_days 最近提交回溯天数，默认 7；0 表示跳过 git 历史
    content_scan 为 True 时，文件名没命中就在文件内容里找（默认 True）
    max_files   内容扫描的文件数上限，默认 4000

返回：
    ok        bool
    root      归一化后的根目录
    total_files / by_ext / by_top_dir
    hits      {keyword: {count, dirs, samples}}
    recent_commits   [{sha, date, subject}]
    report    Markdown 摘要（可直接贴进工作记录）
    notes     本次做了什么、没做什么
"""

from __future__ import annotations

import os
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
MAX_SAMPLE_BYTES = 64 * 1024


def _split_keywords(raw: Any) -> list[str]:
    """关键词既接受 list 也接受逗号分隔字符串；去空、保序、去重。"""

    if raw is None:
        return []
    if isinstance(raw, str):
        parts: Iterable[str] = raw.replace("，", ",").split(",")
    elif isinstance(raw, (list, tuple)):
        parts = [str(x) for x in raw]
    else:
        parts = [str(raw)]
    out: list[str] = []
    for p in parts:
        p = p.strip()
        if p and p not in out:
            out.append(p)
    return out


def _norm_exts(raw: Any) -> list[str]:
    if raw is None:
        return [".lean"]
    if isinstance(raw, str):
        items = [x.strip() for x in raw.replace("，", ",").split(",")]
    else:
        items = [str(x).strip() for x in raw]
    out: list[str] = []
    for x in items:
        if not x:
            continue
        if not x.startswith("."):
            x = "." + x
        out.append(x.lower())
    return out or [".lean"]


def _git_files(root: Path) -> list[str] | None:
    """优先用 git 索引（快、且不受构建产物影响）；不是 git 仓库则返回 None。"""

    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "-r", "--name-only", "HEAD"],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    files = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return files or None


def _walk_files(root: Path) -> list[str]:
    """退路：文件系统遍历，跳过常见的重型目录。"""

    skip = {".git", "node_modules", ".lake", "build", "__pycache__", ".venv", "target"}
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip]
        rel = os.path.relpath(dirpath, root)
        rel = "" if rel == "." else rel.replace("\\", "/")
        for fn in filenames:
            out.append(f"{rel}/{fn}" if rel else fn)
    return out


def _recent_commits(root: Path, days: int) -> list[dict[str, str]]:
    if days <= 0:
        return []
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "log", f"--since={days} days ago",
             "--pretty=format:%h\t%ad\t%s", "--date=short", "-n", "40"],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    rows: list[dict[str, str]] = []
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            rows.append({"sha": parts[0], "date": parts[1], "subject": parts[2]})
    return rows


def _read_head(path: Path, size: int = MAX_SAMPLE_BYTES) -> str:
    try:
        with path.open("rb") as fh:
            blob = fh.read(size)
    except OSError:
        return ""
    return blob.decode("utf-8", errors="replace")


def _top_dir(rel: str, depth: int = 2) -> str:
    parts = rel.split("/")
    if len(parts) <= 1:
        return "(root)"
    return "/".join(parts[:depth])


def run(params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = dict(params or {})
    raw_root = params.get("root") or params.get("path")
    notes: list[str] = []

    if not raw_root:
        return {"ok": False, "error": "缺少 root 参数（目标项目仓库根目录）"}

    root = Path(str(raw_root)).expanduser()
    if not root.is_absolute():
        root = (ROOT / root).resolve()
    if not root.exists() or not root.is_dir():
        return {"ok": False, "error": f"目录不存在或不是目录: {root}", "root": str(root)}

    exts = _norm_exts(params.get("exts"))
    keywords = _split_keywords(params.get("keywords"))
    topk = max(1, min(int(params.get("topk") or 8), 50))
    days = int(params.get("recent_days") if params.get("recent_days") is not None else 7)
    content_scan = params.get("content_scan", True)
    max_files = max(0, int(params.get("max_files") or 4000))

    files = _git_files(root)
    if files is None:
        files = _walk_files(root)
        notes.append("git 索引不可用，退回文件系统遍历（可能包含未跟踪文件）")
    else:
        notes.append("文件清单取自 git 索引 HEAD")

    scoped = [f for f in files if any(f.lower().endswith(e) for e in exts)]
    notes.append(f"按扩展名 {exts} 过滤：{len(scoped)} / {len(files)} 个文件")

    by_ext: Counter[str] = Counter()
    for f in files:
        by_ext[os.path.splitext(f)[1].lower() or "(none)"] += 1

    by_top = Counter(_top_dir(f) for f in scoped)

    hits: dict[str, dict[str, Any]] = {}
    for kw in keywords:
        low = kw.lower()
        name_hits = [f for f in scoped if low in f.lower()]
        content_hits: list[str] = []
        if not name_hits and content_scan and max_files:
            for f in scoped[:max_files]:
                if low in _read_head(root / f).lower():
                    content_hits.append(f)
        matched = name_hits or content_hits
        hits[kw] = {
            "count": len(matched),
            "via": "filename" if name_hits else ("content" if content_hits else "none"),
            "dirs": dict(Counter(_top_dir(f) for f in matched).most_common(topk)),
            "samples": matched[:topk],
        }

    recent = _recent_commits(root, days)

    lines: list[str] = ["# 资产侦察报告", "", f"- 根目录：`{root}`"]
    lines.append(f"- 代码文件（{', '.join(exts)}）：**{len(scoped)}**（仓库文件总数 {len(files)}）")
    if by_top:
        lines.append("")
        lines.append("## 代码分布（按二级目录）")
        lines.append("")
        lines.append("| 目录 | 文件数 |")
        lines.append("| --- | --- |")
        for d, n in by_top.most_common(12):
            lines.append(f"| `{d}` | {n} |")
    if keywords:
        lines.append("")
        lines.append("## 关键词命中")
        lines.append("")
        lines.append("| 关键词 | 命中文件 | 来源 | 主要目录 |")
        lines.append("| --- | --- | --- | --- |")
        for kw in keywords:
            h = hits[kw]
            dirs = ", ".join(f"`{k}`({v})" for k, v in list(h["dirs"].items())[:4]) or "—"
            lines.append(f"| `{kw}` | {h['count']} | {h['via']} | {dirs} |")
    if recent:
        lines.append("")
        lines.append(f"## 最近 {days} 天的提交（前 10 条）")
        lines.append("")
        for r in recent[:10]:
            lines.append(f"- `{r['sha']}` {r['date']} {r['subject']}")
    lines.append("")
    lines.append("> 本报告只陈述「已有什么」，不判断可复用性。命中非零时，**先读再写**。")

    return {
        "ok": True,
        "root": str(root),
        "total_files": len(files),
        "scoped_files": len(scoped),
        "by_ext": dict(by_ext.most_common(20)),
        "by_top_dir": dict(by_top.most_common(30)),
        "keywords": keywords,
        "hits": hits,
        "recent_commits": recent[:20],
        "report": "\n".join(lines),
        "notes": notes,
    }
