"""通信总线：主脑 / Worker / 审查员 / Meta-Agent 与模型之间唯一的通道。

职责：
1. 拼装系统 Prompt（Agent 规则 + 技能目录摘要 + 主脑的历史经验 Context）。
2. 调用模型（经 ModelRouter 选池），把返回文本尽力解析成 JSON。
3. 识别 `[Load_Skill: xxx]`，把技能详情包追加到下一轮请求（按需加载闭环）。
4. 识别 `[Skill_Missing: xxx]`，把缺失技能透传给编排层（触发 Meta-Agent）。
5. 记录调用轨迹（transcripts），便于复盘。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.llm import LLMClient, parse_json_maybe
from core.memory import MemoryStore
from core.router import ModelRouter
from core.skill_registry import SkillRegistry
from core.types import AgentReply, Message
from core.budget import BudgetGuard

LOAD_SKILL_RE = re.compile(r"\[Load_Skill:\s*([A-Za-z0-9_.\-]+)\s*\]")
SKILL_MISSING_RE = re.compile(r"\[Skill_Missing:\s*([A-Za-z0-9_.\-]+)\s*\]")

EXPERIENCE_ITEM_MAX = 240


def _compact(text: Any, limit: int = EXPERIENCE_ITEM_MAX) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[:limit] + "…"


class MessageBus:
    def __init__(
        self,
        registry: SkillRegistry,
        llm: LLMClient,
        router: ModelRouter,
        *,
        memory: MemoryStore | None = None,
        budget: BudgetGuard | None = None,
        max_skill_rounds: int = 3,
        transcript_dir: str | Path | None = None,
        verbose: bool = False,
        experience_top_k: int = 3,
    ) -> None:
        self.registry = registry
        self.llm = llm
        self.router = router
        self.memory = memory
        self.budget = budget
        self.max_skill_rounds = max(0, int(max_skill_rounds))
        self.verbose = verbose
        self.experience_top_k = max(0, int(experience_top_k))
        self.transcript_dir = Path(transcript_dir) if transcript_dir else None
        if self.transcript_dir is not None:
            self.transcript_dir.mkdir(parents=True, exist_ok=True)
        self.call_count = 0

    # ------------------------------------------------------------------ 入口
    def build_system_prompt(self, agent_prompt: str, *, task: str = "", agent: str = "") -> str:
        """Agent 规则 + 技能目录摘要 +（仅主脑）历史经验 Context。"""

        parts = [agent_prompt.rstrip(), self.registry.catalog_text()]
        if self.memory is not None and agent == "master" and task and self.experience_top_k > 0:
            block = self._experience_block(task)
            if block:
                parts.append(block)
        return "\n\n".join(parts)

    def _experience_block(self, task: str) -> str:
        try:
            hits = self.memory.recall(task, k=self.experience_top_k)  # type: ignore[union-attr]
        except Exception:  # 记忆库故障不能阻塞主流程
            return ""
        if not hits:
            return ""
        lines = [
            "[历史经验 Context]（本地 SQLite 关键词检索，仅作参考；"
            "与当前事实冲突时以当前工具结果为准）"
        ]
        for exp in hits:
            lines.append(
                f"- [{str(exp.get('timestamp', ''))[:10]}] 任务：{_compact(exp.get('task_summary'))}"
                f" | SOP：{_compact(exp.get('successful_sop'))}"
            )
        return "\n".join(lines)

    def call_agent(
        self,
        *,
        agent: str,
        agent_prompt: str,
        task: str,
        history: list[Message] | None = None,
        complexity: float = 0.5,
        provider: str = "mock",
    ) -> AgentReply:
        decision = self.router.pick(complexity, agent=agent, provider=provider)

        messages: list[Message] = [
            Message("system", self.build_system_prompt(agent_prompt, task=task, agent=agent))
        ]
        messages.extend(history or [])
        if task:
            messages.append(Message("user", task))

        skills_loaded: list[str] = []
        missing_skills: list[str] = []
        rounds = 0

        for round_idx in range(self.max_skill_rounds + 1):
            rounds = round_idx + 1
            text = self.llm.complete(
                messages,
                model=decision.model,
                temperature=decision.temperature,
                max_tokens=decision.max_tokens,
                meta={"agent": agent, "pool": decision.pool},
            )
            self.call_count += 1
            self._charge(messages, text)
            self._trace(agent, decision, text)

            for name in SKILL_MISSING_RE.findall(text or ""):
                if name not in missing_skills:
                    missing_skills.append(name)

            requested: list[str] = []
            for name in LOAD_SKILL_RE.findall(text or ""):
                if name not in requested and name not in skills_loaded:
                    requested.append(name)

            loadable = [name for name in requested if self.registry.has(name)]
            missing = [name for name in requested if not self.registry.has(name)]

            if loadable and round_idx < self.max_skill_rounds:
                messages.append(Message("assistant", text))
                for name in loadable:
                    messages.append(Message("system", self.registry.detail_text(name), name="skill_package"))
                    skills_loaded.append(name)
                    if self.verbose:
                        print(f"[总线] 按需加载技能详情：{name}")
                if missing:
                    messages.append(
                        Message("system", "以下技能不存在，禁止使用，请改用目录中的名字：" + ", ".join(missing))
                    )
                continue

            if missing and not loadable and round_idx < self.max_skill_rounds:
                # 只申请了不存在的技能：纠正一次，避免把无效请求当成最终答复
                messages.append(Message("assistant", text))
                messages.append(
                    Message("system", "以下技能不存在，禁止使用，请改用目录中的名字：" + ", ".join(missing))
                )
                continue

            parsed = parse_json_maybe(text)
            if self.verbose:
                kind = (parsed or {}).get("type", "text")
                print(
                    f"[总线] {agent} 第 {rounds} 轮返回：{kind}"
                    f"（pool={decision.pool}, model={decision.model}）"
                )
            return AgentReply(
                agent=agent,
                text=text or "",
                parsed=parsed,
                skills_loaded=skills_loaded,
                model=decision.model,
                pool=decision.pool,
                rounds=rounds,
                messages=messages + [Message("assistant", text or "")],
                missing_skills=missing_skills,
            )

        # 理论上不可达：循环内必然 return；保底返回最后一轮结果
        return AgentReply(
            agent=agent,
            text="",
            parsed=None,
            skills_loaded=skills_loaded,
            model=decision.model,
            pool=decision.pool,
            rounds=rounds,
            messages=messages,
            missing_skills=missing_skills,
        )

    # ------------------------------------------------------------------ 预算
    def _charge(self, messages: list[Message], text: str) -> None:
        """把本次调用的 token 计入任务预算；超限时 BudgetGuard 直接抛异常。"""

        if self.budget is None or not self.budget.enabled:
            return

        summary = self.llm.usage_summary() if hasattr(self.llm, "usage_summary") else {}
        if summary.get("total_tokens"):
            self.budget.sync(summary.get("prompt_tokens", 0), summary.get("completion_tokens", 0))
            return

        # mock / 无 usage 的适配器：按字符数估算，保证离线也能验证熔断
        prompt_chars = sum(len(message.content or "") for message in messages)
        self.budget.charge(prompt_chars // 4, len(text or "") // 4)

    # ------------------------------------------------------------------ 轨迹
    def _trace(self, agent: str, decision: Any, text: str) -> None:
        if self.transcript_dir is None:
            return
        record = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "agent": agent,
            "pool": decision.pool,
            "model": decision.model,
            "response": (text or "")[:4000],
        }
        with (self.transcript_dir / "bus.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
