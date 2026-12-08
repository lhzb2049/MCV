"""异构模型池调度（HR 机制）+ DSH 默认模型对齐（Phase 3）。

任务复杂度 → 选池（fast / balanced / deep）→ 选真实模型 ID + 采样参数。

Phase 3：`load_dsh_model_config()` 读取 dsh 当前 profile 的模型配置
（`$DSH_HOME/cordis.patch.yml` 与 `$DSH_HOME/profiles/<profile>/cordis.patch.yml`
中的 `agent-default-model` 行，或环境变量 `MOSS_DSH_MODEL`）。
找到后：
- `balanced` 池使用 dsh 默认模型；
- `fast` / `deep` 可被 `config/models.json → dsh.fast_model / dsh.deep_model` 覆盖。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_POOLS: dict[str, dict[str, Any]] = {
    "fast": {
        "model": "deepseek-v4-flash",
        "api_model": "deepseek-chat",
        "temperature": 0.2,
        "max_tokens": 900,
        "cost": 1,
        "max_complexity": 0.35,
    },
    "balanced": {
        "model": "deepseek-v4",
        "api_model": "deepseek-chat",
        "temperature": 0.2,
        "max_tokens": 1400,
        "cost": 3,
        "max_complexity": 0.72,
    },
    "deep": {
        "model": "deepseek-v4",
        "api_model": "deepseek-reasoner",
        "temperature": 0.1,
        "max_tokens": 2400,
        "cost": 8,
        "max_complexity": 1.0,
    },
}

HARD_KEYWORDS = ("架构", "重构", "设计", "迁移", "排错", "审计", "安全", "性能优化", "多步", "跨文件")
MEDIUM_KEYWORDS = ("实现", "编写", "分析", "对比", "整理", "生成", "排查")

DEFAULT_GUI_KEYWORDS = (
    "找本地文件",
    "找到本地文件",
    "文件管理器",
    "打开文件夹",
    "图形界面",
    "鼠标点击",
    "点击桌面",
    "截图",
    "截屏",
    "桌面应用",
    "窗口操作",
    "拖拽文件",
    "gui",
)

MODEL_LINE_RE = re.compile(r"^\s*model:\s*['\"]?([A-Za-z0-9][A-Za-z0-9._/\-]*)['\"]?\s*$", re.M)


def estimate_complexity(task: str) -> float:
    """0.0 ~ 1.0 的复杂度估算：长度 + 关键词 + 多步骤信号。"""

    text = (task or "").strip()
    if not text:
        return 0.2
    score = 0.18 + min(len(text), 2000) / 2000 * 0.35
    score += 0.25 if any(k in text for k in HARD_KEYWORDS) else 0.0
    score += 0.12 if any(k in text for k in MEDIUM_KEYWORDS) else 0.0
    score += 0.1 if text.count("；") + text.count(";") >= 2 else 0.0
    score += 0.08 if text.count("\n") >= 3 else 0.0
    return round(max(0.0, min(1.0, score)), 3)


def _extract_model(text: str) -> str | None:
    """从 patch YAML 文本里取模型名，优先 `agent-default-model` 附近的行。"""

    index = text.find("agent-default-model")
    segment = text[max(0, index - 200) : index + 2000] if index >= 0 else text
    matches = [match.group(1) for match in MODEL_LINE_RE.finditer(segment)]
    if matches:
        return matches[-1]  # patch 后写覆盖先写
    matches = [match.group(1) for match in MODEL_LINE_RE.finditer(text)]
    return matches[-1] if matches else None


def load_dsh_model_config(home: str | Path | None = None, profile: str | None = None) -> dict[str, Any] | None:
    """读取 dsh 当前默认模型配置；找不到返回 None（调用方回退到本地配置）。"""

    env_model = (os.getenv("MOSS_DSH_MODEL") or "").strip()
    if env_model:
        return {"default_model": env_model, "source": "env:MOSS_DSH_MODEL", "profile": profile}

    home_path = Path(home) if home else Path(os.getenv("DSH_HOME") or (Path.home() / ".dsh"))
    profile_name = profile or os.getenv("DSH_PROFILE") or ""
    candidates: list[Path] = []
    if profile_name:
        candidates.append(home_path / "profiles" / profile_name / "cordis.patch.yml")
    candidates.append(home_path / "cordis.patch.yml")

    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        model = _extract_model(text)
        if model:
            return {"default_model": model, "source": str(path), "profile": profile_name or None}
    return None


@dataclass
class RoutingDecision:
    pool: str
    model: str
    api_model: str
    cost: int
    reason: str
    temperature: float = 0.2
    max_tokens: int = 1200
    model_source: str = "config"

    def to_dict(self) -> dict[str, Any]:
        return {
            "pool": self.pool,
            "model": self.model,
            "api_model": self.api_model,
            "cost": self.cost,
            "reason": self.reason,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "model_source": self.model_source,
        }


class ModelRouter:
    """读取 config/models.json，按 Agent 角色与复杂度选池。"""

    def __init__(
        self,
        config_path: str | Path | None = None,
        *,
        dsh_default_model: str | None = None,
    ) -> None:
        self.config_path = Path(config_path) if config_path else None
        data: dict[str, Any] = {}
        if self.config_path and self.config_path.exists():
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.pools: dict[str, dict[str, Any]] = data.get("pools") or DEFAULT_POOLS
        self.routes: dict[str, str] = data.get("routes") or {}
        ecosystems = data.get("ecosystems") or {}
        self.ecosystem_default = str(ecosystems.get("default") or "workbuddy")
        workbuddy = ecosystems.get(self.ecosystem_default) or {}
        self.ecosystem_keywords = tuple(workbuddy.get("keywords") or DEFAULT_GUI_KEYWORDS)
        dsh_cfg = data.get("dsh") or {}
        self.dsh_default_model = dsh_default_model
        self.dsh_fast_model = str(dsh_cfg.get("fast_model") or "") or None
        self.dsh_deep_model = str(dsh_cfg.get("deep_model") or "") or None
        self._order = sorted(self.pools.items(), key=lambda kv: kv[1].get("max_complexity", 1.0))

    def pick(self, complexity: float, *, agent: str = "worker", provider: str = "mock") -> RoutingDecision:
        complexity = max(0.0, min(1.0, float(complexity)))
        route = self.routes.get(agent, "auto")

        if route in self.pools:
            name = route
            reason = f"routes.{agent} 固定路由"
        else:
            name = self._order[-1][0]
            reason = f"复杂度 {complexity:.2f} 超出所有池上限，降级到最强池"
            for pool_name, cfg in self._order:
                if complexity <= float(cfg.get("max_complexity", 1.0)):
                    name = pool_name
                    reason = f"复杂度 {complexity:.2f} ≤ 上限 {cfg.get('max_complexity')}"
                    break

        cfg = self.pools[name]
        api_model = str(cfg.get("api_model") or cfg.get("model"))
        model_source = "local-config"

        if provider != "mock" and self.dsh_default_model:
            if name == "balanced":
                api_model, model_source = self.dsh_default_model, "dsh"
            elif name == "fast" and self.dsh_fast_model:
                api_model, model_source = self.dsh_fast_model, "dsh"
            elif name == "deep" and self.dsh_deep_model:
                api_model, model_source = self.dsh_deep_model, "dsh"

        model = "mock" if provider == "mock" else api_model
        return RoutingDecision(
            pool=name,
            model=model,
            api_model=api_model,
            cost=int(cfg.get("cost", 1)),
            reason=reason,
            temperature=float(cfg.get("temperature", 0.2)),
            max_tokens=int(cfg.get("max_tokens", 1200)),
            model_source=model_source,
        )

    def detect_ecosystem(self, task: str) -> str | None:
        """任务是否需要外部生态（GUI/桌面）：需要时返回生态名，否则 None。"""

        text = (task or "").lower()
        if any(keyword.lower() in text for keyword in self.ecosystem_keywords):
            return self.ecosystem_default
        return None

    def describe(self) -> str:
        lines = []
        for name, cfg in self.pools.items():
            lines.append(
                f"- {name}: model={cfg.get('model')} api_model={cfg.get('api_model')} "
                f"cost={cfg.get('cost')} 上限复杂度={cfg.get('max_complexity')}"
            )
        if self.dsh_default_model:
            lines.append(f"- dsh 默认模型：{self.dsh_default_model}（覆盖 balanced）")
        return "\n".join(lines)
