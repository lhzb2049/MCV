# MOSS 体系体检报告

- 仓库：`D:\MOSS-Lite`；HEAD `4928134`（2026-12-14 20:54:57 +08:00）
- 体检时间：2026-12-14 21:07:49 – 21:12 +08:00（约 4 分钟，预算内）
- 执行环境：Windows / Python 3.11.9 / Node v24.20.0；PATH 无 bash，`bash scripts/verify.sh` 经 `D:\Git\bin\bash.exe` 执行同一脚本
- 写入范围：仅 `CHECKUP/`；支撑文件有 `verify.log`、`memory_check.log`、`eye-status.json`、`eye-memory.json` 等

## 结论

**overall: warn** — 全量门禁 293 用例全绿、文档/技能检查通过、只读工具可用，但检查过程自身会写入被 gitignore 的真实 `memory/`，且委派台账大量未回执、交接内容已滞后。

最值得注意的 3 条：

1. **`verify` / `check_docs` 的 unittest 会改写真实 `memory/`**（alert）：运行后 `experience.sqlite3`、`knowledge_hits.jsonl` 的 mtime 与命令日志同一秒变化，最新 usage 行是测试用的 token_bench mock 题面，并新增了与测试 fixture 同名的 `部署前确认环境` 委派台账；隔离自检只覆盖 8 个用例类，因此仍然显示通过。
2. **委派台账 1274 条中 1215 条是 submitted（95.4%）**（warn）：其中 982 条 submitted/working 的租约已过期；1170 条是重复的 mock 任务 `部署前确认环境`。`moss_delegations(limit=20)` 也显示 20/20 未回执。
3. **交接 `memory/handoff.md` 滞后**（warn）：仍写“288 用例 OK / HEAD 干净基线 262 / worktree 有未提交批次”，而当前 verify 是 293 用例 OK、`git diff` 为空、HEAD 已是 `4928134`。

## 逐项结果

| 检查项 | 状态 | 关键证据 |
| --- | --- | --- |
| `verify` | pass | `bash scripts/verify.sh` exit 0（38.7s）：`Ran 293 tests in 15.022s` → `OK`；插件冒烟 56 个 PASS、0 FAIL、`all plugin smoke checks passed`；`文档检查通过（46 个文件，测试数量 293，主测试 256）`；`技能自检通过（22 个技能…）`；`仓库技能自检通过（15 个…）`；`隔离自检通过（8 个用例类，memory/ 内容哈希未变）`；`临时目录自清：moss-test-* 0 -> 0`；`✅ 全部通过`（`CHECKUP/verify.log`） |
| `docs_skills` | pass | `python scripts/check_docs.py` exit 0 → `文档检查通过（46 个文件，测试数量 293，主测试 256）`；`python scripts/check_skills.py` exit 0 → `技能自检通过（22 个技能：frontmatter / 命名 / 体积 / 占位符）` + `仓库技能自检通过（15 个：注册表/文件/import/入口/字段）`（`CHECKUP/docs_check.log`、`CHECKUP/skills_check.log`） |
| `memory_db` | pass | 只读 URI 打开 `memory/experience.sqlite3`：`PRAGMA integrity_check` → `ok`，`quick_check` → `ok`；行数 `experiences=58`、`usage_events=819`、`run_metrics=806`（与 eye-memory 快照一致；`CHECKUP/memory_check.log`） |
| `eye_snapshots` | pass | `python scripts/eye_status.py --out CHECKUP/eye-status.json` exit 0 → `overall=ok`、`anomalies=[]`（`schema=moss-eye-v1`，`window_hours=24`，窗口内 `delegations=234`）；`python scripts/eye_memory.py --out CHECKUP/eye-memory.json` exit 0 → `anomalies=[]`、`experiences=58`、`usage.events=819`、`run_metrics.total=806`、`delegations.total=1274`、`handoff.bytes=1514`。注：eye-memory JSON 无顶层 `overall` 字段 |
| `ledger_handoff` | warn | 只读扫描 `memory/delegation/dlg-*.json` 共 1274 个（坏文件 0）：`submitted=1215`、`completed=55`、`failed=3`、`working=1`；submitted/working 中 `lease_until` 已过期 982 条；`部署前确认环境` 任务 1170 条。`moss_delegations(limit=20)` 头部“委派 20 条，未回执 20 条”。`moss_handoff()` 返回 1514 B 的 L1 交接，但内容滞后（见 F3） |
| `hygiene` | warn | `git status --porcelain` → `?? CHECKUP/` + `?? TRY/`；`git diff --stat` 为空；`git log -1` → `4928134 2026-12-14T20:54:57+08:00 refactor(process): 流程简化——AGENTS/技能/拓扑瘦身，归档交接改按需拉取`；`%TEMP%\moss-test-*` 目录数 0（本进程 TEMP 与用户 TEMP 均为 0）。`TRY/` 为检查前已存在（21:03–21:05，早于 21:07:49 开始），见 F4。另：gitignored `memory/` 在检查期间被 verify/check_docs 改写，见 F1 |
| `tools` | pass | 在 dsh 中实际调用：`moss_delegations(limit=5)` → “委派 5 条，未回执 5 条”，列出 `dlg-20261214-131000-1794dd` 等 5 条 submitted；`moss_delegations(limit=20)` → “委派 20 条，未回执 20 条”（文本只展示了前 10 行）；`moss_handoff()` → 返回带“进度 / 下一步 / 卡点”的交接正文。两个只读工具均可用、limit 生效、返回可解析 |

