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
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Delegation:
    """用 Orchestrator 的 planner/critic/memory，但执行交给 dsh。"""

    def __init__(self, orchestrator: Any) -> None:
        self.orch = orchestrator
        self.dir = Path(orchestrator.root) / "memory" / "delegation"

    # ------------------------------------------------------------------ 计划
    def build_plan(self, task: str) -> dict[str, Any]:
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
            steps.append(
                {
                    **step.to_dict(),
                    "model": decision.model,
                    "api_model": decision.api_model,
                    "pool": decision.pool,
                    "budget_tokens": remaining,
                    "system_constraints": DELEGATION_RULES
                    + f"\n可用技能（MOSS 侧）：{', '.join(self.orch.registry.names())}\n"
                    + f"HITL 规则：{', '.join(rule['id'] for rule in hitl_rules)}",
                }
            )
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
            )
            for item in payload.get("steps") or []
        ]
        plan = Plan(goal=str(payload.get("goal") or payload.get("task")), steps=steps)
        by_id = {step.id: step for step in steps}
        reports: list[WorkerReport] = []
        for raw in reports_input:
            if not isinstance(raw, dict):
                continue
            step = by_id.get(str(raw.get("id") or raw.get("step_id") or ""))
            if step is None:
                continue
            reports.append(
                WorkerReport(
                    step_id=step.id,
                    status=str(raw.get("status") or "ok"),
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
                    status=str(raw.get("status") or "ok"),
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
