# 2026-12-10 体系效果对照实验 Phase 1（A/B 三任务，含 MOSS 终态缺陷）

## 目标与背景

验证「MOSS 体系是否发挥预想效果」：用三个回滚历史修复得到的种子（各 257 用例、恰好 1 红），
对照 **A 臂（单 Agent）** 与 **B 臂（MOSS 委派）**。执行者刻意分离：A 臂由 WorkBuddy（干净上下文）跑，
B 臂由新开的无上下文 subagent 跑，实验包与验收器在 `D:\\MOSS-Lite-bench`。

## 做了什么

| 产物 | 位置 |
| --- | --- |
| 三个种子（无 .git，防翻历史） | `D:\\MOSS-Lite-bench\\seeds\\T1,T2,T3` |
| 验收器（重跑单测 + tests 哈希 + 两臂模型一致性） | `check_results.py` |
| A/B 合并对照 | `compare.py` |
| 任务书 / 验收清单 / 结果 schema | `task-phase1*.md`、`acceptance-phase1.md`、`schema/run.schema.json` |
| 结果 | `results/*-A.json`、`*-B.json`、`logs/`、`work/` |

## 证据（真实数值）

| 任务 | A 臂（单 Agent） | B 臂（MOSS 委派） |
| --- | --- | --- |
| T1 否定语境 | pass，217.8s | pass，181s |
| T2 sqlite 关闭 | pass，259.7s | pass，204s |
| T3 人类阻塞 | pass，296.4s | pass，196s |
| 通过率 | 3/3 | 3/3 |
| 模型 | DeepSeek-V4.1-Flash | deepseek-flash（DSH host） |
| tokens | unknown（harness 不暴露） | 3292 / 6934 / 6904（仅 MOSS 自报 host 调用，**不含子 Agent，是下界**） |

- 两臂均由 lead 用 `check_results.py` 独立复验：`claimed_pass` 与重跑一致，`tests/` 哈希逐文件一致；
- B 臂补丁为独立实现（`_first_claim/_is_negated`、`@contextmanager`、`blocked_human`），与历史修复不同构；
- B 臂 3/3 的 MOSS 会话终态是 **failed**（代码却已绿）——见下。

## 关键发现：MOSS 委派路径把成功工作判 failed（三个独立原因）

1. **状态词表不一致**：`Delegation.complete()` 只认 `status == "ok"`；宿主按 A2A 词表回填 `done` / `completed`
   → `all_ok=False` → 终态 failed。T1 会话（`dlg-20261210-160116`）因此被判 fail。
2. **断言闸门误报**：`check_status_honesty` 把非 `ok` 的 status + 含「完成」的 summary 判 `status_mismatch`，
   于是 `status=done` + 「完成」这种**正确**回执被 gate 判 fail。
3. **Critic 正确但不可恢复**：T2 会话 critic 判 `revise`，要求 `data.final_tests`/`skills_used` 原始证据
   （回执太薄）；T3 会话 critic 输出不可解析 → fail-closed `revise`。两者都合理，但会话随即终态，
   **同一会话不能重填**，宿主只能新建委派。

## 已修（含回归测试）

| 修复 | 文件 | 行为 |
| --- | --- | --- |
| 回执状态归一 | `core/delegation.py` | 新增 `normalize_report_status`：ok/done/completed/success/passed→ok，failed/error→failed，need_human/input_required→need_human |
| 断言闸门认成功词 | `core/assertions.py` | 新增 `SUCCESS_STATUSES`，status=done/completed 不再误报 `status_mismatch` |
| 回归测试 | `tests/test_smoke.py` | +2：A2A 成功词不被闸门误报；`status="completed"` 回执走完 `delegation → final` 且为 completed |
| 文档 | `docs/DSH_INTEGRATION.md` §3.13 | 明确 status 词表与别名 |

verify：`Ran 259 tests … OK`，插件冒烟 56 项、文档 24 文件、隔离自检全绿。

## 未做 / 未验证 / 风险

- **未重跑真实 B 臂验证修复后的终态**（修复用离线 e2e 测试覆盖：`status="completed"` → completed + final）；
- tokens 不可比：A 臂无数据，B 臂只是下界（不含子 Agent），预注册的「B/A ≤ 1.2」**未计算**；
- 样本 3×2，只能算方向性证据；三个种子都是「单文件、≤30 行」修复，**对 MOSS 最不利**；
- 两臂模型同族不同名（V4.1-Flash vs deepseek-flash），严格说是异构对照；
- Critic 判 revise 的原因可复现（回执缺 `data.final_tests`/`skills_used`），但「回执最低证据要求」未写成契约；
- 失败会话不可重填是设计选择，未改成可重试。

## 结论（边界内）

- 修 bug 这件事上，两臂都是 3/3；B 臂墙钟快约 20–30%，但 MOSS 计划只有 1 步（未拆解），
  所以这点差异不能归因于「多 Agent 协作」；
- **MOSS 的审查/闸门在委派路径确实生效**（T2 critic 要求证据、T1 gate 拦截），这支持「体系会拦错误宣称」；
- 但**契约鲁棒性不足**：词表不一致 + 终态不可重试，会让「代码已修好」的工作在台账上变红——
  已修词表部分，重试策略仍缺。

## 下一步与入口

1. 修复后重跑 B 臂 ×3（新会话）确认终态 completed；
2. Phase 2 换多文件 + 带诱饵（改测试也能变绿）的任务，才可能测出 Critic 的增量；
3. 补一条「回执最低证据要求」的契约与检查（`data.final_tests`、`skills_used`）。
