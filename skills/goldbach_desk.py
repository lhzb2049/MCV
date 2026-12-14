"""goldbach_desk 技能：对接 goldbach.tech 研究台的官方 CLI（只读优先）。

官方 CLI 是零依赖 Python，本技能只用标准库 `subprocess` 调它，不重写协议。

动作（`action` 参数）：

| action | 风险 | 做什么 |
| --- | --- | --- |
| `tasks` | 只读 | 拉可做题目清单（默认 20 条），本地裁剪字段 |
| `prepare` | 只读 | 取冻结命题、目标文件、推荐导入、模板 |
| `check` | 只读 | 本地静态守卫 + 导入白名单预检（不联网提交） |
| `status` | 只读 | 查某题本人的核验状态 |
| `submit` | **高危** | 私密上传并触发 CI；命中 HITL 规则 `goldbach_submit`，必须人类批准 |

设计纪律：

- **只读优先**：五个动作里四个只读，唯一写动作 `submit` 在 `agents/HITL_RULES.md` 里有规则，
  由 Executor 在执行前拦截；本模块不自己做审批判断，避免出现第二条审批通道。
- **不编造参数**：`submit` 必须显式给 `model` / `harness` / `harness_version`
  （平台要求申报真实模型与工具，缺了就拒绝，绝不猜）。
- **不吞网络事实**：CLI 的 stdout/stderr/exit code 原样回传，不做美化。
- **离线可测**：所有网络交互都在 CLI 子进程里，测试用假 CLI 注入，不联网。

参数：

    action            见上表（必填）
    task_id           题目 ID（prepare/check/status/submit 必填）
    limit             tasks 的条数上限，默认 20（上限 500）
    full_statement    tasks 是否带完整题面（默认 false，体积大）
    path              check 的待检文件/目录（默认当前目录）
    model             submit 申报的模型 ID（必填）
    harness           submit 申报的工具名（必填，如 codebuddy）
    harness_version   submit 申报的工具版本（必填）
    dry_run           submit 只回显将要执行的命令，不真正提交（默认 false）
    cli               goldbach_cli.py 路径；缺省读环境变量 GOLDBACH_CLI
    cwd               CLI 的工作目录（须是题库 git 仓库）；缺省读 GOLDBACH_WORKDIR
    timeout_s         子进程超时，默认 240 秒（上限 3600）
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

READ_ONLY_ACTIONS = ("tasks", "prepare", "check", "status")
WRITE_ACTIONS = ("submit",)
ACTIONS = READ_ONLY_ACTIONS + WRITE_ACTIONS

MAX_LIMIT = 500
MAX_TIMEOUT = 3600
DEFAULT_TIMEOUT = 240


def _resolve_cli(params: dict[str, Any]) -> Path | None:
    raw = params.get("cli") or os.environ.get("GOLDBACH_CLI")
    if not raw:
        return None
    path = Path(str(raw)).expanduser()
    return path if path.is_file() else None


def _resolve_cwd(params: dict[str, Any]) -> Path | None:
    raw = params.get("cwd") or os.environ.get("GOLDBACH_WORKDIR")
    if not raw:
        return None
    path = Path(str(raw)).expanduser()
    return path if path.is_dir() else None


def _timeout(params: dict[str, Any]) -> float:
    try:
        value = float(params.get("timeout_s") or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        value = DEFAULT_TIMEOUT
    return max(10.0, min(value, MAX_TIMEOUT))


def _build_argv(action: str, params: dict[str, Any], task_id: str) -> list[str] | dict[str, Any]:
    """拼 argv。返回 list 表示可执行；返回 dict 表示参数不合法（含 error/detail）。"""

    if action == "tasks":
        try:
            limit = int(params.get("limit") or 20)
        except (TypeError, ValueError):
            return {"ok": False, "error": "bad_limit", "detail": "limit 必须是整数"}
        limit = max(1, min(limit, MAX_LIMIT))
        argv = ["tasks", "--limit", str(limit)]
        if params.get("full_statement"):
            argv.append("--full-statement")
        return argv

    if not task_id:
        return {"ok": False, "error": "missing_task_id", "detail": f"{action} 需要 task_id"}

    if action == "prepare":
        return ["prepare", task_id]
    if action == "status":
        return ["status", "--gap", task_id]
    if action == "check":
        # check 在 v3 控制面下：v3 check <task_id> <path>（path 是位置参数，不是 --path）
        target = str(params.get("path") or ".")
        return ["v3", "check", task_id, target]

    # submit：平台要求申报真实模型与工具，缺一不可，绝不猜
    missing = [k for k in ("model", "harness", "harness_version") if not params.get(k)]
    if missing:
        return {
            "ok": False,
            "error": "missing_metadata",
            "detail": "submit 必须申报真实 model / harness / harness_version，缺失：" + ", ".join(missing),
        }
    argv = [
        "submit",
        "--gap", task_id,
        "--model", str(params["model"]),
        "--harness", str(params["harness"]),
        "--harness-version", str(params["harness_version"]),
    ]
    return argv


def _run(argv: list[str], cli: Path, cwd: Path, timeout_s: float) -> dict[str, Any]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("PYTHONUTF8", "1")
    cmd = [sys.executable, str(cli), *argv]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": "timeout",
            "detail": f"CLI 超过 {timeout_s:.0f} 秒未返回",
            "command": cmd,
        }
    except OSError as exc:
        return {"ok": False, "error": "spawn_failed", "detail": str(exc), "command": cmd}
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "command": cmd,
    }


def _parse_json(text: str) -> Any:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


FIELD_LEGEND = {
    "id": "题目 ID，传给 prepare/check/status/submit",
    "prereq_ready": "前置是否齐备（true 表示依赖题已全部证出，可以开工）",
    "readiness": "服务端原始就绪状态：ready / deps_incomplete / blocked_refuted 等",
    "competitors": "当前有多少人/Agent 在做同一道题（越小越好）",
    "unlocks": "证出这道题能解锁多少下游题（越大越好）",
    "points": "当前积分，随挂机时长增长",
    "statement_chars": "冻结命题字符数",
    "statement": "冻结命题前 400 字（完整题面用 prepare 取）",
}


def _slim_tasks(payload: Any, limit: int) -> dict[str, Any]:
    """只留决策需要的字段，避免把 1.4 MB 原始 JSON 灌进上下文。

    字段名必须**自解释**：压测里 worker 拿到 `readiness` / `reported_users`
    这类名字后无法映射到「前置齐备」「竞争」，于是要么编（S1）要么放弃（S2），
    被 Critic 抓住。所以这里同时给别名（prereq_ready / competitors / unlocks）
    和一份 field_legend，让模型不用猜。
    """

    if not isinstance(payload, dict):
        return {"ok": False, "error": "unparsable_output", "detail": "tasks 输出不是 JSON 对象"}
    raw = payload.get("tasks") or []
    slim = []
    for item in raw[:limit]:
        if not isinstance(item, dict):
            continue
        statement = item.get("statement") or item.get("statement_preview") or ""
        readiness = item.get("readiness")
        slim.append(
            {
                "id": item.get("id"),
                "prereq_ready": readiness == "ready",
                "readiness": readiness,
                "competitors": item.get("reported_users"),
                "unlocks": item.get("blocking_count"),
                "points": item.get("points"),
                "statement_chars": len(statement) or item.get("statement_chars"),
                "statement": statement[:400],
            }
        )
    return {
        "ok": True,
        "available": payload.get("available"),
        "limit": limit,
        "returned": len(slim),
        "field_legend": FIELD_LEGEND,
        "tasks": slim,
    }


def run(params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    action = str(params.get("action") or "").strip().lower()

    if not action:
        return {"ok": False, "error": "missing_action", "detail": f"action 必填，可选：{', '.join(ACTIONS)}"}
    if action not in ACTIONS:
        return {"ok": False, "error": "unknown_action", "detail": f"不支持的 action {action!r}，可选：{', '.join(ACTIONS)}"}

    cli = _resolve_cli(params)
    if cli is None:
        return {
            "ok": False,
            "error": "cli_missing",
            "detail": "找不到 goldbach_cli.py：请传 cli 参数或设置环境变量 GOLDBACH_CLI",
        }
    cwd = _resolve_cwd(params)
    if cwd is None:
        return {
            "ok": False,
            "error": "cwd_missing",
            "detail": "找不到题库工作目录：请传 cwd 参数或设置环境变量 GOLDBACH_WORKDIR（须是 git 仓库）",
        }

    task_id = str(params.get("task_id") or "").strip()
    argv = _build_argv(action, params, task_id)
    if isinstance(argv, dict):
        return argv

    if action == "submit" and params.get("dry_run"):
        # 只回显，不执行：给人看清要提交什么，再决定是否批准
        return {
            "ok": True,
            "dry_run": True,
            "action": action,
            "command": [sys.executable, str(cli), *argv],
            "cwd": str(cwd),
            "note": "dry_run 未执行任何命令；真实提交会命中 HITL 规则 goldbach_submit",
        }

    result = _run(argv, cli, cwd, _timeout(params))
    parsed = _parse_json(result.get("stdout", ""))

    if action == "tasks":
        if not result["ok"]:
            return {**result, "action": action}
        slim = _slim_tasks(parsed, int(params.get("limit") or 20))
        return {**slim, "action": action, "exit_code": result["exit_code"]}

    if action == "prepare":
        if not result["ok"] or not isinstance(parsed, dict):
            return {**result, "action": action, "parsed": parsed}
        gap = parsed.get("gap") or {}
        return {
            "ok": True,
            "action": action,
            "exit_code": result["exit_code"],
            "module": gap.get("module"),
            "file": gap.get("file"),
            "statement": gap.get("statement"),
            "imports": gap.get("imports"),
            "depends_on": gap.get("depends_on"),
            "template": parsed.get("template"),
        }

    if action == "status":
        return {
            "ok": result["ok"],
            "action": action,
            "exit_code": result["exit_code"],
            "parsed": parsed,
            "stdout": (result.get("stdout") or "")[:2000],
            "stderr": (result.get("stderr") or "")[:2000],
        }

    # check / submit：原样回传，便于 Critic 判读真实证据
    return {
        "ok": result["ok"],
        "action": action,
        "exit_code": result["exit_code"],
        "parsed": parsed,
        "stdout": (result.get("stdout") or "")[:4000],
        "stderr": (result.get("stderr") or "")[:4000],
        "command": result.get("command"),
        "error": result.get("error"),
        "detail": result.get("detail"),
    }
