"""Deterministic gate engine — 只跑命令、只认退出码、只留证据。"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

SAFE_TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _tail(text: str, limit: int = 2000) -> str:
    return text[-limit:] if len(text) > limit else text


def _unique_evidence_path(ev_dir: Path, task_id: str, stamp: str) -> Path:
    candidate = ev_dir / f"{task_id}-{stamp}.json"
    counter = 2
    while candidate.exists():
        candidate = ev_dir / f"{task_id}-{stamp}-{counter}.json"
        counter += 1
    return candidate


def run_gate(
    cmd: str,
    *,
    task_id: str = "T-000",
    cwd: str | Path = ".",
    timeout: int = 300,
    evidence_dir: str | Path = "evidence",
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Run one shell command and write a JSON evidence file.

    The command is taken literally from the TaskContract; this function never
    interprets its output as a verdict. Only exit code 0 + no timeout passes.
    """

    if not cmd or not str(cmd).strip():
        raise ValueError("gate command 不能为空")
    task_id = str(task_id)
    if not SAFE_TASK_ID.match(task_id):
        raise ValueError(f"非法 task_id：{task_id!r}")
    root_path = Path(root).resolve() if root is not None else Path.cwd().resolve()
    ev_dir = Path(evidence_dir)
    if not ev_dir.is_absolute():
        ev_dir = root_path / ev_dir
    ev_dir = ev_dir.resolve()
    ev_dir.mkdir(parents=True, exist_ok=True)

    cwd_path = Path(cwd)
    if not cwd_path.is_absolute():
        cwd_path = root_path / cwd_path
    cwd_path = cwd_path.resolve()

    started = time.time()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(started))
    ev_path = _unique_evidence_path(ev_dir, task_id, stamp)
    timed_out = False
    exit_code = 125
    stdout = ""
    stderr = ""
    try:
        proc = subprocess.run(
            str(cmd),
            cwd=str(cwd_path),
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        exit_code = int(proc.returncode)
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = 124
        stdout = _text(exc.stdout)
        stderr = _text(exc.stderr)
        if stderr:
            stderr += "\n"
        stderr += f"[mcv.gate] timeout after {timeout}s"
    except Exception as exc:  # noqa: BLE001 - OSError + platform shell errors are evidence
        exit_code = 125
        stderr = f"{type(exc).__name__}: {exc}"

    duration_ms = int((time.time() - started) * 1000)
    passed = exit_code == 0 and not timed_out
    try:
        ev_rel = ev_path.relative_to(root_path).as_posix()
    except ValueError:
        ev_rel = str(ev_path)
    result: dict[str, Any] = {
        "task_id": task_id,
        "passed": passed,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": duration_ms,
        "evidence": ev_rel,
        "stdout_tail": _tail(stdout),
        "stderr_tail": _tail(stderr),
    }
    full = {
        **result,
        "cmd": str(cmd),
        "cwd": str(cwd_path),
        "stdout": stdout,
        "stderr": stderr,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    ev_path.write_text(json.dumps(full, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_gate.py",
        description="MCV 确定性门禁：运行命令，写 evidence/*.json，只认退出码 0。",
    )
    parser.add_argument("--cmd", required=True, help="门禁命令（由 TaskContract.gate_cmd 提供）")
    parser.add_argument("--task-id", default="T-000", help="任务 ID（写入证据，默认 T-000）")
    parser.add_argument("--cwd", default=".", help="命令工作目录（相对项目根，默认 .）")
    parser.add_argument("--timeout", type=int, default=300, help="超时秒数（默认 300）")
    parser.add_argument("--evidence-dir", default="evidence", help="证据目录（默认 evidence）")
    parser.add_argument("--root", default=None, help="项目根（默认当前目录）")
    return parser


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    args = build_parser().parse_args(argv)
    result = run_gate(
        args.cmd,
        task_id=args.task_id,
        cwd=args.cwd,
        timeout=args.timeout,
        evidence_dir=args.evidence_dir,
        root=args.root or ".",
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
