"""MOSS-Lite 命令行入口。

用法：
    python -m core.main "获取本地系统信息并生成一句话健康摘要"
    python -m core.main --yes "统计沙箱里的文件"        # 触发 Meta-Agent 并自动批准
    python -m core.main --list-skills
    python -m core.main --memory                        # 查看 SQLite 经验库
    python -m core.main --memory-search 系统信息          # 关键词检索经验
    python -m core.main --plan-only "梳理 skills 目录"
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.budget import BudgetExceeded  # noqa: E402
from core.executor import EcosystemRequired  # noqa: E402
from core.learner import LearningError, LearningSession  # noqa: E402
from core.knowledge import KnowledgeBase, KnowledgeError  # noqa: E402
from core.grill import GrillSession  # noqa: E402
from core.llm import LLMError  # noqa: E402
from core.memory import MemoryStore  # noqa: E402
from core.meta_agent import inspect_system  # noqa: E402
from core.orchestrator import ArbitrationRequired, Orchestrator  # noqa: E402
from core.skill_registry import SkillRegistry  # noqa: E402


def _utf8_stdio() -> None:
    """把 stdout 与 stderr 都统一成 UTF-8。

    Windows 控制台默认 cp936，打印中文/✓/emoji 会在“报告成功”那一行抛
    UnicodeEncodeError，导致成功的运行被判成退出码 1（MisakaNet 教训
    win-unicode-print-masks-exit-code）；两个流都要处理。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass



def _memory_path() -> Path:
    rel = "memory/experience.sqlite3"
    settings_file = ROOT / "config/settings.json"
    try:
        data = json.loads(settings_file.read_text(encoding="utf-8"))
        rel = str((data.get("paths") or {}).get("experience_db") or rel)
    except (OSError, json.JSONDecodeError):
        pass
    return ROOT / rel


def _memory_dir() -> Path:
    env = os.getenv("MOSS_MEMORY_DIR")
    if env:
        return Path(env)
    rel = "memory"
    try:
        data = json.loads((ROOT / "config/settings.json").read_text(encoding="utf-8"))
        rel = str((data.get("paths") or {}).get("memory") or rel)
    except (OSError, json.JSONDecodeError):
        pass
    return ROOT / rel


def _delegation_ttl() -> float:
    try:
        data = json.loads((ROOT / "config/settings.json").read_text(encoding="utf-8"))
        return float((data.get("delegation") or {}).get("ttl_hours", 24))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return 24.0


def _usage_retention() -> tuple[int, int]:
    """usage-gc 默认保留策略：最近 N 条 ∪ 最近 D 天，异常时回退 2000/30。"""
    keep, days = 2000, 30
    try:
        data = json.loads((ROOT / "config/settings.json").read_text(encoding="utf-8"))
        section = data.get("usage") or {}
        keep = int(section.get("retention_keep", keep))
        days = int(section.get("retention_days", days))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        pass
    return max(0, keep), max(1, days)


def _grill_max() -> int:
    """从 settings 读取 grill.max_questions，异常时回退 5。"""
    try:
        data = json.loads((ROOT / "config/settings.json").read_text(encoding="utf-8"))
        return int((data.get("grill") or {}).get("max_questions") or 5)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return 5


