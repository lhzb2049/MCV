"""平台适配器：把「规范化的 Agent 输入」翻译成不同生态期望的 Prompt 形态。

规范化输入只有一份（AdapterInput），各平台差异只体现在渲染层，
这样换模型/换生态不需要改动 Orchestrator 与 Worker 逻辑。

Phase 2 新增 `adapters.llm_adapter`：真实模型适配层（DeepSeekAdapter + usage 记账）。
"""

from adapters.base import AdapterInput, PromptAdapter, parse_skill_catalog
from adapters.adapt_dsh import DSHAdapter
from adapters.adapt_luna import LunaAdapter
from adapters.llm_adapter import DeepSeekAdapter, LLMAdapter, LLMError, UsageRecord

ADAPTERS: dict[str, PromptAdapter] = {
    "dsh": DSHAdapter(),
    "luna": LunaAdapter(),
}


def get_adapter(name: str) -> PromptAdapter:
    key = (name or "").strip().lower()
    if key not in ADAPTERS:
        raise KeyError(f"未知适配器：{name!r}（可用：{', '.join(sorted(ADAPTERS))}）")
    return ADAPTERS[key]


def list_adapters() -> list[str]:
    return sorted(ADAPTERS)


__all__ = [
    "AdapterInput",
    "PromptAdapter",
    "DSHAdapter",
    "LunaAdapter",
    "ADAPTERS",
    "get_adapter",
    "list_adapters",
    "parse_skill_catalog",
    "DeepSeekAdapter",
    "LLMAdapter",
    "LLMError",
    "UsageRecord",
]
