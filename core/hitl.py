"""人在回路（HITL）拦截器。

规则来源是 `agents/HITL_RULES.md` 里那段 ```json 代码块——文档即配置，改规则不用改代码。

行为约定：
- 未命中规则 → 直接放行（source=policy）。
- 命中规则 → 终端 `input()` 等待 `y/N`。
- 非交互环境（stdin 不是 TTY）→ fail-closed 拒绝，除非显式 auto=approve。
- 每次决策都落 memory/hitl_audit.jsonl，方便事后审计。
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

FENCED_JSON_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)
AFFIRMATIVE = {"y", "yes", "是", "确认", "approve", "ok"}

# 人类拒绝时可选的理由分类（Phase 8：强制认知摩擦）。
# 目的不是收集措辞，而是逼人类说出"为什么"，避免闭眼按 N 变成无脑审批机器。
DENY_REASONS: dict[str, str] = {
    "1": "安全红线",
    "2": "成本过高",
    "3": "方向不对",
    "4": "信息不足",
    "5": "时机不对",
    "6": "其他（自由说明）",
}

# 非人工拒绝（auto-deny / non-tty / asker-error）没有人类可问，用机器可推导的理由，
# 保证统计口径干净，同时**不阻塞** fail-closed 决策。
MACHINE_DENY_REASON = {
    "auto-deny": "策略强制拒绝（MOSS_HITL_AUTO=deny）",
    "non-tty": "非交互环境无法询问，按 fail-closed 拒绝",
    "asker-error": "宿主审批通道异常，按 fail-closed 拒绝",
}


class HitlConfigError(RuntimeError):
    """HITL_RULES.md 缺失或其中的 JSON 不可解析。"""


class HitlDenied(RuntimeError):
    """高危操作未获批准；需要中断流程时可让调用方抛出它。"""


@dataclass
class HitlRule:
    id: str
    operations: list[str]
    severity: str = "high"
    reason: str = ""


@dataclass
class Decision:
    approved: bool
    rule_id: str | None = None
    reason: str = ""
    source: str = "policy"  # policy | human | auto-approve | auto-deny | non-tty
    # Phase 8：拒绝理由分类（DENY_REASONS 的值，或机器理由）；批准时为空。
    deny_category: str = ""
    # 人类自由补充说明；分类选「其他」时必填。
    annotation: str = ""
    # 关联的经验条目 id（由调用方传入，用于把拒绝理由沉淀到经验库）。
    experience_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "rule_id": self.rule_id,
            "reason": self.reason,
            "source": self.source,
            "deny_category": self.deny_category,
            "annotation": self.annotation,
            "experience_id": self.experience_id,
        }


def _ensure_utf8_stdio() -> None:
    """Windows 控制台 / CI（cp1252、cp936）打印中文不应把审批输出弄崩。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