def _grill_asker():
    """终端交互式提问：选项带代价与推荐标记，回车=推荐，?=先调研。"""

    def ask(question, index: int, total: int) -> str:
        print(
            f"\n[Grill {index}/{total}] {question.area}"
            f"（影响 {question.impact} × 不确定 {question.uncertainty}）"
        )
        print(f"  {question.question}")
        for pos, option in enumerate(question.options, start=1):
            mark = " ★推荐" if option.recommended else ""
            print(f"  {pos}) {option.label}（代价：{option.cost}）{mark}")
        print("  输入序号；回车=推荐；?=先调研/实验；也可以直接输入自定义答案")
        try:
            return input("选择：")
        except EOFError:
            return ""

    return ask


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="moss",
        description="MOSS-Lite：本地多智能体协作框架（主从架构 / 按需加载 / 人在回路 / 记忆沉淀）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：\n"
        '  python -m core.main "获取本地系统信息并生成一句话健康摘要"\n'
        '  python -m core.main --yes "统计沙箱里的文件"        # 触发 Meta-Agent 并自动批准\n'
        "  python -m core.main --memory\n",
    )
    parser.add_argument("task", nargs="*", help="任务描述（不给则进入帮助）")
    parser.add_argument("--provider", choices=["mock", "openai"], default=None, help="模型提供方")
    parser.add_argument("--yes", action="store_true", help="HITL 自动批准（等价 MOSS_HITL_AUTO=approve）")
    parser.add_argument("--deny", action="store_true", help="HITL 自动拒绝（等价 MOSS_HITL_AUTO=deny）")
    parser.add_argument("--auto-hitl", choices=["approve", "deny"], default=None, help="HITL 自动决策")
    parser.add_argument("--plan-only", action="store_true", help="只输出主脑拆解结果")
    parser.add_argument("--no-critic", action="store_true", help="跳过审查员")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出完整 RunResult")
    parser.add_argument("--quiet", action="store_true", help="只输出最终答复")
    parser.add_argument("--list-skills", action="store_true", help="列出技能目录")
    parser.add_argument("--search-skill", metavar="KEYWORD", default=None, help="按关键词检索技能")
    parser.add_argument("--usage", action="store_true", help="查看真实使用埋点聚合")
    parser.add_argument("--usage-gc", action="store_true", help="裁剪使用埋点（保留最近 N 条与最近 D 天的并集）")
    parser.add_argument("--usage-keep", type=int, default=None, help="usage-gc 保留条数（默认 settings.usage.retention_keep）")
    parser.add_argument("--usage-days", type=int, default=None, help="usage-gc 保留天数（默认 settings.usage.retention_days）")
    parser.add_argument("--memory", action="store_true", help="查看 SQLite 经验库统计与最近记录")
    parser.add_argument("--memory-search", metavar="KEYWORD", default=None, help="按关键词检索历史经验")
    parser.add_argument("--forget", type=int, metavar="ID", default=None, help="删除指定 id 的经验（清理被污染记忆）")
    parser.add_argument("--gc", action="store_true", help="手动执行记忆 GC（去重 + 裁剪）")
    parser.add_argument("--inspect", action="store_true", help="运行 Meta-Agent 主动巡检并打印优化建议")
    parser.add_argument("--learn", metavar="KEYWORD", default=None, help="GitHub 寻源学习：生成简报并等待选择")
    parser.add_argument("--learn-pick", type=int, default=None, metavar="N", help="直接吸收第 N 个候选项目")
    parser.add_argument("--offline", action="store_true", help="学习寻源使用离线演示数据")
    parser.add_argument("--delegations", action="store_true", help="列出原生委派台账")
    parser.add_argument("--delegate-start", default="", help="把委派会话标记为 working")
    parser.add_argument("--handoff", action="store_true", help="查看当前交接（L1）")
    parser.add_argument("--handoff-write", default="", help="写入交接（文本或 @file）")
    parser.add_argument("--handoff-clear", action="store_true", help="清空交接")
    parser.add_argument("--handoff-session", default="", help="交接写入时附带的会话 id")
    parser.add_argument("--handoff-json", action="store_true", help="以 JSON 输出交接（含 front-matter）")
    parser.add_argument("--heal", action="store_true", help="运行代码健康度检查（语法 + 导入）")
    parser.add_argument("--heal-apply", action="store_true", help="按 HITL 审批结果自动补依赖")
    parser.add_argument("--knowledge-stats", action="store_true", help="查看 MisakaNet 快照新鲜度与覆盖统计")
    parser.add_argument(
        "--knowledge", nargs="?", const="", default=None, metavar="KEYWORD",
        help="检索已整合的 MisakaNet 经验快照（不给关键词则列出全部）",
    )
    parser.add_argument("--grill", action="store_true", help="规划前澄清：先问清关键决策，再执行任务")
    parser.add_argument("--grill-only", action="store_true", help="只做澄清并输出决策摘要，不执行任务")
    parser.add_argument(
        "--grill-resume", nargs="?", const="latest", default=None, metavar="SESSION",
        help="恢复并继续最近一次澄清会话（默认 latest）",
    )
    parser.add_argument(
        "--grill-answers", default=None, metavar="1,2,?",
        help="非交互答案序列（逗号分隔）；空项=推荐，?=先调研",
    )
    parser.add_argument("--grill-max", type=int, default=None, help="最多问几个问题（默认取 settings.grill）")
    parser.add_argument("--budget", type=int, default=None, help="任务级 token 预算，超过即中断（0 表示不限制）")
    parser.add_argument("--settings", default=None, metavar="PATH", help="settings.json 路径（默认 config/settings.json）")
    return parser


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    args = build_parser().parse_args(argv)
    auto_hitl = "approve" if args.yes else "deny" if args.deny else args.auto_hitl
    verbose = not args.quiet and not args.json and not args.plan_only
    if args.settings:
        # --settings 也要让独立技能（如 misakanet_lessons 写 knowledge_hits）跟随它的 memory 路径
        try:
            conf = json.loads(Path(args.settings).read_text(encoding="utf-8"))
            mem = str((conf.get("paths") or {}).get("memory") or "")
            if mem:
                mp = Path(mem)
                os.environ.setdefault("MOSS_MEMORY_DIR", str(mp if mp.is_absolute() else ROOT / mp))
        except (OSError, json.JSONDecodeError, TypeError, AttributeError):
            pass

    if args.grill_resume is not None:
        try:
            resume_asker = _grill_asker() if sys.stdin.isatty() else None
            session = GrillSession.load(args.grill_resume, root=ROOT, asker=resume_asker)
            result = session.run()
        except KeyboardInterrupt:
            print("\n[Grill] 已中断，进度已保存；再次 --grill-resume latest 可继续。", file=sys.stderr)
            return 130
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            print(f"[错误] 无法恢复澄清会话：{exc}", file=sys.stderr)
            return 1
        print(result.markdown)
        print(f"[Grill] 会话已保存：{result.md_path}")
        return 0

    if args.heal:
        try:
            heal_orchestrator = Orchestrator(provider="mock", verbose=False, settings_path=args.settings or None)
            report = heal_orchestrator.meta.heal_code(apply=args.heal_apply)
        except LLMError as exc:
            print(f"[错误] {exc}", file=sys.stderr)
            return 4
        ok = bool(report.get("ok", True))
        scan = report.get("scan") or {}
        if args.quiet:
            print(
                f"[heal] ok={ok} scanned={scan.get('scanned', 0)} "
                f"syntax_errors={len(scan.get('syntax_errors') or [])} "
                f"missing_imports={len(scan.get('missing_imports') or [])} "
                f"proposals={len(report.get('proposals') or [])} "
                f"applied={len(report.get('applied') or [])}"
            )
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    if args.handoff or args.handoff_json or args.handoff_write or args.handoff_clear:
        from core.handoff import HandoffStore

        store = HandoffStore(ROOT, path=_memory_dir() / "handoff.md")
        if args.handoff_write:
            text = args.handoff_write
            if text.startswith("@"):
                try:
                    text = Path(text[1:]).read_text(encoding="utf-8")
                except OSError as exc:
                    print(json.dumps({"ok": False, "error": "bad_file", "detail": str(exc)}, ensure_ascii=False))
                    return 1
            result = store.write(text, session=args.handoff_session)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result.get("ok") else 1
        if args.handoff_clear:
            print(json.dumps(store.clear(), ensure_ascii=False))
            return 0
        if args.handoff_json:
            print(json.dumps(store.load(), ensure_ascii=False, indent=2))
        else:
            print(store.read() or "（暂无交接）")
        return 0

    if args.delegate_start:
        from core.delegation import Delegation

        obj = Delegation.__new__(Delegation)
        obj.dir = ROOT / "memory" / "delegation"
        try:
            print(json.dumps(obj.start(args.delegate_start), ensure_ascii=False, indent=2))
            return 0
        except (OSError, ValueError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return 1

    if args.delegations:
        from core.delegation import Delegation

        items = Delegation.ledger(ROOT, ttl_hours=_delegation_ttl())
        print(json.dumps({"count": len(items), "items": items}, ensure_ascii=False, indent=2))
        return 0

    if args.learn:
        try:
            learn_orchestrator = Orchestrator(
                provider=args.provider, auto_hitl=auto_hitl, verbose=verbose, settings_path=args.settings or None
            )
            learning = LearningSession(learn_orchestrator)
            brief = learning.brief(args.learn, offline=args.offline)
        except LearningError as exc:
            print(f"[错误] {exc}", file=sys.stderr)
            return 1
        except LLMError as exc:
            print(f"[错误] {exc}", file=sys.stderr)
            return 4

        print(brief["markdown"])
        if brief.get("warning"):
            print(f"\n[提示] {brief['warning']}")

        pick = args.learn_pick
        if pick is None:
            try:
                raw = input("\n选择要吸收的项目编号（0 跳过）：")
                pick = int((raw or "0").strip())
            except (EOFError, ValueError):
                pick = 0
        if pick and int(pick) > 0:
            try:
                absorbed = learning.absorb(int(pick))
            except LearningError as exc:
                print(f"[错误] {exc}", file=sys.stderr)
                return 1
            print(json.dumps(absorbed, ensure_ascii=False, indent=2))
            return 0 if absorbed.get("registered") else 1

        print(
            json.dumps(
                {
                    "pending": True,
                    "keyword": args.learn,
                    "candidates": [
                        {"rank": item.get("rank"), "project": item.get("full_name")}
                        for item in brief["projects"]
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.usage:
        store = MemoryStore(_memory_path())
        print(json.dumps(store.usage_summary(), ensure_ascii=False, indent=2))
        return 0

    if args.usage_gc:
        store = MemoryStore(_memory_path())
        default_keep, default_days = _usage_retention()
        keep = args.usage_keep if args.usage_keep is not None else default_keep
        days = args.usage_days if args.usage_days is not None else default_days
        print(json.dumps(store.gc_usage(keep=keep, days=days), ensure_ascii=False, indent=2))
        return 0

    if args.memory or args.memory_search or args.forget is not None or args.gc:
        store = MemoryStore(_memory_path())
        if args.forget is not None:
            removed = store.forget(args.forget)
            print(f"已删除经验 id={args.forget}" if removed else f"经验 id={args.forget} 不存在")
            return 0 if removed else 1
        if args.gc:
            print(json.dumps(store.gc_memory(max_records=100), ensure_ascii=False, indent=2))
            return 0
        if args.memory_search:
            hits = store.recall(args.memory_search, k=5)
            if not hits:
                print(f"经验库中没有与「{args.memory_search}」匹配的记录。")
                return 0
            for hit in hits:
                print(f"- id={hit['id']} [{hit['timestamp'][:10]}] {hit['task_summary']}")
                print(f"  SOP: {hit['successful_sop']}")
            return 0
        print(json.dumps(store.stats(), ensure_ascii=False, indent=2))
        for hit in store.recent(5):
            print(f"- id={hit['id']} [{hit['timestamp'][:10]}] {hit['task_summary']}")
        return 0

    if args.inspect:
        store = MemoryStore(_memory_path())
        report = inspect_system(store, ROOT / "memory" / "hitl_audit.jsonl", window=5)
        if not report["findings"]:
            print("巡检完成：未发现 token 异常、HITL 频繁拒绝或重复任务。")
        else:
            ok = bool(report.get("ok", True))
        scan = report.get("scan") or {}
        if args.quiet:
            print(
                f"[heal] ok={ok} scanned={scan.get('scanned', 0)} "
                f"syntax_errors={len(scan.get('syntax_errors') or [])} "
                f"missing_imports={len(scan.get('missing_imports') or [])} "
                f"proposals={len(report.get('proposals') or [])} "
                f"applied={len(report.get('applied') or [])}"
            )
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    registry = SkillRegistry(ROOT / "skills/skill_registry.json")
    if args.list_skills:
        print(registry.catalog_text())
        print(f"\n两级加载预估节省 ≈ {registry.estimate_tokens_saved()} tokens（相对全量注入）")
        return 0
    if args.search_skill:
        hits = registry.search_skill(args.search_skill, top_k=5)
        if not hits:
            print(f"没有匹配「{args.search_skill}」的技能。")
            return 0
        for hit in hits:
            print(f"- {hit['name']}（score={hit['score']}）{hit['title']}：{hit['summary']}")
        return 0

    if args.knowledge is not None or args.knowledge_stats:
        try:
            knowledge = KnowledgeBase(memory_dir=_memory_dir())
        except KnowledgeError as exc:
            print(f"[错误] {exc}", file=sys.stderr)
            return 1
        if args.knowledge_stats:
            print(json.dumps(knowledge.stats(), ensure_ascii=False, indent=2))
            return 0
        keyword = args.knowledge.strip()
        hits = knowledge.search(keyword, limit=20)
        knowledge.record_hits(keyword, hits, source="cli")
        print(knowledge.render(hits, detail=bool(keyword)))
        return 0

    task = " ".join(args.task).strip()
    if not task:
        build_parser().print_help()
        return 2

    if args.grill or args.grill_only:
        raw_answers = None
        if args.grill_answers:
            raw_answers = [item.strip() for item in args.grill_answers.split(",")]
        grill_asker = None
        if raw_answers is None:
            grill_asker = _grill_asker() if sys.stdin.isatty() else None
            if grill_asker is None:
                print("[Grill] 非交互环境：未回答项按推荐值记录为「默认假设」，不静默替你拍板。")
        try:
            grill_session = GrillSession(
                task,
                root=ROOT,
                max_questions=args.grill_max or _grill_max(),
                asker=grill_asker,
                answers=raw_answers,
            )
            grill_result = grill_session.run()
        except KeyboardInterrupt:
            print("\n[Grill] 已中断，已保存的答案不会丢；用 --grill-resume latest 继续。", file=sys.stderr)
            return 130
        except ValueError as exc:
            print(f"[错误] {exc}", file=sys.stderr)
            return 2
        print(grill_result.markdown)
        print(f"[Grill] 会话已保存：{grill_result.md_path}")
        if args.grill_only:
            return 0
        task = grill_result.refined_task

    try:
        orchestrator = Orchestrator(
            provider=args.provider,
            auto_hitl=auto_hitl,
            verbose=verbose,
            budget_tokens=args.budget,
            settings_path=args.settings or None,
        )
        if args.no_critic:
            orchestrator.critic_enabled = False
        if args.plan_only:
            plan = orchestrator.plan(task)
            print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2))
            return 0
        result = orchestrator.run(task)
    except ArbitrationRequired as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2))
        return 7
    except EcosystemRequired as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2))
        return 6
    except BudgetExceeded as exc:
        print(f"[熔断] {exc}", file=sys.stderr)
        return 5
    except LLMError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 4

    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        print("\n===== 最终答复 =====")
        print(result.final_answer)
        if result.stats.get("inspection"):
            print("\n----- Meta-Agent 巡检 -----")
            for finding in result.stats["inspection"].get("findings") or []:
                print(f"- {finding.get('title')}：{finding.get('suggestion')}")
        print("\n----- 运行统计 -----")
        print(
            f"provider={result.stats.get('provider')} steps={result.stats.get('steps')} "
            f"llm_calls={result.stats.get('llm_calls')} tool_calls={result.stats.get('tool_calls')} "
            f"hitl_denials={result.stats.get('hitl_denials')} "
            f"skills={','.join(result.stats.get('skills_loaded') or []) or '-'} "
            f"elapsed={result.stats.get('elapsed_s')}s"
        )
        usage = result.stats.get("usage") or {}
        if usage.get("calls"):
            print(
                f"usage: prompt={usage.get('prompt_tokens')} completion={usage.get('completion_tokens')} "
                f"cache_hit={usage.get('prompt_cache_hit_tokens')} "
                f"cache_rate={usage.get('cache_hit_rate')}"
            )
        if result.stats.get("routes"):
            print(f"routes: {' | '.join(result.stats['routes'])}")
        if result.stats.get("experience_id") is not None:
            print(f"experience: 已写入经验库 id={result.stats['experience_id']}")
        for upgrade in result.stats.get("meta_upgrades") or []:
            print(
                f"meta: skill={upgrade.get('skill')} approved={upgrade.get('approved')} "
                f"registered={upgrade.get('registered')} reason={upgrade.get('reason')}"
            )

    statuses = {r.status for r in result.reports}
    if "failed" in statuses:
        return 1
    if "need_human" in statuses:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
