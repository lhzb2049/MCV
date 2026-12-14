# 2026-12-11 polylog-prime-window-majority 攻关：结构全通，卡在 large sieve

## 一、任务与黑板

目标题：`L-goldbach-polylog-prime-window-majority`（1997 分，313 字符，`H ≈ (log₂X)^{3/2}`）：

```lean
∃ X₀ : ℕ, 16 ≤ X₀ ∧
  ∀ X H : ℕ, X₀ ≤ X →
    (1 + Nat.log 2 X)^3 ≥ H^2 →
    (1 + Nat.log 2 X)^3 < (H+1)^2 →
    let W := (Finset.Ico X (2*X)).filter (fun t =>
      (H : ℝ) ≤ 2 * ∑ p ∈ (Finset.Ioc t (t+H)).filter Nat.Prime, Real.log (p : ℝ))
    3*X ≤ 4*W.card
```

**黑板已挂载**（断点重续）：`memory/delegation/dlg-20261211-130004-3a6af3.json`，
`status=working`，24h 租约，`Delegation.ledger('.')` 可直接读出。
里面记录了命题原文、元信息、7 个步骤的状态、三条否决理由与下一步。

## 二、这一轮真实证通了什么（可复用资产）

子 agent 产出、**经主会话独立复编译确认 exit=0**：

| 定理 | 文件 | 内容 |
| --- | --- | --- |
| `sum_window_swap` | `S12_attempt.lean:15` | 把 `∑_t ∑_p` 换成 `∑_p · coverCount`，越界项用 `if` 熄灭，`Finset.sum_comm` 换序 |
| `coverCount_eq_H` | `S12_attempt.lean:60` | 覆盖数恰为 `H`；关键是 `Nat.card_Ico`（不是 `Finset.card_Ico`） |
| `theta_eventually_ge` | `S12_attempt.lean:78` | 由 `Chebyshev.tendsto_theta_div_atTop` 得 `θ(x) ≥ (1−ε)x` |
| `sum_window_main_reduction` | `S12_attempt.lean:98` | 在 `H ≤ X` 与 `∑_{p∈(X+H,2X]} log p ≥ X/2` 下收口到均值主项 |

另有 `S3_attempt.lean`（exit=0）：`raw_second_moment_ge`、`refutes_sum_sq_upper`。

骨架两份（均编译通过）：
- `PolySkeleton.lean` — 路线 A，6 洞（`coverCount_eq_H` 已填）
- `PolySkeletonB.lean` — 路线 B，4 洞

还有两个**已定位、可做**的阻塞（未做完）：
1. `Nat.log 2 X ≤ C·X^{2/3}`（指数压制多项式）——Mathlib 只有 `Nat.log_lt_self` 线性界，需自证；
2. `θ(2X) − θ(X+H)` 的 `ℕ` 和桥接——素材齐（`theta_eq_sum_primesLE_log`、`primesLE_eq_filter_Ioc_zero`、`primesLE_mono`），需 `sum_sdiff` + `Ioc` 差集。

## 三、子 agent 抓到我一个实错

我骨架里写的

```lean
∑ t ∈ Ico X (2X), (windowLogSum t H)^2 ≤ C * X * H * Real.log X
```

**作为陈述是假的**——漏了「减均值」。量级拆分：

```
对角项 ≈ X·H·logX      （已把右端预算用满）
交叉项 ≈ X·H²·(1/2)
合计   ≈ X·H²          比值 H/logX ≈ √(log₂X) → ∞
```

数值（真素数筛，X=10⁶，H=96）：`∑S² = 1.00e10 ≈ X·H² = 9.22e9`，而 `X·H·logX = 1.33e9`，比值 **7.55** 且随 X 增大。

正确形式是**居中版** `∑(S_t − H)² ≤ C·X·H·logX`。这也是「子 agent 注意到我没注意的东西」的实证。

## 四、两条路线为什么都不行（精确阈值）

### 路线 A（二阶矩 + 单侧矩）— 否于 BT 上界不足

需要 `S(t) ≤ (1+ε)H` 的逐点上界；Brun–Titchmarsh 只给 `π(t+H)−π(t) ≤ (2+o(1))H/log H`，
代入 `S ≤ log(2X)·π_upper = 2H·logX/(1.5 loglogX)`，比 `(1+ε)H` 松了 `logX/loglogX` 个量级。
另一支「坏窗口成簇」撞 Maier 现象。

