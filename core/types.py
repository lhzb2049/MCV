"""MOSS-Lite 核心数据结构。

设计约束：Agent 之间只传 JSON 结构化数据。这里的 dataclass 是唯一事实来源，
`to_dict()` 之后即可直接序列化进日志 / 记忆库 / 下一轮 Prompt。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Message:
    """一条对话消息（system / user / assistant / tool）。"""

    role: str
    content: str
    name: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.name:
            data["name"] = self.name
        return data


@dataclass
class Step:
    """主脑拆解出的一个子任务（对应一个一次性 Worker）。"""

    id: str
    title: str
    instruction: str
    complexity: float = 0.3
    depends_on: list[str] = field(default_factory=list)
    # Phase 8：agent_task（默认，交给 AI 子 Agent）| human_task（挂起等人类回填）
    type: str = "agent_task"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "instruction": self.instruction,
            "complexity": round(float(self.complexity), 2),
            "depends_on": list(self.depends_on),
            "type": self.type,
        }


@dataclass
class Plan:
    goal: str
    steps: list[Step]
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "plan",
            "goal": self.goal,
            "steps": [s.to_dict() for s in self.steps],
            "notes": self.notes,
        }


@dataclass
class WorkerReport:
    step_id: str
    status: str  # ok | failed | need_human
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    skills_used: list[str] = field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "status": self.status,
            "summary": self.summary,
            "data": self.data,
            "skills_used": list(self.skills_used),
            "error": self.error,
        }


@dataclass
class AgentReply:
    """一次 Agent 调用（可能包含若干轮 [Load_Skill] 往返）的最终结果。"""

    agent: str
    text: str
    parsed: dict[str, Any] | None
    skills_loaded: list[str]
    model: str
    pool: str
    rounds: int
    messages: list[Message] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)


@dataclass
class RunResult:
    task: str
    plan: Plan | None
    reports: list[WorkerReport]
    review: dict[str, Any]
    final_answer: str
    stats: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "plan": self.plan.to_dict() if self.plan else None,
            "reports": [r.to_dict() for r in self.reports],
            "review": self.review,
            "final_answer": self.final_answer,
            "stats": self.stats,
        }
