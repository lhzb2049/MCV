"""DSH 生态适配器：把 MOSS-Lite 的 Agent 渲染成 DSH agent preset 形态。

要点：技能以「工具索引」挂载（只有名字与一句话说明），
完整调用协议仍然由 [Load_Skill] 按需注入——与 DSH 的插件/工具分层思路一致。
"""

from __future__ import annotations

from typing import Any

from adapters.base import AdapterInput, PromptAdapter, parse_skill_catalog


class DSHAdapter(PromptAdapter):
    name = "dsh"

    def render(self, ctx: AdapterInput) -> dict[str, Any]:
        tools = parse_skill_catalog(ctx.skill_catalog)
        preset_id = f"moss-lite-{ctx.agent}"
        preset = {
            "id": preset_id,
            "name": f"MOSS-Lite {ctx.agent}",
            "prompt": ctx.system_prompt.strip(),
            "tools": tools,
            "notes": "技能仅以索引形式挂载；调用协议由 [Load_Skill: name] 按需注入。",
        }

        yaml_lines = [f"id: {preset_id}", f"name: {preset['name']}", "prompt: |"]
        yaml_lines.extend(f"  {line}" for line in ctx.system_prompt.strip().splitlines())
        yaml_lines.append("tools:")
        yaml_lines.extend(f"  - {tool['name']}: {tool['description']}" for tool in tools)

        return {
            "platform": "dsh",
            "preset": preset,
            "preset_yaml": "\n".join(yaml_lines),
            "messages": [
                {"role": "system", "content": ctx.system_prompt},
                {"role": "user", "content": ctx.task},
            ],
        }
