# 2026-12-14 流程简化：把仪式降为按需拉取

## 目标与背景

用户判断：体系里的多数流程对高级模型已是本能，应尽可能简化。本轮删除陈旧分支，并把
「必须做的归档/交接/观测/审计」降级为**按需拉取的可选件**，只保留底线与验收口径。

## 做了什么

| 变更 | 文件 | 前后 |
| --- | --- | --- |
| 工作区规范瘦身 | `AGENTS.md` | 109 行 → 29 行：只保留 6 条硬约束 + 改前/改后（verify 唯一硬门禁）+ 边界；归档/交接/eye/审计改为「可选件（按需拉取）」 |
| 哥德巴赫约束移出 | `docs/GOLDBACH.md`（新） | 原 AGENTS §7 全文移入，AGENTS 只留一行指针 |
| 技能瘦身 | `D:\.dsh\skills\moss-collab\SKILL.md` | 73 行 / 5564 B → 26 行 / 1936 B：去掉模式表、反模式清单、长示例；保留工具入口 + 规则 + 指针 |
| 拓扑文档瘦身 | `docs/COLLAB_TOPOLOGY.md` | 66 行 → 28 行：只留角色表 + 4 条规矩 + 命令 + Eye 提示词 |
| 陈旧分支清理 | git | 删除已并入 main 的 `feat/phase8-hitl-cognitive`、`opt/token-context-trim`、`workbuddy/main-3a332f06`，并移除 WorkBuddy worktree（其 2 个未跟踪文件已备份到 `.collab/workbuddy-backup/`） |

## 证据（真实输出）

- `python scripts/check_skills.py` → 技能自检通过（22 个）+ 仓库技能自检通过（15 个）；
- `python scripts/check_docs.py` → 文档检查通过（45 个文件，测试数量 296，主测试 256）；
- `bash scripts/verify.sh` → 4/4 全绿（见提交前钩子输出）；
- `git branch -a` → 仅剩 `main` 与 `remotes/origin/main`。

## 未做 / 未验证 / 风险

- 技能/拓扑文档瘦身后**未实跑一次完整委派链路**验证新写法可用（只做了 check_skills 形式校验）；
- 未改 MOSS 运行时（`core/`、`moss` 工具默认行为不变）：本轮只简化「流程与指令」，不改代码语义；
- `docs/VERIFY.md`、`docs/DSH_INTEGRATION.md`、`README.md` 未瘦身（属参考文档，按需查）；
- 归档/交接降为可选后，长期任务的信息延续更依赖人/模型的自觉——这是用户明确选择的取舍。

## 下一步与入口

- 入口：`AGENTS.md`（底线）+ `bash scripts/verify.sh`（验收）；细节按需查 `docs/`。
