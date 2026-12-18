"""mcv 命令行入口：合同 / 门禁 / 黑板 / 换班 / 检索。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import branding, hostenv, onboarding, rooting
from .board import Blackboard, BoardError
from .contracts import (
    ContractError,
    RetrievalPolicy,
    TaskContract,
    load_task_contract,
    next_task_id,
)
from .gate import run_gate
from .intake import build_intake
from .lessons import LessonError, LessonStore, suggest_candidates
from .locking import LockBusy
from .memory import MemoryError, MemoryStore
from .toolbox import candidates as toolbox_candidates
from .toolbox import graduate as toolbox_graduate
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
    lp.add_argument("--domain", default="", help="领域，如 windows / docker / mcp")
    lp.add_argument("--type", dest="lesson_type", default="lesson")
    lp.add_argument("--tag", action="append", dest="tags", default=[])
    lp.set_defaults(func=_cmd_lesson_add)
    lp = lesson_sub.add_parser("list", help="列出最近经验")
    lp.add_argument("--limit", type=int, default=20)
    lp.set_defaults(func=_cmd_lesson_list)
    lp = lesson_sub.add_parser("suggest", help="从门禁证据里挖候选经验（只读，不写盘）")
    lp.add_argument("--task", default="", help="只取某个任务的证据")
    lp.add_argument("--limit", type=int, default=10)
    lp.set_defaults(func=_cmd_lesson_suggest)
    lp = lesson_sub.add_parser("search", help="检索教训（按证据等级过滤；未命中给出 intake）")
    lp.add_argument("query", help="检索词")
    lp.add_argument("--level", default="", help="最低证据等级（E0..E4）")
    lp.add_argument("--domain", default="", help="只看某个领域")
    lp.add_argument("--top-k", type=int, default=5)
    lp.set_defaults(func=_cmd_lesson_search)
    lp = lesson_sub.add_parser("intake", help="登记一条落空的教训（level=E0，待复核）")
    lp.add_argument("--cause", required=True, help="发生了什么（一句话）")
    lp.add_argument("--fix", default="", help="怎么修的（一句话）")
    lp.add_argument("--gate", default="", help="对应门禁命令")
    lp.add_argument("--scope", default="", help="作用域")
    lp.add_argument("--domain", default="", help="领域，如 windows / docker / mcp")
    lp.set_defaults(func=_cmd_lesson_intake)
    lp = lesson_sub.add_parser("promote", help="按证据阶梯把教训升一级（只追加晋级记录）")
    lp.add_argument("--lesson", required=True, help="教训 id")
    lp.add_argument("--to", required=True, help="目标等级 E1..E4")
    lp.add_argument("--who", default="", help="谁做的复核")
    lp.add_argument("--reason", default="", help="凭什么升级（一句话）")
    lp.set_defaults(func=_cmd_lesson_promote)
    lp = lesson_sub.add_parser("usage", help="记录一次复用（不同 client 的复用决定 E4）")
    lp.add_argument("--lesson", required=True, help="教训 id")
    lp.add_argument("--outcome", required=True, choices=["solved", "partial", "miss"])
    lp.add_argument("--client", required=True, help="使用者标识（模型 / 宿主 / 人）")
    lp.set_defaults(func=_cmd_lesson_usage)

    p = sub.add_parser("memory", help="会话记忆库：事件是唯一真相，遗忘是设计")
    memory_sub = p.add_subparsers(dest="memory_command", metavar="ACTION")
    mp = memory_sub.add_parser("remember", help="追加一条事件")
    mp.add_argument(
        "--kind",
        required=True,
        choices=["accident", "correction", "decision", "learn", "done"],
        help="事件类型：事故 / 纠正 / 决策 / 学到 / 做完",
    )
    mp.add_argument("--title", required=True, help="一句话标题")
    mp.add_argument("--detail", default="", help="细节")
    mp.add_argument("--weight", type=int, default=80, help="重要性 0..100")
    mp.add_argument("--client", default="", help="记录者标识")
    mp.add_argument("--tag", action="append", dest="tags", default=[], help="可重复")
    mp.set_defaults(func=_cmd_memory_remember)
    mp = memory_sub.add_parser("recall", help="检索事件（附派生事实与程序）")
    mp.add_argument("query", help="检索词")
    mp.add_argument("--top-k", type=int, default=5)
    mp.set_defaults(func=_cmd_memory_recall)
    mp = memory_sub.add_parser("brief", help="动手前简报：禁令 / 同类事故 / 相关教训 / 程序")
    mp.add_argument("--about", required=True, help="我要做什么")
    mp.add_argument("--top-k", type=int, default=5)
    mp.set_defaults(func=_cmd_memory_brief)
    mp = memory_sub.add_parser("stats", help="记忆库体检")
    mp.set_defaults(func=_cmd_memory_stats)
    mp = memory_sub.add_parser("forget", help="显式休眠一条事件（事故与教训不可遗忘）")
    mp.add_argument("--id", required=True, help="事件 id")
    mp.set_defaults(func=_cmd_memory_forget)
    mp = memory_sub.add_parser("consolidate", help="把重复事件合并成事实视图（不删原始）")
    mp.set_defaults(func=_cmd_memory_consolidate)

    p = sub.add_parser("toolbox", help="稳定尺规索引：毕业候选与落库")
    toolbox_sub = p.add_subparsers(dest="toolbox_command", metavar="ACTION")
    tp = toolbox_sub.add_parser("candidates", help="统计毕业候选（只读）")
    tp.set_defaults(func=_cmd_toolbox_candidates)
    tp = toolbox_sub.add_parser("graduate", help="把一条尺规写进 toolbox/INDEX.md")
    tp.add_argument("--name", required=True, help="尺规名称（索引里的小节标题）")
    tp.add_argument("--summary", required=True, help="一句话摘要：做什么、何时用")
    tp.add_argument("--full", default="", help="全文位置，如 toolbox/<name>/SKILL.md")
    tp.add_argument("--entry", default="", help="入口命令 / 函数")
    tp.add_argument("--support", default="", help="依赖 / 辅助工具，逗号分隔")
    tp.add_argument("--check", default="", help="建议门禁 / 断言，逗号分隔")
    tp.add_argument("--avoid", default="", help="常见失败模式，逗号分隔")
    tp.set_defaults(func=_cmd_toolbox_graduate)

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

    p = sub.add_parser(
        "onboarding",
        help="首检即任务：判定 6 步完成情况，对首次达成的步骤点彩蛋（已点过不再重复）",
    )
    p.add_argument(
        "action",
        nargs="?",
        default="run",
        help="run（默认）/ checklist / doctor / celebrate / 直接给步骤 id",
    )
    p.add_argument("step", nargs="?", help="celebrate 的步骤 id")
    p.add_argument("--failed", action="store_true", help="失败分支：播放 failure-warning 并显示失败文字")
    p.add_argument("--detail", default="", help="附加到通知末尾的动态细节（如测试数量 / task id）")
    p.add_argument("--silent", action="store_true", help="不打印 JSON（供 verify.py 等脚本调用）")
    p.add_argument("--force", action="store_true", help="强制重播（默认幂等：已播过就跳过）")
    p.set_defaults(func=_cmd_onboarding)

    # ---- 兼容别名：功能已并入 `mcv onboarding`，保留旧命令名不破坏既有调用方
    p = sub.add_parser("checklist", help="（已并入 mcv onboarding checklist）列出 6 步清单与彩蛋映射")
    p.set_defaults(func=_cmd_checklist)

    p = sub.add_parser("doctor", help="（已并入 mcv onboarding doctor）检查本机 Python / Node / Git / Bash")
    p.set_defaults(func=_cmd_doctor)

    p = sub.add_parser(
        "host",
        help="探测宿主环境（DSH / 其他）与 dsh 插件安装建议（只读；插件是可选件）",
    )
    p.add_argument(
        "--host",
        dest="declared_host",
        default="",
        help="agent 显式声明宿主（agent 看得见宿主工具表，CLI 看不见）：dsh / unknown",
    )
    p.set_defaults(func=_cmd_host)

    p = sub.add_parser(
        "celebrate",
        help="（已并入 mcv onboarding celebrate）为某一步播放语音彩蛋并发送文字通知",
    )
    p.add_argument("step", choices=[item["id"] for item in onboarding.CHECKLIST])
    p.add_argument("--failed", action="store_true", help="失败分支：播放 failure-warning 并显示失败文字")
    p.add_argument("--detail", default="", help="附加到通知末尾的动态细节（如测试数量 / task id）")
    p.add_argument("--silent", action="store_true", help="不打印 JSON（供 verify.py 等脚本调用）")
    p.add_argument("--force", action="store_true", help="强制重播（默认幂等：已播过就跳过）")
    p.add_argument(
        "--if-not-auto",
        action="store_true",
        help="（已默认开启，保留兼容）该步已播过就跳过",
    )
    p.set_defaults(func=_cmd_celebrate)

    return parser


def _root(args: argparse.Namespace) -> Path:
    """解析数据根：显式 --root > MCV_ROOT > .mcv-root 标记 > 当前目录。"""

    return rooting.resolve_data_root(args.root)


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
        domain=str(args.domain or ""),
    )
    return {"ok": True, "entry": entry}, 0


def _cmd_lesson_list(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    store = LessonStore(_root(args))
    entries = store.entries()
    limit = max(int(args.limit), 0)
    return {"ok": True, "count": len(entries), "lessons": entries[-limit:] if limit else []}, 0


def _cmd_lesson_suggest(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """从门禁证据里挖候选经验：机器出候选，人 / agent 确认后再 lesson add。"""
    items = suggest_candidates(_root(args), task_id=str(args.task or ""), limit=int(args.limit))
    return {"ok": True, "count": len(items), "candidates": items}, 0


def _cmd_toolbox_candidates(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """毕业候选：只读统计，阈值可调；落库由人 / agent 决定。"""
    return toolbox_candidates(_root(args)), 0


def _cmd_toolbox_graduate(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """显式落库：把一条尺规写进 toolbox/INDEX.md。"""
    try:
        result = toolbox_graduate(
            _root(args),
            args.name,
            args.summary,
            full=args.full,
            entry=args.entry,
            support=args.support,
            check=args.check,
            avoid=args.avoid,
        )
    except ValueError as exc:
        raise CliError(str(exc)) from exc
    return result, 0


def _cmd_lesson_search(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """检索教训；未命中时按约定给出一条可直接登记的 intake。"""
    result = LessonStore(_root(args)).search(
        args.query, level=str(args.level or ""), domain=str(args.domain or ""), top_k=int(args.top_k)
    )
    result["ok"] = True
    return result, 0


def _cmd_lesson_intake(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """登记一条落空（intake）：level=E0，等复核后晋级。"""
    store = LessonStore(_root(args))
    draft = build_intake(args.cause, cause=args.cause, domain=str(args.domain or ""))
    entry = store.add(
        gate=str(args.gate or ""),
        result="intake",
        cause=str(args.cause or ""),
        fix=str(args.fix or ""),
        scope=str(args.scope or ""),
        lesson_type="intake",
        level="E0",
        domain=str(args.domain or ""),
    )
    return {"ok": True, "entry": entry, "draft": draft, "next": "mcv lesson promote --lesson {0} --to E1".format(entry["id"])}, 0


def _cmd_lesson_promote(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """按证据阶梯晋级（只追加 promotion 记录）。"""
    result = LessonStore(_root(args)).promote(
        args.lesson, args.to, who=str(args.who or ""), reason=str(args.reason or "")
    )
    return result, 0


def _cmd_lesson_usage(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """记录一次复用；两个不同 client 的复用才能升到 E4。"""
    result = LessonStore(_root(args)).record_usage(
        args.lesson, outcome=str(args.outcome), client=str(args.client)
    )
    return result, 0


def _cmd_memory_remember(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    entry = MemoryStore(_root(args)).append(
        kind=str(args.kind),
        title=str(args.title),
        detail=str(args.detail or ""),
        weight=int(args.weight),
        client=str(args.client or ""),
        tags=list(args.tags or []),
    )
    return {"ok": True, "entry": entry}, 0


def _cmd_memory_recall(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    result = MemoryStore(_root(args)).recall(str(args.query), top_k=int(args.top_k))
    result["ok"] = True
    return result, 0


def _cmd_memory_brief(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    result = MemoryStore(_root(args)).brief(str(args.about), top_k=int(args.top_k))
    result["ok"] = True
    return result, 0


def _cmd_memory_stats(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    return MemoryStore(_root(args)).stats(), 0


def _cmd_memory_forget(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    return MemoryStore(_root(args)).forget(str(args.id)), 0


def _cmd_memory_consolidate(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    return MemoryStore(_root(args)).consolidate(), 0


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
    require_citations = False
    max_rounds = None
    if args.task:
        contract = load_task_contract(root, args.task)
        # 合同整体 + retrieval 策略合并：allowed_sources 等仍在顶层，
        # context_refs 也能被检索层看到（query 扩展）。
        policy = contract.to_dict()
        policy.update(contract.retrieval.to_dict())
        # TaskContract 的 retrieval 策略是权威的；--allow-external 不能越过契约。
        allow_external = contract.retrieval.allow_external
        require_citations = contract.retrieval.require_citations
        max_rounds = contract.retrieval.max_retrieval_rounds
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
        require_citations=require_citations,
        max_rounds=max_rounds,
    )
    result["ok"] = True
    return result, 0


def _cmd_scope(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    root = _root(args)
    contract = load_task_contract(root, args.task)
    paths = args.paths or None
    try:
        result = check_scope(root, contract, paths, write_evidence=not args.no_evidence)
    except RuntimeError as exc:
        # 非 git 根目录：给干净的结构化报错，不抛裸 traceback。
        return (
            {
                "ok": False,
                "error": "scope_check_unavailable",
                "reason": str(exc),
                "hint": "当前 root 不是 git 仓库；用 --path 显式指定路径，或先 git init",
            },
            2,
        )
    if result.get("error") == "path_denied":
        # 彩蛋只进人类 stderr；--json/--quiet/CI 不输出，错误码不变。
        branding.log_path_denied(enabled=not args.quiet and not args.json)
    return result, (0 if result.get("ok") else 2)


def _cmd_host(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    declared = str(getattr(args, "declared_host", "") or "").strip().lower()
    if declared and declared not in {"dsh", "unknown"}:
        raise CliError("--host 只能是 dsh 或 unknown")
    return hostenv.detect_host(declared=declared), 0


def _cmd_checklist(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    return onboarding.checklist_payload(), 0


def _cmd_doctor(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    result = onboarding.run_doctor()
    return result, (0 if result.get("ok") else 1)


def _celebrate_step(args: argparse.Namespace, step: str) -> tuple[dict[str, Any], int]:
    """给某一步点彩蛋（默认幂等：已播过就跳过，除非 --force）。"""

    tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
    result = onboarding.emit_step(
        step,
        tty=tty,
        quiet=args.quiet,
        json_mode=args.json,
        failed=args.failed,
        detail=args.detail,
        asset_root=Path(__file__).resolve().parents[1],
        root=_root(args),
        force=bool(getattr(args, "force", False)),
    )
    return result, 0


def _cmd_celebrate(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    return _celebrate_step(args, args.step)


def _cmd_onboarding(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """首检即任务：判定 6 步完成情况，对首次达成的步骤各点一次彩蛋。"""

    action = str(getattr(args, "action", "") or "run").strip()
    if action == "checklist":
        return _cmd_checklist(args)
    if action == "doctor":
        return _cmd_doctor(args)
    if action == "run":
        tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
        result = onboarding.run_onboarding(
            _root(args),
            tty=tty,
            quiet=args.quiet,
            json_mode=args.json,
            asset_root=Path(__file__).resolve().parents[1],
            force=bool(getattr(args, "force", False)),
        )
        return result, 0
    if action == "celebrate":
        step = str(getattr(args, "step", "") or "").strip()
        if not step:
            raise CliError("onboarding celebrate 需要步骤 id（见 mcv onboarding checklist）")
        return _celebrate_step(args, step)
    if action in {item["id"] for item in onboarding.CHECKLIST}:
        return _celebrate_step(args, action)
    raise CliError(f"未知 onboarding 动作：{action}")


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
    except (ContractError, BoardError, LessonError, CliError, LockBusy, ValueError, OSError) as exc:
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
            # 走 emit_step 以便记账：同一工作区的「展开完成」只响一次。
            onboarding.emit_step(
                "unfold",
                tty=tty,
                quiet=args.quiet,
                json_mode=args.json,
                detail=str(root),
                asset_root=base_root,
                root=root,
            )
        if not getattr(args, "silent", False):
            print(json.dumps(payload, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
