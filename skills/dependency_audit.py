"""dependency_audit 技能：依赖与安装风险审计（改编自本机 dsh skill `dsh-dependency-audit`）。

不联网、不查漏洞库，只做**可确定的静态检查**：

- requirements.txt：是否锁版本（`==`）、是否 git/URL/本地路径来源、是否 editable；
- package.json：依赖范围是否精确（`^`/`~`/`*`/`latest`）、生命周期脚本
  （preinstall/install/postinstall/prepare）——安装依赖=执行第三方代码，这是最高危项；
- 锁文件：声明了依赖却没有 lockfile → 不可复现；
- 仓库是否"零依赖"（本项目的卖点）：统计第三方声明数量。

参数：
    root    仓库根目录（默认仓库根）
    strict  是否把"未锁版本"也升级为 high（默认 false）

返回 findings（severity: high/medium/low）+ 风险摘要；全部只读。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

HOOKS = ("preinstall", "install", "postinstall", "prepare", "prepublish", "prepublishOnly")
RANGE_PREFIXES = ("^", "~", "*", ">", "<", "latest", "next", "beta", "rc")


def _finding(severity: str, path: str, title: str, detail: str, fix: str) -> dict[str, Any]:
    return {"severity": severity, "path": path, "title": title, "detail": detail, "fix": fix}


def _audit_requirements(path: Path, strict: bool) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return [_finding("low", str(path), "无法读取", str(exc), "检查文件权限")]

    for number, raw in enumerate(lines, start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        where = f"{path}:{number}"
        lowered = line.lower()
        if lowered.startswith(("-e ", "--editable")):
            findings.append(
                _finding("high", where, "editable 安装", line,
                         "可编辑安装会把本地目录暴露给运行环境，确认来源后再用")
            )
            continue
        if lowered.startswith(("-r ", "-c ", "--requirement", "--constraint")):
            continue
        if lowered.startswith(("git+", "http://", "https://", "file:", "svn+", "hg+")):
            findings.append(
                _finding("medium", where, "非包索引来源", line,
                         "URL/git 依赖不可复现且可能漂移，尽量固定 commit 或改用发布包")
            )
            continue
        if lowered.startswith("--"):
            continue
        if "==" not in line and "===" not in line:
            severity = "high" if strict else "low"
            findings.append(
                _finding(severity, where, "版本未锁定", line,
                         "用 `包==版本` 固定；未锁定的依赖会在不同机器装出不同版本")
            )
    return findings


def _audit_package_json(path: Path, root: Path, strict: bool) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [_finding("low", str(path), "无法解析", str(exc), "检查 JSON 语法")]

    declared = 0
    for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        deps = data.get(section) or {}
        if not isinstance(deps, dict):
            continue
        for name, spec in deps.items():
            declared += 1
            spec_text = str(spec)
            where = f"{path}:{section}.{name}"
            if spec_text.startswith(RANGE_PREFIXES) or spec_text in ("", "*", "latest"):
                severity = "high" if strict else "medium"
                findings.append(
                    _finding(severity, where, "版本范围不精确", f"{name}@{spec_text}",
                             "生产依赖用精确版本；范围漂移会让构建不可复现")
                )
            if spec_text.startswith(("file:", "link:", "git+", "http")):
                findings.append(
                    _finding("medium", where, "本地/远程直连依赖", f"{name}@{spec_text}",
                             "确认路径稳定性；CI 上可能不存在该路径")
                )

    scripts = data.get("scripts") or {}
    if isinstance(scripts, dict):
        for hook in HOOKS:
            command = scripts.get(hook)
            if command:
                findings.append(
                    _finding("high", f"{path}:scripts.{hook}", "安装期脚本会执行第三方代码",
                             str(command), "装依赖前读一遍该脚本；不需要就删掉")
                )

    if declared:
        lock_candidates = ("package-lock.json", "pnpm-lock.yaml", "yarn.lock")
        if not any((root / name).exists() for name in lock_candidates):
            findings.append(
                _finding("medium", str(root), "缺少锁文件",
                         f"声明了 {declared} 个依赖，但没有 package-lock.json/pnpm-lock.yaml/yarn.lock",
                         "提交锁文件，保证可复现安装")
            )
    return findings


def run(params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    root = Path(str(params.get("root") or ROOT)).resolve()
    strict = bool(params.get("strict", False))
    if not root.exists():
        return {"ok": False, "error": "bad_root", "detail": f"目录不存在：{root}"}

    findings: list[dict[str, Any]] = []
    scanned: list[str] = []
    declared_total = 0

    for name in ("requirements.txt", "requirements-dev.txt"):
        path = root / name
        if path.exists():
            scanned.append(name)
            findings.extend(_audit_requirements(path, strict))

    package_json = root / "package.json"
    if not package_json.exists() and (root / "dsh-plugin" / "package.json").exists():
        package_json = root / "dsh-plugin" / "package.json"
    if package_json.exists():
        scanned.append(str(package_json.relative_to(root)))
        try:
            data = json.loads(package_json.read_text(encoding="utf-8"))
            for section in ("dependencies", "devDependencies"):
                section_data = data.get(section) or {}
                if isinstance(section_data, dict):
                    declared_total += len(section_data)
        except (OSError, json.JSONDecodeError):
            pass
        findings.extend(_audit_package_json(package_json, package_json.parent, strict))

    order = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda item: (order.get(item["severity"], 3), item["path"]))
    counts = {level: sum(1 for item in findings if item["severity"] == level) for level in order}
    ok = counts["high"] == 0

    report = ["# 依赖审计", ""]
    if not scanned:
        report.append("没有找到 requirements.txt 或 package.json。")
    else:
        report.append(f"扫描：{', '.join(scanned)}")
        report.append(f"结论：high={counts['high']} / medium={counts['medium']} / low={counts['low']}")
        for item in findings:
            report.append(f"- [{item['severity']}] {item['path']}：{item['title']} —— {item['detail']}")
            report.append(f"  修复：{item['fix']}")
        if ok:
            report.append("- 没有 high 级问题。")

    return {
        "ok": True,
        "root": str(root),
        "scanned": scanned,
        "declared_third_party": declared_total,
        "findings": findings,
        "counts": counts,
        "risk_ok": ok,
        "stdlib_first": declared_total == 0,
        "report": "\n".join(report),
        "read_only": True,
        "note": "静态审计，不联网、不查安全告警库；只覆盖可确定的安装风险。",
    }
