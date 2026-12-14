# 2026-12-14 体检发现修复：测试不再写真实 memory/（隔离自检改为全量）

## 目标与背景

体检（`CHECKUP/report.md`，overall=warn）的 alert 发现 F1：`verify` / `check_docs` 跑的 unittest
会改写真实 `memory/`（`experience.sqlite3`、`knowledge_hits.jsonl`、`transcripts/bus.jsonl`、`delegation/`、`grill/`），
而 `scripts/check_isolation.py` 只检查 8 个「历史会写」的用例类，漏了 3 个类。
Owner（lead）独立复现确认：一次全量 discover 使 usage_events 819→822、run_metrics 806→809、台账 +6。

## 做了什么（修 F1）

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| 澄清目录可覆盖 | `core/grill.py` | `GrillSession(..., dir=...)` / `load(..., dir=...)`：显式指定 `memory/grill` 位置（默认行为不变） |
| bridge 跟随 settings | `core/dsh_bridge.py` | grill 目录 = `_memory_base(project, args.settings) / "grill"`，不再硬落真实 repo `memory/grill` |
| main 支持 `--settings` | `core/main.py` | 新增 `--settings PATH` → `Orchestrator(settings_path=...)`（heal/learn 同步）；并把其 memory 写入 `MOSS_MEMORY_DIR`，让 `misakanet_lessons` 等独立技能写的 hits 也跟随；`_memory_dir()` 优先 `MOSS_MEMORY_DIR` |
| token_bench 透传 | `scripts/token_bench.py` | 新增 `--settings PATH`，透传给 `core.main` |
| 测试隔离 | `tests/test_smoke.py` | `TestHumanTaskDispatch` 用 `_write_settings(tmp)`；`TestTokenBench` 传 `--settings`；`TestDelegateGrillCompose` 由 bridge 修复后自然隔离 |
| 隔离自检全量化 | `scripts/check_isolation.py` | 不再维护 8 个类白名单，直接跑 `unittest discover -s tests -q` 前后比对 `memory/` 内容哈希；输出「隔离自检通过（全量测试，memory/ 内容哈希未变）」 |
| 回归测试 | `tests/test_topology.py` | +1：`GrillSession(dir=…)` 覆盖目录生效且不落 root/memory/grill → 294 用例 |
| 文档 | `docs/VERIFY.md`、`README.md`、`AGENTS.md`、归档计数 | 294 用例；隔离自检描述改为全量测试；verify 用时 ~60s |

## 证据（真实输出）

- 修复前 A/B：`python -m unittest discover -s tests -q` → usage 819→822、run_metrics 806→809、ledger 1274→1280、
  changed = experience.sqlite3 / knowledge_hits.jsonl / transcripts/bus.jsonl；逐类定位出 3 个泄漏类：
  `TestHumanTaskDispatch`、`TestTokenBench`、`TestDelegateGrillCompose`；
- 修复后：`python scripts/check_isolation.py` → `隔离自检通过（全量测试，memory/ 内容哈希未变）`；
  连续跑 check_isolation / discover / check_docs / 插件冒烟 后计数保持 `{experiences:58, usage_events:825, run_metrics:812}`、ledger 1286 不变；
- `bash scripts/verify.sh` → 4/4 全绿：`Ran 294 tests … OK`、插件 56、文档 46 文件、技能 22+15、隔离自检全量通过。

## 未做 / 未验证 / 风险

- **F2 台账清理未做**：`memory/delegation/` 仍有约 1286 条（1221+ submitted、982 过期、约 1176 条为测试 fixture 名 `部署前确认环境`）；
- **F3 handoff 已更新**（写本归档后通过 `moss_brain.py handoff --write` 写入当前进度）；
- F4 `TRY/`、`CHECKUP/` 仍为未跟踪；F5 ResourceWarning、F6 eye-memory 无 overall 未动（info 级）；
- 全量 discover 现在在 verify 里跑 3 次（step1 / check_docs / check_isolation），verify 用时从 ~40s 升到 ~60s；
- `--settings` 的 `_memory_dir()` 用了 env var 方式，若外部显式设置了 `MOSS_MEMORY_DIR`，env 优先（符合既有 knowledge 解析优先级）。

## 下一步与入口

- 入口：`python scripts/check_isolation.py`；`python -m core.main --settings <tmp settings> ...`；
- 剩余：清理台账测试垃圾（F2）；处置 TRY/CHECKUP。
