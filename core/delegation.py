"""原生派生委派（Phase 7）：MOSS 只做拆解 / 审查 / 记忆，子 Agent 由 dsh 派生。

流程（两段式，与 grill 一致）：
    ① `--delegate-plan`：MOSS 主脑拆解任务，输出标准 JSON + 每步的模型/预算/沙箱约束；
       会话落盘 `memory/delegation/<id>.json`，进程退出（pending）。
    ② dsh 宿主（Agent）按计划用原生 subagent 能力派生并执行；
    ③ `--delegate-session <id> --delegate-results <json>`：MOSS 回收 WorkerReport，
       跑 Critic；通过后 `save_experience()` 沉淀 SOP。

安全：每步的 `system_constraints` 明确要求子 Agent 遇到删除/写入/外发/执行时
不得自行决断，返回 need_human，由 MOSS 的 HITL 走 dsh approval 流程。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

DELEGATION_RULES = """你是 MOSS-Lite 主脑委派给 dsh 的子 Agent。
硬性约束：
1. 只做分析/只读操作；涉及删除、写入、外发、执行命令等高风险动作时，**不要自行执行**，
   在报告里返回 status=need_human 并说明需要什么审批。
2. 预算：本步骤 Token 上限见 budget_tokens，超限请提前收束。
3. 只返回结构化结果：{"status":"ok|failed|need_human","summary":"...","data":{},"skills_used":[],"error":""}
4. 不要伪造文件内容或命令输出；没有验证的信息标注“未验证”。
5. 若你还要把任务拆给更下一级：调用 moss(delegate=true, parent_session="<你的委派会话 id>")，
   再按 subagent_plan 回填；你的最终报告仍按第 3 条返回。
"""

# Phase 8 任务二：向人类派发任务（Human Task Dispatch）。
# 步骤 type="human_task" 时，宿主**不得**把它派给 AI 子 Agent——必须停下来问人。
HUMAN_TASK_TYPE = "human_task"
AI_TASK_TYPE = "agent_task"

#: 报告状态别名 → MOSS 内部词表。A2A 会话状态用 completed/done，子 Agent
#: 回执也常这么写；只认 "ok" 会把成功的工作判成 failed（实测 3/3 委派全红）。
REPORT_STATUS_ALIASES = {
    "ok": "ok",
    "done": "ok",
    "completed": "ok",
    "complete": "ok",
    "success": "ok",
    "succeeded": "ok",
    "passed": "ok",
    "finished": "ok",
    "failed": "failed",
    "failure": "failed",
    "error": "failed",
    "need_human": "need_human",
    "input_required": "need_human",
    "blocked": "need_human",
}


def normalize_report_status(value: object) -> str:
    """把宿主/子 Agent 的状态词归一成 ok | failed | need_human。"""

    text = str(value or "").strip().lower()
    if not text:
        return "ok"
    return REPORT_STATUS_ALIASES.get(text, text)

# 人类任务的指派文案模板：必须写清「要你做什么」+「怎么回填」，否则人类也不知道该答什么。
HUMAN_TASK_TEMPLATE = """【需要你亲自做一件事】{title}

{instruction}

完成后请回填结果（不要让 AI 代答）：
    task_complete: <结果描述>

