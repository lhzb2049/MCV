"""成本熔断器（Phase 3）。

一次 MOSS 运行的所有模型调用都计入同一个 `BudgetGuard`：
- 真实 provider：用适配器 `usage_summary()` 的累计 prompt/completion token；
- mock provider：按字符数 / 4 估算（离线演练也能验证熔断逻辑）。

超过 `max_tokens_per_task` 时立即抛 `BudgetExceeded`，由上层（dsh 插件桥）
捕获并把控制权交还 dsh 终端主脑——不继续烧 token。
"""

from __future__ import annotations

from dataclasses import dataclass


class BudgetExceeded(RuntimeError):
    """任务级 token 预算耗尽。"""

    def __init__(self, used: int, limit: int, task: str = "") -> None:
        self.used = used
        self.limit = limit
        self.task = task
        super().__init__(f"任务 token 消耗 {used} 已超过阈值 {limit}，已中断并交还控制权")


@dataclass
class BudgetUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def to_dict(self) -> dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total,
            "calls": self.calls,
        }


class BudgetGuard:
    def __init__(self, max_tokens: int = 0, *, task: str = "") -> None:
        self.max_tokens = int(max_tokens or 0)
        self.task = task
        self.usage = BudgetUsage()

    @property
    def enabled(self) -> bool:
        return self.max_tokens > 0

    def reset(self, task: str = "") -> None:
        self.task = task or self.task
        self.usage = BudgetUsage()

    def charge(self, prompt_tokens: int, completion_tokens: int) -> None:
        """按本次调用的增量计费。"""

        self.usage.prompt_tokens += max(0, int(prompt_tokens))
        self.usage.completion_tokens += max(0, int(completion_tokens))
        self.usage.calls += 1
        self._check()

    def sync(self, prompt_total: int, completion_total: int) -> None:
        """用适配器的累计 token 对齐（不要重复累加）。"""

        self.usage.prompt_tokens = max(self.usage.prompt_tokens, int(prompt_total))
        self.usage.completion_tokens = max(self.usage.completion_tokens, int(completion_total))
        self.usage.calls += 1
        self._check()

    def _check(self) -> None:
        if self.enabled and self.usage.total > self.max_tokens:
            raise BudgetExceeded(self.usage.total, self.max_tokens, self.task)

    def snapshot(self) -> dict[str, int | bool]:
        return {
            "enabled": self.enabled,
            "limit": self.max_tokens,
            **self.usage.to_dict(),
        }


def estimate_tokens(text: str) -> int:
    """粗略估算：约 4 个字符 1 token（中文偏保守）。"""

    return max(1, len(text or "") // 4)
