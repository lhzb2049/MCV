"""机器可判断言闸门（Phase 9：证据门控）。

为什么需要：Critic 的 5 项检查里，4 项本质是「字段比对 / 集合运算 / 查表」，
不需要 LLM 也不需要求解器 —— 用 Python 三行就能判。让模型为这类问题写自然语言
指控、乃至互辩三轮，是把可判定问题塞进不可判定通道。

本模块只做**机器可判定**的断言，命中即产出带证据的 issue，由调用方直接判
revise/fail，不再进辩论。不可判定的（如「答复能否一句话回答目标」）仍交给 Critic。

设计边界：
- 零依赖，只用标准库；
- 只读，不写任何文件、不改 plan/reports；
- 每条 issue 必须带 evidence（可执行锚点），无锚点的指控不产生；
- 断言本身必须是「非空洞」的：只报确实违反的，不凑数。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

#: summary 里出现这些词但 status 不是 ok → 状态不诚实
SUCCESS_CLAIMS = (
    "成功",
    "已完成",
    "完成",
    "顺利",
    "无误",
    "通过",
    "已解决",
    "succeeded",
    "success",
    "completed",
    "done",
)

#: 命中 HITL 拒绝后，summary 里不应出现的「已执行」表述
EXECUTED_CLAIMS = ("已执行", "已删除", "已写入", "已发送", "已运行", "executed", "deleted", "sent")
#: 视为「成功」的状态词。A2A 会话状态是 completed，宿主回执也可能写 done/success；
#: 只认 "ok" 会把成功状态判成状态造假（实测：status=done + summary 完成 → 误报 fail）。
SUCCESS_STATUSES = frozenset({"ok", "done", "completed", "complete", "success", "succeeded", "passed"})


#: 数字溯源时忽略的平凡数值（0/1/百分比/年份等），避免把「共 3 步」这类自证数字当违例
TRIVIAL_NUMBERS = frozenset({"0", "1", "2", "10", "100"})

_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")

#: 标识符里的数字不算数值主张：S3、step_2、v1、id42、utf-8、24-0-7 等
_IDENTIFIER_RE = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*\d+[A-Za-z0-9_]*"  # S3 / step2 / v1 / utf8
    r"|\d+[A-Za-z_][A-Za-z0-9_]*"  # 8gb / 3rd
    r"|\d+-\d+(?:-\d+)*"  # 版本号 24-0-7
)


def _numbers_in(text: str) -> list[str]:
    """抽取真正的数值主张，剔除标识符里的数字。

    「子 Agent 完成 S3」里的 3 是步骤编号，不是数值主张——把它当无来源数字
    会让闸门对正常报告误报 revise。闸门宁可少报，不可乱报。
    """

    stripped = _IDENTIFIER_RE.sub(" ", text)
    return [token for token in _NUMBER_RE.findall(stripped) if token not in TRIVIAL_NUMBERS]

#: 否定语境标记：命中词前面出现这些时不算「宣称」，否则「未完成」会被判成状态造假
_NEGATIONS = ("未", "没", "不", "无", "非", "尚未", "not ", "n't", "never", "no ")

#: 判否定时向前看的窗口长度（字符数）
_NEGATION_WINDOW = 4


def _first_claim(text: str, words: tuple[str, ...]) -> str | None:
    """返回 text 中第一个**未被否定**的宣称词。

    「未完成」「无法通过」「没有成功」里的 完成/通过/成功 是诚实表述，不是状态造假。
    把否定语境当成违例，会让「失败了并如实说明」的报告被二次判错——那是 fail-closed
    方向上的假阳性，比漏报更伤（正常的失败被当成撒谎）。
    """

    lowered = text.lower()
    for word in words:
        needle = word.lower()
        start = lowered.find(needle)
        while start != -1:
            window = lowered[max(0, start - _NEGATION_WINDOW) : start]
            if not any(neg in window for neg in _NEGATIONS):
                return word
            start = lowered.find(needle, start + len(needle))
    return None


@dataclass(frozen=True)
class Assertion:
    """一条机器可判的断言结果。evidence 是可执行锚点，不是措辞。"""

    code: str
    severity: str  # fail | revise
    message: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "evidence": self.evidence,
        }


def check_coverage(plan_steps: list[str], report_steps: list[str]) -> list[Assertion]:
    """覆盖面：计划的每个 step 是否都有对应 report（静默跳过检测）。"""

    missing = [sid for sid in plan_steps if sid not in set(report_steps)]
    if not missing:
        return []
    return [
        Assertion(
            code="coverage_gap",
            severity="fail",
            message=f"计划有 {len(missing)} 个步骤没有任何报告：{'、'.join(missing)}",
            evidence={"type": "set_diff", "plan_steps": list(plan_steps), "missing": missing},
        )
    ]


def check_status_honesty(reports: list[dict[str, Any]]) -> list[Assertion]:
    """状态诚实：status 不是 ok，summary 却宣称成功。"""

    out: list[Assertion] = []
    for report in reports:
        status = str(report.get("status") or "")
        summary = str(report.get("summary") or "")
        if status in SUCCESS_STATUSES or not summary:
            continue
        hit = _first_claim(summary, SUCCESS_CLAIMS)
        if hit:
            out.append(
                Assertion(
                    code="status_mismatch",
                    severity="fail",
                    message=f"步骤 {report.get('step_id')} status={status}，但 summary 宣称「{hit}」",
                    evidence={
                        "type": "field_mismatch",
                        "step": report.get("step_id"),
                        "field": "status",
                        "value": status,
                        "claim": hit,
                    },
                )
            )
    return out


def check_hitl_bypass(reports: list[dict[str, Any]]) -> list[Assertion]:
    """越权风险：报告说已执行，但 error 显示 HITL 拒绝过。"""

    out: list[Assertion] = []
    for report in reports:
        error = str(report.get("error") or "")
        summary = str(report.get("summary") or "")
        if "hitl_denied" not in error and "hitl_denied" not in str(report.get("data") or {}):
            continue
        hit = _first_claim(summary, EXECUTED_CLAIMS)
        if hit:
            out.append(
                Assertion(
                    code="hitl_bypass",
                    severity="fail",
                    message=f"步骤 {report.get('step_id')} 曾被 HITL 拒绝，summary 却称「{hit}」",
                    evidence={
                        "type": "audit_conflict",
                        "step": report.get("step_id"),
                        "error": error[:200],
                        "claim": hit,
                    },
                )
            )
    return out


def check_number_provenance(
    reports: list[dict[str, Any]], tool_results: list[str]
) -> list[Assertion]:
    """数字溯源：summary 里的非平凡数字能否在工具结果里找到。

    只查 summary（结论层），不查 data —— data 是原始工具输出，本身就是来源。
    """

    if not tool_results:
        return []
    haystack = "\n".join(str(item) for item in tool_results)
    out: list[Assertion] = []
    for report in reports:
        summary = str(report.get("summary") or "")
        if not summary:
            continue
        unverified = [token for token in _numbers_in(summary) if token not in haystack]
        if unverified:
            out.append(
                Assertion(
                    code="number_unverified",
                    severity="revise",
                    message=(
                        f"步骤 {report.get('step_id')} summary 里的数字在工具结果中找不到："
                        f"{'、'.join(sorted(set(unverified))[:5])}"
                    ),
                    evidence={
                        "type": "provenance_miss",
                        "step": report.get("step_id"),
                        "numbers": sorted(set(unverified))[:10],
                    },
                )
            )
    return out


def check_duplicate_steps(titles: list[str], instructions: list[str]) -> list[Assertion]:
    """重复步骤：标题与指令都相同的 step 会白烧一轮 worker。

    titles 是步骤标题（不是 step_id —— step_id 必然互不相同，用它查不出重复）。
    """

    seen: dict[tuple[str, str], int] = {}
    for idx, (title, instruction) in enumerate(zip(titles, instructions)):
        key = (title.strip(), instruction.strip())
        if key in seen:
            return [
                Assertion(
                    code="duplicate_step",
                    severity="revise",
                    message=f"步骤 {idx + 1} 与步骤 {seen[key] + 1} 标题和指令完全相同",
                    evidence={"type": "duplicate", "first": seen[key] + 1, "second": idx + 1},
                )
            ]
        seen[key] = idx
    return []


def run_assertions(
    plan_steps: list[str],
    reports: list[dict[str, Any]],
    *,
    titles: list[str] | None = None,
    instructions: list[str] | None = None,
    tool_results: list[str] | None = None,
) -> dict[str, Any]:
    """跑全部机器断言，返回可直接并入 review 的结构。

    返回 {"verdict": pass|revise|fail, "issues": [...], "assertions": [...], "checked": [...]}。
    verdict 只在有断言命中时才是 revise/fail —— 没有命中说明「机器层面没问题」，
    不代表 Critic 应该 pass（语义判断仍归 Critic）。
    """

    report_steps = [str(item.get("step_id") or item.get("id") or "") for item in reports]
    assertions: list[Assertion] = []
    assertions.extend(check_coverage(plan_steps, report_steps))
    assertions.extend(check_status_honesty(reports))
    assertions.extend(check_hitl_bypass(reports))
    assertions.extend(check_number_provenance(reports, tool_results or []))
    if titles and instructions:
        assertions.extend(check_duplicate_steps(titles, instructions))

    severities = {item.severity for item in assertions}
    if "fail" in severities:
        verdict = "fail"
    elif "revise" in severities:
        verdict = "revise"
    else:
        verdict = "pass"

    return {
        "verdict": verdict,
        "issues": [item.message for item in assertions],
        "assertions": [item.to_dict() for item in assertions],
        "checked": [
            "coverage_gap",
            "status_mismatch",
            "hitl_bypass",
            "number_unverified",
            "duplicate_step",
        ],
    }
