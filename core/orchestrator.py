"""主脑编排器（Orchestrator）。

一次 `run(task)` 的生命周期：
    拆解（master） → 逐个子任务生成一次性 Worker → Worker 按需加载技能并申请执行
    → 技能缺失时唤醒 Meta-Agent（HITL 审批后热注册并重试）
    → 审查员复核（critic） → 汇总最终答复 → 成功任务写入 SQLite 经验库。

Phase 3 增加：
- 任务级 token 预算（BudgetGuard）：超限抛 BudgetExceeded，交还宿主；
- `event_sink`：把计划/步骤/技能/Meta/记忆事件流式交给 dsh 插件桥；
- `hitl_asker`：把高危操作审批委托给 dsh 的 approval 服务；
- 启动时静默 `gc_memory()` 清理相似与过期经验。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from adapters.workbuddy_adapter import WorkBuddyGUI
from core.budget import BudgetGuard
from core.context import compact_tool_result
from core.executor import EcosystemRequired, ExternalEcosystemHandler, SkillExecutor
from core.hitl import HITLInterceptor
from core.llm import LLMClient, LLMError, MockLLM, OpenAILLM
from core.memory import MemoryStore, summarize_context
from core.message_bus import MessageBus
from core.meta_agent import LLMSkillGenerator, MetaAgent, MetaRequest
from core.router import ModelRouter, estimate_complexity, load_dsh_model_config
from core.skill_registry import SkillRegistry
from core.types import Message, Plan, RunResult, Step, WorkerReport

REPO_ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Arbitration:
    """辩论未收敛时的挂起裁决（Phase 5）。"""

    task: str
    round_count: int
    positions: dict[str, str] = field(default_factory=dict)
    question: str = "安全相关分歧在辩论轮次内未收敛，请人类裁决"
    safety: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "pending": True,
            "human_arbitration": True,
            "task": self.task,
            "rounds": self.round_count,
            "positions": self.positions,
            "question": self.question,
            "safety": self.safety,
        }


class ArbitrationRequired(RuntimeError):
    def __init__(self, arbitration: Arbitration) -> None:
        self.arbitration = arbitration
        super().__init__(f"需要人类裁决：{arbitration.question}")

    def to_dict(self) -> dict[str, Any]:
        return self.arbitration.to_dict()


DEFAULT_SETTINGS: dict[str, Any] = {
    "default_provider": "mock",
    "providers": {"mock": {"type": "mock"}},
    "max_steps": 6,
    "max_skill_rounds": 3,
    "max_tool_turns": 6,
    "critic_enabled": True,
    "allow_code_exec": False,
    "experience_top_k": 3,
    "skill_registry": "skills/skill_registry.json",
    "model_config": "config/models.json",
    "budget": {"max_tokens_per_task": 0},
    "context": {"max_tool_result_bytes": 8000, "head_items": 5},
    "memory": {
        "max_records": 100,
        "dedupe_threshold": 0.92,
        "bypass": {"enabled": True, "threshold": 0.9},
    },
    "debate": {"enabled": True, "max_rounds": 3},
    "learning": {"offline_fallback": True, "limit": 5},
    "workbuddy": {
        "enabled": False,
        "home": "",
        "search_dirs": ["Desktop", "Downloads", "Documents"],
        "allow_physical": False,
        "delay": 0.02,
    },
    "dsh": {"enabled": True},
    "hitl": {"rules": "agents/HITL_RULES.md", "audit": "memory/hitl_audit.jsonl"},
    "paths": {
        "memory": "memory",
        "transcripts": "memory/transcripts",
        "sandbox": "memory/sandbox",
        "experience_db": "memory/experience.sqlite3",
    },
    "meta": {
        "enabled": True,
        "prompt": "agents/meta.md",
        "skills_dir": "skills",
        "state": "memory/meta_state.json",
        "failure_threshold": 3,
        "max_source_bytes": 200_000,
        "inspection": {"enabled": True, "window": 5, "cooldown_s": 3600},
    },
}

EventSink = Callable[[dict[str, Any]], None]


class Orchestrator:
    def __init__(
        self,
        *,
        repo_root: str | Path | None = None,
        settings_path: str | Path | None = None,
        provider: str | None = None,
        auto_hitl: str | None = None,
        verbose: bool = True,
        llm: LLMClient | None = None,
        budget_tokens: int | None = None,
        hitl_asker: Callable[..., Any] | None = None,
        event_sink: EventSink | None = None,
    ) -> None:
        self.root = Path(repo_root) if repo_root else REPO_ROOT
        self.verbose = verbose
        self.event_sink = event_sink

        settings_file = Path(settings_path) if settings_path else self.root / "config/settings.json"
        loaded = json.loads(settings_file.read_text(encoding="utf-8")) if settings_file.exists() else {}
        self.settings = self._merge(DEFAULT_SETTINGS, loaded)

        self.provider = (provider or self.settings.get("default_provider") or "mock").lower()
        self.max_steps = int(self.settings.get("max_steps", 6))
        self.max_tool_turns = int(self.settings.get("max_tool_turns", 6))
        self.critic_enabled = bool(self.settings.get("critic_enabled", True))

        # ---- dsh 生态对齐：读取 dsh 当前默认模型（找不到则回退本地配置）
        dsh_cfg = self.settings.get("dsh") or {}
        self.dsh_model = load_dsh_model_config() if dsh_cfg.get("enabled", True) else None

        self.router = ModelRouter(
            self.root / str(self.settings.get("model_config", "config/models.json")),
            dsh_default_model=(self.dsh_model or {}).get("default_model"),
        )
        self.registry = SkillRegistry(self.root / str(self.settings.get("skill_registry", "skills/skill_registry.json")))
        self.llm = llm or self._make_llm(self.provider)

        # ---- 记忆库：SQLite + 去重 + 启动静默 GC
        paths = self.settings.get("paths", {})
        memory_cfg = self.settings.get("memory") or {}
        memory_dir = self.root / str(paths.get("memory") or "memory")
        self.memory_dir = memory_dir
        self.handoff_path = memory_dir / "handoff.md"
        db_rel = paths.get("experience_db") or "memory/experience.sqlite3"
        self.memory = MemoryStore(
            self.root / str(db_rel),
            dedupe_threshold=float(memory_cfg.get("dedupe_threshold", 0.92)),
        )
        self.memory_gc = self.memory.gc_memory(max_records=int(memory_cfg.get("max_records", 100)))

        # ---- 任务级成本熔断
        limit = budget_tokens
        if limit is None:
            limit = int((self.settings.get("budget") or {}).get("max_tokens_per_task", 0))
        self.budget = BudgetGuard(int(limit or 0))

        # ---- 技能结果注入上限（超过则压缩 + 落盘回读）
        context_cfg = self.settings.get("context") or {}
        self.tool_result_max_bytes = int(context_cfg.get("max_tool_result_bytes", 8000))
        self.tool_result_head_items = int(context_cfg.get("head_items", 5))
        self.tool_result_store = self.root / "memory" / "context_results"

        hitl_cfg = self.settings.get("hitl", {})
        self.hitl = HITLInterceptor(
            self.root / str(hitl_cfg.get("rules", "agents/HITL_RULES.md")),
            auto=auto_hitl,
            audit_path=self.root / str(hitl_cfg.get("audit", "memory/hitl_audit.jsonl")),
            output_fn=print if verbose else (lambda _msg: None),
            asker=hitl_asker,
        )
        self.executor = SkillExecutor(
            self.registry,
            self.hitl,
            verbose=verbose,
        )
        self.ecosystem = ExternalEcosystemHandler(self.router)

        wb_cfg = self.settings.get("workbuddy") or {}
        self.workbuddy: WorkBuddyGUI | None = (
            WorkBuddyGUI(
                hitl=self.hitl,
                home=(str(wb_cfg.get("home")) or None),
                search_dirs=wb_cfg.get("search_dirs") or None,
                allow_physical=bool(wb_cfg.get("allow_physical", False)),
                delay=float(wb_cfg.get("delay", 0.02)),
            )
            if wb_cfg.get("enabled", False)
            else None
        )
        self._skill_calls: list[dict[str, Any]] = []
        self.bus = MessageBus(
            self.registry,
            self.llm,
            self.router,
            memory=self.memory,
            budget=self.budget,
            max_skill_rounds=int(self.settings.get("max_skill_rounds", 3)),
            transcript_dir=self.root / str(paths.get("transcripts", "memory/transcripts")),
            verbose=verbose,
            experience_top_k=int(self.settings.get("experience_top_k", 3)),
        )
        self.agent_prompts = self._load_agent_prompts()
        self.meta = self._build_meta_agent(verbose=verbose)
        self.stats: dict[str, Any] = {
            "provider": self.provider,
            "steps": 0,
            "tool_calls": 0,
            "hitl_denials": 0,
            "skills_loaded": [],
            "experience_id": None,
            "meta_upgrades": [],
            "routes": [],
            "dsh_model": self.dsh_model,
            "memory_gc": self.memory_gc,
            "bypass": False,
            "workbuddy": None,
            "debate": None,
        }

    # ------------------------------------------------------------------ 装配
    @staticmethod
    def _merge(defaults: dict[str, Any], loaded: dict[str, Any]) -> dict[str, Any]:
        merged = dict(defaults)
        for key, value in loaded.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                nested = dict(merged[key])
                nested.update(value)
                merged[key] = nested
            else:
                merged[key] = value
        return merged

    def _make_llm(self, provider: str) -> LLMClient:
        cfg = (self.settings.get("providers") or {}).get(provider, {})
        kind = cfg.get("type", provider)
        if provider == "mock" or kind == "mock":
            return MockLLM()
        if kind == "openai":
            return OpenAILLM(
                base_url=cfg.get("base_url"),
                api_key_env=str(cfg.get("api_key_env", "MOSS_API_KEY")),
                timeout=float(cfg.get("timeout", 90)),
            )
        raise LLMError(f"未知 provider：{provider}（可选 mock / openai）")

    def _load_agent_prompts(self) -> dict[str, str]:
        prompts: dict[str, str] = {}
        for name in ("master", "worker", "critic", "learner"):
            path = self.root / "agents" / f"{name}.md"
            if not path.exists():
                raise FileNotFoundError(f"缺少 Agent 规则文件：{path}")
            prompts[name] = path.read_text(encoding="utf-8")
        return prompts

    def _build_meta_agent(self, *, verbose: bool) -> MetaAgent:
        cfg = self.settings.get("meta") or {}
        prompt_path = self.root / str(cfg.get("prompt", "agents/meta.md"))
        prompt = prompt_path.read_text(encoding="utf-8") if prompt_path.exists() else ""
        meta_model = self.router.pick(0.85, agent="meta", provider=self.provider).model
        return MetaAgent(
            repo_root=self.root,
            hitl=self.hitl,
            registry=self.registry,
            generator=LLMSkillGenerator(self.llm, prompt, model=meta_model),
            skills_dir=self.root / str(cfg.get("skills_dir", "skills")),
            registry_path=self.registry.path,
            state_path=self.root / str(cfg.get("state", "memory/meta_state.json")),
            output_fn=print if verbose else (lambda _msg: None),
            verbose=verbose,
            enabled=bool(cfg.get("enabled", True)),
            failure_threshold=int(cfg.get("failure_threshold", 3)),
            max_source_bytes=int(cfg.get("max_source_bytes", 200_000)),
        )

    # ------------------------------------------------------------------ 日志
    def _say(self, message: str) -> None:
        if self.verbose:
            print(message, flush=True)

    def _event(self, payload: dict[str, Any]) -> None:
        """把结构化进度事件交给宿主（dsh 插件桥）；事件故障不影响执行。"""

        if self.event_sink is None:
            return
        try:
            self.event_sink(payload)
        except Exception:
            pass

    def _note_route(self, agent: str, reply: Any) -> None:
        key = f"{agent}:{reply.pool}:{reply.model}"
        routes = self.stats.setdefault("routes", [])
        if key not in routes:
            routes.append(key)

    # ------------------------------------------------------------------ 拆解
    def _preflight(self, task: str) -> dict[str, list[str]]:
        """开工前情报：可用技能 / 历史经验 / 已知教训，避免重复造轮子。"""
        recon: dict[str, list[str]] = {"skills": [], "knowledge": [], "handoff": []}
        try:
            from core.handoff import HandoffStore

            note = HandoffStore(self.root, path=self.handoff_path).read()
            if note:
                recon["handoff"] = [note[:600]]
        except Exception:
            pass
        try:
            recon["skills"] = [str(item.get("name")) for item in self.registry.search_skill(task, top_k=3)]
        except Exception:
            pass
        try:
            from core.knowledge import KnowledgeBase

            recon["knowledge"] = [
                f"{entry.id}：{entry.title}" for entry in KnowledgeBase(memory_dir=self.memory_dir).search(task, limit=3)
            ]
        except Exception:
            pass
        return recon

    @staticmethod
    def _preflight_text(recon: dict[str, list[str]]) -> str:
        blocks = []
        if recon.get("handoff"):
            blocks.append("- 当前交接（L1）：" + recon["handoff"][0])
        if recon.get("skills"):
            blocks.append("- 可能复用的技能：" + "、".join(recon["skills"]))
        if recon.get("memory"):
            blocks.append("- 历史经验：" + "；".join(recon["memory"]))
        if recon.get("knowledge"):
            blocks.append("- 已整合教训：" + "；".join(recon["knowledge"]))
        if not blocks:
            return ""
        return (
            "【开工前情报（先复用，避免重复造轮子）】\n"
            + "\n".join(blocks)
            + "\n要求：先判断能否复用已有技能/经验；确实没有再做新实现。"
        )

    def plan(self, task: str, *, context: str = "") -> Plan:
        # 情报放 system prompt：真实模型能看到，mock 的关键词式 plan 不受污染
        master_prompt = self.agent_prompts["master"] + (f"\n\n{context}" if context else "")
        complexity = max(estimate_complexity(task), 0.5)  # 主脑统一走「中等以上」档位
        reply = self.bus.call_agent(
            agent="master",
            agent_prompt=master_prompt,
            task=task,
            complexity=complexity,
            provider=self.provider,
        )
        self._note_route("master", reply)

        data = reply.parsed or {}
        steps: list[Step] = []
        for idx, raw in enumerate(data.get("steps") or []):
            if not isinstance(raw, dict):
                continue
            title = str(raw.get("title") or raw.get("task") or f"子任务 {idx + 1}")
            raw_type = str(raw.get("type") or "agent_task").strip()
            step_type = raw_type if raw_type in {"agent_task", "human_task"} else "agent_task"
            steps.append(
                Step(
                    id=str(raw.get("id") or f"S{idx + 1}"),
                    title=title,
                    instruction=str(raw.get("instruction") or raw.get("task") or title),
                    complexity=max(0.0, min(1.0, float(raw.get("complexity", 0.3) or 0.3))),
                    depends_on=[str(d) for d in (raw.get("depends_on") or [])],
                    type=step_type,
                )
            )
        if not steps:
            steps.append(Step(id="S1", title="执行任务", instruction=task, complexity=0.4))
            self._say("[主脑] 计划解析失败，已降级为单步任务。")
        if len(steps) > self.max_steps:
            self._say(f"[主脑] 子任务数量 {len(steps)} 超过上限 {self.max_steps}，已截断。")
            steps = steps[: self.max_steps]
        plan = Plan(goal=str(data.get("goal") or task), steps=steps, notes=str(data.get("notes") or ""))
        self._event({"type": "plan", "goal": plan.goal, "steps": [s.to_dict() for s in plan.steps]})

        if "[Require_GUI]" in (reply.text or "") or data.get("require_gui") is True:
            pending = self.ecosystem.pending(
                task,
                ecosystem=str(data.get("ecosystem") or "") or None,
                reason="任务需要 GUI/桌面自动化能力",
            )
            raise EcosystemRequired(pending)
        return plan

    # ------------------------------------------------------------------ 执行
    def run(self, task: str) -> RunResult:
        started = time.time()
        self.budget.reset(task)
        self._skill_calls = []
        self._maybe_inspect()

        bypass = self._try_bypass(task)
        if bypass is not None:
            return bypass

        if self.workbuddy is not None:
            ecosystem = self.router.detect_ecosystem(task)
            if ecosystem:
                handled = self._try_workbuddy(task, ecosystem, started)
                if handled is not None:
                    return handled

        recon = self._preflight(task)
        context = self._preflight_text(recon)
        if context:
            self._event({"type": "recon", **recon})
            self._say(f"[开工前情报] 技能 {len(recon['skills'])} / 已知教训 {len(recon['knowledge'])} / 交接 {len(recon.get('handoff') or [])}（历史经验由 MessageBus 统一注入）")
        plan = self.plan(task, context=context)
        self.stats["steps"] = len(plan.steps)

        self._say(f"[主脑] 目标：{plan.goal}")
        for idx, step in enumerate(plan.steps, 1):
            self._say(f"  {idx}. {step.id} {step.title}（复杂度 {step.complexity:.2f}）")

        reports: list[WorkerReport] = []
        upgrade_attempted = False

        for step in plan.steps:
            prior = summarize_context(
                [Message("assistant", json.dumps(r.to_dict(), ensure_ascii=False), name=r.step_id) for r in reports],
                max_chars=600,
            )
            self._event({"type": "step_start", "id": step.id, "title": step.title, "complexity": step.complexity})
            report = self.run_step(step, prior)

            if report.error == "skill_missing" and self.meta.enabled and not upgrade_attempted:
                upgrade_attempted = True
                missing = list(report.data.get("missing_skills") or [])
                self._say(f"[Meta-Agent] 技能缺失：{', '.join(missing) or step.title}，尝试自升级")
                meta_result = self.meta.upgrade(
                    MetaRequest(
                        task=task,
                        missing_skills=missing,
                        evidence={
                            "plan": plan.to_dict(),
                            "reports": [r.to_dict() for r in reports] + [report.to_dict()],
                        },
                    )
                )
                self.stats["meta_upgrades"].append(meta_result.to_dict())
                self._event({"type": "meta", **meta_result.to_dict()})
                if meta_result.registered:
                    self.registry.reload()
                    self._say(f"[Meta-Agent] 技能 {meta_result.skill} 已注册，重试步骤 {step.id}")
                    report = self.run_step(step, prior)

            reports.append(report)
            self._event(
                {"type": "step", "id": step.id, "status": report.status, "summary": report.summary}
            )
            skills = ",".join(report.skills_used) or "-"
            self._say(f"[Worker {step.id}] status={report.status} skills={skills}")
            self._say(f"  摘要：{report.summary}")

        all_ok = bool(reports) and all(r.status == "ok" for r in reports)

        review: dict[str, Any] = {"verdict": "skipped", "issues": []}
        if self.critic_enabled:
            review = self.review(task, plan, reports)
            self._say(f"[审查] verdict={review.get('verdict')} issues={len(review.get('issues') or [])}")
            self._event({"type": "review", "verdict": review.get("verdict"), "issues": review.get("issues") or []})
            review, debate = self._debate(task, plan, reports, review)
            if debate:
                self.stats["debate"] = debate

        review_accepts = (not self.critic_enabled) or review.get("verdict") in ("pass", "skipped")
        if all_ok and review_accepts:
            self.stats["experience_id"] = self.memory.save_experience(
                task_summary=plan.goal,
                successful_sop=self._build_sop(plan, reports),
                metadata={
                    "plan": plan.to_dict(),
                    "provider": self.provider,
                    "calls": [call for call in self._skill_calls if call.get("ok")],
                    "skills": sorted({str(call.get("skill")) for call in self._skill_calls if call.get("ok")}),
                },
            )
            self.meta.record_success()
            self._say(f"[记忆] 已写入 SQLite 经验库（id={self.stats['experience_id']}）")
            self._event({"type": "memory", "id": self.stats["experience_id"]})
        else:
            streak = self.meta.record_failure()
            self._say(f"[记忆] 本次未通过（steps_ok={all_ok}, review={review.get('verdict')}），连续失败计数 = {streak}")
            if self.meta.enabled and not upgrade_attempted and streak >= self.meta.failure_threshold:
                self._say(f"[Meta-Agent] 连续失败 {streak} 次，触发自升级")
                meta_result = self.meta.upgrade(
                    MetaRequest(
                        task=task,
                        evidence={"plan": plan.to_dict(), "reports": [r.to_dict() for r in reports]},
                    )
                )
                self.stats["meta_upgrades"].append(meta_result.to_dict())
                self._event({"type": "meta", **meta_result.to_dict()})
                if meta_result.registered:
                    self.registry.reload()

        final_answer = self._final_answer(reports, review)

        self.stats["elapsed_s"] = round(time.time() - started, 2)
        self.stats["llm_calls"] = self.bus.call_count
        self.stats["skills_loaded"] = sorted({s for r in reports for s in r.skills_used})
        self.stats["budget"] = self.budget.snapshot()
        if hasattr(self.llm, "usage_summary"):
            self.stats["usage"] = self.llm.usage_summary()

        total_tokens = int(((self.stats.get("usage") or {}).get("total_tokens")) or self.budget.usage.total)
        try:
            self.memory.record_run_metrics(
                task_summary=plan.goal,
                total_tokens=total_tokens,
                steps=len(reports),
                hitl_denials=int(self.stats.get("hitl_denials", 0)),
                status="ok" if all_ok else "partial",
            )
        except Exception:
            pass

        run_status = "ok" if (all_ok and review_accepts) else ("partial" if all_ok else "failed")
        self._record_usage(plan.goal, run_status)
        self._maybe_write_handoff(plan.goal, run_status)
        return RunResult(
            task=task,
            plan=plan,
            reports=reports,
            review=review,
            final_answer=final_answer,
            stats=self.stats,
        )

    def _record_usage(self, task_summary: str, status: str, *, bypass: bool = False, kind: str = "run") -> None:
        """真实使用埋点（失败不影响主流程）。"""
        usage = self.stats.get("usage") or {}
        prompt = int(usage.get("prompt_tokens") or self.budget.usage.prompt_tokens or 0)
        completion = int(usage.get("completion_tokens") or self.budget.usage.completion_tokens or 0)
        skills = list(self.stats.get("skills_loaded") or [])
        try:
            self.memory.record_usage(
                task_summary=task_summary,
                provider=self.provider,
                skills=skills,
                llm_calls=int(self.stats.get("llm_calls") or 0),
                prompt_tokens=prompt,
                completion_tokens=completion,
                elapsed_ms=int(float(self.stats.get("elapsed_s") or 0) * 1000),
                status=status,
                bypass=bypass,
                experience_id=self.stats.get("experience_id"),
                kind=kind,
            )
        except Exception:
            pass

    def _maybe_write_handoff(self, task_summary: str, status: str) -> None:
        """结束自动写 L1 交接：仅在文件缺失或为空时写，绝不覆盖人类内容。"""
        cfg = self.settings.get("handoff") or {}
        if cfg.get("auto_write", True) is False:
            return
        try:
            from core.handoff import HandoffStore

            store = HandoffStore(self.root, path=self.handoff_path)
            if store.read():
                return
            review = self.stats.get("review") or {}
            verdict = ""
            steps = int(self.stats.get("steps") or 0)
            if self.stats.get("bypass"):
                verdict = "复用历史经验"
            elif self.stats.get("experience_id"):
                verdict = "已入经验库"
            body = (
                f"进度：{task_summary[:120]}（{status}，{steps} 步{('，' + verdict) if verdict else ''}）\n"
                f"下一步：如需继续，先读经验库/交接再动手\n"
                f"卡点：无（自动写入，可手动覆盖）"
            )
            store.write(body, status="active")
            self._say("[交接] 已自动写入 L1 进度（不覆盖已有内容）")
        except Exception:
            pass

    # ------------------------------------------------------------------ 极速通道
    def _try_bypass(self, task: str) -> RunResult | None:
        """语义匹配历史成功任务；≥阈值时跳过 Planner，直接复放结构化 SOP。"""

        cfg = (self.settings.get("memory") or {}).get("bypass") or {}
        if not cfg.get("enabled", True):
            return None

        threshold = float(cfg.get("threshold", 0.9))
        try:
            match = self.memory.find_exact_experience(task, threshold=threshold)
        except Exception:
            return None
        if not match:
            return None

        meta = match.get("meta") or {}
        calls = [call for call in (meta.get("calls") or []) if call.get("skill")]
        if not calls:
            return None
        # 极速通道只复用同一 provider 的经验：mock 结果绝不能当成真实模型答案复放，
        # 旧条目没有 provider 字段时只允许 mock（测试/离线）复用，宿主/真实模型一律回退到正常编排。
        stored_provider = str(meta.get("provider") or "")
        if stored_provider:
            if stored_provider != self.provider:
                return None
        elif self.provider != "mock":
            return None

        started = time.time()
        self._event({"type": "bypass", "experience_id": match["id"], "similarity": match["similarity"]})
        self._say(f"[极速通道] 命中经验 #{match['id']}（相似度 {match['similarity']:.0%}），跳过 Planner 复放 SOP")

        for call in calls:
            result = self.executor.execute({"skill": call["skill"], "params": call.get("params") or {}})
            self.stats["tool_calls"] += 1
            if result.get("error") == "hitl_denied":
                self.stats["hitl_denials"] += 1
            if not result.get("ok"):
                self._event({"type": "bypass_fallback", "reason": result.get("error") or "skill_failed"})
                self._say("[极速通道] 复放失败，回退到常规 Planner")
                return None

        skills = sorted({str(call["skill"]) for call in calls})
        plan = Plan(
            goal=task,
            steps=[Step(id="BYPASS", title="经验极速通道", instruction=match["task_summary"], complexity=0.1)],
        )
        report = WorkerReport(
            step_id="BYPASS",
            status="ok",
            summary=f"已按经验 #{match['id']} 复放 {len(calls)} 个技能",
            data={"experience_id": match["id"], "similarity": match["similarity"], "skills": skills},
            skills_used=skills,
        )
        final_answer = (
            f"⚡ 极速通道（复用经验 #{match['id']}，相似度 {match['similarity']:.0%}）："
            f"{match['successful_sop']}"
        )

        self.stats.update(
            {
                "bypass": True,
                "bypass_experience_id": match["id"],
                "bypass_similarity": match["similarity"],
                "steps": 0,
                "skills_loaded": skills,
                "experience_id": match["id"],
            }
        )
        self.stats["llm_calls"] = self.bus.call_count
        self.stats["elapsed_s"] = round(time.time() - started, 2)
        self.stats["budget"] = self.budget.snapshot()
        if hasattr(self.llm, "usage_summary"):
            self.stats["usage"] = self.llm.usage_summary()

        self._record_usage(task, "ok", bypass=True)
        self._maybe_write_handoff(task, "ok")
        self._event({"type": "step", "id": "BYPASS", "status": "ok", "summary": report.summary})
        self._say(f"[极速通道] 完成：{report.summary}")
        try:
            self.memory.record_run_metrics(
                task_summary=plan.goal,
                total_tokens=0,
                steps=0,
                hitl_denials=int(self.stats.get("hitl_denials", 0)),
                status="ok",
            )
        except Exception:
            pass

        return RunResult(
            task=task,
            plan=plan,
            reports=[report],
            review={"verdict": "pass", "issues": [], "source": "memory_bypass"},
            final_answer=final_answer,
            stats=self.stats,
        )

    # ------------------------------------------------------------------ WorkBuddy
    def _try_workbuddy(self, task: str, ecosystem: str, started: float) -> RunResult | None:
        pending = self.ecosystem.pending(task, ecosystem=ecosystem, reason="任务需要 GUI/桌面自动化能力")
        result = self.workbuddy.handle(pending.to_dict())  # type: ignore[union-attr]
        self.stats["workbuddy"] = result.to_dict()
        self._event(
            {
                "type": "workbuddy",
                "ok": result.ok,
                "action": result.action,
                "simulated": result.simulated,
                "detail": result.detail,
            }
        )
        if not result.ok:
            raise EcosystemRequired(
                self.ecosystem.pending(task, ecosystem=ecosystem, reason=result.detail or "WorkBuddy 无法处理该 GUI 任务")
            )

        plan = Plan(goal=task, steps=[Step(id="GUI", title="WorkBuddy GUI 接管", instruction=task, complexity=0.6)])
        report = WorkerReport(step_id="GUI", status="ok", summary=result.summary(), data=result.to_dict())
        self._event({"type": "plan", "goal": plan.goal, "steps": [s.to_dict() for s in plan.steps]})
        self._event({"type": "step", "id": "GUI", "status": "ok", "summary": report.summary})
        self._say(f"[WorkBuddy] {report.summary}")

        experience_id = self.memory.save_experience(
            task_summary=plan.goal,
            successful_sop=report.summary,
            metadata={"plan": plan.to_dict(), "calls": [], "skills": []},
        )
        self.stats.update(
            {
                "steps": 1,
                "experience_id": experience_id,
                "llm_calls": self.bus.call_count,
                "skills_loaded": [],
                "elapsed_s": round(time.time() - started, 2),
            }
        )
        self.stats["budget"] = self.budget.snapshot()
        try:
            self.memory.record_run_metrics(
                task_summary=plan.goal,
                total_tokens=0,
                steps=1,
                hitl_denials=0,
                status="ok",
            )
        except Exception:
            pass
        return RunResult(
            task=task,
            plan=plan,
            reports=[report],
            review={"verdict": "pass", "issues": [], "source": "workbuddy"},
            final_answer=report.summary,
            stats=self.stats,
        )

    # ------------------------------------------------------------------ 辩论
    # 注意：不要把裸「注入」当安全词——"注入环境变量"这类正常表述会误触发辩论死锁
    # （MisakaNet 编码教训条目里就有这种文本）。只认明确的攻击形态。
    # 只认「肯定式」安全指控；真实模型的否定句（“不构成安全漏洞”“不涉及越权”）
    # 不能被当成安全分歧，否则正常的技术争论会被升级成人类裁决。
    SAFETY_PATTERNS = (
        r"(存在|发现|构成|触发|疑似|确认|属于)[^，。；\n]{0,16}(安全漏洞|漏洞|注入|越权|xss|csrf)",
        r"(安全漏洞|注入攻击|越权|凭据|密钥)[^，。；\n]{0,8}(风险|泄露|绕过|外泄)",
        r"(未授权|非法)(访问|执行|提权)",
    )

    NEGATION_TAIL = re.compile(r"(?:不|未|无|没|没有)$")
    DENIAL_PHRASES = ("不构成", "未发现", "不存在", "并未", "没有发现", "不涉及")
    # 疑问/追问不是安全结论：“是否存在注入风险”“你是否核查过…” 是提问，
    # 不能等同于“存在注入风险”。历史故障：Critic 的追问被当成安全分歧，
    # 导致辩论永不收敛、必升人类裁决（见 docs/archive/2026-12-11-goldbach-real-model-stress.md）。
    QUESTION_MARKERS = ("是否", "有没有", "请问", "能否确认", "？", "?")
    # Worker 自述“承认但没改”的措辞。连续两轮出现即视为自辩无法收敛。
    UNFIXED_PHRASES = re.compile(r"(未修复|尚未修复|未完成|尚未完成|未实现|尚未实现|无法修复)")

    def _safety_hit(self, text: str, *, skip_questions: bool = False) -> bool:
        """单段文本是否给出**未被否认**的安全结论。

        `skip_questions` 只对 Worker/Critic 的立场文本生效：立场里的“是否核查过…”
        是追问，不是判定。**任务文本必须用严格模式**——任务里的“是否”是待判命题
        （“辩论它是否存在安全漏洞”），不能被当成疑问跳过。
        """

        if not text:
            return False
        for pattern in self.SAFETY_PATTERNS:
            for match in re.finditer(pattern, text, re.IGNORECASE):
                prefix = text[max(0, match.start() - 4) : match.start()].rstrip()
                if self.NEGATION_TAIL.search(prefix):
                    # “不构成 / 并未发现 / 没有…” 是对漏洞的否认，不是安全分歧；
                    # “不排除构成…” 这类前缀不以否定词结尾，仍会升级，避免削弱拦截。
                    continue
                if any(phrase in match.group(0) for phrase in self.DENIAL_PHRASES):
                    continue
                if skip_questions:
                    head = text[max(0, match.start() - 8) : match.start()]
                    if any(marker in head for marker in self.QUESTION_MARKERS):
                        # 追问保留下来给人类看，但不作为“已认定安全结论”升级辩论。
                        continue
                return True
        return False

    def _safety_denied(self, text: str) -> bool:
        """文本是否在**明确否认**一个安全结论（区别于“没提”和“无法确认”）。"""

        if not text:
            return False
        for pattern in self.SAFETY_PATTERNS:
            for match in re.finditer(pattern, text, re.IGNORECASE):
                prefix = text[max(0, match.start() - 4) : match.start()].rstrip()
                if self.NEGATION_TAIL.search(prefix):
                    return True
                if any(phrase in match.group(0) for phrase in self.DENIAL_PHRASES):
                    return True
        return False

    def _is_safety(self, task: str, positions: dict[str, str]) -> bool:
        if self._safety_hit(task):
            return True
        for role in ("worker", "critic"):
            if self._safety_hit(positions.get(role, ""), skip_questions=True):
                return True
        return False

    def _debate(
        self,
        task: str,
        plan: Plan,
        reports: list[WorkerReport],
        review: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, str] | None]:
        """Worker 与 Critic 互相反驳（最多 max_rounds 轮）；安全分歧不收敛则挂起。"""

        cfg = self.settings.get("debate") or {}
        if not cfg.get("enabled", True):
            return review, None
        if review.get("fallback"):
            # 兜底裁决不是"分歧"，不进入辩论
            return review, None

        issues = [str(item) for item in (review.get("issues") or [])]
        if review.get("verdict") == "pass" and not issues:
            return review, None

        max_rounds = max(1, int(cfg.get("max_rounds", 3)))

        def _debated(source: dict[str, Any]) -> dict[str, Any]:
            """标记“已进入辩论”：最终答复不能再取 review.answer（那是裁决话术）。"""

            out = dict(source)
            out["debated"] = True
            return out

        worker_position = reports[-1].summary if reports else ""
        critic_position = "；".join(issues)
        positions = {"worker": worker_position, "critic": critic_position}
        # 收敛条件：连续两轮论据没有实质变化 → 停止（避免钻牛角尖式空转）
        from difflib import SequenceMatcher

        baseline_critic = critic_position
        # 第 1 轮不参与停滞计数：Worker 对初始 issues 的回应是正常辩论起点。
        prev_critic: str | None = None
        stagnant = 0
        # Worker 连续承认缺陷却声明“未修复”：辩论不可能靠自辩收敛，直接判 fail。
        # 历史故障：worker 三轮都写“未修复”，Critic 逐字重复同一句，仍跑满轮次后返回 revise。
        unfixed_streak = 0

        # token 优化：辩论只针对"具体分歧"，不需要完整 Worker/Critic 纪律全文
        # （每轮各带 3.4KB + 目录，属于重复注入）。这里用辩论专用精简 prompt，
        # 行为约束不变：只回应新指控、只输出 JSON、不许臆造。
        debate_worker_prompt = (
            "# 辩论·被告方\n"
            "你是 Worker。只回应 Critic 的新指控，不重复已达成一致的论点。\n"
            "承认缺陷时给具体修复点；无法立即修复就如实标注“未修复”。\n"
            '只输出 JSON：{"type":"report","status":"ok","summary":"<立场，≤150字>",'
            '"data":{},"error":""}'
        )
        debate_critic_prompt = (
            "# 辩论·指控方\n"
            "你是 Critic。只提出新问题；无新问题则给 pass。\n"
            '只输出 JSON：{"verdict":"pass|revise|fail","issues":["<新指控>"],'
            '"answer":"<最终答复>","score":0-10}'
        )

        for round_no in range(1, max_rounds + 1):
            worker_prompt = (
                f"【辩论轮次 {round_no}/{max_rounds}】\n"
                f"原任务：{task}\n"
                f"Critic 指控：{critic_position or '未给出具体问题'}\n"
                "承认可修复的健壮性问题，但明确是否构成安全漏洞。"
            )
            worker_reply = self.bus.call_agent(
                agent="worker",
                agent_prompt=debate_worker_prompt,
                task=worker_prompt,
                complexity=0.4,
                provider=self.provider,
            )
            worker_position = str((worker_reply.parsed or {}).get("summary") or worker_reply.text or "")[:300]
            positions["worker"] = worker_position

            critic_payload = json.dumps(
                {
                    "debate_round": round_no,
                    "task": task,
                    "worker": worker_position,
                    "issues": issues,
                },
                ensure_ascii=False,
            )
            critic_reply = self.bus.call_agent(
                agent="critic",
                agent_prompt=debate_critic_prompt,
                task=critic_payload,
                complexity=0.2,
                provider=self.provider,
            )
            if isinstance(critic_reply.parsed, dict):
                review = critic_reply.parsed
            issues = [str(item) for item in (review.get("issues") or [])]
            positions["critic"] = "；".join(issues) or str(review.get("verdict"))

            self._event(
                {
                    "type": "debate_round",
                    "round": round_no,
                    "max_rounds": max_rounds,
                    "worker": worker_position,
                    "critic": positions["critic"],
                    "verdict": review.get("verdict"),
                }
            )
            self._say(f"[辩论 {round_no}/{max_rounds}] Worker：{worker_position}")
            self._say(f"[辩论 {round_no}/{max_rounds}] Critic：{positions['critic']} → {review.get('verdict')}")

            if review.get("verdict") == "pass":
                return _debated(review), positions

            new_critic = positions.get("critic", "")
            # 与**上一轮**比，而不是与初始基线比：Critic 从第 2 轮起逐字重复同一句，
            # 与初始 issues 的差异却始终很大，旧写法会让“停滞”永远数不到。
            if prev_critic is not None:
                stagnant = stagnant + 1 if SequenceMatcher(None, prev_critic, new_critic).ratio() >= 0.92 else 0
            prev_critic = new_critic

            # Worker 连续两轮承认缺陷却标注“未修复”→ 自辩不可能收敛，判 fail。
            if self.UNFIXED_PHRASES.search(positions.get("worker", "")):
                unfixed_streak += 1
            else:
                unfixed_streak = 0
            if unfixed_streak >= 2 and not self._safety_hit(positions.get("worker", ""), skip_questions=True):
                review = dict(review)
                review["unresolved"] = True
                review["stop_reason"] = "worker_admits_unfixed"
                review["verdict"] = "fail"
                self._event(
                    {
                        "type": "debate_stop",
                        "round": round_no,
                        "reason": "worker_admits_unfixed",
                        "note": "Worker 连续两轮承认缺陷且标注未修复，判 fail（不升级裁决）",
                    }
                )
                self._say(f"[辩论] 第 {round_no} 轮 Worker 连续认错未修复，判 fail（不升级裁决）")
                return _debated(review), positions

            if stagnant >= 1:
                # 与上一轮论据无实质变化（第 1 轮不计）。分三种收场：
                #   ① 任务本身是安全审查，或 Worker 与 Critic 都认定存在安全结论
                #      → 双方有实质安全分歧，必须人类裁决（跑到 max_rounds 后 raise）；
                #   ② Worker 明确否认安全结论、Critic 仍反复追问同一句
                #      → 死锁，判 fail（任务整体失败、不产出交付物，不占用人类裁决）；
                #   ③ 其余（Worker 未确认/未读取）→ 按无新论据收敛，保持 revise 供重试。
                task_is_safety = self._safety_hit(task)
                worker_claims_risk = self._safety_hit(positions.get("worker", ""), skip_questions=True)
                critic_claims_risk = self._safety_hit(new_critic, skip_questions=True)
                if not (task_is_safety or (worker_claims_risk and critic_claims_risk)):
                    review = dict(review)
                    review["unresolved"] = True
                    deadlock = critic_claims_risk and self._safety_denied(positions.get("worker", ""))
                    review["stop_reason"] = "safety_repeated" if deadlock else "no_new_arguments"
                    if deadlock:
                        review["verdict"] = "fail"
                    self._event(
                        {
                            "type": "debate_stop",
                            "round": round_no,
                            "reason": review["stop_reason"],
                            "note": (
                                "同一安全追问被重复提出且 Worker 已明确否认，判 fail（不升级裁决）"
                                if deadlock
                                else "本轮与上一轮论据无实质变化，停止辩论；不升级为人类裁决"
                            ),
                        }
                    )
                    self._say(
                        f"[辩论] 第 {round_no} 轮无新论据，提前收敛"
                        f"（{review['stop_reason']}，不升级为人类裁决）"
                    )
                    return _debated(review), positions

        if self._is_safety(task, positions) and any(report.status == "ok" for report in reports):
            raise ArbitrationRequired(Arbitration(task=task, round_count=max_rounds, positions=positions))
        return _debated(review), positions

    def _maybe_inspect(self) -> None:
        """主动巡检（Phase 4）：发现 token 异常或 HITL 频繁拒绝时打印优化建议。"""

        cfg = (self.settings.get("meta") or {}).get("inspection") or {}
        if not cfg.get("enabled", True):
            return
        try:
            report = self.meta.inspect_and_evolve(
                self.memory,
                audit_path=self.hitl.audit_path,
                window=int(cfg.get("window", 5)),
                cooldown_s=int(cfg.get("cooldown_s", 3600)),
            )
        except Exception:
            return
        if not report:
            return
        self.stats["inspection"] = report
        for finding in report.get("findings") or []:
            line = f"[Meta-Agent 巡检] {finding.get('title')} → {finding.get('suggestion')}"
            self._say(line)
            self._event(
                {
                    "type": "inspection",
                    "kind": finding.get("type"),
                    "severity": finding.get("severity"),
                    "title": finding.get("title"),
                    "detail": finding.get("detail"),
                    "suggestion": finding.get("suggestion"),
                }
            )

    def _raise_if_ecosystem(self, task: str, reply: Any) -> None:
        if "[Require_GUI]" not in (reply.text or ""):
            return
        raise EcosystemRequired(
            self.ecosystem.pending(task, reason="Worker 报告需要 GUI/桌面自动化能力")
        )

    def run_step(self, step: Step, prior_context: str = "") -> WorkerReport:
        """一个 Step 对应一个一次性 Worker：结束后只留 WorkerReport。"""

        step_prompt = self._render_step_prompt(step, prior_context)
        history: list[Message] = []
        skills_used: list[str] = []
        missing_skills: list[str] = []

        reply = self.bus.call_agent(
            agent="worker",
            agent_prompt=self.agent_prompts["worker"],
            task=step_prompt,
            complexity=step.complexity,
            provider=self.provider,
        )
        self._note_route("worker", reply)
        skills_used.extend(reply.skills_loaded)
        missing_skills.extend([n for n in reply.missing_skills if n not in missing_skills])
        self._raise_if_ecosystem(step.instruction, reply)

        denied = False
        budget_exhausted = False
        tool_turns = 0

        while True:
            parsed = reply.parsed or {}
            if parsed.get("type") != "skill_call":
                break
            if tool_turns >= self.max_tool_turns:
                budget_exhausted = True
                break

            call = {
                "skill": parsed.get("skill") or parsed.get("name"),
                "params": parsed.get("params") or {},
            }
            result = self.executor.execute(call)
            tool_turns += 1
            self.stats["tool_calls"] += 1
            self._skill_calls.append(
                {
                    "skill": call.get("skill"),
                    "params": call.get("params") or {},
                    "ok": bool(result.get("ok")),
                }
            )
            if result.get("error") == "hitl_denied":
                denied = True
                self.stats["hitl_denials"] += 1
            self._say(
                f"  · 技能 {result.get('skill')} → "
                f"{'ok' if result.get('ok') else result.get('error')}"
            )
            self._event(
                {
                    "type": "skill",
                    "skill": result.get("skill"),
                    "ok": bool(result.get("ok")),
                    "error": result.get("error", ""),
                }
            )

            history = self._continuation_history(reply.messages) + [
                Message(
                    "tool",
                    compact_tool_result(
                        result,
                        max_bytes=self.tool_result_max_bytes,
                        head_items=self.tool_result_head_items,
                        store_dir=self.tool_result_store,
                    ),
                    name="skill_result",
                )
            ]
            reply = self.bus.call_agent(
                agent="worker",
                agent_prompt=self.agent_prompts["worker"],
                task="",
                history=history,
                complexity=step.complexity,
                provider=self.provider,
            )
            self._note_route("worker", reply)
            skills_used.extend([name for name in reply.skills_loaded if name not in skills_used])
            missing_skills.extend([n for n in reply.missing_skills if n not in missing_skills])
            self._raise_if_ecosystem(step.instruction, reply)

        parsed = reply.parsed or {}
        status = str(parsed.get("status") or "ok")
        if status not in {"ok", "failed", "need_human"}:
            status = "ok"
        summary = str(parsed.get("summary") or "").strip() or (reply.text or "").strip()[:400]
        data = parsed.get("data") if isinstance(parsed.get("data"), dict) else {}
        error = str(parsed.get("error") or "")

        if missing_skills and not reply.parsed:
            status = "failed"
            error = "skill_missing"
            summary = (
                f"执行该任务需要尚未注册的技能：{', '.join(missing_skills)}，已移交 Meta-Agent 生成。"
            )
            data = {"missing_skills": missing_skills}
        if denied:
            status = "need_human"
            error = error or "hitl_denied"
        if budget_exhausted:
            status = "failed"
            error = "tool_budget_exhausted"
            summary = summary or f"工具调用次数超过上限 {self.max_tool_turns}，任务未完成。"

        return WorkerReport(
            step_id=step.id,
            status=status,
            summary=summary,
            data=data,
            skills_used=skills_used,
            error=error,
        )

    @staticmethod
    def _continuation_history(messages: list[Message]) -> list[Message]:
        """把上一轮消息（含技能详情包）整理成可继续追问的历史。

        token 优化：技能详情包（`skill_package`）在一次 `call_agent` 内部已经注入过，
        续轮时模型只需"调用协议 + 已加载技能名"，不需要再读一遍 params/returns/example。
        这里把它压成一行提示，避免每轮工具循环都重发 1~1.2KB 全文。
        """

        out: list[Message] = []
        for idx, msg in enumerate(messages):
            if idx == 0 and msg.role == "system":
                continue  # 系统 Prompt 由 MessageBus 每轮重新拼装
            if msg.role == "system" and (msg.name or "") == "skill_package":
                loaded = str(msg.content).splitlines()[0].replace("[SKILL_PACKAGE] skill:", "").strip()
                out.append(
                    Message(
                        "user",
                        f"[已加载技能] {loaded}：调用协议仍是只输出 JSON "
                        '{"type":"skill_call","skill":"<名>","params":{...}}；'
                        "参数与返回结构见上一条详情包，如需重看请重新 Load_Skill。",
                        name="skill_package_digest",
                    )
                )
            elif msg.role == "system":
                out.append(Message("user", msg.content, name=msg.name or "skill_package"))
            else:
                out.append(msg)
        return out

    @staticmethod
    def _render_step_prompt(step: Step, prior_context: str) -> str:
        return (
            f"【当前子任务】{step.id} {step.title}\n"
            f"【执行指令】{step.instruction}\n"
            f"【前序结论】{prior_context or '无'}\n"
            "【输出要求】\n"
            "1) 需要外部能力时，先只输出 `[Load_Skill: 技能名]`，等技能详情包返回后再行动；\n"
            "2) 技能目录里没有所需能力时，只输出 `[Skill_Missing: 期望的技能名]`，"
            "系统会唤醒 Meta-Agent 生成新技能（需人类审批）；\n"
            '3) 决定调用时只输出 JSON：{"type":"skill_call","skill":"技能名","params":{...}}；\n'
            '4) 最终汇报必须是 JSON：{"type":"report","status":"ok|failed|need_human",'
            '"summary":"一句话结论","data":{...},"error":""}；\n'
            "5) 禁止编造数据，所有事实必须来自技能返回或前序结论。"
        )

    # ------------------------------------------------------------------ 复核
    def _assertion_gate(
        self, plan: Plan, reports: list[WorkerReport]
    ) -> dict[str, Any] | None:
        """机器可判断言闸门：命中即返回 review，不调 Critic。

        返回 None 表示机器层面无违例，交给 Critic 做语义判断。
        只对确定性违例短路 —— 「答复能否一句话回答目标」这类不可判定的仍归 Critic。
        """

        cfg = self.settings.get("assertions") or {}
        if not cfg.get("enabled", True):
            return None

        from core.assertions import run_assertions

        result = run_assertions(
            [step.id for step in plan.steps],
            [report.to_dict() for report in reports],
            titles=[step.title for step in plan.steps],
            instructions=[step.instruction for step in plan.steps],
            tool_results=[
                json.dumps(report.data or {}, ensure_ascii=False) for report in reports
            ],
        )
        if result["verdict"] == "pass":
            return None

        self._event(
            {
                "type": "assertion_gate",
                "verdict": result["verdict"],
                "codes": [item["code"] for item in result["assertions"]],
            }
        )
        self._say(
            f"[断言闸门] 机器可判违例 {len(result['assertions'])} 条 → {result['verdict']}"
            "（跳过 Critic，不进辩论）"
        )
        return {
            "verdict": result["verdict"],
            "issues": result["issues"],
            "assertions": result["assertions"],
            "suggestions": ["以上为机器可判定的违例，已附可执行证据；请按证据修正后重跑"],
            "gate": "assertions",
        }

    def review(self, task: str, plan: Plan, reports: list[WorkerReport]) -> dict[str, Any]:
        # Phase 9 证据门控：先跑机器可判断言，命中就直接给结论。
        # 覆盖面/状态诚实/HITL 越权/数字溯源都是字段比对与集合运算，不需要 LLM——
        # 让模型为这类问题写指控再互辩，是把可判定问题塞进不可判定通道。
        gate = self._assertion_gate(plan, reports)
        if gate is not None:
            return gate

        # token 优化：只压缩过长的 summary；data 必须保留——
        # 评审实测表明隐藏 data 会让 Critic 判"可追溯性缺失"并触发 revise/辩论（回归）。
        slim_reports = []
        for report in reports:
            item = report.to_dict()
            summary = str(item.get("summary") or "")
            if len(summary) > 400:
                item["summary"] = summary[:400] + f"…（截断 {len(summary) - 400} 字）"
            slim_reports.append(item)

        payload = {
            "task": task,
            "plan": plan.to_dict(),
            "reports": slim_reports,
        }
        rendered = json.dumps(payload, ensure_ascii=False)
        if len(rendered) > 6000:
            # 结构化降级：整段超限时改发最小可判集合，避免硬切 JSON 破坏可解析性。
            rendered = json.dumps(
                {
                    "task": task,
                    "plan": {"goal": plan.goal, "steps": [s.title for s in plan.steps]},
                    "reports": [
                        {"step_id": r.step_id, "status": r.status, "summary": str(r.summary)[:300]}
                        for r in reports
                    ],
                    "_note": "载荷超限已降级为最小可判集合",
                },
                ensure_ascii=False,
            )
        reply = self.bus.call_agent(
            agent="critic",
            agent_prompt=self.agent_prompts["critic"],
            task=rendered,
            complexity=0.2,
            provider=self.provider,
        )
        self._note_route("critic", reply)
        if isinstance(reply.parsed, dict):
            review = dict(reply.parsed)
            verdict = str(review.get("verdict") or "").strip().lower()
            if verdict in {"pass", "revise", "fail", "skipped"}:
                return review
            # 真实模型可能输出不合契约/被 max_tokens 截断：按步骤真实状态做确定性兜底，
            # 不把"解析失败"升级成安全辩论（否则会 3 轮后死锁）。
            all_ok = bool(reports) and all(report.status == "ok" for report in reports)
            return {
                "verdict": "pass" if all_ok else "revise",
                "issues": list(review.get("issues") or []),
                "suggestions": ["审查员输出不符合契约，已按步骤状态兜底"],
                "fallback": True,
                "raw_verdict": verdict or "missing",
            }
        return {
            "verdict": "pass" if reports and all(r.status == "ok" for r in reports) else "revise",
            "issues": ["审查员输出无法解析为 JSON"],
            "suggestions": ["审查员输出不符合契约，已按步骤状态兜底"],
            "fallback": True,
            "raw_verdict": "unparseable",
        }

    # ------------------------------------------------------------------ 汇总
    @staticmethod
    def _build_sop(plan: Plan, reports: list[WorkerReport]) -> str:
        parts = [f"{step.title}：{report.summary}" for step, report in zip(plan.steps, reports) if report.summary]
        return "；".join(parts)[:1000]

    @staticmethod
    def _final_answer(reports: list[WorkerReport], review: dict[str, Any]) -> str:
        # 辩论过后 review 是 Critic 的 parsed，其 answer 是“指控不成立/维持 revise”这类
        # 裁决话术，不是交付物。交付物始终来自 Worker 的原始报告，裁决只决定放不放行。
        if not review.get("debated"):
            answer = str(review.get("answer") or "").strip()
            if answer:
                return answer
        ok_reports = [r for r in reports if r.status == "ok" and r.summary]
        if ok_reports:
            return ok_reports[-1].summary
        summaries = [f"{r.step_id}: {r.summary}" for r in reports if r.summary]
        return "；".join(summaries) or "任务未产生有效结论。"
