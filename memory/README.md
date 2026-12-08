# memory —— 本地经验库与运行期产物

Phase 2 起，经验库使用 Python 内置 `sqlite3`（零第三方依赖），默认路径
`memory/experience.sqlite3`（可在 `config/settings.json → paths.experience_db` 修改）。

| 文件/目录 | 产生者 | 内容 |
| --- | --- | --- |
| `experience.sqlite3` | `MemoryStore` | 成功任务的 SOP（`experiences`）+ 结构化技能调用（`experience_meta`）+ 运行指标（`run_metrics`） |
| `meta_state.json` | `MetaAgent` | 连续失败计数、最近的技能升级记录、巡检冷却时间 |
| `meta_inspection.json` | `MetaAgent.inspect_and_evolve` | 最近一次主动巡检报告（token/HITL/重复任务建议） |
| `learning/latest.json` | `LearningSession` | 最近一次学习简报（候选项目、痛点、Markdown） |
| `health_report.md` | `MetaAgent.heal_code` | 代码健康度报告（语法错误 / 缺失依赖与修复建议） |
| `hitl_audit.jsonl` | `HITLInterceptor` | 每次高危操作的审批记录（操作/参数/规则/结论/来源） |
| `outbox.jsonl` | `send_email`（mock） | 模拟发出的邮件 |
| `transcripts/bus.jsonl` | `MessageBus` | 每次模型调用的完整请求/响应轨迹 |
| `sandbox/` | `file_ops`、生成技能 | 技能 I/O 的沙箱根目录，越界会被拒绝 |

## 查看与清理经验库

```bash
python -m core.main --memory
python -m core.main --memory-search 系统信息
python -m core.main --gc
python -m core.main --forget 3
```

或直接用 sqlite3 客户端：

```sql
SELECT id, task_summary, successful_sop, timestamp FROM experiences ORDER BY id DESC;
```

## 表结构与约定

```sql
CREATE TABLE experiences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_summary TEXT NOT NULL,   -- 任务目标（≤ 400 字）
    successful_sop TEXT NOT NULL, -- 成功 SOP：步骤标题 + 结论（≤ 2000 字）
    timestamp TEXT NOT NULL       -- UTC ISO8601
);
```

- 只有一次运行中**所有 step 都 status=ok** 才会写入；失败只更新 `meta_state.json` 的失败计数。
- **去重更新**：新任务与已有 `task_summary` 归一化后相似度 ≥ `dedupe_threshold`（默认 0.92）时，
  更新旧记录的 SOP 与时间戳，而不是新增一条。
- `recall()` 用 `LIKE ... ESCAPE '\'` 检索，自动转义 `% _ \`，中文额外补 2~4 字滑窗；
  没有命中返回空列表（不会硬塞无关经验）。
- **GC**：`gc_memory(max_records=100)` 先合并相似记录（保留最新），再裁掉超限的最旧记录；
  `Orchestrator` 初始化时静默执行（dsh 插件每次运行也会触发）。
- **精确清理**：`forget(id)`；命令行 `moss --forget <id>`，手动 GC 用 `moss --gc`。
- **运行指标**：每次运行额外写入 `run_metrics(task_summary, total_tokens, steps, hitl_denials, status, timestamp)`；
  `moss --inspect` 与自动巡检据此发现 token 异常、HITL 频繁拒绝与重复任务。
- **极速通道**：`experience_meta(experience_id, payload)` 保存结构化 SOP（步骤 + 实际技能调用参数）；
  新任务与历史相似度 ≥ `memory.bypass.threshold`（默认 0.9）时直接复放，跳过 Planner 与 Critic。
- 这些是运行期产物，默认被 `.gitignore` 忽略；删除后会自动重建空库。

## 替换成别的后端

`MemoryStore` 只暴露 `save_experience / recall / recent / stats`：
换成 PostgreSQL、向量库或远程服务时，保持这 4 个方法签名即可，
`Orchestrator` 与 `MessageBus` 不需要改动。
