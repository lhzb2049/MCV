"""dsh 插件桥（Phase 3）。

把一次 MOSS-Lite 运行包装成 **stdout JSONL 事件流**，供 dsh 插件（Node）消费：

    启动事件   {"type":"start", ...}
    进度事件   {"type":"plan"|"step_start"|"skill"|"meta"|"step"|"review"|"memory", ...}
    审批请求   {"type":"hitl_request","id":1,"operation":"file_ops.delete", ...}
      ← stdin 回应 {"id":1,"approved":true,"source":"allowed-once"}
    最终结果   {"type":"final","ok":true,"result":{...RunResult...}}
    错误       {"type":"error","error":"budget_exceeded", ...}

HITL 审批由 dsh 的 approval 服务回答（插件侧），本进程只负责请求/等待；
通道断开或应答非法时 fail-closed（拒绝）。

退出码：0 成功 / 1 failed / 3 need_human / 4 模型配置错误 / 5 预算熔断 / 6 需要外部生态挂起 / 7 需要人类裁决。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for candidate in (str(ROOT),):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from core.budget import BudgetExceeded  # noqa: E402
from core.executor import EcosystemRequired  # noqa: E402
from core.hitl import Decision, HitlRule  # noqa: E402
from core.learner import LearningError, LearningSession  # noqa: E402
from core.grill import GrillSession  # noqa: E402
from core.delegation import Delegation  # noqa: E402
from core.host_llm import HostLLM  # noqa: E402
from core.llm import LLMError  # noqa: E402
from core.orchestrator import ArbitrationRequired, Orchestrator  # noqa: E402


def _memory_base(project: Path, settings_arg: str) -> Path:
    """memory 根目录跟随 settings.paths.memory，避免测试/临时 settings 污染真实 memory。"""
    rel = "memory"
    settings_file = Path(settings_arg) if settings_arg else project / "config" / "settings.json"
    try:
        data = json.loads(settings_file.read_text(encoding="utf-8"))
        rel = str((data.get("paths") or {}).get("memory") or rel)
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    base = Path(rel)
    return base if base.is_absolute() else project / base


def _delegation_dir(project: Path, settings_arg: str) -> Path:
    return _memory_base(project, settings_arg) / "delegation"


def emit(event: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
    sys.stdout.flush()


class StdinApproval:
    """通过 stdin/stdout 与 dsh 插件交换审批决定。"""

    def __init__(self) -> None:
        self.counter = 0

    def __call__(self, rule: HitlRule, operation: str, params: dict[str, Any]) -> Decision:
        self.counter += 1
        request_id = self.counter
        emit(
            {
                "type": "hitl_request",
                "id": request_id,
                "rule": rule.id,
                "severity": rule.severity,
                "operation": operation,
                "params": params,
                "reason": rule.reason,
            }
        )
        line = sys.stdin.readline()
        if not line:
            return Decision(False, rule.id, "dsh 审批通道关闭，fail-closed", "dsh-unavailable")
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            return Decision(False, rule.id, "审批响应不是 JSON，fail-closed", "dsh-invalid")
        try:
            response_id = int(message.get("id", -1))
        except (TypeError, ValueError):
            response_id = -1
        if response_id != request_id:
            return Decision(False, rule.id, "审批响应 id 不匹配，fail-closed", "dsh-invalid")
        # 严格布尔：字符串 "false"/"denied" 不能被判成批准（fail-closed）
        approved = message.get("approved") is True
        return Decision(
            approved,
            rule.id,
            "dsh 审批通过" if approved else "dsh 审批拒绝",
            f"dsh:{message.get('source', 'decision')}",
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss-dsh-bridge", description="MOSS-Lite ↔ dsh 事件桥")
    parser.add_argument("task", nargs="?", default="", help="任务描述")
    parser.add_argument("--task", dest="task_option", default=None, help="任务描述（与位置参数二选一）")
    parser.add_argument("--provider", choices=["mock", "openai", "host"], default="mock")
    parser.add_argument("--budget-tokens", type=int, default=0, help="任务级 token 预算，0 表示不限制")
    parser.add_argument("--hitl", choices=["ask", "approve", "deny"], default="ask")
    parser.add_argument("--max-records", type=int, default=100)
    parser.add_argument("--project-dir", default=str(ROOT))
    parser.add_argument("--settings", default=None, help="可选：覆盖 config/settings.json 路径（测试/多环境）")
    parser.add_argument("--learn", default=None, help="学习关键词（GitHub 寻源）")
    parser.add_argument("--learn-pick", type=int, default=0, help="吸收第 N 个候选项目")
    parser.add_argument("--offline", action="store_true", help="学习寻源使用离线演示数据")
    parser.add_argument("--grill", action="store_true", help="规划前澄清（未答项记默认假设）")
    parser.add_argument("--grill-plan-only", action="store_true", help="只生成澄清问题并落盘，等待宿主作答")
    parser.add_argument("--grill-session", default="", help="继续已有澄清会话（id 或 json 路径）")
    parser.add_argument("--grill-answers", default="", help="逗号分隔的澄清答案：序号 / 空 / ?")
    parser.add_argument("--delegations", action="store_true", help="列出委派台账（planned/closed/expired）")
    parser.add_argument("--delegate-plan", action="store_true", help="只输出原生派生计划（不执行）")
    parser.add_argument("--parent-session", default="", help="上级委派会话 id（嵌套委派时写入台账）")
    parser.add_argument("--delegate-start", default="", help="把委派会话标记为 working（写租约）")
    parser.add_argument("--delegate-session", default="", help="原生派生会话 id")
    parser.add_argument("--delegate-results", default="", help="子 Agent 报告 JSON 或 @file")
    parser.add_argument("--human-tasks", action="store_true", help="列出会话中待人类回填的 human_task")
    parser.add_argument("--human-task-session", default="", help="human_task 所属委派会话 id")
    parser.add_argument("--human-reply", action="store_true", help="提交人类对 human_task 的回填")
    parser.add_argument("--human-step", default="", help="human_task 步骤 id")
    parser.add_argument("--human-text", default="", help="回填文本：task_complete: ... / task_blocked: ...")
    return parser


def _utf8_stdio() -> None:
    """把 stdout/stderr 统一成 utf-8。

    JSONL 协议的消费方（dsh 插件）按 utf-8 解码；而 Windows 下子进程连管道时
    Python 默认用 locale 编码（cp936），直接调用（如测试、其他宿主）就会写出
    GBK 字节，导致消费方 UnicodeDecodeError / 中文乱码。这里在入口处固定住。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def final_ok(result: Any) -> bool:
    """任务是否成功：报告全 ok **且** Critic 结论为 pass/skipped。

    之前只看报告状态，导致 review=revise 也显示 ok=true；现在统一收口。
    """
    statuses = {report.status for report in result.reports}
    verdict = str(((result.review or {}).get("verdict")) or "skipped").lower()
    return (
        "failed" not in statuses
        and "need_human" not in statuses
        and verdict in {"pass", "skipped"}
    )


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    args = build_parser().parse_args(argv)
    task = (args.task_option or args.task or "").strip()
    learn_keyword = (args.learn or "").strip()
    if not learn_keyword and task.startswith("学习 "):
        learn_keyword = task[3:].strip()
    if not task and not learn_keyword and not (
        args.delegate_plan
        or args.delegate_session
        or args.delegate_start
        or args.human_tasks
        or args.human_reply
    ):
        emit({"type": "error", "error": "missing_task", "detail": "必须提供任务描述或学习关键词"})
        return 2

    project = Path(args.project_dir).resolve()
    if not (project / "core" / "orchestrator.py").exists():
        emit({"type": "error", "error": "bad_project_dir", "detail": f"不是 MOSS-Lite 目录：{project}"})
        return 2
    os.chdir(project)
    if str(project) not in sys.path:
        sys.path.insert(0, str(project))
    # 技能（如 misakanet_lessons）默认按仓库 memory/ 写埋点；用会话 settings 覆盖一次，
    # 让「技能侧」与委派/学习目录保持同一 memory 根。
    os.environ.setdefault("MOSS_MEMORY_DIR", str(_memory_base(project, args.settings)))

    emit(
        {
            "type": "start",
            "task": task,
            "provider": args.provider,
            "budget_tokens": args.budget_tokens,
            "hitl": args.hitl,
            "project_dir": str(project),
        }
    )

    asker = StdinApproval() if args.hitl == "ask" else None
    auto = "approve" if args.hitl == "approve" else ("deny" if args.hitl == "deny" else None)
    host_llm = (
        HostLLM(emit=emit, read_line=lambda: sys.stdin.readline())
        if args.provider == "host"
        else None
    )

    if args.human_tasks or args.human_reply:
        from core.delegation import Delegation as _HumanDelegation

        session = (args.human_task_session or "").strip()
        if not session:
            emit({"type": "error", "error": "bad_session", "detail": "必须提供 --human-task-session"})
            return 2
        obj = _HumanDelegation.__new__(_HumanDelegation)
        obj.dir = _delegation_dir(project, args.settings)
        try:
            if args.human_tasks:
                items = obj.human_tasks(session)
                emit(
                    {
                        "type": "human_tasks",
                        "session_id": session,
                        "count": len(items),
                        "items": items,
                        "next": obj.pending_reports(session),
                    }
                )
                return 0
            step = (args.human_step or "").strip()
            text = (args.human_text or "").strip()
            if not step or not text:
                emit(
                    {
                        "type": "error",
                        "error": "bad_reply",
                        "detail": "必须提供 --human-step 与 --human-text（task_complete: ... / task_blocked: ...）",
                    }
                )
                return 2
            result = obj.submit_human_reply(session, step, text)
        except (FileNotFoundError, ValueError) as exc:
            emit({"type": "error", "error": "human_task_failed", "detail": str(exc)})
            return 1
        emit({"type": "human_task_reply", **result, "next": obj.pending_reports(session)})
        return 0

    if args.delegations:
        ttl = 24.0
        try:
            settings_file = Path(args.settings) if args.settings else Path(project) / "config" / "settings.json"
            ttl = float((json.loads(settings_file.read_text(encoding="utf-8")).get("delegation") or {}).get("ttl_hours", 24))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            ttl = 24.0
        items = Delegation.ledger_dir(_delegation_dir(project, args.settings), ttl_hours=ttl)
        emit({"type": "delegations", "count": len(items), "items": items})
        return 0

    if args.delegate_session:
        results = args.delegate_results
        if results.startswith("@"):
            try:
                results = Path(results[1:]).read_text(encoding="utf-8")
            except OSError as exc:
                emit({"type": "error", "error": "bad_results", "detail": str(exc)})
                return 1
        stored: dict = {}
        try:
            raw_session = (_delegation_dir(project, args.settings) / f"{args.delegate_session}.json").read_text(encoding="utf-8")
            stored = json.loads(raw_session)
        except (OSError, json.JSONDecodeError):
            stored = {}
        session_provider = str(stored.get("provider") or args.provider)
        session_hitl = str(stored.get("hitl") or args.hitl)
        session_asker = StdinApproval() if session_hitl == "ask" else None
        session_auto = "approve" if session_hitl == "approve" else ("deny" if session_hitl == "deny" else None)
        try:
            session_budget = int(stored.get("budget_tokens") or args.budget_tokens or 0)
        except (TypeError, ValueError):
            session_budget = 0
        session_llm = (
            HostLLM(emit=emit, read_line=lambda: sys.stdin.readline())
            if session_provider == "host"
            else None
        )
        try:
            delegate_orchestrator = Orchestrator(
                repo_root=project,
                settings_path=args.settings,
                provider=session_provider,
                llm=session_llm,
                auto_hitl=session_auto,
                budget_tokens=session_budget,
                hitl_asker=session_asker,
                verbose=False,
                event_sink=emit,
            )
            delegate = Delegation(delegate_orchestrator)
            delegate.dir = _delegation_dir(project, args.settings)
            result = delegate.complete(args.delegate_session, results)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            emit({"type": "error", "error": "delegate_failed", "detail": str(exc)})
            return 1
        except LLMError as exc:
            emit({"type": "error", "error": "llm_config", "detail": str(exc)})
            return 4
        emit({"type": "delegation", **result})
        emit(
            {
                "type": "final",
                "ok": bool(result["ok"] or result.get("interrupted")),
                "result": {
                    "final_answer": result["final_answer"],
                    "review": result.get("review") or {},
                    "stats": result.get("stats") or {},
                },
            }
        )
        return 0 if result["ok"] else 1

    if args.grill and task and not learn_keyword:
        answers = [item.strip() for item in args.grill_answers.split(",")] if args.grill_answers else None
        try:
            grill_dir = _memory_base(project, args.settings) / "grill"
            if args.grill_session:
                grill_session = GrillSession.load(
                    args.grill_session, root=project, dir=grill_dir, answers=answers
                )
            else:
                grill_session = GrillSession(task, root=project, dir=grill_dir, answers=answers)
            if args.grill_plan_only and answers is None:
                # 两段式：先只出问题，宿主用 ask_user_question 弹给用户后再带答案回来
                grill_session.save()
                emit(
                    {
                        "type": "grill_plan",
                        "session_id": grill_session.session_id,
                        "task": grill_session.task,
                        "max_questions": grill_session.max_questions,
                        "questions": [item.to_dict() for item in grill_session.questions],
                    }
                )
                return 0
            grill_result = grill_session.run()
        except (OSError, ValueError) as exc:
            emit({"type": "error", "error": "grill_failed", "detail": str(exc)})
            return 1
        emit(
            {
                "type": "grill",
                "session_id": grill_result.session_id,
                "questions": [item.to_dict() for item in grill_result.questions],
                "answers": [item.to_dict() for item in grill_result.answers],
                "assumptions": grill_result.assumptions,
                "open_questions": grill_result.open_questions,
                "refined_task": grill_result.refined_task,
                "interactive": True,
            }
        )
        task = grill_result.refined_task

    if args.delegate_start:
        try:
            from core.delegation import Delegation as _Delegation

            delegate = _Delegation.__new__(_Delegation)
            delegate.dir = _delegation_dir(project, args.settings)
            result = delegate.start(args.delegate_start)
        except (OSError, ValueError) as exc:
            emit({"type": "error", "error": "delegate_start_failed", "detail": str(exc)})
            return 1
        emit({"type": "delegation_start", **result})
        return 0

    if args.delegate_plan and task and not learn_keyword:
        try:
            delegate_orchestrator = Orchestrator(
                repo_root=project,
                settings_path=args.settings,
                provider=args.provider,
                llm=host_llm,
                auto_hitl=auto,
                budget_tokens=args.budget_tokens,
                hitl_asker=asker,
                verbose=False,
                event_sink=emit,
            )
            delegate = Delegation(delegate_orchestrator)
            delegate.dir = _delegation_dir(project, args.settings)
            payload = delegate.build_plan(task, parent_session=args.parent_session or None)
        except LLMError as exc:
            emit({"type": "error", "error": "llm_config", "detail": str(exc)})
            return 4
        except BudgetExceeded as exc:
            emit({"type": "error", "error": "budget_exceeded", "detail": str(exc)})
            return 5
        emit({"type": "subagent_plan", **payload})
        return 0

    if learn_keyword:
        try:
            learning_orchestrator = Orchestrator(
                repo_root=project,
                settings_path=args.settings,
                provider=args.provider,
                llm=host_llm,
                auto_hitl=auto,
                budget_tokens=args.budget_tokens,
                hitl_asker=asker,
                verbose=False,
                event_sink=emit,
            )
            learning = LearningSession(learning_orchestrator)
            learning.store_dir = _memory_base(project, args.settings) / "learning"
            learning.latest_path = learning.store_dir / "latest.json"
            brief = learning.brief(learn_keyword, offline=args.offline)
        except LLMError as exc:
            emit({"type": "error", "error": "llm_config", "detail": str(exc)})
            return 4
        except LearningError as exc:
            emit({"type": "error", "error": "learning_failed", "detail": str(exc)})
            return 1

        emit(
            {
                "type": "learning_brief",
                "keyword": brief["keyword"],
                "source": brief.get("source"),
                "simulated": brief.get("simulated"),
                "warning": brief.get("warning"),
                "markdown": brief["markdown"],
                "candidates": [
                    {"rank": item.get("rank"), "project": item.get("full_name")}
                    for item in brief["projects"]
                ],
            }
        )

        pick = int(args.learn_pick or 0)
        if pick > 0:
            try:
                absorbed = learning.absorb(pick)
            except LearningError as exc:
                emit({"type": "error", "error": "learning_failed", "detail": str(exc)})
                return 1
            emit({"type": "learning_absorbed", "result": absorbed})
            emit(
                {
                    "type": "final",
                    "ok": bool(absorbed.get("registered")),
                    "result": {
                        "task": learn_keyword,
                        "final_answer": (
                            f"已吸收 {absorbed.get('project')}：技能 {absorbed.get('skill')} 已注册，"
                            f"{absorbed.get('hot_reload') or '可热加载'}"
                        ),
                        "stats": {"learning": absorbed},
                    },
                }
            )
            return 0 if absorbed.get("registered") else 1

        emit(
            {
                "type": "learning_selection",
                "pending": True,
                "keyword": brief["keyword"],
                "markdown": brief["markdown"],
                "candidates": [
                    {"rank": item.get("rank"), "project": item.get("full_name")}
                    for item in brief["projects"]
                ],
            }
        )
        return 0

    try:
        orchestrator = Orchestrator(
            repo_root=project,
            settings_path=args.settings,
            provider=args.provider,
            llm=host_llm,
            auto_hitl=auto,
            budget_tokens=args.budget_tokens,
            hitl_asker=asker,
            verbose=False,
            event_sink=emit,
        )
        result = orchestrator.run(task)
    except ArbitrationRequired as exc:
        emit({"type": "human_arbitration", **exc.to_dict()})
        return 7
    except EcosystemRequired as exc:
        emit({"type": "ecosystem_required", **exc.to_dict()})
        return 6
    except BudgetExceeded as exc:
        emit(
            {
                "type": "error",
                "error": "budget_exceeded",
                "detail": str(exc),
                "used": exc.used,
                "limit": exc.limit,
            }
        )
        return 5
    except LLMError as exc:
        emit({"type": "error", "error": "llm_config", "detail": str(exc)})
        return 4
    except Exception as exc:  # 桥必须把失败转成事件，不能让宿主读到半截输出
        emit({"type": "error", "error": "internal", "detail": repr(exc)})
        return 1

    statuses = {report.status for report in result.reports}
    ok = final_ok(result)
    emit({"type": "final", "ok": ok, "result": result.to_dict()})
    if ok:
        return 0
    return 3 if "need_human" in statuses else 1


if __name__ == "__main__":
    raise SystemExit(main())
