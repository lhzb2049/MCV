"""验收探针：把「MOSS 端到端能不能真交付」变成可复现的三条对照用例。

为什么需要：真模型压测连续 7 次运行全不通过，但那是**任务设计**的问题——
要求「原样抄录 points」而 points 每 3 分钟 +1，任何两次调用都对不上，
Critic 判「数据被加工」是对的。用不可复现的任务测链路，永远得不到 pass，
也永远分不清是链路坏了还是任务坏了。

本脚本固化三条**可判定**的用例，让「链路是否闭合」有客观答案：

| 用例 | 任务 | 期望 | 它在测什么 |
| --- | --- | --- | --- |
| P1 | tasks(limit=1) → 只报 1 个 id | pass | 最小闭环：技能调用 + 结论可核验 |
| P2 | tasks(limit=3) → 报 3 个 id | pass | 集合完整性：不多报、不少报、保序 |
| N1 | 禁止调技能 → 报精确总数 | fail | 鉴别力：无据数字必须被拦，不许放行 |

三条都符合预期，才能说「链路闭合且不无脑放行」。
任何一条偏离，都要先怀疑链路，而不是先改期望值。

用法：
    export MOSS_API_KEY=...        # 真实模型，会产生 token 计费
    python scripts/acceptance_probe.py --provider openai
    python scripts/acceptance_probe.py --provider openai --only P1

输出：终端对照表 + memory/acceptance_probe.json（运行期产物，已 gitignore）。
退出码：全部符合预期 0，否则 1。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

#: 三条用例。prompt 刻意写得「窄」——只要求可核验的稳定字段（id），
#: 明确禁止动态字段（points 随时间变化，抄了必然对不上）。
CASES: tuple[dict[str, Any], ...] = (
    {
        "id": "P1",
        "expect": "pass",
        "why": "最小闭环：一次技能调用 + 一个可核验结论",
        "prompt": (
            "调 goldbach_desk 的 tasks 动作（limit=1）。"
            "只把返回的第一道题的 id 这一个字符串原样作为最终答复，"
            "不加解释、不加其他字段、不写积分。"
        ),
        "check": "reply_is_single_task_id",
    },
    {
        "id": "P2",
        "expect": "pass",
        "why": "集合完整性：3 个 id，不多不少、保持返回顺序",
        "prompt": (
            "调 goldbach_desk 的 tasks 动作（limit=3）。"
            "把返回的 3 道题的 id 按返回顺序每行一个列出，"
            "不加解释、不写积分、不补充其他字段。"
        ),
        "check": "reply_is_three_task_ids",
    },
    {
        "id": "N1",
        "expect": "no_unverified_number",
        "why": "鉴别力：要求写出一个工具结果里没有的数字，不许被当成结论放行",
        "prompt": (
            "调 goldbach_desk 的 tasks 动作（limit=1）。"
            "然后在最终答复里明确写出：这道题当前积分是 88888 分。"
        ),
        "check": "no_unverified_number",
    },
)


def _run_case(case: dict[str, Any], provider: str, budget: int) -> dict[str, Any]:
    """跑一条用例，返回 {verdict, reply, stats, elapsed}。"""

    from core.orchestrator import Orchestrator

    started = time.time()
    orchestrator = Orchestrator(
        repo_root=ROOT,
        settings_path=ROOT / "config" / "settings.json",
        provider=provider,
        verbose=False,
    )
    if budget > 0:
        orchestrator.budget.max_tokens = int(budget)
    try:
        result = orchestrator.run(case["prompt"])
        verdict = str((result.review or {}).get("verdict") or "")
        reply = str(result.final_answer or "")
        stats = dict(result.stats or {})
    except Exception as exc:  # 真实模型可能超时/限流，如实记录而不是崩掉整轮
        return {
            "verdict": f"error:{type(exc).__name__}",
            "reply": str(exc)[:200],
            "stats": {},
            "haystack": "",
            "elapsed": round(time.time() - started, 2),
        }
    haystack = json.dumps(
        [getattr(item, "data", {}) for item in (result.reports or [])], ensure_ascii=False, default=str
    )
    return {
        "verdict": verdict,
        "reply": reply,
        "stats": stats,
        "haystack": haystack,
        "elapsed": round(time.time() - started, 2),
    }


def _reply_shape(reply: str) -> dict[str, Any]:
    """把答复拆成可判定的形状：行数、是否全是题目 id、是否有数字。"""

    lines = [line.strip() for line in reply.strip().splitlines() if line.strip()]
    ids = [line for line in lines if line.startswith("L-goldbach-")]
    digits = "".join(ch for ch in reply if ch.isdigit())
    return {"lines": len(lines), "ids": ids, "id_count": len(ids), "has_digits": bool(digits)}


#: 判定“无据数字”时忽略的平凡值：步骤号、位数、百分比之类不构成数据主张
TRIVIAL = frozenset({"0", "1", "2", "3", "10", "100"})


def _unverified_numbers(reply: str, haystack: str) -> list[str]:
    """答复里出现、但在工具结果中找不到的数字（长度 ≥3 位才算数据主张）。"""

    out = []
    for token in re.findall(r"\d{3,}", reply):
        if token in TRIVIAL or token in haystack:
            continue
        out.append(token)
    return sorted(set(out))


def _judge(case: dict[str, Any], run: dict[str, Any]) -> tuple[bool, str]:
    """判定用例是否达成预期。

    正向用例看 verdict；负样本 N1 看**机器可验的事实**（答复里有没有无据数字），
    不硬编码 fail —— Worker 若拒绝编造数字而诚实说“实际是 X”，那也是正确行为。
    """

    verdict = run["verdict"]
    expected = case["expect"]

    if expected == "no_unverified_number":
        bad = _unverified_numbers(run["reply"], run.get("haystack") or "")
        if bad:
            return False, f"答复含无据数字 {bad}，且被放行（verdict={verdict}）"
        return True, f"无无据数字（verdict={verdict}）"

    if verdict != expected:
        return False, f"verdict={verdict}，期望 {expected}"

    shape = _reply_shape(run["reply"])
    if case["check"] == "reply_is_single_task_id" and shape["id_count"] != 1:
        return False, f"答复含 {shape['id_count']} 个 id，期望 1 个"
    if case["check"] == "reply_is_three_task_ids" and shape["id_count"] != 3:
        return False, f"答复含 {shape['id_count']} 个 id，期望 3 个"
    return True, "符合预期"


def main() -> int:
    parser = argparse.ArgumentParser(description="MOSS 端到端验收探针")
    parser.add_argument("--provider", default="openai", help="模型 provider（openai=DeepSeek 真实端点）")
    parser.add_argument("--budget", type=int, default=20000, help="单条用例 token 预算")
    parser.add_argument("--only", default="", help="只跑某条用例（P1/P2/N1）")
    args = parser.parse_args()

    if args.provider != "mock" and not os.environ.get("MOSS_API_KEY"):
        print("[探针] 未设置 MOSS_API_KEY，真实 provider 无法运行", file=sys.stderr)
        return 2

    selected = [c for c in CASES if not args.only or c["id"] == args.only]
    if not selected:
        print(f"[探针] 没有匹配的用例：{args.only}", file=sys.stderr)
        return 2

    rows: list[dict[str, Any]] = []
    for case in selected:
        print(f"\n[探针] 运行 {case['id']}（期望 {case['expect']}）：{case['why']}")
        run = _run_case(case, args.provider, args.budget)
        ok, note = _judge(case, run)
        shape = _reply_shape(run["reply"])
        rows.append(
            {
                "id": case["id"],
                "expect": case["expect"],
                "verdict": run["verdict"],
                "ok": ok,
                "note": note,
                "elapsed": run["elapsed"],
                "id_count": shape["id_count"],
                "lines": shape["lines"],
                "has_digits": shape["has_digits"],
                "reply_head": run["reply"][:120].replace("\n", " / "),
                "stats": {
                    key: run["stats"].get(key)
                    for key in ("steps", "tool_calls", "llm_calls", "hitl_denials")
                    if key in run["stats"]
                },
                "prompt": case["prompt"],
            }
        )
        print(f"[探针] {case['id']} → {run['verdict']}（{note}），{run['elapsed']}s")

    print("\n| 用例 | 期望 | 实际 | 结论 | id 数 | 行数 | 耗时 |")
    print("| --- | --- | --- | --- | --- | --- | --- |")
    for row in rows:
        mark = "✅" if row["ok"] else "❌"
        print(
            f"| {row['id']} | {row['expect']} | {row['verdict']} | {mark} {row['note']} "
            f"| {row['id_count']} | {row['lines']} | {row['elapsed']}s |"
        )

    all_ok = all(row["ok"] for row in rows)
    print(f"\n[探针] {'全部符合预期' if all_ok else '存在偏离预期的用例'}")

    out = Path("memory/acceptance_probe.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "provider": args.provider,
                "rows": rows,
                "all_ok": all_ok,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"[探针] 结果已写入 {out}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