补充：`verify` 的单元测试输出中有 1 条 `ResourceWarning: unclosed file`（`CHECKUP/verify.log`，见 F5）。

## 异常与风险

### F1 `verify` / `check_docs` 的 unittest 会改写真实 `memory/`，隔离自检只覆盖 8 个用例类
- 级别：alert
- 现象：跑完 `bash scripts/verify.sh` 与 `python scripts/check_docs.py` 后，gitignored 的 `memory/experience.sqlite3` 与 `memory/knowledge_hits.jsonl` 在 21:10:07 被改写（与 `CHECKUP/docs_check.log` 同一秒）；`verify` 的运行时段（约 21:09:07–21:09:46）也在 `knowledge_hits.jsonl` 留下 13:09:22、13:09:41 UTC 的新命中。最新 `usage_events` id=817–819（13:10:07Z）的题面是 `scripts/token_bench.py` 的 mock 任务；21:09:35、21:10:00 新增的委派文件任务是 `部署前确认环境`，与 `tests/test_smoke.py` 的 `TestHumanTaskDispatch._delegation()` fixture 一致。隔离自检 `scripts/check_isolation.py` 只在自身 8 个类运行前后做快照，不覆盖这些 unittest 写入，因此仍报“memory/ 内容哈希未变”。
- 证据：`bash scripts/verify.sh`；`python scripts/check_docs.py`；文件 mtime `CHECKUP/docs_check.log` / `memory/experience.sqlite3` / `memory/knowledge_hits.jsonl` 均为 `2026-12-14 21:10:07`；`CHECKUP/memory_check.log` 的台账扫描与 `usage_events` 最新行；`memory/knowledge_hits.jsonl` 末尾 3 行（13:09:22、13:09:41、13:10:07）。
- 说明：时间关联 + fixture 内容吻合；未做检查前后哈希的 A/B 对照（见“未验证”）。是否清理这些运行产物由 Owner 另派，本次未修复。

### F2 委派台账大量未回执、租约过期、还有同名 mock 任务堆积
- 级别：warn
- 现象：1274 个 `memory/delegation/dlg-*.json` 中 `submitted=1215`、`completed=55`、`failed=3`、`working=1`；submitted/working 中 982 条 `lease_until` 已过期；任务名 `部署前确认环境` 重复 1170 条。`moss_delegations(limit=20)` 返回“未回执 20 条”，列出的全为 submitted；`eye-memory` 的 `knowledge.hits_lines=401`、`unique_ids=8`。eye-status 的窗口内计数 234 与全量 1274 不矛盾（`window_hours=24`）。
- 证据：只读扫描 `memory/delegation/dlg-*.json`（`CHECKUP/memory_check.log`）；`moss_delegations(limit=20)`、`moss_delegations(limit=5)`；`CHECKUP/eye-memory.json`；`CHECKUP/eye-status.json`。

