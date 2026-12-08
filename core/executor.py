"""技能执行器：Agent 只能通过这里触碰真实世界。

执行顺序固定为：解析调用 → 查目录 → HITL 闸门 → 加载技能模块 → 执行 → 结构化返回。
任何失败都以 JSON 返回（error 字段），绝不把异常直接抛回编排层。

Phase 2：技能模块**按文件路径加载**（`<注册表目录>/<skill>.py`），
而不是依赖 `import skills.xxx`。这样 Meta-Agent 写入的任何技能目录都能立刻生效，
也不受 Python 模块缓存影响。
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.hitl import HITLInterceptor, HitlDenied


@dataclass
class EcosystemPending:
    """跨生态挂起状态：任务需要外部调度程序（如 WorkBuddy）接管。"""

    ecosystem: str
    task: str
    reason: str = ""
    phase: str = "planned"

    def to_dict(self) -> dict[str, Any]:
        return {
            "pending": True,
            "ecosystem_required": self.ecosystem,
            "task": self.task,
            "reason": self.reason,
            "phase": self.phase,
        }


class EcosystemRequired(RuntimeError):
    """需要外部生态接管：抛出挂起状态，由宿主（dsh 插件桥）转交调度器。"""

    def __init__(self, pending: EcosystemPending) -> None:
        self.pending = pending
        super().__init__(
            f"任务需要外部生态 {pending.ecosystem} 接管：{pending.reason or '需要 GUI/桌面能力'}"
        )

    def to_dict(self) -> dict[str, Any]:
        return self.pending.to_dict()


class ExternalEcosystemHandler:
    """跨生态出口（Phase 4，Mock 级）。

    Master 在计划里标记 `[Require_GUI]` 时，`require()` 抛出 EcosystemRequired，
    上层把 `ecosystem_required: workbuddy` 交还宿主；这里不做任何真实 GUI 操作。
    """

    def __init__(self, router: Any | None = None, *, default_ecosystem: str = "workbuddy") -> None:
        self.router = router
        self.default_ecosystem = default_ecosystem

    def detect(self, task: str) -> str | None:
        if self.router is not None:
            return self.router.detect_ecosystem(task)
        text = (task or "").lower()
        return self.default_ecosystem if ("gui" in text or "图形界面" in text) else None

    def pending(self, task: str, *, ecosystem: str | None = None, reason: str = "", phase: str = "planned") -> EcosystemPending:
        return EcosystemPending(
            ecosystem=ecosystem or self.detect(task) or self.default_ecosystem,
            task=task,
            reason=reason,
            phase=phase,
        )

    def require(self, task: str, *, ecosystem: str | None = None, reason: str = "", phase: str = "planned") -> None:
        raise EcosystemRequired(self.pending(task, ecosystem=ecosystem, reason=reason, phase=phase))


class SkillExecutor:
    def __init__(
        self,
        registry: Any,
        hitl: HITLInterceptor,
        *,
        verbose: bool = False,
    ) -> None:
        self.registry = registry
        self.hitl = hitl
        self.verbose = verbose

    def execute(self, call: Any) -> dict[str, Any]:
        """执行一次技能调用。

        call 形如 {"skill": "system_info", "params": {"target": "all"}}，
        也接受 {"name": ..., "params": ...} 或带同名属性的对象。
        """

        if isinstance(call, dict):
            name = str(call.get("skill") or call.get("name") or "").strip()
            params = call.get("params") or {}
        else:
            name = str(getattr(call, "skill", "") or getattr(call, "name", "")).strip()
            params = getattr(call, "params", None) or {}
        if not isinstance(params, dict):
            params = {"value": params}

        if not self.registry.has(name):
            return {
                "ok": False,
                "skill": name,
                "error": "unknown_skill",
                "detail": f"技能 {name!r} 不在技能目录中，请先查目录或换用合法技能名。",
            }

        record = self.registry.get(name)
        action = params.get("action")
        operation = f"{name}.{action}" if action else name
        decision = self.hitl.require(operation, params)
        if decision.rule_id is None and action:
            # 技能行为不一定由 action 分发；action 拼出的名字没命中规则时，
            # 再按裸技能名匹配，避免用无关 action 参数绕过既有规则。
            fallback = self.hitl.require(name, params)
            if fallback.rule_id is not None:
                decision = fallback
        base: dict[str, Any] = {"skill": name, "operation": operation, "hitl": decision.to_dict()}

        if not decision.approved:
            return {**base, "ok": False, "error": "hitl_denied", "detail": decision.reason}

        try:
            module = self._load_module(name, record)
            entry = getattr(module, record.get("entry", "run"))
            result = entry(params)
        except Exception as exc:  # 技能内部异常统一转结构化错误
            return {**base, "ok": False, "error": "skill_exception", "detail": repr(exc)}

        if not isinstance(result, dict):
            result = {"ok": True, "data": result}
        return {**base, "ok": bool(result.get("ok", True)), "result": result}

    def _load_module(self, name: str, record: dict[str, Any]) -> Any:
        """优先按注册表所在目录加载 <name>.py；找不到再回退到 module 字段。"""

        path = self.registry.path.parent / f"{name}.py"
        if path.exists():
            module_name = f"moss_lite_skill_{name}"
            spec = importlib.util.spec_from_file_location(module_name, path)
            if spec is None or spec.loader is None:
                raise ImportError(f"无法加载技能文件：{path}")
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)
            return module
        return importlib.import_module(str(record.get("module") or f"skills.{name}"))


class CodeRunner:
    """执行 Worker 生成的 Python 代码（最高危能力）。

    默认关闭；即使打开也必须先过 HITL。框架把「代码执行」与「技能调用」分离，
    是为了让出问题时的爆炸半径可以被审计和回滚。
    """

    def __init__(self, hitl: HITLInterceptor, *, allow_code_exec: bool = False, timeout: float = 15.0) -> None:
        self.hitl = hitl
        self.allow_code_exec = allow_code_exec
        self.timeout = timeout

    def run(self, code: str, *, cwd: str | Path | None = None) -> dict[str, Any]:
        if not self.allow_code_exec:
            raise HitlDenied("代码执行未开启（config/settings.json → allow_code_exec: false）")

        decision = self.hitl.require("code_exec", {"code": code[:800]})
        if not decision.approved:
            raise HitlDenied(f"代码执行被 HITL 拒绝：{decision.reason}")

        # MisakaNet 教训 win-subprocess-hidden-decode-error / py-node-utf8-bridge-contract：
        # text=True 未指定 encoding 时按 locale(cp936) 解码，子进程输出 UTF-8 中文会让
        # 读线程抛错而 communicate() 返回空 stdout（假阴性）。两端都钉死 UTF-8。
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=self.timeout,
            cwd=str(cwd) if cwd else None,
            env=env,
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "")[:8000],
            "stderr": (proc.stderr or "")[:8000],
        }


