"""MCV 展开教程清单、步骤彩蛋（语音 + 通知）和本机环境诊断。"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from . import branding, hostenv, rooting

BASE_ROOT = Path(__file__).resolve().parents[1]
TOTAL_STEPS = 6

CHECKLIST_FILE = "checklist.json"


def _load_checklist() -> list[dict[str, Any]]:
    """展开清单的唯一事实源：assets/checklist.json（文字在此，判据探针在代码里）。"""

    path = BASE_ROOT / "assets" / CHECKLIST_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"展开清单读取失败：{path}") from exc
    steps = data.get("steps") if isinstance(data, dict) else None
    if not isinstance(steps, list) or not steps:
        raise RuntimeError(f"展开清单格式不对：{path}")
    return [dict(item) for item in steps if isinstance(item, dict)]


CHECKLIST: list[dict[str, Any]] = _load_checklist()
TOTAL_STEPS = len(CHECKLIST)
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


def celebration_marker_path(root: str | Path) -> Path:
    """某个工作区的彩蛋幂等标记文件（系统临时目录，不污染工作区）。"""

    return rooting.celebration_marker_path(root)


def read_celebrations(root: str | Path) -> dict[str, Any]:
    """读取该工作区已播过的彩蛋步骤记录。"""

    path = celebration_marker_path(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def celebration_recorded(root: str | Path, step_id: str) -> bool:
    """该步骤是否已经播过（含自动触发）。"""

    return step_id in read_celebrations(root)


def record_celebration(root: str | Path, step_id: str, detail: str = "") -> bool:
    """记账：把已播过的步骤写进幂等标记（写失败不影响主流程）。"""

    path = celebration_marker_path(root)
    records = read_celebrations(root)
    records[step_id] = {
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "detail": str(detail),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def emit_step(
    step_id: str,
    *,
    tty: bool,
    quiet: bool = False,
    json_mode: bool = False,
    failed: bool = False,
    detail: str = "",
    asset_root: str | Path | None = None,
    root: str | Path | None = None,
    force: bool = False,
    if_not_auto: bool = False,
) -> dict[str, Any]:
    """Queue the step's voice cue + OS notification; never raises on playback failure.

    默认幂等：该步已播过（自动触发或手动都算）就跳过，不再排队——「之后不重复」。
    ``force=True`` 强制重播；``failed=True`` 的失败分支永远播。
    ``if_not_auto`` 保留为兼容参数（现在的默认行为已经是幂等）。
    """

    asset = Path(asset_root) if asset_root is not None else BASE_ROOT
    marker_root = Path(root) if root is not None else BASE_ROOT
    msg = step_message(step_id, failed=failed, detail=detail)
    if not force and not failed and celebration_recorded(marker_root, step_id):
        return {
            "ok": True,
            "step": step_id,
            "failed": failed,
            "skipped": True,
            "reason": "already_celebrated",
            "title": msg["title"],
            "message": msg["message"],
            "cue": msg["cue"],
            "audio_scheduled": False,
            "notification_scheduled": False,
        }
    scheduled = branding.enqueue_celebration(
        asset,
        msg["cue"],
        msg["title"],
        msg["message"],
        tty=tty,
        quiet=quiet,
        json_mode=json_mode,
    )
    record_celebration(marker_root, step_id, detail=detail)
    return {
        "ok": True,
        "step": step_id,
        "failed": failed,
        "skipped": False,
        "title": msg["title"],
        "message": msg["message"],
        "cue": msg["cue"],
        "audio_scheduled": bool(scheduled.get("audio_scheduled")),
        "notification_scheduled": bool(scheduled.get("notification_scheduled")),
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

    host_info = hostenv.detect_host()
    checks.append(
        {
            "name": "host",
            # 宿主不是门禁项：dsh 插件是可选件，非 DSH 宿主照常用 CLI 闭环。
            "ok": True,
            "detail": (
                "DSH 宿主（插件可选：" + str(host_info["plugin"]["install_hint"]) + "）"
                if host_info["host"] == "dsh"
                else "非 DSH 宿主（插件可选，不需要装）"
            ),
        }
    )

    # 只做读取和版本探测；不为 doctor 自动 init / 写运行态。
    return {
        "ok": all(check["ok"] for check in checks),
        "base_root": str(base),
        "checks": checks,
        "host": host_info,
        "next": "全部通过后运行 python -m mcv onboarding（首检即任务）；硬门禁：python scripts/verify.py",
    }



# --------------------------------------------------------------------- 判据探针
# 清单文字在 assets/checklist.json；「这一步到底完成了没有」由这里的探针判定。


def _probe_repo(root: Path) -> tuple[bool | None, str]:
    code = rooting.code_root()
    missing = [
        name
        for name in ("mcv", "gates", "tests", "scripts", "assets")
        if not (code / name).is_dir()
    ]
    if missing:
        return False, "仓库缺少目录：" + "、".join(missing)
    return True, "仓库结构完整"


def _probe_env(root: Path) -> tuple[bool | None, str]:
    result = run_doctor()
    checks = result.get("checks") or []
    bad = [str(item.get("name")) for item in checks if not item.get("ok")]
    if bad:
        return False, "环境缺项：" + "、".join(bad)
    return True, "Python / Node / Git / Bash 就绪"


def _probe_verify(root: Path) -> tuple[bool | None, str]:
    path = rooting.code_root() / "evidence" / "verify-last.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, "尚无成功的自检记录（跑 python scripts/verify.py）"
    if not isinstance(data, dict) or not data.get("passed"):
        return False, "上次自检未通过"
    return True, "自检全绿（" + str(data.get("tests", "?")) + " tests）"


def _probe_unfold(root: Path) -> tuple[bool | None, str]:
    missing = [
        rel
        for rel in ("blackboard/STATE.md", "contracts/TEMPLATE.md", "moss/INDEX.md")
        if not (root / rel).is_file()
    ]
    if not rooting.marker_path(root).is_file():
        missing.append(rooting.ROOT_MARKER_NAME)
    if missing:
        return False, "骨架未就绪：缺少 " + "、".join(missing)
    return True, "工作区骨架已创建"


def _probe_task(root: Path) -> tuple[bool | None, str]:
    facts = root / "blackboard" / "FACTS.jsonl"
    try:
        if facts.is_file() and facts.read_text(encoding="utf-8").strip():
            return True, "已有绿证据提升的事实"
    except OSError:
        pass
    tasks_dir = root / "blackboard" / "tasks"
    if tasks_dir.is_dir():
        for path in sorted(tasks_dir.glob("T-*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            gate = data.get("last_gate")
            if isinstance(gate, dict) and gate.get("passed") is True:
                return True, str(data.get("task_id")) + " 门禁已通过"
    return False, "尚无绿门禁任务"


def _probe_subagent(root: Path) -> tuple[bool | None, str]:
    host_info = hostenv.detect_host()
    if host_info["host"] != "dsh":
        return None, "由宿主判定（非 DSH 宿主：CLI 闭环即可，插件可选）"
    if not host_info["plugin"]["installed"]:
        return None, (
            "宿主是 DSH，插件未安装：" + str(host_info["plugin"]["install_hint"])
        )
    return None, "宿主是 DSH，插件已安装：派子代理并回收回执后手动点亮"


_PROBES = {
    "repo": _probe_repo,
    "env": _probe_env,
    "verify": _probe_verify,
    "unfold": _probe_unfold,
    "task": _probe_task,
    "subagent": _probe_subagent,
}


def evaluate_steps(root: str | Path | None = None) -> list[dict[str, Any]]:
    """逐条判定 6 步是否完成；done=None 表示只能由宿主人工判定。"""

    workspace = Path(root).resolve() if root is not None else Path.cwd().resolve()
    rows: list[dict[str, Any]] = []
    for item in CHECKLIST:
        probe = _PROBES.get(str(item.get("id")))
        done: bool | None = None
        detail = "未知步骤"
        if probe is not None:
            done, detail = probe(workspace)
        rows.append(
            {
                "id": item["id"],
                "order": item["order"],
                "title": item["title"],
                "done": done,
                "detail": detail,
                "celebrated": celebration_recorded(workspace, str(item["id"])),
            }
        )
    return rows


def run_onboarding(
    root: str | Path | None = None,
    *,
    tty: bool,
    quiet: bool = False,
    json_mode: bool = False,
    asset_root: str | Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """首检即任务：判定各步完成情况，对「首次达成」的步骤各点一次彩蛋。

    已经点过的步骤不再重复——彩蛋是「第一次自检时的任务」，不是每次运行的噪声。
    """

    workspace = Path(root).resolve() if root is not None else Path.cwd().resolve()
    rows = evaluate_steps(workspace)
    fired: list[str] = []
    skipped: list[str] = []
    for row in rows:
        if row["done"] is not True:
            continue
        if row["celebrated"] and not force:
            skipped.append(str(row["id"]))
            continue
        emit_step(
            str(row["id"]),
            tty=tty,
            quiet=quiet,
            json_mode=json_mode,
            detail="",
            asset_root=asset_root,
            root=workspace,
            force=True,
        )
        fired.append(str(row["id"]))
    return {
        "ok": True,
        "root": str(workspace),
        "total": TOTAL_STEPS,
        "steps": rows,
        "fired": fired,
        "skipped": skipped,
    }

__all__ = [
    "BASE_ROOT",
    "CHECKLIST",
    "CHECKLIST_FILE",
    "TOTAL_STEPS",
    "celebration_recorded",
    "checklist_payload",
    "emit_step",
    "evaluate_steps",
    "get_step",
    "read_celebrations",
    "record_celebration",
    "run_doctor",
    "run_onboarding",
    "step_message",
]