### F3 交接 `memory/handoff.md` 内容滞后于当前仓库状态
- 级别：warn
- 现象：`moss_handoff()` 返回的交接仍写“verify（工作树）：288 用例 OK…HEAD 干净基线 262 用例”“worktree 仍有并行未提交批次”；实际当前 `verify` 是 293 用例 OK、`git diff --stat` 为空、HEAD 为 `4928134`（20:54:57）。文件 1514 B、mtime 20:31:58，早于最新提交；`eye-memory.handoff.updated_at=2026-12-14T12:31:58Z`。
- 证据：`moss_handoff()`；`memory/handoff.md`；`CHECKUP/verify.log`；`git log -1`；`CHECKUP/eye-memory.json`。

### F4 工作区存在检查前遗留的未跟踪 `TRY/` 目录
- 级别：warn
- 现象：`git status --porcelain` 为 `?? CHECKUP/` 与 `?? TRY/` 两项；除本次写入的 `CHECKUP/` 外，`TRY/` 已存在：`TRY/task.md`（mtime 21:03:31）与 `TRY/done.md`（21:05:14），内容为“另一窗口 Agent 的 GUI 派活链路验证”（`TASK-OK` / `42` / UTC 13:05:14Z），早于本体检开始（21:07:49），不是本次检查写入。按 Owner 约束“除 CHECKUP/ 外不应有改动”，记录为卫生项。
- 证据：`git status --porcelain`；`git status --porcelain -uall`；`TRY/task.md`、`TRY/done.md`；文件时间戳。

### F5 verify 单元测试输出 1 条 ResourceWarning
- 级别：info
- 现象：`verify.log` 中 `D:\Python311\Lib\threading.py:986: ResourceWarning: unclosed file <_io.TextIOWrapper name=3 encoding='utf-8'>`，随后 `del self._target, self`；293 用例仍 `OK`。
- 证据：`CHECKUP/verify.log`。

### F6 `eye-memory.json` 没有顶层 `overall` 字段
- 级别：info
- 现象：`scripts/eye_memory.py` 产出的 schema 是 `moss-eye-memory-v1`，顶层键为 `schema, ts, observer, memory_db, experiences, usage, run_metrics, delegations, knowledge, handoff, anomalies, notes, recommendation`，没有 `overall`；`anomalies=[]`。`eye-status.json`（`moss-eye-v1`）有 `overall=ok`、`anomalies=[]`。按任务要求“看 overall 与 anomalies”时，只能对 eye-status 读 overall。
- 证据：`CHECKUP/eye-memory.json`、`CHECKUP/eye-status.json`。

## 未验证

- **未对 F1 做前后哈希 A/B 对照**：未在运行 verify 前保存 `memory/` 的哈希/计数（约束只写 `CHECKUP/`）；F1 为“同秒 mtime + 新增行 + 测试 fixture 内容”的时间关联证据。也未验证检查开始前 `memory/` 的原始计数（当前 58/819/806/1274 含检查期间新增的写入）。
- 未验证 1215 条 submitted 委派的业务原因、是否有仍在运行的真实任务，或是否应清理；未调用任何非只读工具（未续跑、未回填、未清理）。
- 未做真实网络 / 真实模型调用；本次工具返回及 eye 摘要中的 mock 数据不作为真实能力结论。
- 未逐一审阅 1274 个台账文件内容与历史 reports（只做只读扫描状态、任务名、租约过期与坏文件）；`completed/failed` 的原因未验证。
- 未验证 `TRY/` 由哪个窗口/会话创建（只看文件内容与时间戳推断为另一窗口的 GUI 派活测试）。
- 未验证 `eye_status.py` / `eye_memory.py` 内部算法是否漏报；只按它们输出的 `overall` / `anomalies` 记录（两者均未报异常，但 F1 的 memory 写入并不在其异常口径内）。
- 未恢复 / 清理被 unittest 写入的 memory 运行产物（发现问题只记录不修复，且约束不得改 `CHECKUP/` 之外文件）。
- 未跑 `scripts/verify.sh fast`、未跑其它未在任务清单中的检查（如网络、goldbach、依赖等）。