### 路线 B（素数间隙二阶矩）— 否于量级不够 / 缺 large sieve

数值给出干净信号：`Σgap²/(X logX) ≈ 1.68 / 1.73 / 1.75`（X=10⁵/10⁶/10⁷）。

推导：坏窗口 ⟹ 窗内素数 ≤ 3 ⟹ 存在 gap ≥ H/4；每 gap 贡献坏 t ≤ 2g；故

```
#bad ≤ 8·Σgap²/H
```

要求 `#bad ≤ X/4`，得阈值 `Σgap² ≤ X·H/32 = X·(logX)^{3/2}/32`。对照：

| 上界 | 代入结果 | 够否 |
| --- | --- | --- |
| Gallagher `X·logX` | `8CX/√logX` | ✓（需 `√logX ≥ 32C`） |
| `X·log²X` | `8CX·(logX)^{1/2}` → ∞ | ✗ 渐近失败 |
| `X·log³X` | 更差 | ✗ |
| 初等界 `x·maxGap` | `maxGap ≪ x^{0.525}` → `x^{1.525}` | ✗ 差正幂指数 |

**必须拿到 Gallagher 严格版**。而 Gallagher 的证明核心是 **large sieve**（对多模/多区间的 ℓ² 偏差求和）；Mathlib 的 `SelbergSieve.lean` 是**单点计数上界筛**（`#{n ≤ N : (n,P)=1} ≤ mainSum + errSum`），两者是不同工具。

**结论：缺的是 large sieve 整块基础设施，不是几千行实例化。**

## 五、最终判定

| 环节 | 状态 |
| --- | --- |
| 题面 elaboration | ✅ 通过 |
| 换序 / 覆盖数 | ✅ 证通 |
| θ 下界（θ ≥ (1−ε)x） | ✅ 证通 |
| 均值主项（归约形式） | ✅ 证通 |
| 均值主项的两个技术阻塞 | 🟡 已定位，可做（各数百行） |
| **二阶矩（大间隙 / 居中二阶矩）** | ❌ **需 large sieve，Mathlib 无** |

**「除二阶矩外全部结构都已打通」**——这是本轮最硬的结论。它把「这题能不能做」从模糊的「太难了」压缩成「只缺一个具名的基础设施」。

## 六、未做 / 风险

- 两个技术阻塞（`Nat.log` 压制多项式、θ 的 ℕ 和桥接）**未实际写出**，只是定位；
- 路线 B 的「坏窗口 ⟹ gap ≥ H/4」有个边界漏洞：若要塞 3 个素数，两端各留 `H/4` 的无素数段也够，
  此时不存在「窗内」的大 gap（大段可能延伸出窗口）。严格化需要把「gap」换成「无素数段的长度」，
  这个修正**未做**，可能进一步抬高阈值要求；
- `S3_attempt.lean` 的 `refutes_sum_sq_upper` 证伪的是**我自己写错的中间引理**，不是平台命题，
  平台命题实测为真（好窗口 95.56%），不存在可交的证伪；
- 平台 `verified-imports.json` 两个域名 404/502，本地预检链路仍是断的。

## 七、下一步

1. **首选换题**：这题的墙是 large sieve，投进去不划算；
2. 若要坚持：先形式化 large sieve（独立工程，数百到上千行），再回来接 gap 二阶矩；
3. 复用资产：`sum_window_swap` / `coverCount_eq_H` / `theta_eventually_ge` /
   `sum_window_main_reduction` 在其它短区间题里可直接用；
4. 黑板 `dlg-20261211-130004-3a6af3` 保留 `status=working` 直到主动关闭或 24h 过期，
   内含完整断点信息。

## 八、入口

- 黑板：`D:\MOSS-Lite\memory\delegation\dlg-20261211-130004-3a6af3.json`
- 骨架：`D:\goldbach-work\leancheck\PolySkeleton.lean`、`PolySkeletonB.lean`
- 已证代码：`S12_attempt.lean`、`S3_attempt.lean`
- 子 agent 报告：`D:\goldbach-work\reports\agent-s12.md`、`agent-s3.md`
