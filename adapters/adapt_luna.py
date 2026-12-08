"""Luna 生态适配器：把输入渲染成单文本 chat template（<|system|> ... <|assistant|>）。"""

from __future__ import annotations

from typing import Any

from adapters.base import AdapterInput, PromptAdapter, parse_skill_catalog


class LunaAdapter(PromptAdapter):
    name = "luna"

    def render(self, ctx: AdapterInput) -> dict[str, Any]:
        tools = parse_skill_catalog(ctx.skill_catalog)
        skill_block = "\n".join(f"- {tool['name']}: {tool['description']}" for tool in tools) or "- （无）"

        prompt = (
            "<|system|>\n"
            f"{ctx.system_prompt.strip()}\n\n"
            "[技能索引]（仅名字与说明；需要详情时输出 [Load_Skill: 名字]）\n"
            f"{skill_block}\n"
            "<|user|>\n"
            f"{ctx.task.strip()}\n"
            "<|assistant|>\n"
        )

        return {
            "platform": "luna",
            "prompt": prompt,
            "temperature": 0.3,
            "messages": [
                {"role": "system", "content": ctx.system_prompt},
                {"role": "user", "content": ctx.task},
            ],
        }
