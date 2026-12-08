# 2026-12-08 verify 内容级隔离（WorkBuddy 协作复核）

## 目标与背景

与 WorkBuddy 做交叉复核。它按 `task.md` 复跑三项后指出：verify 在「文件数」维度干净，
但 `memory/` 里 5 个文件被真实改写（内容哈希变化），「零副作用」的结论口径不够。
本轮把口径从「文件数」升级到「内容哈希」，并修掉根因。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| 命中埋点可配置 | `core/knowledge.py` | `KnowledgeBase` 的 `hits_path` 支持 `memory_dir` 参数或 `MOSS_MEMORY_DIR`，不再硬编码 `ROOT/memory` |
| 学习目录跟随配置 | `core/dsh_bridge.py` | 抽出 `_memory_base()`；委派与学习会话都取 `settings.paths.memory` |
| 测试隔离 | `tests/test_smoke.py` | `TestMisakaNetKnowledge`（端到端 + 技能直调）、`TestMetaInspection`（改用 mini repo）、`TestCodeHealth`（heal 用临时 `REPO_ROOT`）、`--knowledge` CLI 命中埋点均指向临时目录 |
| 隔离自检 | `scripts/check_isolation.py`、`scripts/verify.sh` | verify 新增第 4 步：跑 8 个历史污染类，比对 `memory/` 内容哈希，变了就红 |
| 文档纠偏 | `docs/VERIFY.md`、`docs/SKILLS_IMPORT.md` | 预期输出改成真实中文输出、改成 4 步；「五个技能」改为「本批 5 个技能」 |

## 证据（真实命令输出）

- 修复前（WorkBuddy 报告 + 我复现）：`experience.sqlite3`、`knowledge_hits.jsonl`、
  `meta_inspection.json`、`learning/latest.json`、`health_report.md` 被改写；
  `knowledge_hits.jsonl` +881 B。
- 修复后：`python -m unittest discover -s tests` 前后 `memory/` 内容哈希
  **changed=0 / added=0 / removed=0**；完整 `bash scripts/verify.sh` 前后同样为 0。
- 新自检：`python scripts/check_isolation.py` → 「隔离自检通过（8 个用例类，memory/ 内容哈希未变）」。
- 计数：`Ran 192 tests ... OK`；文档检查「测试数量 192，主测试 183」。

## 未做 / 未验证 / 风险

- `check_isolation.py` 的类清单是手工维护的：新增端到端用例如果又走默认路径，需要手动加进去。
- 直接 `Orchestrator()`（不传 `settings_path`）仍按仓库默认 `memory/` 写，这是产品行为，不是 bug；
  自定义 `paths.memory` 的场景已由 `MOSS_MEMORY_DIR`/桥的 settings 覆盖，但技能侧（如 `misakanet_lessons`）
  仍依赖默认构造，未做全链路注入。
- WorkBuddy 报告的测试 socket `ResourceWarning` 未处理（整洁度问题，不影响结论）。
- 结构项（巨型 `main()`、测试单文件、LICENSE/lint）仍未动。

## 下一步与入口

- 入口：`bash scripts/verify.sh`（4 步）；`docs/VERIFY.md` 已同步。
- 下一步：把第 4 步的类清单做成「自动发现」（扫描测试里 `Orchestrator(` 无 settings 的用例）。
