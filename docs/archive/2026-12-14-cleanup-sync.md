# 2026-12-14 清理测试垃圾 + 有用记忆同步私有仓库

## 目标与背景

体检 + 修复后，`memory/` 里仍堆着大量测试/mock 产物（F2）。Owner 决定：清掉垃圾，把有用记录与
清理后的记忆快照同步进私有仓库（`records/`、`CHECKUP/`、`TRY/`）。

## 做了什么

### 1) 委派台账 1286 → 5（删除 1281 条 mock 垃圾）

| 删除组 | 条数 |
| --- | --- |
| `部署前确认环境`（mock，TestHumanTaskDispatch 历史泄漏） | 1182 |
| `获取本地系统信息`（mock，插件冒烟/测试；含 `【Grill 已确认】` 变体） | 90（45+45） |
| `审查 dsh-plugin/index.js <uuid>`（mock，tool_smoke 历史泄漏） | 9 |

保留 5 条真实记录（provider host/openai）：
`统计 dsh-plugin …`(completed/host)、3× `这个仓库里有一个回归测试是红的…`(failed/host)、
`哥德巴赫研究台 …`(working/openai)。
删除规则：task 为 `部署前确认环境`，或以 `获取本地系统信息` / `审查 dsh-plugin/index.js ` 开头。

### 2) 经验库清理（`memory/experience.sqlite3`，VACUUM 后 450560 → 65536 字节）

| 表 | 前 | 后 |
| --- | --- | --- |
| experiences | 58 | 9 |
| experience_meta | 58 | 9 |
| usage_events | 825 | 29 |
| run_metrics | 812 | 25 |

删除规则（mock 测试/基准任务）：`查询 MisakaNet 经验里的编码教训%`、`获取本地系统信息并生成一句话健康摘要%`、
`查看 docs/VERIFY.md 的 verify 步骤说明%`、`删除沙箱里的 demo.txt%`、`获取本地系统信息`（精确）、
`获取本地系统信息 <uuid/时间戳>`、`…【Grill 已确认】…`、`审查 dsh-plugin/index.js <uuid>`。
保留 9 条真实经验（本机系统信息 3、审查 send_email 1、统计 dsh-plugin 1、goldbach_desk 4）；`PRAGMA integrity_check=ok`。
`python scripts/eye_memory.py` 清理后：experiences=9、usage=29、delegations=5、anomalies=0。

### 3) 有用产物入库（私有仓库）

- `CHECKUP/`：保留 `task.md`、`report.md`、`report.json`（体检任务书 + 报告）；删掉日志/eye 快照/`_inspect.py` 等临时件；
- `TRY/`：保留 `task.md`、`done.md`（GUI 派活测试记录）；
- `records/2026-12-14-memory/`（新）：清理后的 `experience.sqlite3`、`handoff.md`、`delegation/`（5 条）与 `README.md`（清理规则）；
- `AGENTS.md` 硬约束 3 补一句：经 Owner 确认的干净快照可放 `records/`；
- `memory/handoff.md` 更新到清理后状态（1.2KB）。

## 证据（真实输出）

- 清理前：ledger 1286；`{experiences:58, meta:58, usage:825, run_metrics:812}`；
- 清理后：ledger 5（96 KB）；`{experiences:9, meta:9, usage:29, run_metrics:25}`；`integrity_check: ok`；
- `python scripts/eye_memory.py` → `experiences=9 usage=29 delegations=5 anomalies=0`；
- `bash scripts/verify.sh` → 4/4 全绿（296 用例；隔离自检通过）；
- CI：待推送后确认（run 49298733341 / 35df9fc 已通过）。

## 未做 / 未验证 / 风险

- `memory/knowledge_hits.jsonl`（401 行，几乎全是测试命中）**未清**；`memory/transcripts/`、`memory/eye/`、`memory/goldbach_stress.json` 等未动；
- 清理是**按任务名模式**判定的（规则见 records/README.md），没有逐条人工核对 reports/review 内容；保留/删除边界是启发式；
- `records/` 是快照：实时 `memory/` 仍在 gitignored 路径继续写入，不会自动同步；
- flaky `test_skill_missing_triggers_meta_and_retries` 仍未定位。

## 下一步与入口

- 记录入口：`records/2026-12-14-memory/README.md`；体检：`CHECKUP/report.md`；归档索引：`docs/archive/INDEX.md`。
