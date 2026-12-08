"""Meta-Agent：技能缺失 / 连续失败时的自升级闭环（Phase 2）。

流程（**必须**经过 HITL）：

    触发判定（[Skill_Missing: xxx] 或连续失败 N 次）
      → 生成技能包（name + 完整 Python 源码）
      → 静态校验（命名 / 重复 / 语法 / run 入口）
      → 在终端完整展示待写入的源码
      → HITL 等待人类输入 y / Approve（拒绝则一行都不写）
      → 批准后才写入 skills/<name>.py 并注册进 skill_registry.json

离线演示用 MockLLM 生成确定性的技能包；接入真实模型时由 `agents/meta.md`
约束模型输出同样的 JSON 结构。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from core.health import scan_code_health
from core.llm import parse_json_maybe
from core.memory import task_similarity
from core.types import Message

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")

# 与框架核心模块重名会污染导入，直接拒绝
RESERVED_NAMES = {
    "meta_agent",
    "orchestrator",
    "executor",
    "hitl",
    "message_bus",
    "skill_registry",
    "router",
    "main",
    "memory",
    "types",
    "llm",
    "base",
}


class MetaGenerationError(RuntimeError):
    """Meta-Agent 生成失败（模型没返回合法技能包等）。"""


def _read_audit(audit_path: str | Path | None, limit: int = 200) -> list[dict[str, Any]]:
    if audit_path is None:
        return []
    path = Path(audit_path)
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    except OSError:
        return []
    rows: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def inspect_system(
    store: Any,
    audit_path: str | Path | None = None,
    *,
    window: int = 5,
    now: str | None = None,
    code_root: str | Path | None = None,
) -> dict[str, Any]:
    """巡检最近运行指标与 HITL 审计，产出系统优化建议。

    规则（Mock 级，可解释）：
    - 最近 window 次运行里，单次 token 超过全量中位数 2 倍且 > 2000 → 建议压缩 Prompt/复用经验；
    - 最近审计中同一 HITL 规则被拒 ≥ 3 次 → 建议复核规则或加前置校验；
    - 最近 10 次里同类任务重复 ≥ 3 次 → 建议固化 SOP。
    """

    runs = store.recent_run_metrics(limit=max(window * 4, 20))
    audits = _read_audit(audit_path)
    findings: list[dict[str, Any]] = []

    recent = runs[:window]
    if len(runs) >= 3:
        totals = sorted(int(run.get("total_tokens") or 0) for run in runs)
        median = totals[len(totals) // 2]
        for run in recent:
            tokens = int(run.get("total_tokens") or 0)
            if tokens > 2000 and median > 0 and tokens > median * 2:
                findings.append(
                    {
                        "type": "token",
                        "severity": "medium",
                        "title": f"任务「{str(run.get('task_summary', ''))[:30]}」token 偏高：{tokens}（中位数 {median}）",
                        "detail": "单次任务 token 超过历史中位数 2 倍。",
                        "suggestion": "压缩系统 Prompt / 缩小技能详情注入，或让同类任务直接复用经验库中的 SOP",
                    }
                )
                break

    denial_counter = Counter(
        str(audit.get("rule_id"))
        for audit in audits
        if audit.get("approved") is False and audit.get("rule_id")
    )
    for rule, count in denial_counter.most_common(3):
        if count >= 3:
            findings.append(
                {
                    "type": "hitl",
                    "severity": "medium",
                    "title": f"HITL 规则 {rule} 被频繁拒绝（近 {len(audits)} 次审计中 {count} 次）",
                    "detail": "高频拒绝说明规则可能过严，或 Agent 反复提交不合规参数。",
                    "suggestion": "复核规则阈值；或在技能层增加前置校验与更明确的参数说明",
                }
            )

    # Phase 8：按「拒绝理由」聚合。同一理由反复出现说明问题不在规则阈值，
    # 而在 Agent 持续产出同类不该做的方案——该改的是 Prompt / 技能说明。
    # 这里只产出建议，不自动改 HITL_RULES.md：规则是安全边界本身，
    # 让被监督者自动改监督规则等于权限提升，必须由人确认后修改。
    denials = [audit for audit in audits if audit.get("approved") is False]
    if denials:
        reason_counter = Counter(
            str(audit.get("deny_category") or "未说明") for audit in denials
        )
        distribution = "，".join(
            f"{category} {count} 次" for category, count in reason_counter.most_common()
        )
        findings.append(
            {
                "type": "hitl_reason",
                "severity": "medium" if len(denials) >= 3 else "low",
                "title": f"过去 {len(denials)} 次 denied，原因分布：{distribution}",
                "detail": (
                    "拒绝理由集中说明 Agent 在反复提交同类不该做的方案；"
                    "「未说明」占比高则说明审批流于形式，认知摩擦不足。"
                ),
                "suggestion": (
                    "按主导理由修订对应 Prompt / 技能说明（不是放宽规则）："
                    "安全红线→在 agents/*.md 补禁止项；成本过高→压缩步骤或加预算提示；"
                    "方向不对→补任务边界说明。规则改动需人工确认后编辑 HITL_RULES.md"
                ),
                "reason_distribution": dict(reason_counter),
                "denied_total": len(denials),
            }
        )
        # 主导理由重复 ≥3 次 → 单独提一条可执行的规则修订建议
        top_reason, top_count = reason_counter.most_common(1)[0]
        if top_count >= 3 and top_reason != "未说明":
            rules_hit = Counter(
                str(audit.get("rule_id") or "无")
                for audit in denials
                if str(audit.get("deny_category") or "未说明") == top_reason
            )
            findings.append(
                {
                    "type": "hitl_rule_review",
                    "severity": "high",
                    "title": f"理由「{top_reason}」重复 {top_count} 次，涉及规则：{'、'.join(rules_hit)}",
                    "detail": "同一理由反复拒绝同一批规则，Agent 侧没有吸收教训。",
                    "suggestion": (
                        f"人工复核 agents/HITL_RULES.md 中 {'、'.join(rules_hit)} 的表述，"
                        "并在对应 agent Prompt 里补上该理由对应的禁止项；"
                        "本建议不自动落盘——规则是安全边界，需人确认"
                    ),
                    "reason": top_reason,
                    "rules": dict(rules_hit),
                }
            )

    groups: list[list[dict[str, Any]]] = []
    for run in runs[:10]:
        for group in groups:
            if task_similarity(str(run.get("task_summary", "")), str(group[0].get("task_summary", ""))) >= 0.85:
                group.append(run)
                break
        else:
            groups.append([run])
    for group in groups:
        if len(group) >= 3:
            findings.append(
                {
                    "type": "reuse",
                    "severity": "low",
                    "title": f"同类任务重复 {len(group)} 次：{str(group[0].get('task_summary', ''))[:30]}",
                    "detail": "重复任务会反复消耗规划与工具调用 token。",
                    "suggestion": "把稳定 SOP 固化到经验库，并在主脑 Prompt 中优先复用",
                }
            )
            break

    if code_root is not None:
        health = scan_code_health(code_root)
        if not health["ok"]:
            findings.append(
                {
                    "type": "health",
                    "severity": "high",
                    "title": (
                        f"代码健康度异常：{len(health['syntax_errors'])} 个语法错误 / "
                        f"{len(health['missing_imports'])} 个缺失依赖"
                    ),
                    "detail": "核心或技能文件可能因环境变化无法调用。",
                    "suggestion": "运行 moss --heal 查看修复建议并审批（自动补依赖/生成报告）",
                }
            )

    return {
        "ok": True,
        "generated_at": now or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scanned": {"runs": len(runs), "audits": len(audits), "window": window},
        "findings": findings,
    }


@dataclass
class MetaRequest:
    task: str
    missing_skills: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class GeneratedSkill:
    name: str
    title: str
    summary: str
    source: str
    risk: str = "medium"
    tags: list[str] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)
    returns: dict[str, Any] = field(default_factory=dict)
    usage: str = ""
    example: dict[str, Any] = field(default_factory=dict)


@dataclass
class MetaResult:
    triggered: bool
    approved: bool | None = None
    registered: bool = False
    skill: str | None = None
    path: str | None = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "triggered": self.triggered,
            "approved": self.approved,
            "registered": self.registered,
            "skill": self.skill,
            "path": self.path,
            "reason": self.reason,
        }


class LLMSkillGenerator:
    """让模型按 `agents/meta.md` 的协议生成新技能包。"""

    def __init__(
        self,
        llm: Any,
        prompt: str,
        *,
        model: str = "mock",
        temperature: float = 0.1,
        max_tokens: int = 2400,
    ) -> None:
        self.llm = llm
        self.prompt = prompt or ""
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens

    def generate(self, request: MetaRequest) -> GeneratedSkill:
        payload = json.dumps(
            {
                "task": request.task,
                "missing_skills": request.missing_skills,
                "evidence": request.evidence,
            },
            ensure_ascii=False,
            default=str,
        )[:6000]

        try:
            text = self.llm.complete(
                [Message("system", self.prompt), Message("user", payload)],
                model=self.model,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                meta={"agent": "meta"},
            )
        except Exception as exc:
            raise MetaGenerationError(f"Meta-Agent 模型调用失败：{exc}") from exc

        data = parse_json_maybe(text)
        if not isinstance(data, dict):
            raise MetaGenerationError("Meta-Agent 没有返回可解析的 JSON 技能包")

        name = str(data.get("name") or "").strip()
        source = str(data.get("source") or "").strip()
        if not name or not source:
            raise MetaGenerationError("技能包缺少必填字段 name / source")

        return GeneratedSkill(
            name=name,
            title=str(data.get("title") or name),
            summary=str(data.get("summary") or f"Meta-Agent 生成的技能 {name}"),
            source=source,
            risk=str(data.get("risk") or "medium"),
            tags=[str(tag) for tag in (data.get("tags") or [])],
            params=data.get("params") if isinstance(data.get("params"), dict) else {},
            returns=data.get("returns") if isinstance(data.get("returns"), dict) else {},
            usage=str(data.get("usage") or ""),
            example=data.get("example") if isinstance(data.get("example"), dict) else {},
        )

    def revise(self, skill: GeneratedSkill, feedback: str) -> dict[str, Any]:
        """按人类意见重构技能包，返回解析后的 JSON dict（Phase 8 Teach_Me）。

        只产出新源码，不写盘——审批与落盘由 MetaAgent.install_skill 负责。
        """

        payload = json.dumps(
            {
                "mode": "teach_revision",
                "human_feedback": feedback,
                "current_skill": {
                    "name": skill.name,
                    "title": skill.title,
                    "summary": skill.summary,
                    "risk": skill.risk,
                    "source": skill.source,
                },
                "requirement": (
                    "按 human_feedback 修改 current_skill.source，保持 name 不变、"
                    "保留 run(params) 入口、只返回完整技能包 JSON（字段同生成协议）。"
                    "不要解释，不要省略未改动的部分。"
                ),
            },
            ensure_ascii=False,
            default=str,
        )[:8000]

        try:
            text = self.llm.complete(
                [Message("system", self.prompt), Message("user", payload)],
                model=self.model,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                meta={"agent": "meta", "mode": "teach"},
            )
        except Exception as exc:
            raise MetaGenerationError(f"Teach_Me 重构失败：{exc}") from exc

        data = parse_json_maybe(text)
        if not isinstance(data, dict):
            raise MetaGenerationError("Teach_Me 没有返回可解析的 JSON 技能包")
        return data


class MetaAgent:
    def __init__(
        self,
        *,
        repo_root: str | Path,
        hitl: Any,
        generator: Any,
        registry: Any | None = None,
        skills_dir: str | Path | None = None,
        registry_path: str | Path | None = None,
        state_path: str | Path | None = None,
        output_fn: Callable[[str], None] | None = None,
        verbose: bool = True,
        enabled: bool = True,
        failure_threshold: int = 3,
        max_source_bytes: int = 200_000,
    ) -> None:
        self.root = Path(repo_root)
        self.skills_dir = Path(skills_dir) if skills_dir else self.root / "skills"
        self.registry_path = Path(registry_path) if registry_path else self.skills_dir / "skill_registry.json"
        self.state_path = Path(state_path) if state_path else self.root / "memory" / "meta_state.json"
        self.hitl = hitl
        self.generator = generator
        self.registry = registry
        self.output_fn = output_fn or print
        self.verbose = verbose
        self.enabled = enabled
        self.failure_threshold = max(1, int(failure_threshold))
        self.max_source_bytes = int(max_source_bytes)
        self.state = self._load_state()

    # ------------------------------------------------------------------ 状态
    def _load_state(self) -> dict[str, Any]:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                data = {}
        except (OSError, json.JSONDecodeError):
            data = {}
        data.setdefault("consecutive_failures", 0)
        data.setdefault("upgrades", [])
        return data

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")

    @property
    def consecutive_failures(self) -> int:
        return int(self.state.get("consecutive_failures", 0))

    def record_failure(self) -> int:
        self.state["consecutive_failures"] = self.consecutive_failures + 1
        self._save_state()
        return self.consecutive_failures

    def record_success(self) -> None:
        if self.consecutive_failures:
            self.state["consecutive_failures"] = 0
            self._save_state()

    def _record_upgrade(self, skill: GeneratedSkill, *, approved: bool, registered: bool, reason: str) -> None:
        upgrades = self.state.setdefault("upgrades", [])
        upgrades.append(
            {
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "skill": skill.name,
                "approved": approved,
                "registered": registered,
                "reason": reason[:300],
            }
        )
        del upgrades[:-20]
        self._save_state()

    # ------------------------------------------------------------------ 主流程
    def upgrade(self, request: MetaRequest) -> MetaResult:
        if not self.enabled:
            return MetaResult(triggered=False, reason="Meta-Agent 未启用")

        missing = ", ".join(request.missing_skills) or "（无明确技能名）"
        self._say(f"[Meta-Agent] 触发：任务={request.task[:80]!r} 缺失技能={missing}")
        started = time.time()

        try:
            skill = self.generator.generate(request)
        except MetaGenerationError as exc:
            self._say(f"[Meta-Agent] 生成失败：{exc}")
            return MetaResult(triggered=True, reason=str(exc))

        return self.install_skill(skill)

    # ------------------------------------------------------------------ 安装
    # ------------------------------------------------------------ Teach_Me
    def teach(self, skill: GeneratedSkill, feedback: str) -> GeneratedSkill:
        """按人类的自然语言意见重构技能包（Phase 8 任务三）。

        只返回新技能包，**不写盘、不注册**——必须重新走 install_skill 的完整审批。
        人类意见是「怎么改」的说明，不是「批准」；把它当批准就等于绕过 HITL。
        """

        note = (feedback or "").strip()
        if not note:
            raise MetaGenerationError("Teach_Me 意见不能为空")
        if len(note) > 2000:
            note = note[:2000]

        revise = getattr(self.generator, "revise", None)
        if not callable(revise):
            raise MetaGenerationError("当前技能生成器不支持 Teach_Me 重构（缺少 revise 方法）")

        data = revise(skill, note)
        if not isinstance(data, dict):
            raise MetaGenerationError("Teach_Me 没有返回可解析的 JSON 技能包")

        source = str(data.get("source") or "").strip()
        if not source:
            raise MetaGenerationError("Teach_Me 返回的技能包缺少 source")
        # 技能名不允许被意见带偏：改名等于换一个未经审批的新技能
        revised = GeneratedSkill(
            name=skill.name,
            title=str(data.get("title") or skill.title),
            summary=str(data.get("summary") or skill.summary),
            source=source,
            risk=str(data.get("risk") or skill.risk),
            tags=[str(t) for t in (data.get("tags") or skill.tags)],
            params=data.get("params") if isinstance(data.get("params"), dict) else skill.params,
            returns=data.get("returns") if isinstance(data.get("returns"), dict) else skill.returns,
        )
        if revised.source.strip() == skill.source.strip():
            raise MetaGenerationError("Teach_Me 重构后源码没有变化，请给出更具体的意见")
        return revised

    def install_skill(self, skill: GeneratedSkill) -> MetaResult:
        """校验 → 展示源码 → HITL → 写盘并注册（学习闭环也会复用）。"""

        started = time.time()
        validation_error = self._validate(skill)
        if validation_error:
            self._say(f"[Meta-Agent] 拒绝写入：{validation_error}")
            self._record_upgrade(skill, approved=False, registered=False, reason=validation_error)
            return MetaResult(triggered=True, approved=False, skill=skill.name, reason=validation_error)

        self._show_code(skill)

        decision = self.hitl.require(
            "meta.write_skill",
            {
                "skill": skill.name,
                "path": str(self.skills_dir / f"{skill.name}.py"),
                "bytes": len(skill.source.encode("utf-8")),
                "sha256": hashlib.sha256(skill.source.encode("utf-8")).hexdigest()[:16],
                # 审批必须看得见要落盘并会被执行的代码（截断展示，hash 用于核对完整内容）
                "source": skill.source[:4000],
                # Phase 8：告诉人类可以只给意见，不必自己写代码
                "teach_me": "回复 teach: <你的修改意见>，MOSS 会按意见重构后重新提交审批",
            },
        )
        if not decision.approved:
            reason = f"HITL 拒绝：{decision.reason}"
            self._say(f"[Meta-Agent] {reason}，未写入任何文件")
            self._record_upgrade(skill, approved=False, registered=False, reason=reason)
            return MetaResult(triggered=True, approved=False, skill=skill.name, reason=reason)

        try:
            path = self._write_skill(skill)
            self._register_skill(skill)
        except OSError as exc:
            reason = f"写入/注册失败：{exc}"
            self._say(f"[Meta-Agent] {reason}")
            self._record_upgrade(skill, approved=False, registered=False, reason=reason)
            return MetaResult(triggered=True, approved=True, skill=skill.name, reason=reason)

        self.state["consecutive_failures"] = 0
        self._record_upgrade(skill, approved=True, registered=True, reason="已写入并注册")
        self._say(
            f"[Meta-Agent] 已注册技能 {skill.name} → {path}（耗时 {round(time.time() - started, 2)}s）"
        )
        return MetaResult(
            triggered=True,
            approved=True,
            registered=True,
            skill=skill.name,
            path=str(path),
            reason="已写入并注册",
        )

    # ------------------------------------------------------- Teach_Me 闭环
    #: 人类连续给意见的次数上限。防止"改一版→再改一版"无限循环烧 token。
    MAX_TEACH_ROUNDS = 3

    @staticmethod
    def parse_teach_reply(text: str) -> dict[str, Any]:
        """解析审批时的 `teach: <意见>`。返回 {"kind","feedback","error"}。

        只认 `teach:` 前缀——其他输入仍按普通审批处理，不改变 y/N 语义。
        """

        raw = (text or "").strip()
        if not raw.lower().startswith("teach:"):
            return {"kind": "not_teach", "feedback": "", "error": ""}
        feedback = raw[len("teach:") :].strip()
        if not feedback:
            return {"kind": "invalid", "feedback": "", "error": "teach: 后面要写具体意见"}
        return {"kind": "teach", "feedback": feedback[:2000], "error": ""}

    def install_with_teach(
        self,
        skill: GeneratedSkill,
        feedback_fn: Callable[[GeneratedSkill], str | None],
    ) -> MetaResult:
        """Teach_Me 闭环：审批被拒时若人类给了意见，就重构后重新提交审批。

        feedback_fn(skill) 返回 `teach: ...` 意见则继续；返回 None 表示人类放弃，
        流程结束。每一轮重构都必须重新走 install_skill 的完整校验与审批——
        意见本身不是批准。
        """

        current = skill
        for round_no in range(1, self.MAX_TEACH_ROUNDS + 1):
            result = self.install_skill(current)
            if result.approved:
                if round_no > 1:
                    self._say(f"[Meta-Agent] Teach_Me 第 {round_no} 版通过审批")
                return result

            feedback = feedback_fn(current)
            if feedback is None:
                return result
            parsed = self.parse_teach_reply(feedback)
            if parsed["kind"] != "teach":
                # 人类没给意见（普通拒绝）→ 尊重拒绝，不重构
                return result

            self._say(f"[Meta-Agent] Teach_Me 第 {round_no} 轮：按意见重构后重新提交审批")
            try:
                current = self.teach(current, parsed["feedback"])
            except MetaGenerationError as exc:
                reason = f"Teach_Me 重构失败，已停止（未写入任何文件）：{exc}"
                self._say(f"[Meta-Agent] {reason}")
                return MetaResult(
                    triggered=True, approved=False, skill=skill.name, reason=reason
                )

        reason = (
            f"Teach_Me 已达上限 {self.MAX_TEACH_ROUNDS} 轮仍未通过审批，"
            "停止重构（未写入任何文件）；请人工直接编写或调整意见后重试"
        )
        self._say(f"[Meta-Agent] {reason}")
        return MetaResult(triggered=True, approved=False, skill=skill.name, reason=reason)

    # ------------------------------------------------------------------ 自愈
    def heal_code(self, *, apply: bool = False, root: str | Path | None = None) -> dict[str, Any]:
        """代码健康度检查（语法 + 顶层导入）；apply 时经 HITL 审批后自动补依赖。"""

        root_path = Path(root) if root else self.root
        scan = scan_code_health(root_path)
        modules = sorted({str(item["module"]) for item in scan["missing_imports"]})
        proposals: list[dict[str, Any]] = []
        if modules:
            proposals.append(
                {
                    "id": "deps",
                    "type": "requirements",
                    "modules": modules,
                    "files": sorted({str(item["file"]) for item in scan["missing_imports"]}),
                    "action": "把缺失依赖追加到 requirements.txt",
                }
            )
        if scan["syntax_errors"]:
            proposals.append(
                {
                    "id": "syntax",
                    "type": "manual",
                    "files": sorted({str(item["file"]) for item in scan["syntax_errors"]}),
                    "action": "语法错误无法安全自动修复，需要人工修改",
                }
            )

        report: dict[str, Any] = {
            "ok": scan["ok"],
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "scan": scan,
            "proposals": proposals,
            "applied": [],
        }

        try:
            target = root_path / "memory" / "health_report.md"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(self._health_markdown(report), encoding="utf-8")
            report["report_path"] = str(target)
        except OSError:
            pass

        if apply and proposals:
            decision = self.hitl.require(
                "meta.heal",
                {"proposals": [proposal["id"] for proposal in proposals], "modules": modules},
            )
            report["hitl"] = decision.to_dict()
            if not decision.approved:
                report["denied"] = True
                report["reason"] = decision.reason
                return report

            if modules:
                req = root_path / "requirements.txt"
                existing = req.read_text(encoding="utf-8") if req.exists() else ""
                added = [
                    module
                    for module in modules
                    if f"{module}>=" not in existing
                    and f"{module}==" not in existing
                    and f"\n{module}\n" not in f"\n{existing}\n"
                ]
                if added:
                    body = existing.rstrip() + "\n\n# MOSS-Lite auto-heal：运行期缺失的依赖\n"
                    body += "\n".join(added) + "\n"
                    tmp = req.with_name("requirements.txt.tmp")
                    tmp.write_text(body, encoding="utf-8")
                    tmp.replace(req)
                report["applied"].append({"type": "requirements", "modules": added, "path": str(req)})

        return report

    @staticmethod
    def _health_markdown(report: dict[str, Any]) -> str:
        scan = report["scan"]
        lines = [
            "# 代码健康度报告",
            "",
            f"- 生成时间：{report['generated_at']}",
            f"- 扫描文件：{scan['scanned']}",
            f"- 语法错误：{len(scan['syntax_errors'])}",
            f"- 缺失依赖：{len(scan['missing_imports'])}",
            "",
        ]
        if report["proposals"]:
            lines.append("## 修复建议")
            for proposal in report["proposals"]:
                lines.append(f"- [{proposal['id']}] {proposal['action']}")
                if proposal.get("modules"):
                    lines.append(f"  - 模块：{', '.join(proposal['modules'])}")
                if proposal.get("files"):
                    lines.append(f"  - 文件：{', '.join(proposal['files'])}")
        else:
            lines.append("未发现语法错误或缺失依赖。")
        return "\n".join(lines) + "\n"

    # ------------------------------------------------------------------ 巡检
    def inspect_and_evolve(
        self,
        store: Any,
        *,
        audit_path: str | Path | None = None,
        window: int = 5,
        cooldown_s: int = 3600,
    ) -> dict[str, Any] | None:
        """主动巡检：有异常时生成优化建议报告并落盘；冷却期内跳过。"""

        now = time.time()
        last = float(self.state.get("last_inspection_ts") or 0)
        if cooldown_s and now - last < cooldown_s:
            return None

        report = inspect_system(
            store,
            audit_path or (self.root / "memory" / "hitl_audit.jsonl"),
            window=window,
            code_root=self.root,
        )
        self.state["last_inspection_ts"] = now
        if report["findings"]:
            self.state["last_inspection"] = {
                "generated_at": report["generated_at"],
                "findings": len(report["findings"]),
            }
            try:
                target = self.root / "memory" / "meta_inspection.json"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass
        self._save_state()
        return report if report["findings"] else None

    # ------------------------------------------------------------------ 校验
    def _validate(self, skill: GeneratedSkill) -> str:
        if not NAME_RE.match(skill.name):
            return f"非法技能名 {skill.name!r}：需小写字母开头、3~41 位 a-z0-9_"
        if skill.name in RESERVED_NAMES:
            return f"技能名 {skill.name!r} 与框架核心模块冲突"
        size = len(skill.source.encode("utf-8"))
        if size > self.max_source_bytes:
            return f"源码过大：{size} bytes > {self.max_source_bytes}"
        if "def run(" not in skill.source:
            return "生成的模块缺少 run(params) 入口函数"
        if (self.skills_dir / f"{skill.name}.py").exists():
            return f"技能文件已存在：{self.skills_dir / (skill.name + '.py')}"
        if self.registry is not None and self.registry.has(skill.name):
            return f"技能 {skill.name!r} 已在注册表中"
        try:
            compile(skill.source, f"<meta:{skill.name}>", "exec")
        except SyntaxError as exc:
            return f"生成代码语法错误：{exc.msg}（第 {exc.lineno} 行）"
        return ""

    # ------------------------------------------------------------------ 展示
    def _show_code(self, skill: GeneratedSkill) -> None:
        target = self.skills_dir / f"{skill.name}.py"
        self.output_fn("")
        self.output_fn("=" * 72)
        self.output_fn(
            f"[Meta-Agent] 待审批技能：{skill.name}（{len(skill.source.encode('utf-8'))} bytes, risk={skill.risk}）"
        )
        self.output_fn(f"[Meta-Agent] 批准后将写入：{target}")
        self.output_fn("-" * 72)
        for line in skill.source.splitlines():
            self.output_fn(line)
        self.output_fn("-" * 72)
        self.output_fn("请阅读上面的完整代码；输入 y / Approve 才会写入并注册。")
        self.output_fn("=" * 72)

    # ------------------------------------------------------------------ 落盘
    def _write_skill(self, skill: GeneratedSkill) -> Path:
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        path = self.skills_dir / f"{skill.name}.py"
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(skill.source, encoding="utf-8")
        tmp.replace(path)
        return path

    def _register_skill(self, skill: GeneratedSkill) -> None:
        raw = json.loads(self.registry_path.read_text(encoding="utf-8"))
        skills = raw.setdefault("skills", [])
        if any(item.get("name") == skill.name for item in skills):
            raise OSError(f"注册表中已存在技能 {skill.name!r}")

        skills.append(
            {
                "name": skill.name,
                "title": skill.title,
                "summary": skill.summary,
                "tags": skill.tags,
                "risk": skill.risk,
                "module": f"skills.{skill.name}",
                "entry": "run",
                "params": skill.params,
                "returns": skill.returns,
                "usage": skill.usage,
                "example": skill.example or {"type": "skill_call", "skill": skill.name, "params": {}},
                "generated": True,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
        )

        tmp = self.registry_path.with_name(self.registry_path.name + ".tmp")
        tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.registry_path)

    # ------------------------------------------------------------------ 日志
    def _say(self, message: str) -> None:
        if self.verbose:
            self.output_fn(message)
