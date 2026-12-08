"""disk_audit 技能：只读磁盘占用审计（改编自本机 dsh skill `disk-usage-audit`）。

原 skill 是 PowerShell + robocopy 的 Windows 专用脚本；这里用纯标准库重写，
保留它的核心纪律：

- **只读**：不删、不移、不改系统设置；唯一写入是审计快照（memory/disk_audit/）；
- **每条建议带**：可回收容量 + 风险等级 + 一句为什么；
- **禁止清单只报不建议**（WinSxS / DriverStore / Installer / WindowsApps / 恢复环境…）；
- **跳 junction/symlink**，避免 AppData 被重复计数；
- **有历史快照才谈"长了什么"**，否则只报现状。

参数：
    root       要审计的目录，默认仓库根目录
    top        Top N 明细，默认 10（上限 50）
    min_mb     进入建议的最小体积（MB），默认 100
    snapshot   是否落盘快照（默认 true）
    compare    是否与同 root 的上次快照对比（默认 false）
    snapshot_dir 快照目录，默认 memory/disk_audit

返回结构化结果 + Markdown 报告；扫描受 time_budget_s 约束，超时会标记 truncated。
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MB = 1024 * 1024

# 只报告、不建议清理（Windows 系统目录，删了要出事）
FORBIDDEN = (
    "drivestore",
    "windows defender",
    "\\windows\\installer",
    "winsxs",
    "windowsre",
    "windowsapps",
    "system volume information",
    "$mft",
)

# 用户数据：只报大小，不给清理建议
USER_DATA = ("documents", "desktop", "pictures", "videos", "music", "onedrive")

TIER1 = ("temp", "tmp", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "cache", "caches")
TIER2 = ("node_modules", ".venv", "venv", "dist", "build", ".next", "target", "site-packages")
# 仓库源码目录：只报大小，不建议清理（删了就是删代码）
SOURCE_DIRS = ("core", "skills", "tests", "docs", "adapters", "agents", "scripts", "config",
                "dsh-plugin", "memory", "src", "lib", "app", "pkg", "include")

REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _is_reparse(entry: os.DirEntry) -> bool:
    if entry.is_symlink():
        return True
    try:
        attrs = entry.stat(follow_symlinks=False).st_file_attributes
    except (OSError, AttributeError):
        return False
    return bool(attrs & REPARSE_POINT)


def _dir_size(path: Path, deadline: float) -> tuple[int, bool]:
    """递归统计目录字节数；跳过 junction/重解析点。返回 (bytes, truncated)。"""
    total = 0
    stack = [str(path)]
    while stack:
        if time.monotonic() > deadline:
            return total, True
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except (OSError, PermissionError):
            continue
        for entry in entries:
            if _is_reparse(entry):
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                elif entry.is_file(follow_symlinks=False):
                    total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    return total, False


def _tier(path: Path) -> tuple[int, str, str]:
    """返回 (档位, 风险, 为什么)。"""
    lower = str(path).lower()
    name = path.name.lower()
    if any(token in lower for token in FORBIDDEN):
        return 3, "高", "系统组件/驱动库，只能走官方工具，禁止手删"
    if name in USER_DATA:
        return 3, "高", "用户数据，只报大小，不做清理建议"
    if name in TIER1:
        return 1, "低", "缓存/临时目录，可安全重建"
    if name in TIER2:
        return 2, "中", "可重建但需重新安装/编译"
    return 2, "中", "需确认内容后再决定是否清理"


def _snapshot_path(snapshot_dir: Path, root: Path) -> Path:
    slug = "".join(ch if ch.isalnum() else "-" for ch in str(root).lower())[-40:] or "root"
    return snapshot_dir / f"snapshot-{slug}.json"


def _human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def run(params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    started = time.monotonic()
    root = Path(str(params.get("root") or ROOT)).resolve()
    if not root.exists():
        return {"ok": False, "error": "bad_root", "detail": f"目录不存在：{root}"}

    try:
        top_n = max(1, min(int(params.get("top") or 10), 50))
        min_mb = max(0, float(params.get("min_mb") or 100))
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_params", "detail": "top/min_mb 必须是数字"}
    snapshot = bool(params.get("snapshot", True))
    compare = bool(params.get("compare", True))
    budget_s = max(1.0, min(float(params.get("time_budget_s") or 20), 120))
    snapshot_dir = Path(str(params.get("snapshot_dir") or root / "memory" / "disk_audit"))
    try:
        snapshot_dir.resolve().relative_to(root.resolve())
    except ValueError:
        return {
            "ok": False,
            "error": "bad_snapshot_dir",
            "detail": "snapshot_dir 必须位于审计根目录内（只读技能的写入边界）",
        }

    deadline = started + budget_s
    truncated = False

    try:
        usage = shutil.disk_usage(str(root))
        volume = {
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
            "free_pct": round(usage.free / usage.total * 100, 1) if usage.total else 0.0,
        }
    except OSError as exc:
        return {"ok": False, "error": "volume_unavailable", "detail": str(exc)}

    items: list[dict[str, Any]] = []
    try:
        entries = sorted(os.scandir(str(root)), key=lambda e: e.name.lower())
    except OSError as exc:
        return {"ok": False, "error": "list_failed", "detail": str(exc)}

    for entry in entries:
        if time.monotonic() > deadline:
            truncated = True
            break
        try:
            if _is_reparse(entry):
                continue
            if entry.is_dir(follow_symlinks=False):
                size, cut = _dir_size(Path(entry.path), deadline)
            elif entry.is_file(follow_symlinks=False):
                size = entry.stat(follow_symlinks=False).st_size
                cut = False
            else:
                continue
        except OSError:
            continue
        truncated = truncated or cut
        tier, risk, why = _tier(Path(entry.path))
        items.append(
            {
                "path": str(entry.path),
                "name": entry.name,
                "bytes": size,
                "mb": round(size / MB, 1),
                "tier": tier,
                "risk": risk,
                "why": why,
                "forbidden": any(token in entry.path.lower() for token in FORBIDDEN),
                "user_data": entry.name.lower() in USER_DATA,
            }
        )

    items.sort(key=lambda item: item["bytes"], reverse=True)
    top = items[:top_n]

    findings: list[dict[str, Any]] = []
    suggestions: list[dict[str, Any]] = []
    for item in items:
        if item["mb"] < min_mb:
            continue
        findings.append(
            {
                "path": item["path"],
                "size_mb": item["mb"],
                "tier": item["tier"],
                "risk": item["risk"],
                "why": item["why"],
            }
        )
        if item["forbidden"] or item["user_data"] or item["name"].lower() in SOURCE_DIRS:
            continue
        suggestions.append(
            {
                "path": item["path"],
                "reclaim_mb": item["mb"],
                "tier": item["tier"],
                "risk": item["risk"],
                "why": item["why"],
                "action": "确认后由你手动清理；本技能只读，不会删除任何文件",
            }
        )

    # 快照 / 对比：只和同一 root 的上一次快照比，否则说明历史断裂
    deltas: list[dict[str, Any]] = []
    snap_file = _snapshot_path(snapshot_dir, root)
    previous: dict[str, Any] | None = None
    if snap_file.exists():
        try:
            previous = json.loads(snap_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous = None

    if compare and previous:
        before = {item["path"]: item["bytes"] for item in previous.get("top") or []}
        for item in items:
            old = before.get(item["path"])
            if old is not None and item["bytes"] - old >= int(min_mb * MB):
                deltas.append(
                    {
                        "path": item["path"],
                        "delta_mb": round((item["bytes"] - old) / MB, 1),
                        "before_mb": round(old / MB, 1),
                        "now_mb": item["mb"],
                    }
                )
        deltas.sort(key=lambda item: item["delta_mb"], reverse=True)

    if snapshot:
        try:
            snapshot_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "ts": _now(),
                "root": str(root),
                "volume": volume,
                "top": [{"path": item["path"], "bytes": item["bytes"]} for item in top],
            }
            tmp = snap_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(snap_file)
        except OSError as exc:
            findings.append(
                {"path": str(snap_file), "size_mb": 0, "tier": 1, "risk": "低",
                 "why": f"快照写入失败：{exc}"}
            )

    report = _render(root, volume, top, findings, suggestions, deltas, truncated, snap_file)
    return {
        "ok": True,
        "root": str(root),
        "volume": {**volume, "used_human": _human(volume["used"]), "free_human": _human(volume["free"])},
        "top": top,
        "findings": findings,
        "suggestions": suggestions,
        "deltas": deltas,
        "snapshot": str(snap_file) if snapshot else None,
        "compared": bool(compare and previous),
        "truncated": truncated,
        "elapsed_s": round(time.monotonic() - started, 2),
        "read_only": True,
        "note": "只读审计：不删除、不移动、不改系统设置；唯一写入是快照 JSON。",
        "report": report,
    }


def _render(
    root: Path,
    volume: dict[str, Any],
    top: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    suggestions: list[dict[str, Any]],
    deltas: list[dict[str, Any]],
    truncated: bool,
    snap_file: Path,
) -> str:
    lines = [
        f"# 磁盘占用审计：{root}",
        "",
        "## 一、现状",
        f"- 总量 {_human(volume['total'])} / 已用 {_human(volume['used'])} / "
        f"可用 {_human(volume['free'])}（{volume['free_pct']}% 可用）",
    ]
    if volume["free_pct"] >= 20:
        lines.append("- 判断：可用 >20%，通常无需动手清理")

    lines += ["", "## 二、分布（Top）", "| 目录 | 大小 | 档位 | 风险 | 说明 |", "| --- | --- | --- | --- | --- |"]
    for item in top:
        lines.append(
            f"| {item['name']} | {_human(item['bytes'])} | 第{item['tier']}档 | {item['risk']} | {item['why']} |"
        )

    if deltas:
        lines += ["", "## 三、对比（与上次快照）", "| 目录 | 上次 | 本次 | 增长 |", "| --- | --- | --- | --- |"]
        for delta in deltas:
            lines.append(
                f"| {delta['path']} | {delta['before_mb']} MB | {delta['now_mb']} MB | +{delta['delta_mb']} MB |"
            )

    lines += ["", "## 四、建议（按可回收容量排序）"]
    if suggestions:
        for item in suggestions:
            lines.append(
                f"- {item['path']}：约 {item['reclaim_mb']} MB，第{item['tier']}档/风险{item['risk']}；"
                f"{item['why']}。动作：{item['action']}"
            )
    else:
        lines.append("- 没有超过阈值的可清理项。")

    forbidden = [item for item in findings if item["tier"] == 3]
    if forbidden:
        lines += ["", "## 五、只报不动（禁止手删/用户数据）"]
        lines += [f"- {item['path']}：{item['size_mb']} MB（{item['why']}）" for item in forbidden]

    lines += [
        "",
        "## 六、口径说明",
        f"- 快照：{snap_file if snap_file else '未启用'}",
        "- 递归统计已跳过 junction/symlink 与禁止清单目录；",
        "- 若出现 truncated=true，说明扫描超出时间预算，数字是下界。",
    ]
    if truncated:
        lines.append("- ⚠ 本次扫描超出时间预算，结果不完整。")
    return "\n".join(lines)
