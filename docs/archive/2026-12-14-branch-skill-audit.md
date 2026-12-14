# 2026-12-14 本地分支与技能检查 + 审计提示词

## 目标与背景

推送后核对未推的本地分支与文档里提到的各项技能；把技能检查从 DSH 技能包扩展到 MOSS 仓库注册表；
并给出一段可复用的只读审计提示词（`docs/AUDIT_PROMPT.md`）。

## 检查结果（事实）

### 本地分支（`git fetch origin` 后）

| 分支 | 领先 main | 落后 main | 并入状态 |
| --- | --- | --- | --- |
| `feat/phase8-hitl-cognitive` (76064bb) | 0 | 13 | 已是 main 祖先 |
| `opt/token-context-trim` (bcd147f) | 0 | 27 | 已是 main 祖先 |
| `workbuddy/main-3a332f06` (9d4f220) | 0 | 33 | 已是 main 祖先 |

- 三个分支都没有 main 没有的提交（`git log main..b` 为空）→ 都是陈旧已并入分支；
- `feat/phase8-hitl-cognitive` 被 WorkBuddy worktree（`C:/Users/Administrator/WorkBuddy/Worktrees/...`）占用，
  该 worktree 里还有 2 个未跟踪文件（postmortem md、sqlite3.bak）；其余两个可直接删；
- 远端只有 `main`；本地 `main` 与 `origin/main` 同步。

### 技能（文档提到的各项）

- DSH 技能包：22 个，`scripts/check_skills.py` 通过（frontmatter/命名/体积/占位符）；
- MOSS 仓库技能：**15 个**（`skills/*.py` ↔ `skills/skill_registry.json` 一一对应，无缺文件/未注册）；
  全部 `import` 成功、`entry`（run）可调用、必需字段齐全（`params` 可为空 `{}` 表示无参技能）；
- 风险与 HITL：high 风险 3 个（`file_ops`/`send_email`/`goldbach_desk`）与 medium 的 `skill_scaffold`、`http_fetch`
  均命中 `agents/HITL_RULES.md`；**`github_explorer` 标 medium 但未出现在 HITL 规则里**（它只做只读网络 GET，
  是否需要规则留给后续判断，本轮只报告）；
- `docs/OUT_OF_SCOPE.md`、`README.md`、`docs/` 提到的技能名均能在注册表找到；`check_docs` 通过（43 文件）。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| 仓库技能自检 | `scripts/check_skills.py` | 新增 `check_repo_skills`：`skill_registry.json` ↔ `skills/*.py` ↔ import ↔ 可调用入口 ↔ 必需字段 ↔ risk 合法性；`--repo` 默认当前目录；输出改为 GBK 安全字符 |
| 测试 | `tests/test_topology.py` | +2：当前仓库 15 个技能自检通过；缺文件/未注册文件被标出 |
| 审计提示词 | `docs/AUDIT_PROMPT.md` | 只读审计：分支 vs 远端、技能检查、仅本地数据、固定四段输出格式 |
| 文档计数 | AGENTS/README/VERIFY 与归档 | 291→293 |

## 证据（真实输出）

- `python scripts/check_skills.py` → `技能自检通过（22 个技能…）` + `仓库技能自检通过（15 个：注册表/文件/import/入口/字段）`；
- `bash scripts/verify.sh` → 4/4 全绿：`Ran 293 tests … OK`、插件冒烟 56 项、`文档检查通过（43 个文件，测试数量 293，主测试 256）`、
  技能 22+15 个、隔离自检通过。

## 未做 / 未验证 / 风险

- 技能检查是**静态的**（注册表/文件/import/入口/字段）；没有逐个**运行**技能（网络类与写类技能未调用）；
- `github_explorer` 的 medium 风险未配 HITL 规则——未改规则，只在检查里保留为观察项；
- 三个陈旧分支未删除（删分支是写操作，且 `feat/phase8-hitl-cognitive` 被 WorkBuddy worktree 占用），只报告；
- 审计提示词未在 real Eye 会话完整跑过（本次是手工按它的步骤执行）。

## 下一步与入口

- 入口：`python scripts/check_skills.py`；提示词：`docs/AUDIT_PROMPT.md`；
- 建议：人决定是否删除 `opt/token-context-trim`、`workbuddy/main-3a332f06` 两个本地分支，及是否处理 WorkBuddy worktree。
