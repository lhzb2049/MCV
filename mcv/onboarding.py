"""MCV 展开教程清单、步骤彩蛋（语音 + 通知）和本机环境诊断。"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import branding

BASE_ROOT = Path(__file__).resolve().parents[1]
TOTAL_STEPS = 6

CHECKLIST: list[dict[str, Any]] = [
    {
        "id": "repo",
        "order": 1,
        "title": "拉取仓库成功",
        "goal": "git clone 后仓库结构完整：mcv/、gates/、tests/、scripts/、assets/ 可读。",
        "command": "git clone https://github.com/lhzb2049/MOSS-Lite.git && cd MOSS-Lite && python -m mcv doctor",
        "cue": "connect-success",
        "notification": "基地车已到位：mcv/、gates/、tests/、assets/ 齐全，准备检查本机环境。",
        "failure": "仓库文件不齐或无法读取；请重新克隆并检查目录。",
    },
    {
        "id": "env",
        "order": 2,
        "title": "本机环境就绪",
        "goal": "Python 3.11+、Node 20+、Git、Bash 可用；python -m mcv 可运行，mcv doctor 全绿。",
        "command": "python -m mcv doctor",
        "cue": "pair-success",
        "notification": "本机环境就绪：Python / Node / Git / Bash 检查通过。",
        "failure": "本机环境缺项；按 mcv doctor 的提示安装 Python 3.11+ / Node 20+ / Git Bash 后重试。",
    },
    {
        "id": "verify",
        "order": 3,
        "title": "系统自检通过",
        "goal": "bash scripts/verify.sh 全绿：单元测试、插件冒烟、文档检查、隔离自检。",
        "command": "bash scripts/verify.sh",
        "cue": "lesson-found",
        "notification": "系统自检通过：门禁、黑板、检索、插件冒烟全部正常。",
        "failure": "系统自检未通过；读 scripts/verify.sh 输出并修复后重跑。",
    },
    {
        "id": "unfold",
        "order": 4,
        "title": "正式展开完成",
        "goal": "在新目录 mcv init 实际创建 contracts/、blackboard/、模板与导航（不是重复 init）。",
        "command": "python -m mcv --root <新目录> init --project demo",
        "cue": "deploy",
        "notification": "Geofront 展开完成：新目录骨架已创建，可以开始接任务。",
        "failure": "展开未完成；检查目录权限 / 目标目录是否已初始化或 --root 是否正确。",
    },
    {
        "id": "task",
        "order": 5,
        "title": "第一条门禁通过",
        "goal": "new-task → gate 绿 → promote-fact（绿证据入 FACTS）→ check-scope 全程走通。",
        "command": "python -m mcv new-task ... → python -m mcv gate --task T-001 → python -m mcv promote-fact ...",
        "cue": "pair-success",
        "notification": "第一条门禁通过：合同、证据、黑板闭环成功。",
        "failure": "第一条任务未闭环；读 evidence 尾部并按 STATUS 提示重试或生成 Handoff。",
    },
    {
        "id": "subagent",
        "order": 6,
        "title": "子代理派遣正常",
        "goal": "宿主 subagent 可派生、可回收回执；dsh 插件重载后可调用 mcv / moss 工具。",
        "command": "dsh: subagent(...) 收到回执；python -m mcv celebrate subagent",
        "cue": "connect-success",
        "notification": "Misaka Network 子代理派遣正常，已返回回执。",
        "failure": "子代理派遣失败；检查宿主额度 / 工具可用性后重试。",
    },
]

_BY_ID = {item["id"]: item for item in CHECKLIST}


def get_step(step_id: str) -> dict[str, Any]:
    try:
        return _BY_ID[step_id]
    except KeyError as exc:
        known = ", ".join(item["id"] for item in CHECKLIST)
        raise ValueError(f"未知展开步骤：{step_id!r}；可选：{known}") from exc


def checklist_payload() -> dict[str, Any]:
    steps = []
    for item in CHECKLIST:
        entry = dict(item)
        entry["celebrate"] = f"python -m mcv celebrate {item['id']}"
        steps.append(entry)
    return {"ok": True, "total": TOTAL_STEPS, "steps": steps}


def step_message(step_id: str, *, failed: bool = False, detail: str = "") -> dict[str, str]:
    step = get_step(step_id)
    idx = step["order"]
    if failed:
        title = f"MCV 展开 [{idx}/{TOTAL_STEPS}] 未通过 — {step['title']}"
        message = step["failure"]
        cue = "failure-warning"
    else:
        title = f"MCV 展开 [{idx}/{TOTAL_STEPS}] {step['title']}"
        message = step["notification"]
        cue = step["cue"]
    if detail:
        message = f"{message} · {detail}"
    return {"title": title, "message": message, "cue": cue}


def emit_step(
    step_id: str,
    *,
    tty: bool,
    quiet: bool = False,
    json_mode: bool = False,
    failed: bool = False,
    detail: str = "",
    asset_root: str | Path | None = None,
) -> dict[str, Any]:
    """Schedule the step's voice cue + OS notification; never raises on playback failure."""

    root = Path(asset_root) if asset_root is not None else BASE_ROOT
    msg = step_message(step_id, failed=failed, detail=detail)
    if msg["cue"] == "deploy":
        audio = branding.play_deploy_audio(
            root, tty=tty, quiet=quiet, json_mode=json_mode
        )
    else:
        audio = branding.play_cue(
            root, msg["cue"], tty=tty, quiet=quiet, json_mode=json_mode
        )
    notified = branding.send_notification(
        msg["title"], msg["message"], tty=tty, quiet=quiet, json_mode=json_mode
    )
    return {
        "ok": True,
        "step": step_id,
        "failed": failed,
        "title": msg["title"],
        "message": msg["message"],
        "cue": msg["cue"],
        "audio_scheduled": bool(audio),
        "notification_scheduled": bool(notified),
    }


