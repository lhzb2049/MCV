# 2026-12-08 token 性价比优化轮（WorkBuddy 自主 + 真实复测）

## 目标与背景

WorkBuddy 按 `task-optimize.md` 自主优化 token 性价比，交付分支
`opt/token-context-trim`（3 个提交）+ 我复核后补的 data 修复与测试（`r2`）。
本轮我做了真实模型复测，结论与它的推算不一致，按实测数据决定合入。

## WorkBuddy 的改动（已合入）

| 提交 | 改动 | 机制 |
| --- | --- | --- |
| `a830e1c` | `core/skill_registry.py` 目录去重 | 目录只发 summary，title 留给详情包（省 492B/次） |
| `c19e1d6` | 续轮历史压缩技能详情包 | 已注入的 params/returns 压成一行提示（省 931B/轮） |
| `c19e1d6` | critic 载荷瘦身（**被我修回**） | 原本隐藏 data，实测导致 critic 判“不可追溯”→ revise/辩论回归 |
| `f3faf00` | 辩论专用精简 prompt | 每轮不再重发完整 Worker/Critic 纪律（省 ~5.6KB/轮） |
| `6b0302a`（我） | 保留 critic 所需 data | 只截断 summary，不隐藏 data |
| `95610db`（我） | 4 条回归测试 | 目录去重、续轮压缩、审查保留 data、辩论精简 |

## 真实复测（关键证据）

同一 `scripts/token_bench.py`、同一 Key（仅环境变量）、单任务预算 40k、**每样本独立 worktree（无 bypass 污染）**：

| 版本 | 样本 | 通过 | prompt | completion | calls |
| --- | --- | --- | --- | --- | --- |
| 基线 `9d4f220` | b1 | 1/3 | 42025 | 5589 | 22 |
| 合入 `95610db` | r2 | 2/3 | 33439 | 3323 | 17 |
| 合入 `95610db` | m1 | 0/3 | 24298 | 5143 | 16 |
| 合入 `95610db` | m2 | 1/3 | 45017 | 12063 | 30 |

- 平均 token：基线 47614 → 合入 41094（**约 -14%**），不是 WorkBuddy 报告里推算的 -31.5%；
- 平均通过：基线 1.0/3 → 合入 1.0/3（三样本 2/0/1），**在噪声内，未证明变好也未证明变坏**；
- 方差极大：同一版本 16–30 次调用、29–57k token，主因是 critic 判 revise 后的辩论/重试。

结论：**按实测合入**（token 有下降、通过率无显著下降、测试与 verify 全绿），
但“token 性价比大幅提升”这个说法不成立——省的是固定前缀，不是失败重试。

## 顺带发现的真问题（未在本轮修）

1. `doc_read` 在基线与合入版本都出现「verdict=pass 但 exit=1」（报告里有非 ok 步骤），属既有行为；
2. `system_info` 偶发 revise 后进 3 轮辩论（10–12 次调用），这是真正的成本大头；
3. 一次 `knowledge` 运行在 `--json` 输出时 `RecursionError`（数据相关，重跑不复现），
   `core/main.py` 的 `--json` 打印缺少对异常结构的兜底。

## 未做 / 未验证 / 风险

- 样本量小（每版本 1–3 次），真实模型方差大；-14% 只能算方向，不算定论。
- 辩论精简 prompt 是行为变更：目前测试覆盖了“用精简 prompt”，但没有真实模型下的
  长期质量对比；若后续 verdict 分布变差，优先回退 `f3faf00`。
- 未处理失败重试/辩论成本——下一轮优化应针对“revise 触发链”，而不是再抠前缀字节。

## 下一步与入口

- 入口：`bash scripts/verify.sh`（199 用例）；`scripts/token_bench.py --label <x>`。
- 建议：给 `system_info` 这类只读任务加“revise 一次即止”的上限，或让 critic 对只读任务降级；
  同时给 `--json` 输出加 `default=str` / 深度兜底。
