# MCV 人类协议（HUMAN_PROTOCOL）

> 目标：让人类做高价值输入，不做审批机器；让硅基沉淀 SOP 与失败模式，让碳基沉淀品味与变更原因。
> 相关：`contracts/CR-TEMPLATE.md`、`blackboard/STATE.md`、`handoff/T-XXX.json`。

## 1. 反复无常的甲方 → 变更显式化（Change Request）

- 区分**大改**（Goal / DoD / Scope）与**小改进**：大改走 CR，小改进写入偏好库，不打断短任务。
- CR 模板：`contracts/CR-TEMPLATE.md`。字段：`cr_id, task_id, requested_by, change, reason, scope_impact, cost, decision, decided_by, decided_at`。
- 流程：冻结当前工蜂 → 生成新合同版本 / 新 task_id → 保留旧任务与旧合同 → 评估作废门禁 / Token / 时间 → Owner 决定 → 通过才继续。
- 已合并 / 门禁绿的区域进入锁定区；再改走 CR + 宿主 HITL。
- **当前实现**：模板与协议已落地；CR 状态机 / CLI 自动化未做，需 Owner 与宿主 Agent 按模板维护。

## 2. Agent 工作期间无事可做 → 异步事件驱动

- 正常静默；只在里程碑 / 阻塞 / 需裁决时亮灯。
- MCV 的最小异步载体是 `handoff/T-XXX.json`：
  - `python -m mcv handoff` 列出全部；
  - `python -m mcv handoff --task T-XXX --reason ambiguous --ask "..." --option A --option B` 创建；
  - 自动触发：门禁连续失败超过 `retry_limit`（`retry_exceeded`）。
- 人类回答后，主控记录决定并更新合同 / 开新任务；不要把回答塞回旧聊天全文，只留结论。
- **当前实现**：Handoff 创建 / 列出 / 自动超限触发已落地；人类回填的自动消费未接 CLI（由宿主 / 主控处理）。

## 3. 审批机器 → 分层授权与结构化反馈

- 自动放行只读、沙箱草稿、低危；同类低危批量合并；强制人工只留高危 / 红线 / 主观品味。
- 审批卡应给：变更摘要、diff / 源码、sha256、门禁结果、风险影响。
- 拒绝必须带理由 / 选项，回写 lessons / 失败模式 / 偏好库。
- 建议设每日关键审批上限；超限触发合并 / 降噪，不轰炸人类。
- **硬边界**：模型只能 `ask` / `deny`，不能自选 `approve`；非 TTY / 无审批服务 fail-closed；审批与执行由宿主原生 approval 负责，MCV 层不执行外发 / 删除类动作，也没有自批通道。
- **当前实现**：高危审批走宿主；每日审批上限与偏好库统计未自动化。旧 MOSS-Lite 的 `moss_human` 等工具已随旧引擎移除。CR 为**可选**制度：仓库不提供 CR 模板与状态机，需要时由人类自建（见上）。

## 4. 品味与暗知识

- 不可机器判断的偏好（命名、风格、取舍）写进偏好库或 CR 的 reason；不要伪装成硬断言。
- 事实与门禁必须硬：品味可以主观，但“是否通过”只认确定性证据。
- 抽检失败聚类、人工暗知识补充可作为 Handoff 的 `ask`。

## 5. 人机接触面（当前命令）

```bash
python -m mcv --json --root . status               # 看 STATE 与任务摘要
python -m mcv --json --root . status --task T-001  # 看单任务
python -m mcv --json --root . handoff              # 列出待人类裁决的交接包
python -m mcv --json --root . handoff --task T-001 --reason ambiguous --ask "选 A 还是 B？" --option A --option B
```

Windows 可把 `python -m mcv` 换成 `mcv.cmd`；POSIX 用 `bin/mcv`。所有命令输出 JSON（`--json` 还会关闭 TTY 彩蛋）。

## 6. 双向上发 / 隐私

- 硅基：成功 SOP + 失败反例写入 `lessons.jsonl` 脱敏摘要；原始终端日志 / 证据不入库。
- 碳基：CR、偏好、暗知识写入可版本化文档；密钥永远只在环境变量。
- 不提交运行态（`evidence/`、`blackboard/tasks/`、具体 `handoff/T-*.json`、检索证据）。详见 [DESIGN.md](DESIGN.md) 第 7 节。
