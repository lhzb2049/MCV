# 2026-12-14 Eye 记忆与经验摘要 + 仓库差异检查

## 目标与背景

上传到私有仓库后核对本地/远端差异；同时把「记忆与经验总结」交给只读观察者 Eye：
不需要它改经验库，只需一份结构化摘要 + 自己的判断（notes/recommendation），由 Lead 决定是否采纳。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| 记忆摘要快照 | `scripts/eye_memory.py` | 只读生成 `memory/eye/memory-digest.json`（schema `moss-eye-memory-v1`）：experiences（总数/分层/最近 N 条 SOP）、usage（事件数/token/kind/status/近 7 天）、run_metrics、delegations（按状态）、knowledge（hits 行数/去重 id）、handoff（字节/front-matter 块数/更新时间）、anomalies、notes、recommendation |
| 交接写入修复 | `core/handoff.py` | 调用方传入的内容若自带 `---` front-matter，写入前剥掉，避免叠成两段（Eye 摘要会报 `handoff_duplicate_frontmatter`）；并清理了现有 `memory/handoff.md` |
| 文档 | `docs/COLLAB_TOPOLOGY.md` | 新增「Eye 的第二份快照」字段/异常 kind/命令；Eye 提示词模板改为同时跑 `eye_status.py` 与 `eye_memory.py`；写明 Eye 不写经验库、Lead 决定采纳 |
| 回归测试 | `tests/test_topology.py` | +3：摘要读库/知识 id 统计、重复 front-matter 被标记、HandoffStore 写入剥掉自带 front-matter |

## 仓库差异检查（事实）

- `git fetch origin` 后本地 `main` 与 `origin/main` 同一提交 `57f68ec`；工作树干净；
- 远端只有 `main`；本地未推分支 3 个：`feat/phase8-hitl-cognitive`(76064bb)、`opt/token-context-trim`(bcd147f)、`workbuddy/main-3a332f06`(9d4f220)；
- 仅在本地、未入库的运行数据约 11 MB（`memory/` 下的 `experience.sqlite3`、`delegation/` 1094 个台账、`handoff.md`、`knowledge_hits.jsonl`、`hitl_audit.jsonl` 等，已被 `.gitignore` 排除）。

## 证据（真实输出）

- `python scripts/eye_memory.py` 首跑：`experiences=58 usage=729 delegations=1094 anomalies=1`
  （异常即 `handoff_duplicate_frontmatter`：`memory/handoff.md` 有 4 条 `---`）；
- 修 `HandoffStore.write` 并清理现有 handoff 后重跑：`anomalies=0`；
- `python -m unittest tests.test_topology -v` → `Ran 6 tests … OK`；
- `bash scripts/verify.sh`：4/4 全绿，`Ran 294 tests`、插件冒烟 56 项、文档 41 文件、技能 22 个、隔离自检通过。

## 未做 / 未验证 / 风险

- **Eye 会话未实跑**：`eye_status.py`/`eye_memory.py` 只验证了脚本与 JSON 契约，真实另开会话的提示词流程未走；
- 摘要只看「量」与异常（handoff 叠 front-matter/缺失/过大/过期），**不评估经验质量**（哪些 SOP 真正可复用仍靠 Eye/Lead 判断）；
- 未推的 3 个本地分支未处理；
- 技能（`moss-collab`）仍未写入拓扑与摘要读取（按用户要求后置）。

## 下一步与入口

- 入口：`python scripts/eye_memory.py --out memory/eye/memory-digest.json`；契约 `docs/COLLAB_TOPOLOGY.md`；
- 下一步：开一次 Eye 会话跑两份脚本，Lead 读 `notes/recommendation` 后决定是否 `moss_brain remember`。