def _run_tool(argv: list[str], timeout: int = 15) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        return False, (detail[0] if detail else f"exit {proc.returncode}")
    lines = (proc.stdout or proc.stderr or "").strip().splitlines()
    return True, (lines[0].strip() if lines else "ok")


def _find_bash(git_executable: str | None = None) -> str | None:
    found = shutil.which("bash")
    if found:
        return found
    if sys.platform == "win32":
        candidates: list[Path] = []
        if git_executable:
            git_path = Path(git_executable).resolve()
            candidates.extend(
                [
                    git_path.parent.parent / "bin" / "bash.exe",
                    git_path.parent.parent / "usr" / "bin" / "bash.exe",
                ]
            )
        candidates.extend(
            [
                Path(r"C:\Program Files\Git\bin\bash.exe"),
                Path(r"C:\Program Files\Git\usr\bin\bash.exe"),
                Path(r"C:\Program Files (x86)\Git\bin\bash.exe"),
            ]
        )
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
    return None


def run_doctor() -> dict[str, Any]:
    """Check the local machine and repository prerequisites (read-only)."""

    checks: list[dict[str, Any]] = []
    base = BASE_ROOT
    required = [
        "mcv/__init__.py",
        "mcv/cli.py",
        "mcv/board.py",
        "mcv/onboarding.py",
        "mcv/branding.py",
        "mcv/retrieval/retrieve.py",
        "gates/run_gate.py",
        "contracts/TEMPLATE.md",
        "scripts/verify.sh",
        "tests/test_mcv.py",
        "assets/mcv_deploy.wav",
        *[f"assets/voice/{cue}.mp3" for cue in branding.VOICE_CUES],
    ]
    missing = [rel for rel in required if not (base / rel).is_file()]
    checks.append(
        {
            "name": "repo",
            "ok": not missing,
            "detail": ("missing: " + ", ".join(missing)) if missing else "仓库结构完整",
        }
    )

    python_ok = sys.version_info >= (3, 11)
    checks.append(
        {
            "name": "python",
            "ok": python_ok,
            "detail": platform.python_version()
            + ("" if python_ok else " (需要 >= 3.11)"),
        }
    )

    node_path = shutil.which("node")
    node_ok = False
    node_detail = "未找到 node（需要 Node 20+）"
    if node_path:
        ok, detail = _run_tool([node_path, "--version"])
        node_detail = detail if ok else f"node 无法运行：{detail}"
        if ok:
            try:
                major = int(detail.lstrip("v").split(".", 1)[0])
                node_ok = major >= 20
                if not node_ok:
                    node_detail += " (需要 >= 20)"
            except ValueError:
                node_detail += " (无法解析版本)"
    checks.append({"name": "node", "ok": node_ok, "detail": node_detail})

    git_path = shutil.which("git")
    git_ok = False
    git_detail = "未找到 git"
    if git_path:
        git_ok, git_detail = _run_tool([git_path, "--version"])
        if not git_ok:
            git_detail = f"git 无法运行：{git_detail}"
    checks.append({"name": "git", "ok": git_ok, "detail": git_detail})

    bash_path = _find_bash(git_path)
    checks.append(
        {
            "name": "bash",
            "ok": bool(bash_path),
            "detail": bash_path or "未找到 bash（Windows 请安装 Git for Windows，用 Git Bash 跑 scripts/verify.sh）",
        }
    )

    # 只做读取和版本探测；不为 doctor 自动 init / 写运行态。
    return {
        "ok": all(check["ok"] for check in checks),
        "base_root": str(base),
        "checks": checks,
        "next": "全部通过后运行 python -m mcv celebrate env；然后 bash scripts/verify.sh",
    }


__all__ = [
    "BASE_ROOT",
    "CHECKLIST",
    "TOTAL_STEPS",
    "checklist_payload",
    "emit_step",
    "get_step",
    "run_doctor",
    "step_message",
]
