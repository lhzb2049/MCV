"""mcv 命令行入口：合同 / 门禁 / 黑板 / 换班 / 检索。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import branding, onboarding
from .board import Blackboard, BoardError
from .contracts import (
    ContractError,
    RetrievalPolicy,
    TaskContract,
    load_task_contract,
    next_task_id,
)
from .gate import run_gate
from .lessons import LessonError, LessonStore
from .warden import check_scope


class CliError(RuntimeError):
    code = "cli_error"


def _split_multi(values: list[str] | None) -> list[str]:
    out: list[str] = []
    for value in values or []:
        for item in str(value).replace("，", ",").split(","):
            item = item.strip()
            if item and item not in out:
                out.append(item)
    return out


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcv",
        description="MCV (Misaka-CentralDogma-Vehicle) — 合同 + 确定性门禁 + 极简黑板 + 检索薄层",
    )
    parser.add_argument("--version", action="version", version=branding.VERSION_LINE)
    parser.add_argument("--root", default=None, help="项目根目录（默认当前目录）")
    parser.add_argument("--json", action="store_true", help="纯 JSON 输出（同时关闭 TTY 彩蛋/横幅）")
    parser.add_argument("--quiet", action="store_true", help="关闭横幅/音频/人类提示")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser("version", help="打印版本")
    p.set_defaults(func=None)

    p = sub.add_parser("init", help="幂等初始化 MCV 项目目录/黑板")
    p.add_argument("--project", default=None, help="黑板 project 名（默认目录名）")
    p.add_argument("--goal", default="", help="项目目标")
    p.set_defaults(func=_cmd_init)

    p = sub.add_parser("new-task", help="生成 TaskContract 与任务黑板")
    p.add_argument("--task-id", default=None, help="任务 ID（默认按现有合同自增 T-001）")
    p.add_argument("--goal", required=True, help="一句话目标")
    p.add_argument("--deliverable", default="", help="产物路径/摘要要求")
    p.add_argument("--write-scope", action="append", default=[], metavar="GLOB", help="可写路径模式（可重复/逗号分隔）")
    p.add_argument("--read-scope", action="append", default=[], metavar="GLOB", help="只读依赖路径模式")
    p.add_argument("--gate-cmd", required=True, help="确定性门禁命令；退出码 0 才算通过")
    p.add_argument("--gate-timeout", type=int, default=300, help="门禁超时秒数（默认 300）")
    p.add_argument("--retry-limit", type=int, default=3, help="允许重试次数（默认 3）")
    p.add_argument("--trigger-explicit", default="", help="显式触发（GUI/CUA/联网搜索等）")
    p.add_argument("--constraints", default="", help="正式约束（禁改路径/禁操作）")
    p.add_argument("--risk-notes", default="", help="不可逆/高危说明；走宿主审批")
    p.add_argument("--context-refs", action="append", default=[], metavar="REF", help="可选取材/经验关键词")
    p.add_argument("--allow-external", action="store_true", help="契约允许外部检索（须同时写 trigger_explicit）")
    p.add_argument("--allowed-sources", action="append", default=[], metavar="LIST", help="允许的外部来源（逗号分隔）")
    p.add_argument("--require-citations", action=argparse.BooleanOptionalAction, default=True, help="外部断言必须带引用（默认 true）")
    p.add_argument("--max-retrieval-rounds", type=int, default=3, help="最大检索轮数（默认 3）")
    p.set_defaults(func=_cmd_new_task)

    p = sub.add_parser("gate", help="运行确定性门禁并写回黑板")
    p.add_argument("--task", default=None, help="按 contracts/<task>.md 的 gate_cmd 运行并回写黑板")
    p.add_argument("--cmd", default=None, help="无契约直接运行（不给 --task 时必填）")
    p.add_argument("--task-id", default="T-000", help="无契约直接运行时的证据 task_id（默认 T-000）")
    p.add_argument("--cwd", default=".", help="命令工作目录（相对 root，默认 .）")
    p.add_argument("--timeout", type=int, default=None, help="超时覆盖（默认契约 gate_timeout_sec）")
    p.add_argument("--evidence-dir", default="evidence", help="证据目录（默认 evidence）")
    p.add_argument("--no-record", action="store_true", help="只运行与留证据，不写黑板")
    p.set_defaults(func=_cmd_gate)

    p = sub.add_parser("status", help="查看 STATE / 任务黑板")
    p.add_argument("--task", default=None, help="查看单个任务详情")
    p.set_defaults(func=_cmd_status)

    p = sub.add_parser("promote-fact", help="凭门禁绿证据向 FACTS.jsonl 追加一条事实")
    p.add_argument("--task", required=True, help="任务 ID")
    p.add_argument("--text", required=True, help="一句话事实")
    p.add_argument("--evidence", required=True, help="evidence/*.json 路径")
    p.add_argument("--gate-exit", type=int, default=0, help="门禁退出码（必须为 0 且与证据一致）")
    p.set_defaults(func=_cmd_fact)

    p = sub.add_parser("handoff", help="列出交接包，或为任务创建 Handoff（retry_exceeded / ambiguous / high_risk）")
    p.add_argument("--task", default=None, help="要创建交接的任务 ID；省略则列出全部")
    p.add_argument("--reason", default="ambiguous", choices=["retry_exceeded", "ambiguous", "high_risk"])
    p.add_argument("--ask", default="", help="一句话说明需要人类决定什么")
    p.add_argument("--current-state", default="", help="已完成到哪、卡在哪")
    p.add_argument("--evidence", action="append", default=[], help="可重复；省略则用 last_gate evidence")
    p.add_argument("--option", action="append", dest="options", default=[], help="可重复的选项")
    p.set_defaults(func=_cmd_handoff)

    p = sub.add_parser("lesson", help="lessons.jsonl 经验读写")
    lesson_sub = p.add_subparsers(dest="lesson_command", metavar="ACTION")
    lp = lesson_sub.add_parser("add", help="追加一条一句话经验")
    lp.add_argument("--gate", required=True, help="对应门禁命令")
    lp.add_argument("--result", required=True, choices=["pass", "fail", "sop"])
    lp.add_argument("--cause", default="", help="失败原因（一句话）")
    lp.add_argument("--fix", default="", help="修复/SOP（一句话）")
    lp.add_argument("--scope", default="", help="作用域")
    lp.add_argument("--type", dest="lesson_type", default="lesson")
    lp.add_argument("--tag", action="append", dest="tags", default=[])
    lp.set_defaults(func=_cmd_lesson_add)
    lp = lesson_sub.add_parser("list", help="列出最近经验")
    lp.add_argument("--limit", type=int, default=20)
    lp.set_defaults(func=_cmd_lesson_list)

    p = sub.add_parser("retrieve", help="按需检索 internal / skills / external；--full 回读全文")
    p.add_argument("query", nargs="?", default="", help="检索词")
    p.add_argument("--scope", choices=["internal", "skills", "external", "all"], default="internal")
    p.add_argument("--top-k", type=int, default=5)
    p.add_argument("--max-chars-per-hit", type=int, default=1200)
    p.add_argument("--max-total-chars", type=int, default=6000)
    p.add_argument("--source", default=None, help="外部检索源（URL 或本地文档路径）")
    p.add_argument("--allow-external", action="store_true", help="显式允许外部检索（或由 --task 契约提供）")
    p.add_argument("--task", default=None, help="按 TaskContract.retrieval 策略约束检索")
    p.add_argument("--no-full-ref", action="store_true", help="不在结果里暴露 full_ref")
    p.add_argument("--full", default=None, metavar="REF", help="按 ref/full_ref 回读全文")
    p.add_argument("--max-chars", type=int, default=None, help="回读时最大字符数")
    p.set_defaults(func=_cmd_retrieve)

    p = sub.add_parser("check-scope", help="AT Field：检查变更路径是否都在 write_scope 内")
    p.add_argument("--task", required=True, help="任务 ID")
    p.add_argument("--path", action="append", dest="paths", default=[], help="显式路径（可重复；省略则读 git status）")
    p.add_argument("--no-evidence", action="store_true", help="越界时不写 scope 证据（仅供测试/调试）")
    p.set_defaults(func=_cmd_scope)

    p = sub.add_parser("checklist", help="列出 MCV 展开教程的 6 步任务清单与语音/通知彩蛋映射")
    p.set_defaults(func=_cmd_checklist)

    p = sub.add_parser("doctor", help="检查本机 Python / Node / Git / Bash 与仓库结构（只读）")
    p.set_defaults(func=_cmd_doctor)

    p = sub.add_parser(
        "celebrate",
        help="为 MCV 展开清单的某一步播放语音彩蛋并发送文字通知（交互 TTY；agent 非 TTY 可设 MCV_EGG_FORCE=1）",
    )
    p.add_argument("step", choices=[item["id"] for item in onboarding.CHECKLIST])
    p.add_argument("--failed", action="store_true", help="失败分支：播放 failure-warning 并显示失败文字")
    p.add_argument("--detail", default="", help="附加到通知末尾的动态细节（如测试数量 / task id）")
    p.add_argument("--silent", action="store_true", help="不打印 JSON（供 verify.sh 等交互脚本调用）")
    p.set_defaults(func=_cmd_celebrate)

    return parser


def _root(args: argparse.Namespace) -> Path:
    if args.root:
        return Path(args.root).resolve()
    return Path.cwd().resolve()


def _cmd_init(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    result = Blackboard(_root(args)).init(project=args.project, goal=args.goal)
    return result, 0


def _cmd_new_task(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    root = _root(args)
    task_id = args.task_id or next_task_id(root)
    contract = TaskContract(
        task_id=task_id,
        goal=args.goal,
        deliverable=args.deliverable,
        write_scope=_split_multi(args.write_scope),
        read_scope=_split_multi(args.read_scope),
        gate_cmd=args.gate_cmd,
        gate_timeout_sec=args.gate_timeout,
        retry_limit=args.retry_limit,
        trigger_explicit=args.trigger_explicit,
        constraints=args.constraints,
        risk_notes=args.risk_notes,
        context_refs=_split_multi(args.context_refs),
        retrieval=RetrievalPolicy(
            allow_external=bool(args.allow_external),
            allowed_sources=_split_multi(args.allowed_sources),
            require_citations=bool(args.require_citations),
            max_retrieval_rounds=args.max_retrieval_rounds,
        ),
    )
    contract.validate()
    result = Blackboard(root).create_task(contract)
    return {"ok": True, **result}, 0


def _cmd_gate(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    root = _root(args)
    bb = Blackboard(root)
    task_mode = bool(args.task)
    if task_mode and args.cmd:
        raise CliError("--task 与 --cmd 互斥：有契约时 gate 命令只来自契约")
    if not task_mode and not args.cmd:
        raise CliError("未给 --task 时必须提供 --cmd")
    if task_mode:
        contract = load_task_contract(root, args.task)
        gate_cmd = contract.gate_cmd
        task_id = contract.task_id
        timeout = args.timeout if args.timeout is not None else contract.gate_timeout_sec
    else:
        gate_cmd = args.cmd
        task_id = args.task_id
        timeout = args.timeout if args.timeout is not None else 300
    result = run_gate(
        gate_cmd,
        task_id=task_id,
        cwd=args.cwd,
        timeout=timeout,
        evidence_dir=args.evidence_dir,
        root=root,
    )
    if task_mode and not args.no_record:
        result["board"] = bb.apply_gate(task_id, result["evidence"])
    return {"ok": bool(result["passed"]), **result}, (0 if result["passed"] else 1)


def _cmd_status(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    bb = Blackboard(_root(args))
    state = bb.read_state()
    if args.task:
        task = bb.read_task(args.task)
        return {"ok": True, "state": state, "task": task}, 0
    summaries = []
    for task in bb.list_tasks():
        summaries.append(
            {
                "task_id": task.get("task_id"),
                "status": task.get("status"),
                "gate_status": (task.get("last_gate") or {}).get("passed")
                if isinstance(task.get("last_gate"), dict)
                else None,
                "retry_count": task.get("retry_count", 0),
                "retry_limit": task.get("retry_limit", 0),
                "last_gate": task.get("last_gate"),
                "handoff_note": task.get("handoff_note", ""),
                "updated_at": task.get("updated_at", ""),
            }
        )
    return {"ok": True, "state": state, "tasks": summaries}, 0


def _cmd_fact(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    entry = Blackboard(_root(args)).promote_fact(
        args.task, args.text, args.evidence, args.gate_exit
    )
    return {"ok": True, "entry": entry}, 0


def _cmd_handoff(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    bb = Blackboard(_root(args))
    if not args.task:
        items: list[dict[str, Any]] = []
        if bb.handoff_dir.is_dir():
            for path in sorted(bb.handoff_dir.glob("T-*.json")):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                items.append({"path": path.relative_to(bb.root).as_posix(), "data": data})
        return {"ok": True, "handoffs": items}, 0
    options = _split_multi(args.options) if args.options else None
    evidence = args.evidence or None
    result = bb.create_handoff(
        args.task,
        args.reason,
        args.ask,
        evidence=evidence,
        current_state=args.current_state,
        options=options,
    )
    return result, 0


def _cmd_lesson_add(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    entry = LessonStore(_root(args)).add(
        gate=args.gate,
        result=args.result,
        cause=args.cause,
        fix=args.fix,
        scope=args.scope,
        lesson_type=args.lesson_type,
        tags=args.tags,
    )
    return {"ok": True, "entry": entry}, 0


def _cmd_lesson_list(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    store = LessonStore(_root(args))
    entries = store.entries()
    limit = max(int(args.limit), 0)
    return {"ok": True, "count": len(entries), "lessons": entries[-limit:] if limit else []}, 0


def _cmd_retrieve(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    root = _root(args)
    from .retrieval import read_full, retrieve

    if args.full:
        content = read_full(root, args.full, max_chars=args.max_chars)
        return {"ok": True, "ref": args.full, "content": content}, 0
    if not args.query or not args.query.strip():
        raise CliError("retrieve 需要 query，或使用 --full REF 回读")
    policy = None
    allow_external = bool(args.allow_external)
    if args.task:
        contract = load_task_contract(root, args.task)
        policy = contract.retrieval.to_dict()
        # TaskContract 的 retrieval 策略是权威的；--allow-external 不能越过契约。
        allow_external = contract.retrieval.allow_external
    result = retrieve(
        root=root,
        query=args.query,
        scope=args.scope,
        top_k=args.top_k,
        max_chars_per_hit=args.max_chars_per_hit,
        max_total_chars=args.max_total_chars,
        allow_full_ref=not args.no_full_ref,
        source=args.source,
        allow_external=allow_external,
        contract=policy,
    )
    result["ok"] = True
    return result, 0


def _cmd_scope(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    root = _root(args)
    contract = load_task_contract(root, args.task)
    paths = args.paths or None
    result = check_scope(root, contract, paths, write_evidence=not args.no_evidence)
    if result.get("error") == "path_denied":
        # 彩蛋只进人类 stderr；--json/--quiet/CI 不输出，错误码不变。
        branding.log_path_denied(enabled=not args.quiet and not args.json)
    return result, (0 if result.get("ok") else 2)


def _cmd_checklist(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    return onboarding.checklist_payload(), 0


def _cmd_doctor(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    result = onboarding.run_doctor()
    return result, (0 if result.get("ok") else 1)


def _cmd_celebrate(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
    result = onboarding.emit_step(
        args.step,
        tty=tty,
        quiet=args.quiet,
        json_mode=args.json,
        failed=args.failed,
        detail=args.detail,
        asset_root=Path(__file__).resolve().parents[1],
    )
    return result, 0


def _dispatch(args: argparse.Namespace) -> tuple[dict[str, Any] | None, int]:
    if args.command is None:
        build_parser().print_help()
        return None, 0
    if args.command == "version":
        print(branding.VERSION_LINE)
        return None, 0
    if not hasattr(args, "func") or args.func is None:
        raise CliError("未知命令")
    return args.func(args)


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
    root = _root(args)
    base_root = Path(__file__).resolve().parents[1]
    try:
        payload, code = _dispatch(args)
    except (ContractError, BoardError, LessonError, CliError, ValueError, OSError) as exc:
        err = {
            "ok": False,
            "error": getattr(exc, "code", "mcv_error"),
            "reason": str(exc),
        }
        print(json.dumps(err, ensure_ascii=False))
        return 2
    if payload is not None:
        # 彩蛋只在“正式展开完成”后触发：首次 init 实际创建了骨架文件。
        # 普通命令 / 重复 init / 失败 init 都保持静默。
        if (
            args.command == "init"
            and code == 0
            and payload.get("ok") is True
            and bool(payload.get("created"))
        ):
            branding.print_banner(tty=tty, quiet=args.quiet, json_mode=args.json)
            # 音频素材属于 MCV 基础仓库（base vehicle），不是目标项目根。
            branding.play_deploy_audio(
                base_root, tty=tty, quiet=args.quiet, json_mode=args.json
            )
            msg = onboarding.step_message("unfold", detail=str(root))
            branding.send_notification(
                msg["title"], msg["message"], tty=tty, quiet=args.quiet, json_mode=args.json
            )
        if not getattr(args, "silent", False):
            print(json.dumps(payload, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
