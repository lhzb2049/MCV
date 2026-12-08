"""HostLLM：把 MOSS 的模型调用转发给 dsh 宿主（`ctx.llm`），复用会话的真实 DeepSeek。

协议（与 HITL 同一个 stdin/stdout 通道）：
    → {"type":"llm_request","id":1,"model":"deepseek-flash","temperature":0.2,
       "max_tokens":900,"messages":[{"role":"system|user|assistant|tool","content":"..."}]}
    ← {"id":1,"ok":true,"text":"...","usage":{"prompt_tokens":N,"completion_tokens":N,
       "cache_hit_tokens":N}}
    ← {"id":1,"ok":false,"error":"..."}   # 失败 → LLMError

真实 token 由宿主 `llm.stream` 的 usage chunk 提供（含 cacheReadTokens），
`usage_summary()` 返回与 DeepSeekAdapter 相同的字段形状，BudgetGuard 可直接计费。
"""

from __future__ import annotations

import json
from typing import Any, Callable

from core.llm import LLMError


class HostLLM:
    provider = "host"

    def __init__(self, emit: Callable[[dict[str, Any]], None], read_line: Callable[[], str]) -> None:
        self.emit = emit
        self.read_line = read_line
        self.counter = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.cache_hit_tokens = 0
        self.calls = 0
        self.by_model: dict[str, dict[str, int]] = {}

    def complete(
        self,
        messages: list[Any],
        *,
        model: str,
        temperature: float = 0.2,
        max_tokens: int = 1200,
        meta: dict[str, Any] | None = None,
    ) -> str:
        self.counter += 1
        request_id = self.counter
        payload = {
            "type": "llm_request",
            "id": request_id,
            "model": str(model or ""),
            "temperature": float(temperature or 0.2),
            "max_tokens": int(max_tokens or 1200),
            "messages": [
                {"role": str(getattr(msg, "role", "user")), "content": str(getattr(msg, "content", ""))}
                for msg in messages
            ],
            "meta": meta or {},
        }
        try:
            self.emit(payload)
            line = self.read_line()
        except (OSError, ValueError) as exc:
            raise LLMError(f"宿主 LLM 通道异常：{exc}") from exc
        if not line:
            raise LLMError("宿主 LLM 通道关闭（fail-closed）")
        try:
            reply = json.loads(line)
        except json.JSONDecodeError as exc:
            raise LLMError(f"宿主 LLM 应答不是 JSON：{exc}") from exc
        if int(reply.get("id", -1)) != request_id:
            raise LLMError("宿主 LLM 应答 id 不匹配")
        if not reply.get("ok"):
            raise LLMError(f"宿主 LLM 调用失败：{reply.get('error') or 'unknown'}")

        usage = reply.get("usage") or {}
        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
        cache = int(usage.get("cache_hit_tokens") or 0)
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.cache_hit_tokens += cache
        self.calls += 1
        bucket = self.by_model.setdefault(
            str(reply.get("model") or model),
            {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0},
        )
        bucket["calls"] += 1
        bucket["prompt_tokens"] += prompt
        bucket["completion_tokens"] += completion
        return str(reply.get("text") or "")

    def usage_summary(self) -> dict[str, Any]:
        total = self.prompt_tokens + self.completion_tokens
        rate = (self.cache_hit_tokens / self.prompt_tokens) if self.prompt_tokens else 0.0
        return {
            "provider": "host",
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": total,
            "prompt_cache_hit_tokens": self.cache_hit_tokens,
            "prompt_cache_miss_tokens": max(0, self.prompt_tokens - self.cache_hit_tokens),
            "cache_hit_rate": round(rate, 4),
            "by_model": self.by_model,
            "note": "经 dsh 宿主 llm 服务调用，token/缓存命中来自宿主 usage",
        }
