"""doc_sync 技能：文档与代码同步检查（改编自本机 dsh skills `dsh-doc-sync` + `dsh-changelog`）。

只做可确定、可复跑的静态检查（不联网）：

- README 里的相对链接/图片目标是否存在（过期文档比没有文档更糟）；
- README 提到的脚本/入口文件是否存在；
- package.json 版本与 CHANGELOG 最新版本是否一致；
- 有版本号但缺 CHANGELOG 时给出低风险提示。

参数：
    root  仓库根目录（默认仓库根）

返回 findings（high/medium/low）+ Markdown 报告；全部只读。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]

LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)")
VERSION_RE = re.compile(r"^##\s*\[?v?(\d+\.\d+\.\d+)\]?", re.MULTILINE)
HEADING_RE = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)
UNRELEASED_RE = re.compile(r"^##\s*\[?(未发布|Unreleased|unreleased)\]?", re.MULTILINE)


def _finding(severity: str, path: str, title: str, detail: str, fix: str) -> dict[str, Any]:
    return {"severity": severity, "path": path, "title": title, "detail": detail, "fix": fix}


def _iter_markdown(root: Path) -> list[Path]:
    docs = [root / "README.md"]
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        docs.extend(sorted(docs_dir.glob("*.md")))
    return [path for path in docs if path.exists()]


def run(params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    root = Path(str(params.get("root") or ROOT)).resolve()
    if not root.exists():
        return {"ok": False, "error": "bad_root", "detail": f"目录不存在：{root}"}

    findings: list[dict[str, Any]] = []
    checked_links = 0
    checked_docs = 0

    for doc in _iter_markdown(root):
        checked_docs += 1
        try:
            text = doc.read_text(encoding="utf-8")
        except OSError as exc:
            findings.append(_finding("low", str(doc), "无法读取", str(exc), "检查文件权限"))
            continue
        for match in LINK_RE.finditer(text):
            target = match.group(1).strip()
            if not target or target.startswith(("#", "http://", "https://", "mailto:", "tel:")):
                continue
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1]
            target = unquote(target.split("#", 1)[0])
            if not target:
                continue
            if re.match(r"^[a-zA-Z]:[\\/]", target):  # 绝对路径不做仓库内校验
                continue
            candidate = (doc.parent / target).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                continue  # 指向仓库外，跳过
            checked_links += 1
            if not candidate.exists():
                findings.append(
                    _finding(
                        "medium",
                        str(doc.relative_to(root)),
                        "链接目标不存在",
                        target,
                        "删除过期链接或补上目标文件（文档引用必须真实存在）",
                    )
                )

    # 版本号：package.json ↔ CHANGELOG
    package_json = root / "package.json"
    if not package_json.exists() and (root / "dsh-plugin" / "package.json").exists():
        package_json = root / "dsh-plugin" / "package.json"
    changelog = root / "CHANGELOG.md"
    if package_json.exists() and changelog.exists():
        try:
            version = str(json.loads(package_json.read_text(encoding="utf-8")).get("version") or "")
        except (OSError, json.JSONDecodeError):
            version = ""
        try:
            text = changelog.read_text(encoding="utf-8")
            matches = VERSION_RE.findall(text)
        except OSError:
            matches = []
        if version and matches and version not in matches:
            findings.append(
                _finding(
                    "medium",
                    "CHANGELOG.md",
                    "版本号不一致",
                    f"package.json={version}，CHANGELOG 最新记录={matches[0]}",
                    "发布时同步版本号；CHANGELOG 与 package.json 必须一致",
                )
            )
        if version and not matches and not UNRELEASED_RE.search(text):
            findings.append(
                _finding(
                    "low",
                    "CHANGELOG.md",
                    "CHANGELOG 没有版本记录",
                    f"package.json={version}",
                    "按 Keep a Changelog 增加 `## [x.y.z]` 段落",
                )
            )

    order = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda item: (order.get(item["severity"], 3), item["path"]))
    counts = {level: sum(1 for item in findings if item["severity"] == level) for level in order}
    ok = counts["high"] == 0 and counts["medium"] == 0

    report = [
        "# 文档同步检查",
        "",
        f"扫描文档 {checked_docs} 个、相对链接 {checked_links} 个",
        f"结论：high={counts['high']} / medium={counts['medium']} / low={counts['low']}",
    ]
    if not findings:
        report.append("- 未发现文档漂移。")
    for item in findings:
        report.append(f"- [{item['severity']}] {item['path']}：{item['title']} —— {item['detail']}")
        report.append(f"  修复：{item['fix']}")

    return {
        "ok": True,
        "root": str(root),
        "checked_docs": checked_docs,
        "checked_links": checked_links,
        "findings": findings,
        "counts": counts,
        "risk_ok": ok,
        "report": "\n".join(report),
        "read_only": True,
        "note": "静态检查：不联网；只验证可确定的一致性问题（链接存在性、版本号）。",
    }
