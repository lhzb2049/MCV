# MOSS 体系体检任务（Owner: lead）

## 背景

Owner（lead）要对 `D:\MOSS-Lite` 当前的 MOSS 体系做一次**全量体检**，确认各部件是否健康、
有哪些异常或风险。你是**执行者**，按下面要求跑完检查并交付报告；发现问题只记录、不修复。

## 交付物（只允许写入 `D:\MOSS-Lite\CHECKUP\` 目录）

1. `CHECKUP/report.md`：人读报告，固定四段：
   - `## 结论`：`overall`（pass / warn / fail）+ 一句话 + 最值得注意的 3 条
   - `## 逐项结果`：表格（检查项 / 状态 pass|warn|fail|skip / 关键证据）
   - `## 异常与风险`：每条含现象、证据（命令或文件路径）、级别（info|warn|alert）
   - `## 未验证`：没跑的、没拿到的
2. `CHECKUP/report.json`：机读结果，schema `moss-checkup-v1`：

```json
{
  "schema": "moss-checkup-v1",
  "ts": "<ISO8601>",
  "overall": "pass|warn|fail",
  "checks": [
    {"id": "<检查项 id>", "status": "pass|warn|fail|skip", "evidence": "<关键输出摘录>", "detail": "<说明>"}
  ],
  "findings": [
    {"level": "info|warn|alert", "title": "<现象>", "evidence": "<命令或路径>"}
  ]
}
```

`checks` 必须覆盖下面 7 个 id，一个都不能少（做不了就写 `skip` 并说明原因）。

## 必须检查的 7 项

| id | 检查项 | 怎么做 |
| --- | --- | --- |
| `verify` | 全量门禁 | `bash scripts/verify.sh`；记录关键输出：用例数 + OK/FAILED、插件冒烟是否全过、文档/技能检查是否通过、隔离自检是否通过 |
| `docs_skills` | 文档与技能一致性 | `python scripts/check_docs.py`；`python scripts/check_skills.py`（DSH 技能 + 仓库注册表） |
| `memory_db` | 记忆库健康 | 对 `memory/experience.sqlite3` 做 `PRAGMA integrity_check`，统计 `experiences` / `usage_events` / `run_metrics` 行数（只读打开即可） |
| `eye_snapshots` | 只读观测件 | `python scripts/eye_status.py --out CHECKUP/eye-status.json`；`python scripts/eye_memory.py --out CHECKUP/eye-memory.json`；看 `overall` 与 `anomalies` |
| `ledger_handoff` | 台账与交接 | 调 `moss_delegations(limit=20)` 看最近委派状态；调 `moss_handoff()` 读交接；汇总台账里 `status` 分布（可只读扫描 `memory/delegation/dlg-*.json`） |
| `hygiene` | 工作区卫生 | `git status --porcelain`（除 `CHECKUP/` 外不应有改动）；`git log -1`；统计 `%TEMP%\moss-test-*` 目录数（应 0 或记录实际值） |
| `tools` | MOSS 工具可用性 | 在 dsh 里实际调一次只读工具：`moss_delegations(limit=5)` 与 `moss_handoff()`，记录是否可用、返回是否合理；不可用记 `fail` 或 `skip` |

## 约束（Owner 定的）

1. **只写 `CHECKUP/` 下的文件**；不得修改仓库其它任何文件（`git status` 必须只多出 `CHECKUP/`）。
2. 不提交、不 push、不删文件、不装依赖；不跑会改仓库的命令。
3. 不写密钥/token；不改测试；不把 mock 当真实结论。
4. 发现问题**只记录不修复**（Owner 会另派）。
5. 结论只写事实（附命令与关键输出）；没跑/没拿到的写进 `## 未验证`。
6. 预算：≤ 10 分钟。超了就把已完成的写进报告，未完成标 skip。

## 完成后回复 Owner（lead）

在最终回复里给出：`overall`、3 条最值得注意的发现、`CHECKUP/report.md` 与 `CHECKUP/report.json` 的绝对路径。
