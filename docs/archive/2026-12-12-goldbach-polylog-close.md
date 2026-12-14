# 2026-12-12 · polylog 短窗题收口：判定不可证、交回、留下诊断

## 目标与背景

题：`L-goldbach-polylog-prime-window-majority`（goldbach.tech，2322 分）。
`H = ⌊(1+log₂X)^{3/2}⌋` 的极短窗，要求 75% 的起点 `t ∈ [X,2X)` 满足 `2∑_{p∈(t,t+H]} log p ≥ H`。
承接 2026-12-11 的 large sieve 基建（A/B/C 框架，A 与 C 已证），本轮要回答的是 **B 到底能不能证**。

## 做了什么

1. **b1 接线收口**（`B1a.lean`，298 行，自包含）：区间从居中 `[α−r,α+r]` 改成**右锚定** `[α,α+d]`，
   一步消掉 `α=0` 越界问题——既不需要周期折叠，也不必丢该项，且 `f` 不必周期。
2. **闸门 0**（`probe_gate0.py`）：钉死 `R(H)/(H·logH) → −0.512`（δ=1，只需 1/3）；
   得到闭式 `Vc ≈ X·H·(logX − 2c·logH − 1)`；补上恒等式里被漏掉的**因子 2**。
3. **平台资产盘点**（新的 `asset_recon` 技能）：发现目标仓库已有 53,155 个 `.lean`，
   迁移了 `lixiang90/AnalyticNumberTheory-Lean`（1,126 文件），我们手写的 L1/L2/L3/b1/b2 与之重叠。
4. **B 步判决**（`probe_s32.py` + `agent-S32-复核.md` + `agent-库检索.md` + `agent-情报.md`）：
   8 倍筛法上界代入给 `bad ≤ 28X ≥ X`；即便用真值，16 式收口也只给 0.33–0.35X；
   定量屏障（#9668）显示纯筛/Type I 上限约 1.5% 节省，而需要 ~15%。
5. **收口动作**：`release missing_lemma` 成功；诊断发到 #8819 讨论区；心跳停止。

## 证据（真实输出，区分事实与判断）

**事实（可复现）**

- `probe_s32.py`（X=1e5/5e5/1e6）：坏窗占比 **5.87% / 5.48% / 4.74%**；`Vc/(XH²)` = 0.0826/0.0873/0.0881；
  `∑S/(XH)` = 0.9986/0.9983/1.0001；非对角项 `/(XH²/2)` = 1.080/1.084/1.088。
- Chebyshev(16 式) 用真值给 `0.330/0.349/0.352 X`；8 倍上界给 `28.0X`。
- 12 式闭合点：`Cv=0.60→3.1e7`、`0.627→1.5e8`、`0.65→6.3e8`、`0.70→1.6e10`。
- 仓库：`primePair_eight` 常数 8，证明依赖 `squarefree_weighted_bombieri_vinogradov 3`。
- 两个 `proved` 定理（`KcDeviationWindowPairSieveUpper` / `KcDeviationShortShiftsWindow`）
  证明体为 `exact False.elim (analytic_bump_impossible …)`，假设不可满足 ⇒ 空洞为真。
- `release missing_lemma` → `Unfinished assignment returned to the desk.`（并删除 stub）。
- `verify.sh` 全绿：**285 用例**（原 276 + 新增 `asset_recon` 9 个）。

**判断（非定理）**

- 本题在现有形式化资产下**不可证**：缺 `C(H) < 2 − L/H − ε`（short-shift Fejér pair bound）
  这类带符号结构，属公开问题形状，不是形式化缺口。
- 「75% 弱化」前人未试，但只改变需要的起点比例、不改变 15% 的精度要求。

## 未做 / 未验证 / 风险

- **Gate A（矩恒等式形式化）未做**：纯组合、约 1 周、必成，但只在上述新数学出现后才有接线价值。
- `#9204` 的盘点说 Gallagher 混合均值引理仓库里没有，与实测（`gallagher_L2_interval` 存在）冲突，
  只读条件下**未能裁决**——以代码为准，但这条存疑。
- 平台 discussions 的部分内容（如 #8819 的作者自述「6 claim / 5 release」）无法在本地 checkout 核验。
- 仓库 1,336 个文件含 `False.elim`，其中多少是真空洞**未逐一判定**（抽样显示多数落在 Refute/Cut，属正常用法）。

## 下一步与入口

- **入口**：`D:/goldbach-work/reports/最终结论与发布反馈.md`（收尾文件，含证据链、第三方佐证、评论链接）。
- **重启条件**：出现单 log 绝对窗二阶矩，或有人证出 `C(H) < 2 − L/H − ε`。
- **可复用资产**：`leancheck/B1a.lean`（`farey_b1`，右锚定）、`B2a.lean`（有限 Parseval）、
  `lead-scratch/endgame.lean`（坏窗收口）、4 个 `probe_*.py` 数值脚本。
- **方法论沉淀**：开工前 `asset_recon` 扫目标仓库（AGENTS.md §2 已强制）；引用仓库定理前查假设可满足性；
  外部平台任务先读 discussions。
