"""真实模型适配层（Phase 2）。

- `UsageRecord`：一次调用的 token 账本，**必须**记录 DeepSeek 返回的
  `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens`（成本控制的关键）。
- `LLMAdapter`：模型基类，统一 `complete()` 与 usage 汇总。
- `DeepSeekAdapter`：OpenAI 兼容协议实现，默认端点 https://api.deepseek.com/v1，
  同一份代码也能指向 vLLM / 自建网关。

MockLLM 仍留在 `core/llm.py`，它不联网、不产生真实 usage，用于离线演练与测试。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from core.types import Message


class LLMError(RuntimeError):
    """模型层配置/调用错误（缺 Key、缺 SDK、连接失败等）。"""


def _num(obj: Any, key: str, default: int = 0) -> int:
    """从 SDK 对象或 dict 里安全取整数（不同版本 openai 返回类型不一致）。"""

    if obj is None:
        return default
    value = obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return default


@dataclass
class UsageRecord:
    """单次模型调用的计量结果。"""

    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    prompt_cache_hit_tokens: int = 0
    prompt_cache_miss_tokens: int = 0
    latency_s: float = 0.0
    agent: str = ""
    pool: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "prompt_cache_hit_tokens": self.prompt_cache_hit_tokens,
            "prompt_cache_miss_tokens": self.prompt_cache_miss_tokens,
            "latency_s": self.latency_s,
            "agent": self.agent,
            "pool": self.pool,
        }


class LLMAdapter:
    """模型基类：统一调用签名 + 累计 usage。"""

    provider = "base"

    def __init__(self) -> None:
        self.usage_log: list[UsageRecord] = []
        self._last_usage: UsageRecord | None = None

    @property
    def last_usage(self) -> UsageRecord | None:
        return self._last_usage

    def complete(
        self,
        messages: list[Message],
        *,
        model: str,
        temperature: float = 0.2,
        max_tokens: int = 1200,
        meta: dict[str, Any] | None = None,
    ) -> str:  # pragma: no cover - 抽象方法
        raise NotImplementedError

    def _record(self, record: UsageRecord) -> None:
        self.usage_log.append(record)
        self._last_usage = record

    def usage_summary(self) -> dict[str, Any]:
        """汇总 token 用量与缓存命中率，供 CLI / 记忆库 / 成本监控消费。"""

        log = self.usage_log
        prompt = sum(u.prompt_tokens for u in log)
        completion = sum(u.completion_tokens for u in log)
        hit = sum(u.prompt_cache_hit_tokens for u in log)
        miss = sum(u.prompt_cache_miss_tokens for u in log)
        by_model: dict[str, dict[str, int]] = {}
        for u in log:
            bucket = by_model.setdefault(
                u.model,
                {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cache_hit_tokens": 0},
            )
            bucket["calls"] += 1
            bucket["prompt_tokens"] += u.prompt_tokens
            bucket["completion_tokens"] += u.completion_tokens
            bucket["cache_hit_tokens"] += u.prompt_cache_hit_tokens
        return {
            "provider": self.provider,
            "calls": len(log),
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
            "prompt_cache_hit_tokens": hit,
            "prompt_cache_miss_tokens": miss,
            "cache_hit_rate": round(hit / (hit + miss), 3) if (hit + miss) else 0.0,
            "by_model": by_model,
        }

    @staticmethod
    def _to_payload(messages: list[Message]) -> list[dict[str, Any]]:
        """把内部 Message 转成 chat completions 消息。

        部分厂商只接受「首条 system」，所以中途插入的技能详情包会降级成 user。
        """

        payload: list[dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            if idx == 0 and msg.role == "system":
                payload.append({"role": "system", "content": msg.content})
                continue
            if msg.role == "tool":
                payload.append({"role": "user", "content": f"[工具结果]\n{msg.content}"})
                continue
            if msg.role == "system":
                payload.append({"role": "user", "content": msg.content})
                continue
            payload.append({"role": msg.role, "content": msg.content})
        return payload



DEFAULT_BASE_URL = "https://api.deepseek.com/v1"


class DeepSeekAdapter(LLMAdapter):
    """DeepSeek（OpenAI 兼容）适配器，标准库 urllib 实现，零第三方依赖。

    - 端点：``{base_url}/chat/completions``，默认 ``https://api.deepseek.com/v1``；
    - 记录 DeepSeek 扩展的 prompt cache 命中/未命中（成本控制核心指标）；
    - 失败统一抛 ``LLMError``，错误信息不含 API Key；
    - 同一份代码可指向 vLLM / 自建网关（换 base_url 即可）。
    """

    provider = "deepseek"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        api_key_env: str = "MOSS_API_KEY",
        timeout: float = 90.0,
    ) -> None:
        super().__init__()
        key = (
            api_key
            or os.getenv(api_key_env)
            or os.getenv("MOSS_API_KEY")
            or os.getenv("DEEPSEEK_API_KEY")
            or os.getenv("OPENAI_API_KEY")
        )
        if not key:
            raise LLMError(
                f"缺少 API Key：请设置环境变量 {api_key_env}"
                "（config/settings.json → providers.openai.api_key_env），或改用 --provider mock"
            )
        self.api_key = key
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.endpoint = self.base_url + "/chat/completions"
        self.timeout = float(timeout)

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.endpoint,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except OSError:
                detail = ""
            raise LLMError(f"模型调用失败（HTTP {exc.code}）：{detail}") from exc
        except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
            raise LLMError(f"模型调用失败：{exc}") from exc

    def complete(
        self,
        messages: list[Message],
        *,
        model: str,
        temperature: float = 0.2,
        max_tokens: int = 1200,
        meta: dict[str, Any] | None = None,
    ) -> str:
        payload = {
            "model": model,
            "messages": self._to_payload(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        started = time.perf_counter()
        data = self._post(payload)
        latency = round(time.perf_counter() - started, 3)

        usage = data.get("usage") or {}
        prompt_tokens = _num(usage, "prompt_tokens")
        completion_tokens = _num(usage, "completion_tokens")
        total_tokens = _num(usage, "total_tokens") or prompt_tokens + completion_tokens

        # DeepSeek 扩展字段：命中缓存的 prompt token 数（成本控制核心指标）
        cache_hit = _num(usage, "prompt_cache_hit_tokens")
        cache_miss = _num(usage, "prompt_cache_miss_tokens")
        if not cache_hit and not cache_miss:
            details = usage.get("prompt_tokens_details") if isinstance(usage, dict) else None
            cache_hit = _num(details, "cached_tokens")
            cache_miss = max(0, prompt_tokens - cache_hit)

        self._record(
            UsageRecord(
                model=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                prompt_cache_hit_tokens=cache_hit,
                prompt_cache_miss_tokens=cache_miss,
                latency_s=latency,
                agent=str((meta or {}).get("agent", "")),
                pool=str((meta or {}).get("pool", "")),
            )
        )

        choices = data.get("choices") or []
        if not choices:
            return ""
        message = choices[0].get("message") or {}
        return str(message.get("content") or "")