例如：task_complete: Docker 已在运行，版本 24.0.7
如果做不了或不想做，回填 task_blocked: <原因>，MOSS 会如实记录并继续后续步骤。
"""

# 非交互兜底：宿主无法问人时**不能静默替人拍板**，必须显式标为未完成。
HUMAN_TASK_SKIP_SENTINEL = "__skipped__"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Delegation:
    """用 Orchestrator 的 planner/critic/memory，但执行交给 dsh。"""

    def __init__(self, orchestrator: Any) -> None:
        self.orch = orchestrator
        # 跟随 settings.paths.memory（与交接/学习一致）；拿不到时回退仓库 memory/
        base = getattr(orchestrator, "memory_dir", None)
        if base is None:
            base = Path(orchestrator.root) / "memory"
        self.dir = Path(base) / "delegation"

    # ------------------------------------------------------------------ 计划
    def build_plan(self, task: str, *, parent_session: str | None = None) -> dict[str, Any]:
        # 与主链路同源：先做开工前情报，再拆解（避免委派绕开复用）
        recon = self.orch._preflight(task)
        context = self.orch._preflight_text(recon)
        plan = self.orch.plan(task, context=context)
        budget = self.orch.budget
        remaining = 0
        if budget.enabled:
            remaining = max(0, budget.max_tokens - budget.usage.total)
        hitl_rules = [
            {"id": rule.id, "severity": rule.severity, "reason": rule.reason}
            for rule in self.orch.hitl.rules
        ]
        steps: list[dict[str, Any]] = []
        for step in plan.steps:
            decision = self.orch.router.pick(
                step.complexity, agent="worker", provider=self.orch.provider
            )
            raw_step = step.to_dict()
            # Phase 8：步骤类型。human_task 不派给 AI，宿主必须停下来问人。
            step_type = str(raw_step.get("type") or AI_TASK_TYPE)
            is_human = step_type == HUMAN_TASK_TYPE
            entry: dict[str, Any] = {
                **raw_step,
                "type": step_type,
                "model": decision.model,
                "api_model": decision.api_model,
                "pool": decision.pool,
                "budget_tokens": remaining,
            }
            if is_human:
                # 人类步骤不消耗 token、不需要模型，但仍要写清指派要求与回填协议
                entry.update(
                    {
                        "model": None,
                        "api_model": None,
                        "pool": None,
                        "budget_tokens": 0,
                        "assign_to": "human",
                        "dispatch_prompt": HUMAN_TASK_TEMPLATE.format(
                            title=raw_step.get("title") or raw_step.get("id"),
                            instruction=raw_step.get("instruction") or "",
                        ),
                        "reply_protocol": {
                            "done": "task_complete: <结果描述>",
                            "blocked": "task_blocked: <原因>",
                        },
                        "system_constraints": (
                            "本步骤 type=human_task：**不要派给 AI 子 Agent**。"
                            "把 dispatch_prompt 原样展示给人类，等人类回填 "
                            "task_complete / task_blocked 后再继续。"
                            "人类未回填时不得自行编造结果。"
                        ),
                    }
                )
            else:
                entry["assign_to"] = "agent"
                entry["system_constraints"] = (
                    DELEGATION_RULES
                    + f"\n可用技能（MOSS 侧）：{', '.join(self.orch.registry.names())}\n"
                    + f"HITL 规则：{', '.join(rule['id'] for rule in hitl_rules)}"
                )
            steps.append(entry)
        ttl_hours = 24.0
        try:
            ttl_hours = float((self.orch.settings.get("delegation") or {}).get("ttl_hours", 24))
        except (TypeError, ValueError):
            ttl_hours = 24.0
        created = _now()
        lease_until = (datetime.now(timezone.utc) + timedelta(hours=ttl_hours)).isoformat(timespec="seconds")
        payload = {
            "status": "submitted",
            "updated_at": created,
            "attempts": 0,
            "provider": self.orch.provider,
            "hitl": self.orch.hitl.auto or "ask",
            "budget_tokens": int(self.orch.budget.max_tokens or 0),
            "preflight": recon,
            "events": [{"type": "created", "at": created, "status": "submitted"}],
            "working_at": None,
            "lease_until": lease_until,
            "session_id": f"dlg-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}",
            "parent_session": (str(parent_session).strip() or None) if parent_session is not None else None,
            "task": task,
            "goal": plan.goal,
            "created_at": _now(),
            "provider": self.orch.provider,
            "budget": {"max_tokens": budget.max_tokens, "remaining": remaining},
            "hitl_rules": hitl_rules,
            "steps": steps,
            "notes": plan.notes,
        }
        self._save(payload)
        return payload

    # ------------------------------------------------------------------ 人类回填
    @staticmethod
    def parse_human_reply(text: str) -> dict[str, Any]:
        """解析人类回填的 `task_complete:` / `task_blocked:`。

        返回 {"kind": "completed"|"blocked"|"invalid", "content": str, "error": str}。
        不接受其他格式——避免把 AI 的自由文本当成人类答复。
        """

        raw = (text or "").strip()
        lowered = raw.lower()
        for prefix, kind in (("task_complete:", "completed"), ("task_blocked:", "blocked")):
            if lowered.startswith(prefix):
                content = raw[len(prefix) :].strip()
                if not content:
                    return {"kind": "invalid", "content": "", "error": f"{prefix} 后面不能为空"}
                if content == HUMAN_TASK_SKIP_SENTINEL:
                    return {
                        "kind": "invalid",
                        "content": "",
                        "error": "宿主无法询问人类（skipped）；不得替人类拍板，请让人类亲自回填",
                    }
                return {"kind": kind, "content": content[:2000], "error": ""}
        return {
            "kind": "invalid",
            "content": "",
            "error": "必须以 task_complete: 或 task_blocked: 开头",
        }

    def human_tasks(self, session_id: str) -> list[dict[str, Any]]:
        """列出计划里等待人类完成的步骤（宿主据此决定是否挂起）。"""

        payload = self._load(session_id)
        if payload is None:
            raise FileNotFoundError(f"委派会话不存在：{session_id}")
        done = {
            str(item.get("step_id") or item.get("id"))
            for item in (payload.get("human_replies") or [])
            if isinstance(item, dict)
        }
        return [
            {
                "id": str(step.get("id")),
                "title": str(step.get("title") or ""),
                "dispatch_prompt": str(step.get("dispatch_prompt") or ""),
                "reply_protocol": step.get("reply_protocol") or {},
                "answered": str(step.get("id")) in done,
            }
            for step in (payload.get("steps") or [])
            if str(step.get("type") or AI_TASK_TYPE) == HUMAN_TASK_TYPE
        ]

    def pending_reports(self, session_id: str) -> dict[str, Any]:
        """还缺什么才能收口：AI 步骤报告 / 人类回填，以及下一步建议。"""

        payload = self._load(session_id)
        if payload is None:
            raise FileNotFoundError(f"委派会话不存在：{session_id}")
        steps = payload.get("steps") or []
        human_answered = {
            str(item.get("step_id"))
            for item in (payload.get("human_replies") or [])
            if isinstance(item, dict)
        }
        reported = {
            str(item.get("step_id"))
            for item in (payload.get("reports") or [])
            if isinstance(item, dict)
        }
        pending_agent = [
            str(step.get("id"))
            for step in steps
            if str(step.get("type") or AI_TASK_TYPE) == AI_TASK_TYPE
            and str(step.get("id")) not in reported
        ]
        pending_human = [
            str(step.get("id"))
            for step in steps
            if str(step.get("type") or AI_TASK_TYPE) == HUMAN_TASK_TYPE
            and str(step.get("id")) not in human_answered
        ]
        ready = not pending_agent and not pending_human
        if ready:
            next_action = "complete"
            hint = "所有步骤都已就绪：调用 moss(delegate_session=...) 并传空数组或已收齐的报告即可收口"
        elif pending_agent:
            next_action = "delegate_results"
            hint = (
                f"派发并收集这些 AI 步骤的报告：{', '.join(pending_agent)}；"
                f"然后 moss(delegate_session=..., delegate_results=[...])"
            )
        else:
            next_action = "human_reply"
            hint = f"等待人类回填：{', '.join(pending_human)}（moss_human action=reply）"
        return {
            "session_id": session_id,
            "pending_agent_steps": pending_agent,
            "pending_human_steps": pending_human,
            "ready_to_complete": ready,
            "next_action": next_action,
            "hint": hint,
        }

    def submit_human_reply(self, session_id: str, step_id: str, reply: str) -> dict[str, Any]:
        """记录人类对某个 human_task 的回填，并生成对应的 WorkerReport。

        人类步骤的结论只来自这段回填文本——不调用模型、不允许子 Agent 代答。
        """

        payload = self._load(session_id)
        if payload is None:
            raise FileNotFoundError(f"委派会话不存在：{session_id}")
        steps = payload.get("steps") or []
        target = next((s for s in steps if str(s.get("id")) == str(step_id)), None)
        if target is None:
            raise ValueError(f"计划里没有步骤 {step_id}")
        if str(target.get("type") or AI_TASK_TYPE) != HUMAN_TASK_TYPE:
            raise ValueError(f"步骤 {step_id} 不是 human_task，不能用人类回填通道")

        parsed = self.parse_human_reply(reply)
        if parsed["kind"] == "invalid":
            raise ValueError(f"人类回填无效：{parsed['error']}")

        from core.types import WorkerReport

        report = WorkerReport(
            step_id=str(step_id),
            status="ok" if parsed["kind"] == "completed" else "failed",
            summary=parsed["content"],
            data={"human_task": True, "reply_kind": parsed["kind"]},
            skills_used=[],
            error="" if parsed["kind"] == "completed" else f"人类标记无法完成：{parsed['content']}",
        )
        replies = [item for item in (payload.get("human_replies") or []) if isinstance(item, dict)]
        replies = [item for item in replies if str(item.get("step_id")) != str(step_id)]
        replies.append(
            {
                "step_id": str(step_id),
                "kind": parsed["kind"],
                "content": parsed["content"],
                "at": _now(),
                "report": report.to_dict(),
            }
        )
        payload["human_replies"] = replies
        payload["updated_at"] = _now()
        events = list(payload.get("events") or [])
        events.append(
            {
                "type": "human_task_reply",
                "at": _now(),
                "step_id": str(step_id),
                "kind": parsed["kind"],
            }
        )
        payload["events"] = events
        self._save(payload)
        return {"ok": True, "step_id": str(step_id), "kind": parsed["kind"], "report": report.to_dict()}

    # ------------------------------------------------------------------ 回收
    # A2A TaskState 对齐（含本地超时态 expired）
    TERMINAL = {"completed", "failed", "rejected", "canceled"}
    ALLOWED_FROM = {
        "submitted": {"working", "completed", "failed", "rejected", "canceled", "expired"},
        "working": {"completed", "failed", "rejected", "input_required", "canceled", "expired"},
        "input_required": {"working", "completed", "failed", "rejected", "canceled", "expired"},
        "expired": {"working", "canceled", "completed", "rejected", "failed"},
        "completed": set(),
        "failed": set(),
        "rejected": set(),
        "canceled": set(),
    }

    def complete(self, session_id: str, reports_input: Any) -> dict[str, Any]:
        payload = self._load(session_id)
        if payload is None:
            raise FileNotFoundError(f"委派会话不存在：{session_id}")
        current = str(payload.get("status") or "submitted")
        if current in self.TERMINAL:
            raise ValueError(f"委派会话已是终态 {current}，如需重跑请新建委派")
        if isinstance(reports_input, str):
            reports_input = json.loads(reports_input)
        if not isinstance(reports_input, list):
            raise ValueError("delegate_results 必须是报告数组")

        from core.types import Plan, Step, WorkerReport

        steps = [
            Step(
                id=str(item.get("id")),
                title=str(item.get("title") or item.get("id")),
                instruction=str(item.get("instruction") or ""),
                complexity=float(item.get("complexity") or 0.3),
                depends_on=list(item.get("depends_on") or []),
                type=str(item.get("type") or AI_TASK_TYPE),
            )
            for item in payload.get("steps") or []
        ]
        plan = Plan(goal=str(payload.get("goal") or payload.get("task")), steps=steps)
        by_id = {step.id: step for step in steps}
        human_step_ids = {
            str(item.get("id"))
            for item in (payload.get("steps") or [])
            if str(item.get("type") or AI_TASK_TYPE) == HUMAN_TASK_TYPE
        }
        reports: list[WorkerReport] = []
        for raw in reports_input:
            if not isinstance(raw, dict):
                continue
            step = by_id.get(str(raw.get("id") or raw.get("step_id") or ""))
            if step is None:
                continue
            # Phase 8：human_task 步骤只能由 submit_human_reply 回填。
            # 走 delegate_results（AI 子 Agent 通道）交报告等于让 AI 替人类作答，直接拒绝。
            if step.id in human_step_ids:
                raise ValueError(
                    f"步骤 {step.id} 是 human_task，不能由子 Agent 交报告；"
                    "请让人类用 submit_human_reply 回填 task_complete: / task_blocked:"
                )
            reports.append(
                WorkerReport(
                    step_id=step.id,
                    status=normalize_report_status(raw.get("status")),
                    summary=str(raw.get("summary") or "")[:2000],
                    data=raw.get("data") if isinstance(raw.get("data"), dict) else {},
                    skills_used=[str(s) for s in (raw.get("skills_used") or [])],
                    error=str(raw.get("error") or ""),
                )
            )
        # 并入人类已回填的报告（人类步骤的结论只来自 submit_human_reply）
        for item in payload.get("human_replies") or []:
            if not isinstance(item, dict) or not isinstance(item.get("report"), dict):
                continue
            raw = item["report"]
            step = by_id.get(str(raw.get("step_id") or ""))
            if step is None:
                continue
            reports.append(
                WorkerReport(
                    step_id=step.id,
                    status=normalize_report_status(raw.get("status")),
                    summary=str(raw.get("summary") or "")[:2000],
                    data=raw.get("data") if isinstance(raw.get("data"), dict) else {},
                    skills_used=[str(s) for s in (raw.get("skills_used") or [])],
                    error=str(raw.get("error") or ""),
                )
            )
        # 中断恢复：合并上一次已回执的报告（新报告按 step id 覆盖）
        previous = {
            str(item.get("step_id") or item.get("id")): item
            for item in (payload.get("reports") or [])
            if isinstance(item, dict)
        }
        merged: dict[str, dict[str, Any]] = {}
        for raw in previous.values():
            merged[str(raw.get("step_id") or raw.get("id"))] = raw
        for report in reports:
            merged[report.step_id] = report.to_dict()
        reports = []
        for raw in merged.values():
            step = by_id.get(str(raw.get("id") or raw.get("step_id") or ""))
            if step is None:
                continue
            reports.append(
                WorkerReport(
                    step_id=step.id,
                    status=normalize_report_status(raw.get("status")),
                    summary=str(raw.get("summary") or "")[:2000],
                    data=raw.get("data") if isinstance(raw.get("data"), dict) else {},
                    skills_used=[str(s) for s in (raw.get("skills_used") or [])],
                    error=str(raw.get("error") or ""),
                )
            )
        if not reports:
            raise ValueError("没有任何匹配计划步骤的报告")

        task = str(payload.get("task") or plan.goal)
        review = {"verdict": "skipped", "issues": []}
        if self.orch.critic_enabled:
            review = self.orch.review(task, plan, reports)
            self.orch._say(f"[审查] verdict={review.get('verdict')} issues={len(review.get('issues') or [])}")

        need_human = [report.step_id for report in reports if report.status == "need_human"]
        # 供极速通道复用：子 Agent 在 report.data.calls 里回传实际技能调用（skill + params）
        replay_calls: list[dict[str, Any]] = []
        seen_calls: set[str] = set()
        for report in reports:
            raw_calls = (report.data or {}).get("calls")
            if not isinstance(raw_calls, list):
                continue
            for call in raw_calls[:10]:
                if not isinstance(call, dict) or not call.get("skill"):
                    continue
                params = call.get("params") if isinstance(call.get("params"), dict) else {}
                key = f"{call['skill']}:{json.dumps(params, ensure_ascii=False, sort_keys=True)}"
                if key in seen_calls:
                    continue
                seen_calls.add(key)
                replay_calls.append({"skill": str(call["skill"]), "params": params})
        replay_calls = replay_calls[:20]

        all_ok = all(report.status == "ok" for report in reports)
        accepted = review.get("verdict") in ("pass", "skipped")
        experience_id: int | None = None
        if all_ok and accepted:
            experience_id = self.orch.memory.save_experience(
                task_summary=plan.goal,
                successful_sop=self.orch._build_sop(plan, reports),
                metadata={
                    "delegation": session_id,
                    "provider": self.orch.provider,
                    "plan": plan.to_dict(),
                    "reports": [report.to_dict() for report in reports],
                    "calls": replay_calls,
                },
            )
            self.orch.meta.record_success()
            self.orch._say(f"[记忆] 原生子 Agent 的 SOP 已写入 SQLite（id={experience_id}）")

        answer = self.orch._final_answer(reports, review)
        # 人类标记 blocked 时，最终答复不能只挑 ok 步骤的摘要把阻塞吞掉。
        blocked = [
            report
            for report in reports
            if report.status == "failed" and (report.data or {}).get("human_task")
        ]
        if blocked:
            note = "；".join(
                f"人类阻塞 {report.step_id}：{report.error or report.summary}" for report in blocked
            )
            answer = f"{answer}\n[人类阻塞] {note}" if answer else f"[人类阻塞] {note}"
        child_tokens = sum(
            int((report.data or {}).get("tokens") or 0) for report in reports
        )
        if need_human:
            status = "input_required"
        elif all_ok and accepted:
            status = "completed"
        elif all(report.status == "ok" for report in reports):
            status = "rejected"
        else:
            status = "failed"
        allowed = self.ALLOWED_FROM.get(current, set())
        if current != "submitted" and status not in allowed:
            raise ValueError(f"非法状态迁移：{current} → {status}")
        attempted_at = _now()
        payload.setdefault("events", []).append(
            {"type": "attempt", "at": attempted_at, "attempt": int(payload.get("attempts") or 0) + 1}
        )
        payload["status"] = status
        payload["updated_at"] = attempted_at
        payload["reported_at"] = attempted_at
        payload["lease_until"] = None
        payload.setdefault("events", []).append({"type": "status", "at": attempted_at, "status": status})
        payload["attempts"] = int(payload.get("attempts") or 0) + 1
        payload["reports"] = [report.to_dict() for report in reports]
        payload["review"] = review
        self._save(payload)

        try:
            self.orch.memory.record_usage(
                task_summary=plan.goal,
                provider=self.orch.provider,
                skills=[name for report in reports for name in report.skills_used],
                llm_calls=int(payload.get("attempts") or 0),
                prompt_tokens=0,
                completion_tokens=child_tokens,
                elapsed_ms=0,
                status={"completed": "ok", "input_required": "interrupted"}.get(status, status),
                experience_id=experience_id,
                kind="delegation",
            )
        except Exception:
            pass

        result = {
            "ok": status == "completed",
            "status": status,
            "interrupted": status == "input_required",
            "need_human": need_human,
            "attempts": payload["attempts"],
            "session_id": session_id,
            "task": task,
            "review": review,
            "experience_id": experience_id,
            "final_answer": answer,
            "stats": {
                "provider": self.orch.provider,
                "steps": len(reports),
                "attempts": payload["attempts"],
                "child_tokens": child_tokens,
                "experience_id": experience_id,
                "delegated": True,
            },
        }
        return result

    def start(self, session_id: str, *, ttl_hours: float = 24.0) -> dict[str, Any]:
        """标记派发中：submitted → working，并写入租约（防重复派发/超时回收）。"""
        payload = self._load(session_id)
        if payload is None:
            raise FileNotFoundError(f"委派会话不存在：{session_id}")
        current = str(payload.get("status") or "submitted")
        if current in self.TERMINAL:
            raise ValueError(f"委派会话已是终态 {current}")
        now = _now()
        lease = (datetime.now(timezone.utc) + timedelta(hours=float(ttl_hours))).isoformat(timespec="seconds")
        payload["status"] = "working"
        payload["working_at"] = now
        payload["updated_at"] = now
        payload["lease_until"] = lease
        payload.setdefault("events", []).append({"type": "working", "at": now, "lease_until": lease})
        self._save(payload)
        return {"session_id": session_id, "status": "working", "lease_until": lease}

    # ------------------------------------------------------------------ 台账
    @classmethod
    def ledger(cls, root: str | Path, *, ttl_hours: float = 24.0, max_items: int = 50) -> list[dict[str, Any]]:
        """不构造 Orchestrator 也能读台账（CLI 用）。"""
        return cls.ledger_dir(Path(root) / "memory" / "delegation", ttl_hours=ttl_hours, max_items=max_items)

    @classmethod
    def ledger_dir(
        cls, directory: str | Path, *, ttl_hours: float = 24.0, max_items: int = 50
    ) -> list[dict[str, Any]]:
        """从指定目录读台账（桥用：目录取 settings.paths.memory）。"""
        obj = cls.__new__(cls)
        obj.dir = Path(directory)
        return obj.list_delegations(ttl_hours=ttl_hours, max_items=max_items)

    def list_delegations(self, *, ttl_hours: float = 24.0, max_items: int = 50) -> list[dict[str, Any]]:
        """列出委派会话与状态；planned 超时标 expired（防止派单进黑洞）。"""
        if not self.dir.is_dir():
            return []
        now = datetime.now(timezone.utc)
        items: list[dict[str, Any]] = []
        for path in sorted(self.dir.glob("dlg-*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            status = str(data.get("status") or "submitted")
            if status == "planned":
                status = "submitted"
            if status == "closed":
                status = "completed"
            created = str(data.get("created_at") or "")
            age_h = None
            try:
                age_h = round((now - datetime.fromisoformat(created)).total_seconds() / 3600, 1)
            except ValueError:
                pass
            if status in {"submitted", "working"} and age_h is not None and age_h > float(ttl_hours):
                status = "expired"
            session_id = data.get("session_id") or path.stem
            resume_with = None
            if status in {"submitted", "working", "input_required", "expired"}:
                resume_with = {"tool": "moss", "arguments": {"delegate": True, "delegate_session": session_id}}
            items.append(
                {
                    "session_id": session_id,
                    "task": str(data.get("task") or "")[:120],
                    "status": status,
                    "created_at": created,
                    "parent_session": data.get("parent_session"),
                    "updated_at": data.get("updated_at") or created,
                    "age_hours": age_h,
                    "attempts": int(data.get("attempts") or 0),
                    "steps": len(data.get("steps") or []),
                    "lease_until": data.get("lease_until"),
                    "stale": bool(
                        status == "working"
                        and data.get("lease_until")
                        and str(data["lease_until"]) < now.isoformat(timespec="seconds")
                    ),
                    "last_event": (data.get("events") or [{}])[-1],
                    "next_action": {
                        "submitted": "dispatch",
                        "working": "report",
                        "input_required": "resume",
                        "expired": "resume_or_cancel",
                    }.get(status, "none"),
                    "resume_with": resume_with,
                }
            )
        items.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        return items[: max(1, int(max_items))]

    # ------------------------------------------------------------------ 存储
    def _path(self, session_id: str) -> Path:
        return self.dir / f"{session_id}.json"

    def _save(self, payload: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self._path(str(payload["session_id"]))
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _load(self, session_id: str) -> dict[str, Any] | None:
        import re

        if not re.fullmatch(r"dlg-\d{8}-\d{6}-[0-9a-f]{6}", session_id or ""):
            return None
        path = self._path(session_id)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None
