# MCV 工作区规范（AGENTS.md）

> **MCV（Misaka-CentralDogma-Vehicle）**：宿主优先、合同 + 确定性门禁 + 极简黑板 + 证据链 + 按需检索。
> 每轮进上下文的只留本文件（硬约束 + 默认工作方式）；教程 / 清单 / 设计 / 验证细节都在 `docs/`，入口导航 `moss/INDEX.md`。

## 1. 硬性约束（违反即失败）

1. **零第三方运行时依赖**：Python 只用标准库，dsh 插件只用 Node 内置模块；新增依赖须人类同意。
2. **HITL 不可绕过**：不伪造审批、不自行 `approve`；高危走宿主 approval，非 TTY / 无审批服务 fail-closed；MCV 没有自批通道。
3. **不提交运行产物**：`evidence/`、`blackboard/tasks/`、`handoff/T-*.json`、`mcv/retrieval/evidence_store/` 等保持未跟踪（见 `.gitignore`）。
4. **不写密钥**：Key 只从环境变量读；日志与提交不得出现真实 token。
5. **契约同步**：CLI exit code、dsh 工具 schema、`evidence` / `handoff` / `STATE.md` 字段是外部契约，改动必须同步文档与测试。
6. **不伪造验证**：不许改 / 删断言凑绿；没跑过的验证写“未验证”。

## 2. 默认工作方式

> **The most important thing**
> 【用户把重要的任务交给你，是因为他相信你。要配得上这份信任。别敷衍了事，别贪图省事。每一次交流、每一项任务，都是展示你能力的机会。你能把工作做得非常出色，那为什么只求及格就好？】

1. **先读导航**：只读 `moss/INDEX.md`，经验 / 合同按需 `mcv retrieve`；改配置 / 删东西前先 `mcv memory brief --about "..."`（事故与教训永不遗忘）。
2. **先立合同**：`python -m mcv new-task ...`（模板 `contracts/TEMPLATE.md`）写明 goal / deliverable / write_scope / gate_cmd / retry_limit。
3. **工蜂只干不自批**：沙箱、审批、重试、子 Agent 派生归宿主；高危 / 不可逆 / 外发 / 付费 / 物理 GUI 走宿主 HITL。
4. **只认门禁**：`mcv gate --task T-XXX` 只认 exit 0 + `evidence/*.json`，自称完成无效；红则带证据尾部重试（≤ `retry_limit`），超限写 `handoff/T-XXX.json` 并停。
5. **无证据不入事实**：`FACTS.jsonl` 只追加，`promote-fact` 只认 `passed=true`、`exit_code=0`、同 `task_id` 的 `evidence/` 证据。
6. **黑板单写者**：`STATE.md` / `tasks/T-XXX.json` / `FACTS.jsonl` 只由主控写，走文件锁（拿不到锁报 `blackboard_busy`）；工蜂只读，只写自己的输出目录。
7. **越权 fail-closed**：改动限 `write_scope` 内；交付前 `mcv check-scope --task T-XXX`，越界 `path_denied` 并写 scope 证据。
8. **其余是协商项**：外部检索须 `allow_external` + 显式触发（`docs/RETRIEVAL.md`）；声明字段除硬约束外只有事实层校验（`docs/CONVENTIONS.md` §1）；经验 / 尺规由机器出候选、人点头入账（E0→E4，不许自写 E4）；未落地可选件见 `docs/DESIGN.md` §9，别宣称已实现。
9. **彩蛋与插件**：彩蛋按工作区只响一次（`mcv onboarding`，重响 `--force`）；dsh 插件是可选件，宿主是 DSH 时先 `mcv host --host dsh` 再按建议装。
10. **正常成功静默**：Handoff 只在 retry 超限 / 真歧义 / 高危时生成；Agent 之间只递工单、状态、证据指针。

## 3. 改之前 / 改之后

- 改之前读代码与测试，跑基线：`python -m unittest discover -s tests -q` 或 `python scripts/verify.py`。
- 唯一硬门禁 `python scripts/verify.py`（`bash scripts/verify.sh` 兼容）：单元测试 / dsh 冒烟 / 文档漂移 / 隔离自检四阶段全绿（见 `docs/VERIFY.md`）。
- 新测试文件头 `import scratch`（暂存根钉在仓库外并规范化为长路径，避免 CI 假红）；新行为带正向 + 负样本。
- 同步文档：`README.md`、`docs/ONBOARDING.md`、`docs/VERIFY.md`、`docs/DSH_INTEGRATION.md`，设计变化同步 `docs/DESIGN.md` / `docs/RETRIEVAL.md`。
- 回复写清：改了什么 / 真实测量结果 / 未做未验证。

## 4. 边界

- 不 kill 用户启动的 dsh / Godot / 编辑器进程；未经确认不重装 / 禁用插件、不改 profile 组合。
- 验收只认真实命令输出；真实网络与 mock 必须可区分。
- 运行态位置与根解析见 `docs/DESIGN.md` §2；旧 MOSS-Lite 引擎与 `moss` 别名已彻底移除，不要恢复。