class HITLInterceptor:
    def __init__(
        self,
        rules_path: str | Path = "agents/HITL_RULES.md",
        *,
        auto: str | None = None,
        input_fn: Callable[[str], str] | None = None,
        output_fn: Callable[[str], None] | None = None,
        audit_path: str | Path | None = None,
        asker: Callable[[HitlRule, str, dict[str, Any]], Decision] | None = None,
    ) -> None:
        self.rules_path = Path(rules_path)
        _ensure_utf8_stdio()
        if auto is not None:
            raw_auto = str(auto).strip().lower()
        elif asker is not None:
            # 宿主审批通道优先：忽略 MOSS_HITL_AUTO，避免 shell 环境变量静默压过 dsh 审批
            raw_auto = ""
        else:
            raw_auto = os.getenv("MOSS_HITL_AUTO", "").strip().lower()
        if raw_auto in ("", "ask", "none"):
            raw_auto = None
        if raw_auto not in (None, "approve", "deny"):
            raise HitlConfigError(f"MOSS_HITL_AUTO 只能是 approve / deny / ask，收到：{raw_auto!r}")
        self.auto = raw_auto
        self._input = input_fn
        self._asker = asker
        self._output = output_fn or print
        self.audit_path = Path(audit_path) if audit_path else None
        self.rules = self._load_rules()

    # ---------------------------------------------------------------- 规则加载
    def _load_rules(self) -> list[HitlRule]:
        if not self.rules_path.exists():
            raise HitlConfigError(f"找不到 HITL 规则文件：{self.rules_path}")
        text = self.rules_path.read_text(encoding="utf-8")
        match = FENCED_JSON_RE.search(text)
        if not match:
            raise HitlConfigError(f"{self.rules_path} 中缺少 ```json 规则块")
        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError as exc:
            raise HitlConfigError(f"HITL 规则 JSON 解析失败：{exc}") from exc

        rules: list[HitlRule] = []
        for raw in data.get("rules", []):
            ops = raw.get("operations") or ([raw["operation"]] if raw.get("operation") else [])
            if not ops:
                continue
            rules.append(
                HitlRule(
                    id=str(raw.get("id", f"rule_{len(rules) + 1}")),
                    operations=[str(op) for op in ops],
                    severity=str(raw.get("severity", "high")),
                    reason=str(raw.get("reason", "")),
                )
            )
        if not rules:
            raise HitlConfigError(f"{self.rules_path} 的规则块里没有任何规则")
        return rules

    # ------------------------------------------------------------------ 匹配
    # 参数子串匹配只用于识别“通用技能 + action 参数”的绕过（如 file_ops + action=delete）；
    # 路径类参数里的文件名（skills/send_email.py）不是动作，不能拿来做规则匹配，
    # 否则“审查 send_email.py”会被误判成“对外发邮件”。
    PATH_LIKE_KEYS = frozenset(
        {"path", "file", "filepath", "filename", "source", "cwd", "dir", "directory", "relative", "rel"}
    )

    def _param_text(self, params: dict[str, Any] | None) -> str:
        def walk(value: Any, key: str) -> str:
            if isinstance(value, dict):
                return " ".join(walk(item, str(k)) for k, item in value.items())
            if isinstance(value, (list, tuple)):
                return " ".join(walk(item, key) for item in value)
            if key.lower() in self.PATH_LIKE_KEYS:
                return ""
            return json.dumps(value, ensure_ascii=False)

        return walk(params or {}, "").lower()

    def match(self, operation: str, params: dict[str, Any] | None = None) -> HitlRule | None:
        probe = (operation or "").strip().lower()
        param_text = self._param_text(params)
        for rule in self.rules:
            for pattern in rule.operations:
                pat = pattern.lower()
                if fnmatch.fnmatchcase(probe, pat):
                    return rule
                if pat.endswith(".*") and probe.startswith(pat[:-1]):
                    return rule
                if len(pat) >= 5 and pat in param_text:
                    return rule
        return None

    # ------------------------------------------------------------------ 审批
    def require(
        self,
        operation: str,
        params: dict[str, Any] | None = None,
        *,
        context: str = "",
        experience_id: str = "",
    ) -> Decision:
        rule = self.match(operation, params)
        if rule is None:
            return Decision(approved=True, reason="未命中高危规则，自动放行", source="policy")

        if self.auto == "approve":
            decision = Decision(True, rule.id, f"[auto-approve] {rule.reason}", "auto-approve")
            return self._finish(decision, operation, params)
        if self.auto == "deny":
            decision = Decision(
                False,
                rule.id,
                f"[auto-deny] {rule.reason}",
                "auto-deny",
                deny_category=MACHINE_DENY_REASON["auto-deny"],
                experience_id=experience_id,
            )
            return self._finish(decision, operation, params)

        if self._asker is not None:
            # 宿主审批通道（Phase 3：dsh approval 服务）；异常必须 fail-closed
            try:
                decision = self._asker(rule, operation, params or {})
            except Exception as exc:
                decision = Decision(
                    False,
                    rule.id,
                    f"审批通道异常：{exc}",
                    "asker-error",
                    deny_category=MACHINE_DENY_REASON["asker-error"],
                )
            if decision.rule_id is None:
                decision.rule_id = rule.id
            decision.experience_id = decision.experience_id or experience_id
            # 宿主通道若没给分类，按来源补机器理由（不追问宿主，宿主可能不是人类）
            if not decision.approved and not decision.deny_category:
                decision.deny_category = MACHINE_DENY_REASON.get(
                    decision.source, "宿主审批通道拒绝（未提供理由）"
                )
            return self._finish(decision, operation, params)

        if not self._interactive():
            decision = Decision(
                False,
                rule.id,
                "非交互环境（stdin 不是 TTY），按 fail-closed 原则拒绝；"
                "可用 --yes / MOSS_HITL_AUTO=approve 显式授权",
                "non-tty",
                deny_category=MACHINE_DENY_REASON["non-tty"],
                experience_id=experience_id,
            )
            return self._finish(decision, operation, params)

        prompt = (
            f"\n[HITL] 高危操作待人工确认\n"
            f"  规则    : {rule.id}（{rule.severity}）\n"
            f"  操作    : {operation}\n"
            f"  参数    : {json.dumps(params or {}, ensure_ascii=False)[:500]}\n"
            f"  原因    : {rule.reason}\n"
            f"  允许执行吗？输入 y / Approve 批准，其他一律拒绝 [y/N]: "
        )
        try:
            answer = self._input(prompt) if self._input else input(prompt)
        except (EOFError, KeyboardInterrupt):
            answer = ""
        approved = str(answer).strip().lower() in AFFIRMATIVE
        if approved:
            decision = Decision(True, rule.id, "人工批准", "human", experience_id=experience_id)
            return self._finish(decision, operation, params)

        # Phase 8：人工拒绝必须给出理由，避免"闭眼按 N"。
        # 询问失败（EOF/Ctrl-C）时不能卡死流程，按"未说明"落库并保持拒绝。
        category, annotation = self._ask_deny_reason(rule, operation)
        decision = Decision(
            approved=False,
            rule_id=rule.id,
            reason="人工拒绝（默认 N）",
            source="human",
            deny_category=category,
            annotation=annotation,
            experience_id=experience_id,
        )
        return self._finish(decision, operation, params)

    def _ask_deny_reason(self, rule: HitlRule, operation: str) -> tuple[str, str]:
        """拒绝时要求人类选一个理由分类；选「其他」必须写一句说明。

        返回 (分类, 说明)。任何读取失败都回退到「未说明」——决策本身已 fail-closed，
        这里绝不能因为收集理由而把流程卡死或改成批准。
        """

        options = "\n".join(f"    {key}. {label}" for key, label in DENY_REASONS.items())
        prompt = (
            f"\n[HITL] 已拒绝 {operation}（规则 {rule.id}）。请说明理由，帮助系统改进：\n"
            f"{options}\n"
            f"  选择 [1-{len(DENY_REASONS)}，直接回车=未说明]: "
        )
        try:
            raw = self._input(prompt) if self._input else input(prompt)
        except (EOFError, KeyboardInterrupt):
            return "未说明", ""

        choice = str(raw).strip()
        label = DENY_REASONS.get(choice)
        if label is None:
            # 允许直接输入自由文本作为理由，不必先选分类
            if choice:
                return "其他（自由说明）", choice[:500]
            return "未说明", ""

        if not label.startswith("其他"):
            return label, ""

        note_prompt = "  请用一句话说明具体问题（必填，直接回车=未说明）: "
        try:
            note = self._input(note_prompt) if self._input else input(note_prompt)
        except (EOFError, KeyboardInterrupt):
            return label, ""
        note = str(note).strip()[:500]
        return (label, note) if note else ("未说明", "")

    def _interactive(self) -> bool:
        if self._input is not None:
            return True
        try:
            return bool(sys.stdin and sys.stdin.isatty())
        except Exception:  # pragma: no cover
            return False

    def _finish(self, decision: Decision, operation: str, params: dict[str, Any] | None) -> Decision:
        flag = "[通过]" if decision.approved else "[拒绝]"
        self._output(f"[HITL] {flag} {operation}（规则 {decision.rule_id or '无'} / {decision.source}）")
        if not decision.approved and decision.deny_category:
            self._output(f"[HITL]   拒绝理由：{decision.deny_category}")
            if decision.annotation:
                self._output(f"[HITL]   补充说明：{decision.annotation}")
        if self.audit_path is not None:
            try:
                self.audit_path.parent.mkdir(parents=True, exist_ok=True)
                record = {
                    "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "operation": operation,
                    "params": params or {},
                    "rule_id": decision.rule_id,
                    "approved": decision.approved,
                    "source": decision.source,
                    "reason": decision.reason,
                    # Phase 8：拒绝理由分类 + 自由说明 + 关联经验 id
                    "deny_category": decision.deny_category,
                    "annotation": decision.annotation,
                    "experience_id": decision.experience_id,
                }
                with self.audit_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError as exc:
                # 审计写失败不能中断任务，但必须可见（fail-closed 决策仍然有效）
                self._output(f"[HITL] 审计写入失败（决策仍然有效）：{exc}")
        return decision

    # ------------------------------------------------------------------ 展示
    def describe_rules(self) -> str:
        lines = ["已加载 HITL 规则："]
        for rule in self.rules:
            lines.append(
                f"- {rule.id} [{rule.severity}] operations={rule.operations} :: {rule.reason}"
            )
        return "\n".join(lines)
