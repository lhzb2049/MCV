#!/usr/bin/env python3
"""固定任务集 token 基准：同一套任务、同一预算，比较优化前后的 token 性价比。

用法：
    # 真实模型（Key 只从环境变量读，不落盘）
    MOSS_API_KEY=sk-... python scripts/token_bench.py --label baseline
    MOSS_API_KEY=sk-... python scripts/token_bench.py --label after-opt

    # 离线冒烟（不消耗真实 token，只验证脚本通路）
    python scripts/token_bench.py --label mock --provider mock

输出：终端表格 + `.collab/bench/<label>.json`（不入库，.collab 已 gitignore）。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 固定任务集：覆盖「技能采集 / 读文档 / 知识检索」三类常见路径
SUITE = [
    ("system_info", "获取本地系统信息并生成一句话健康摘要"),
    ("doc_read", "查看 docs/VERIFY.md 的 verify 步骤说明，回答一共有几步、每步验证什么（3 行以内）"),
    ("knowledge", "查询 MisakaNet 经验里的编码教训，列出 2 条并说明落地位置"),
]


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def run_one(name: str, task: str, *, provider: str, budget: int, settings: str | None = None) -> dict:
    started = time.perf_counter()
    cmd = [
        sys.executable, "-m", "core.main",
        "--provider", provider,
        "--budget", str(budget),
        "--json",
    ]
    if settings:
        cmd += ["--settings", settings]
    cmd.append(task)
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    elapsed = round(time.perf_counter() - started, 2)
    data: dict = {}
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        data = {}
    stats = data.get("stats") or {}
    usage = stats.get("usage") or {}
    reports = data.get("reports") or []
    verdict = (data.get("review") or {}).get("verdict")
    ok = bool(data) and all(r.get("status") == "ok" for r in reports) and verdict in ("pass", "skipped")
    return {
        "name": name,
        "task": task,
        "exit": proc.returncode,
        "elapsed_s": elapsed,
        "ok": ok,
        "verdict": verdict,
        "steps": stats.get("steps"),
        "llm_calls": stats.get("llm_calls"),
        "tool_calls": stats.get("tool_calls"),
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "cache_hit_tokens": usage.get("prompt_cache_hit_tokens", 0),
        "cache_hit_rate": usage.get("cache_hit_rate", 0.0),
        "stderr_tail": (proc.stderr or "")[-300:],
    }


def main() -> int:
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="固定任务集 token 基准")
    parser.add_argument("--label", default="run", help="结果标签，如 baseline / after-opt")
    parser.add_argument("--provider", default="openai", choices=["openai", "mock"])
    parser.add_argument("--budget", type=int, default=40000, help="单任务预算（默认 40000）")
    parser.add_argument("--out", default=".collab/bench", help="结果目录")
    parser.add_argument("--settings", default=None, help="settings.json 路径（默认仓库 config/settings.json）")
    args = parser.parse_args()

    if args.provider == "openai" and not os.getenv("MOSS_API_KEY"):
        print("缺少 MOSS_API_KEY：真实基准需要它（只从环境变量读，不写文件）", file=sys.stderr)
        return 2

    rows = []
    for name, task in SUITE:
        row = run_one(name, task, provider=args.provider, budget=args.budget, settings=args.settings)
        rows.append(row)
        flag = "ok" if row["ok"] else "FAIL"
        print(
            f"[{flag}] {name:<12} calls={row['llm_calls']} "
            f"prompt={row['prompt_tokens']} completion={row['completion_tokens']} "
            f"cache={row['cache_hit_tokens']}({row['cache_hit_rate']}) "
            f"{row['elapsed_s']}s verdict={row['verdict']} exit={row['exit']}"
        )

    passed = sum(1 for r in rows if r["ok"])
    total = {
        "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
        "completion_tokens": sum(r["completion_tokens"] for r in rows),
        "cache_hit_tokens": sum(r["cache_hit_tokens"] for r in rows),
        "llm_calls": sum(r["llm_calls"] or 0 for r in rows),
        "elapsed_s": round(sum(r["elapsed_s"] for r in rows), 2),
        "tasks": len(rows),
        "passed": passed,
    }
    print(
        f"\nTOTAL {args.label}: tasks={total['tasks']} passed={passed} "
        f"prompt={total['prompt_tokens']} completion={total['completion_tokens']} "
        f"cache={total['cache_hit_tokens']} calls={total['llm_calls']} {total['elapsed_s']}s"
    )

    out_dir = ROOT / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {"label": args.label, "provider": args.provider, "budget": args.budget,
               "rows": rows, "total": total}
    target = out_dir / f"{args.label}.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved: {target}")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
