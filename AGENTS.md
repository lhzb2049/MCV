# MOSS-Lite 工作区规范（AGENTS.md）

> 只留底线与验收口径；流程细节按需查 `docs/`（可被拉取，不是必填仪式）。

## 1. 硬性约束（违反即失败）

1. **零第三方运行时依赖**：Python 只用标准库；dsh 插件只用 Node 内置模块。新增依赖须人类同意。
2. **HITL 不可绕过**：不伪造审批、不自行选 `approve`；高危操作走 `core/hitl.py` / dsh approval。
3. **不提交运行产物**：`memory/*.sqlite3`、`hitl_audit.jsonl`、`transcripts/`、`delegation/`、`grill/`、`.tmp-tests/` 保持未跟踪；经 Owner 确认的干净快照可放 `records/`（如 `records/2026-12-14-memory/`）。
4. **不写密钥**：Key 只从环境变量读；日志与提交里不得出现真实 token。
5. **契约同步**：exit code、dsh 工具 schema、bridge 事件名是外部契约，改动必须同步文档与测试。
6. **不伪造验证**：不许改/删断言凑绿；没跑过的验证写“未验证”。

## 2. 改之前

- 读相关代码与测试；改动前跑 `bash scripts/verify.sh` 确认基线绿。
- 先查能否复用：`skills/`、`moss_delegations`、`moss_handoff`、`core/memory`、目标项目自身代码（`asset_recon`）。

## 3. 改之后（唯一硬门禁）

```bash
bash scripts/verify.sh          # Python 296 个用例 + 插件冒烟 + 文档/技能 + 隔离自检，必须全绿
```

- 新行为带测试（正向 + 负样本）；文档同步（`README.md`、`docs/VERIFY.md`、`docs/DSH_INTEGRATION.md`）。
- 回复里写：改了什么 / 真实测量结果 / 未做未验证。

## 4. 边界

- 不 kill 用户启动的 dsh / Godot / 编辑器进程；未经确认不重装/禁用插件、不改 profile 组合。
- 大改前先立测试基线；验收只认真实命令输出。
- 真实网络与 mock 可区分；委派状态以 MOSS 台账为唯一事实源，Team 板只做可视化。

## 5. 可选件（按需拉取，不是流程必填）

- 归档：`docs/archive/YYYY-MM-DD-<slug>.md` + `INDEX.md` 一行。
- 交接：`moss_handoff`（≤4KB：进度 / 下一步 / 卡点）。
- 只读观测：`scripts/eye_status.py` / `scripts/eye_memory.py`（见 `docs/COLLAB_TOPOLOGY.md`）。
- 否决登记：`docs/OUT_OF_SCOPE.md`；只读审计提示词：`docs/AUDIT_PROMPT.md`。

## 6. 外部项目（按需）

哥德巴赫研究台约束见 `docs/GOLDBACH.md`。
