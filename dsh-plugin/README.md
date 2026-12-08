# MOSS-Lite for dsh

把本地多智能体引擎 `D:\MOSS-Lite` 暴露为 dsh 的原生工具 `moss`。

## 能力

- 主脑拆解任务 → 一次性 Worker 执行 → 技能按需加载（两级上下文）；
- 主动学习：`task` 以「学习 」开头会走 GitHub 寻源，返回简报与候选（`pending`）；再用 `learn_pick=N` 吸收，新技能热加载；
- 一键续跑：`POST /moss-resume` 接收 reports 并复用原会话 provider（数据接口，无 UI 按钮）。
- 台账/交接：`moss_delegations` 查未回执派单，`moss_handoff` 读写 L1 交接（≤4KB）；
- 人类任务：`moss_human` 列 `human_task` 步骤 / 提交人类回填（task_complete / task_blocked），返回 `next` 指引下一步；
- 宿主 LLM：`provider="host"` 经 dsh `ctx.llm` 调用真实 DeepSeek（无需 MOSS_API_KEY），token/缓存命中来自宿主 usage；
- 原生委派：`delegate=true` 先返回 `subagent_plan`，宿主用 `subagent` 工具执行后带 `delegate_results` 续跑，Critic 通过即写记忆；
- 规划前澄清：`grill=true` 先按影响×不确定性问关键问题，再用精炼后的任务执行；`grill_answers="1,2,?,1"` 提供答案，未答项记为默认假设；
- 代码体检：`moss --heal` / `--heal-apply`（CLI）；巡检会把代码健康异常作为发现项；
- WorkBuddy 接管：GUI 任务（如找本地文件）由 mock 后端扫描桌面完成；物理操作需 HITL；失败则挂起 `ecosystem_required: workbuddy`；
- 多 Agent 辩论：Worker/Critic 分歧最多 3 轮；安全分歧不收敛则挂起 `human_arbitration` 并输出双方论点；
- 记忆极速通道：相同/高度相似任务命中历史成功后，跳过 Planner 直接复放技能（0 token）；
- 真实代码审查：`moss(task="审查 dsh-plugin/index.js…")` 只读扫描真实文件并给出重构建议；
- 本机适配审计技能：任务含「磁盘占用 / 依赖 / 文档同步」时自动加载 `disk_audit` / `dependency_audit` / `doc_sync`（全部只读）；
- 高危操作经 dsh approval 服务审批，故障时 fail-closed；
- 成功 SOP 写入本地 SQLite 经验库（去重 + GC + `moss --forget <id>`）；
- Meta-Agent 主动巡检 token 异常 / HITL 频繁拒绝 / 重复任务，并在 trace 中打印优化建议；
- 任务级 token 预算，超限立即中断并把控制权交还 dsh；
- 可选：`provider="openai"` 使用 DeepSeek 兼容适配器，并读取 dsh 当前默认模型。

## 安装

GUI：**Plugins → Add plugin** → 选择本目录。
Agent：`plugin_manager(action="install_bundle", target="D:\MOSS-Lite\dsh-plugin")`。

完整指南见仓库根目录 [`docs/DSH_INTEGRATION.md`](../docs/DSH_INTEGRATION.md)。

## 配置

见 `cordis.patch.yml`（`projectDir` / `python` / `provider` / `budgetTokens` / `hitl` / `timeoutMs` / `maxRecords`）。
