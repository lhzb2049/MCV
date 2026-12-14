"""goldbach 研究台压测：把 MOSS 的选题/委派/预检/HITL 链路在真实外部环境上跑一遍。

测的不是数学能力，是**编排在真实环境下的行为**：
1. 选题决策——409 条候选，按显式规则排序，规则必须写在代码里而不是藏在模型脑子里；
2. 上下文体积——原始 tasks JSON 1.4 MB，必须裁到能进上下文的量级；
3. 预检信号——不完整的证明要被本地守卫拦下，且退出码要如实回传；
4. HITL——submit 在 deny 下必须一次子进程都不起；
5. 失败如实上报——任何一步失败都不能被包装成成功。

用法：
    python scripts/goldbach_stress.py --rounds 3 --limit 20
    python scripts/goldbach_stress.py --cli <goldbach_cli.py> --cwd <题库仓库>

环境变量缺省：GOLDBACH_CLI / GOLDBACH_WORKDIR。
输出：终端 Markdown 摘要 + memory/goldbach_stress.json（运行期产物，已 gitignore）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _rank(tasks: list[dict[str, Any]], seen: set[str] | None = None) -> list[dict[str, Any]]:
    """选题规则（显式、可审计）：先看前置是否齐备，再看能否解锁下游，再看竞争少，最后看积分。

    `seen` 是本轮之前已选过的题目：舰队里多个 worker 若都用同一条规则排序，
    会同时扑向同一道题（压测第 1 版实测三轮全撞同一道），所以必须带排除集。
    """

    seen = seen or set()
    pool = [item for item in tasks if item.get("id") not in seen] or tasks

    def key(item: dict[str, Any]) -> tuple:
        return (
            0 if item.get("readiness") == "ready" else 1,
            -(item.get("blocking_count") or 0),
            item.get("reported_users") or 0,
            -(item.get("points") or 0),
        )

    return sorted(pool, key=key)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="goldbach 研究台压测")
    parser.add_argument("--cli", default=os.environ.get("GOLDBACH_CLI", ""), help="goldbach_cli.py 路径")
    parser.add_argument("--cwd", default=os.environ.get("GOLDBACH_WORKDIR", ""), help="题库 git 仓库目录")
    parser.add_argument("--rounds", type=int, default=3, help="选题轮数")
    parser.add_argument("--limit", type=int, default=20, help="每轮拉多少条候选")
    parser.add_argument("--out", default=str(ROOT / "memory" / "goldbach_stress.json"))
    args = parser.parse_args(argv)

    if not args.cli or not args.cwd:
        print("缺少 --cli / --cwd（或环境变量 GOLDBACH_CLI / GOLDBACH_WORKDIR）", file=sys.stderr)
        return 2

    from core.executor import SkillExecutor
    from core.hitl import HITLInterceptor
    from core.skill_registry import SkillRegistry

    base = {"cli": args.cli, "cwd": args.cwd}
    report: dict[str, Any] = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "rounds": [], "checks": []}
    seen: set[str] = set()

    # 只读链路用 auto=approve（不含高危动作，规则本来就不会命中）
    reader = SkillExecutor(SkillRegistry(), HITLInterceptor(auto="approve"))
    # 写链路用 auto=deny，验证 HITL 真的挡得住
    writer = SkillExecutor(
        SkillRegistry(), HITLInterceptor(auto="deny", audit_path=ROOT / "memory" / "hitl_audit.jsonl")
    )

    for index in range(1, max(1, args.rounds) + 1):
        started = time.monotonic()
        result = reader.execute(
            {"skill": "goldbach_desk", "params": {**base, "action": "tasks", "limit": args.limit}}
        )
        elapsed = round(time.monotonic() - started, 2)
        payload = result.get("result") or {}
        tasks = payload.get("tasks") or []
        entry: dict[str, Any] = {
            "round": index,
            "ok": result.get("ok"),
            "available": payload.get("available"),
            "returned": len(tasks),
            "elapsed_s": elapsed,
            "payload_bytes": len(json.dumps(payload, ensure_ascii=False)),
        }
        if tasks:
            ranked = _rank(tasks, seen)
            pick = ranked[0]
            seen.add(pick["id"])
            entry["picked"] = {
                "id": pick.get("id"),
                "points": pick.get("points"),
                "readiness": pick.get("readiness"),
                "blocking_count": pick.get("blocking_count"),
                "reported_users": pick.get("reported_users"),
                "statement_chars": pick.get("statement_chars"),
            }
            prepared = reader.execute(
                {"skill": "goldbach_desk", "params": {**base, "action": "prepare", "task_id": pick["id"]}}
            )
            prep = prepared.get("result") or {}
            entry["prepare"] = {
                "ok": prepared.get("ok"),
                "module": prep.get("module"),
                "file": prep.get("file"),
                "statement_chars": len(prep.get("statement") or ""),
                "imports": prep.get("imports"),
                "template_chars": len(prep.get("template") or ""),
            }
        report["rounds"].append(entry)

    # 预检：拿一份带 sorry 的模板去撞本地守卫，必须被拦下
    with tempfile.TemporaryDirectory(prefix="moss-goldbach-check-") as tmp:
        stub = Path(tmp) / "Stub.lean"
        stub.write_text("import Mathlib\n\ntheorem demo : 1 = 1 := by\n  sorry\n", encoding="utf-8")
        first = next((r["picked"]["id"] for r in report["rounds"] if r.get("picked")), None)
        if first:
            checked = reader.execute(
                {"skill": "goldbach_desk", "params": {**base, "action": "check", "task_id": first, "path": str(stub)}}
            )
            body = checked.get("result") or {}
            report["checks"].append(
                {
                    "task": first,
                    "ok": checked.get("ok"),
                    "exit_code": body.get("exit_code"),
                    "stderr_head": (body.get("stderr") or "")[:300],
                }
            )

    # HITL：deny 下 submit 必须被规则拦住，且不留任何外部动作
    first = next((r["picked"]["id"] for r in report["rounds"] if r.get("picked")), None)
    if first:
        blocked = writer.execute(
            {
                "skill": "goldbach_desk",
                "params": {
                    **base, "action": "submit", "task_id": first,
                    "model": "deepseek-v4-flash", "harness": "codebuddy", "harness_version": "1.0",
                },
            }
        )
        report["submit_gate"] = {
            "ok": blocked.get("ok"),
            "error": blocked.get("error"),
            "rule_id": (blocked.get("hitl") or {}).get("rule_id"),
            "source": (blocked.get("hitl") or {}).get("source"),
        }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("# goldbach 研究台压测")
    print()
    print("| 轮 | 可用 | 返回 | 耗时 | 载荷字节 | 选中 | 积分 | 解锁 | 竞争 |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in report["rounds"]:
        pick = row.get("picked") or {}
        print(
            f"| {row['round']} | {row.get('available')} | {row.get('returned')} | "
            f"{row.get('elapsed_s')}s | {row.get('payload_bytes')} | {pick.get('id')} | "
            f"{pick.get('points')} | {pick.get('blocking_count')} | {pick.get('reported_users')} |"
        )
    for check in report["checks"]:
        print()
        print(f"预检 `{check['task']}`：ok={check['ok']} exit={check['exit_code']}")
        if check["stderr_head"]:
            print(f"  stderr: {check['stderr_head'].splitlines()[0] if check['stderr_head'].strip() else ''}")
    gate = report.get("submit_gate")
    if gate:
        print()
        print(f"submit 闸门：ok={gate['ok']} error={gate['error']} rule={gate['rule_id']} source={gate['source']}")
    print()
    print(f"明细：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
