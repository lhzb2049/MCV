# 协作拓扑（可被拉取）

> 各部件只在被调用 / 被读取时生效；不规定“什么时候用”——由人决定。

## 角色

| 角色 | 是谁 | 做 | 不做 |
| --- | --- | --- | --- |
| **Owner** | 人类 | 提需求、定优先级、决定拉取什么 | 不直接指挥 worker |
| **Lead** | 主会话 | 汇总 → `moss(delegate=true)` 出计划 → 派 Sub-lead → 收回执、回填 → 汇报 | 不绕过回执；不把快照当事实源 |
| **Sub-lead** | Lead 派生的一级 subagent | 再拆子步（`moss(delegate=true, parent_session=…)` 或直接 `subagent`），汇总回报 | 不越级联系 Owner |
| **Eye** | 另开的只读会话 | 读台账/状态，写 `memory/eye/*.json` 并附判断 | 不派单、不改台账、不改经验库/代码、不阻塞 Lead |

## 四条规矩

1. **唯一事实源 = MOSS 台账**（`memory/delegation/dlg-*.json`）；Eye 快照是派生，冲突以台账为准。
2. **Eye 只读、不阻塞**：Lead 不等待 Eye；快照过期（`now - ts > 2 × ttl_seconds`）按“没有”处理。
3. **嵌套委派带 `parent_session`**（台账字段，`moss_delegations` 可见），观察者据此建树。
4. **预算随层给**：step 的 `budget_tokens` 是上限（超限 exit 5）；回执状态词表按 `docs/DSH_INTEGRATION.md` §3.13 归一。

## 命令

```bash
python scripts/eye_status.py --out memory/eye/status.json --note "<判断>"
python scripts/eye_memory.py --out memory/eye/memory-digest.json --note "<判断>"
```

两份快照的字段与异常 kind 见脚本 docstring / `--help`：
`memory/eye/status.json`（`moss-eye-v1`：delegations / anomalies / overall / notes / recommendation）；
`memory/eye/memory-digest.json`（`moss-eye-memory-v1`：experiences / usage / run_metrics / delegations / knowledge / handoff / anomalies / notes）。

## Eye 会话提示词（粘到另开的会话里）

```text
你是只读观察者 Eye：不派任务、不改台账/经验库/代码。在 D:\MOSS-Lite 运行：
  python scripts/eye_status.py --out memory/eye/status.json --note "<你的判断>"
  python scripts/eye_memory.py --out memory/eye/memory-digest.json --note "<你的判断>"
```
