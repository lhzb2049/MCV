"""适配器基类与共享工具。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

SKILL_LINE_RE = re.compile(r"^-\s+([A-Za-z0-9_.\-]+):\s*(.*)$")


@dataclass
class AdapterInput:
    """归一化后的 Agent 调用输入（与厂商无关）。"""

    agent: str
    system_prompt: str
    task: str
    skill_catalog: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)


class PromptAdapter:
    name = "base"

    def render(self, ctx: AdapterInput) -> dict[str, Any]:  # pragma: no cover - 抽象方法
        raise NotImplementedError


def parse_skill_catalog(catalog_text: str) -> list[dict[str, str]]:
    """把 `[技能目录]` 文本解析成 [{name, description}]，供各平台生成工具索引。"""

    tools: list[dict[str, str]] = []
    for raw_line in (catalog_text or "").splitlines():
        match = SKILL_LINE_RE.match(raw_line.strip())
        if not match:
            continue
        name = match.group(1)
        body = match.group(2)
        title, _, summary = body.partition("——")
        description = f"{title.strip()} {summary.strip()}".strip() or title.strip()
        tools.append({"name": name, "description": description})
    return tools
