# 协作拓扑：Owner / Lead / Sub-lead / Eye

> MOSS 是**可被拉取**的体系：每个部件（委派计划、交接、Eye 快照、台账）只在被调用/被读取时起作用。
> 本文件只定义角色、契约与数据流，**不规定“什么时候该用/该开哪个”**——那由人类判断。

## 角色

| 角色 | 是谁 | 做 | 不做 |
| --- | --- | --- | --- |
| **Owner** | 人类 | 提需求、定优先级、决定拉取哪些部件 | 不直接给 worker 派活 |
| **Lead** | 主会话（一个 DSH 会话） | 汇总需求 → `moss(delegate=true)` 出计划 → 派一级 subagent（Sub-lead）→ 收报告、回填 → 对账 → 向 Owner 汇报 | 不绕过回执；不把 Eye 快照当事实源 |
| **Sub-lead** | Lead 派生的一级 subagent | 把任务再拆成互相独立的小步（可再调 `moss(delegate=true, parent_session=…)` 或直接 `subagent`），汇总后交结构化报告 | 不越级联系 Owner |
| **Eye** | 人类另开的一个只读会话 | 读台账/状态，生成 `memory/eye/status.json`（`moss-eye-v1`），并可在快照里写自己的判断 | 不派任务、不改台账、不改代码、不阻塞 Lead |

## 数据流

```text
Owner ──需求──▶ Lead
                 │ moss(delegate=true) → subagent_plan（会话 dlg-P，steps）
                 ├─派生 Sub-lead（可多个）──▶ Sub-lead 再拆子步
                 │                              │ 汇总成结构化报告
                 │ moss(delegate_session=dlg-P, delegate_results=[...])
                 │      └─ Critic/断言闸门 → 终态（completed/failed）
                 └─阶段边界读 memory/eye/status.json（若存在且未过期）
Eye（另一会话）──只读──▶ 台账 memory/delegation/dlg-*.json ──▶ 写 memory/eye/status.json
```

## 铁律

1. **唯一事实源是 MOSS 台账**（`memory/delegation/dlg-*.json`：status / steps / reports / events）。
   `memory/eye/status.json` 是**派生快照**；与台账冲突时以台账为准。
2. **Eye 只读**：不派单、不回填、不改代码；Lead **不等待** Eye，也不因 Eye 缺席而停。
3. **嵌套委派必须带 `parent_session`**：Sub-lead 若再调 `moss(delegate=true)`，传上一级会话 id，
   否则观察者无法把子会话挂回树上（台账字段 `parent_session`，`moss_delegations` 列表可见）。
4. **预算随层给**：父级给每个 step 的 `budget_tokens` 是上限；超了按 exit 5 中止并交还控制权。
5. **回执状态词表**按 `docs/DSH_INTEGRATION.md` §3.13 归一（ok/done/completed→ok 等）。
6. **快照新鲜度**：Lead 读快照时检查 `now - ts <= 2 × ttl_seconds`；过期按“没有”处理，不追问、不阻塞。

## Eye 快照契约 `moss-eye-v1`

- 路径：`memory/eye/status.json`（运行产物，不入库；原子写）
- 字段：

| 字段 | 含义 |
| --- | --- |
| `schema` | 固定 `moss-eye-v1` |
| `ts` | 生成时间（ISO8601，UTC 或带偏移） |
| `ttl_seconds` | 建议有效期（默认 900） |
| `observer` | 生成者标识（默认 `$DSH_SESSION_ID` 或 `eye`） |
| `overall` | `ok` / `warn` / `alert`（由 anomalies 最高 severity 决定） |
| `window_hours` | 快照只看这个时间窗口内的会话（默认 24） |
| `delegations[]` | `session_id / parent_session / task / status / steps_total / steps_reported / created_at / updated_at / lease_until / stale` |
| `anomalies[]` | `kind / severity / ref / detail`；kind ∈ `status_failed`(alert) `lease_expired`(alert) `session_expired`(alert) `needs_human`(warn) `submitted_stale`(warn) |
| `notes` | Eye 的判断（≤2000 字） |
| `recommendation` | 建议（≤500 字，不是命令） |

- 生成命令（只读台账，只写 `--out`）：

```bash
python scripts/eye_status.py \
  --ledger-dir memory/delegation --out memory/eye/status.json \
  --note "我的判断" --recommendation "建议"
```

## Eye 的第二份快照：记忆与经验摘要 `moss-eye-memory-v1`

- 路径：`memory/eye/memory-digest.json`（只读生成，不动经验库）
- 命令：`python scripts/eye_memory.py --out memory/eye/memory-digest.json --note "<判断>" --recommendation "<建议>"`
- 读取（全部只读）：`memory/experience.sqlite3`（SQLite ro URI）、`memory/delegation/`、`memory/knowledge_hits.jsonl`、`memory/handoff.md`
- 字段：`experiences{total,by_layer,latest,recent[]}`、`usage{events,prompt_tokens,completion_tokens,by_kind,by_status,recent{days,events,prompt_tokens,completion_tokens}}`、`run_metrics{total,by_status}`、`delegations{total,by_status}`、`knowledge{hits_lines,unique_ids,last_at}`、`handoff{exists,bytes,front_matter_blocks,updated_at}`、`anomalies[]`、`notes`、`recommendation`
- 异常 kind：`handoff_missing`、`handoff_duplicate_frontmatter`、`handoff_too_large`、`handoff_stale`、`memory_db_missing`、`memory_db_unreadable`、`memory_db_query_failed`
- Eye 的判断写进 `notes`/`recommendation`；**Lead 决定是否采纳**（例如把可复用经验用 `moss_brain remember` 写回经验库——Eye 自己不写经验库）。

## Eye 会话提示词模板（粘到另开的会话里即可）

```text
你是只读观察者 Eye。不要派任务、不要改台账、不要改经验库、不要改代码。
在 D:\MOSS-Lite 里运行：
  python scripts/eye_status.py --ledger-dir memory/delegation --out memory/eye/status.json --note "<你的判断>" --recommendation "<建议>"
  python scripts/eye_memory.py --out memory/eye/memory-digest.json --note "<关于记忆与经验总结的判断>" --recommendation "<建议>"
按你的节奏重复生成这两份快照即可；overall=alert 或 anomalies 非空时在回复里点出对应条目。
```
