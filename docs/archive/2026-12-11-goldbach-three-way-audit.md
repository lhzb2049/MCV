# 2026-12-11 哥德巴赫研究台：三路 agent 交叉复核（123 道，0 可做）

## 一、这次是怎么做的

不再由单个会话下判断，而是拆成三路独立复核 + MOSS 体系参与：

| 路 | 范围 | 数量 | 分工依据 |
| --- | --- | --- | --- |
| A | `L-goldbach-cut-*` 自动拆题 | 42 | 题面短、常数具体，最像"有限可判定" |
| B | 含 `QuadraticAlgebra` / `Zsqrtd` | 15 | 代数环，可能有构造性答案 |
| C | `brief` 双语皆空、非 cut、非代数环 | 66 | 无平台描述，可能是纯技术引理 |

合计 **123 道**（425 道池子里最"像能做"的部分，剩下 302 道含明确渐近量词）。

**MOSS 体系参与**：`goldbach_desk` 技能返回自解释字段（`prereq_ready`/`competitors`/`unlocks` + `field_legend`），
编排层真实跑通一次：

```
provider=openai steps=1 llm_calls=5 tool_calls=1 skills=goldbach_desk elapsed=6.33s
experience: 已写入经验库 id=58
```

只读动作，未报备、未提交。

## 二、三路结论：**0 / 123 可做**

### 路 A：42 道 cut 题，有限可判定 0 道

分类实测 `Counter({'B': 18, 'A': 14, 'C': 9, 'A*': 1})`：
14 道 `x3` 无上界（真渐近）、1 道模数爬到 `X^{3/5}`（需 Siegel–Walfisz）、
18 道截到 `10^12` 但**不是计算题**（1e12 项求和 / 9.7×10⁸ 网格点）、9 道圆法/筛法/零点链。

**核心证据（自己编译的探针，非推断）：**

```lean
-- rev_probe2.lean，编译零错误
Σ_{n≤x+1, n≡a mod q} Λ n ≤ (log 4 + 4) * (x + 1)
```

任务要**双向** `O(√x)` + 主项 `x/φ(q)`，这个天花板只有单向 `O(x)`，**差约 10⁶ 倍**。

四条旁证：
1. `#eval (Λ 12 : ℝ)` → `dependsOnNoncomputable`，`decide`/`native_decide`/`norm_num` 原理上不可用；
2. Mathlib 的 AP-PNT 只有无速率版，`WeakPNT.lean` 自己写着「AP 版 `eventually_exists_prime_mem_Ioc` 未做」；
3. `grep` 全空：`Walfisz`、`Pólya`、`Vinogradov`、`ExplicitFormula`、`zeroFree`、`Bombieri`、`circle method`；
4. 42 条 statement 全部 elaboration 通过（42 `sorry` 警告、零 error）→ 不能靠"题面有错、假设空真"白捡。

最接近的 `#33 0e40b955…`（纯 ψ 型双向不等式），缺零自由区、显式公式、已验证零点表三件，Mathlib 全无。

### 路 B：15 道代数环题，技术引理 0 道

- **A 类 9 道：开放猜想**（qneg11/zneg2/eisenstein/qgold5 的二元与三元形式），
  `brief` 自承「不是论文中的断言」或「尚未被证明的开放猜想」；
- **B 类 6 道：文献已证但不可形式化**（Mitsui 1960、Körner 1961、Hinz 1991）。
  核查 Mathlib：`NumberField/HeckeLFunction.lean` **仅 134 行**（只有 Euler 因子，无零点估计）；
  `SelbergSieve.lean` 406 行仅 ℕ 上 `Λ²` 上界筛；无 Bombieri–Vinogradov、无圆法、无解析类数公式。
  重建这些等于重建半个解析数论库。

**三个实测修正（推翻了我此前的说法）：**

| 我之前的说法 | 实测结果 |
| --- | --- |
| `QuadraticAlgebra` 有 `CommRing`，可直接用 | `IsDomain` **不是**无条件可得，必须显式给 `Fact (¬ IsSquare (discr a b))`（`Int.lean:130`）；四个环的判别式可 `norm_num` 一句话关掉 |
| `Prime → Irreducible` 只需补实例 | 根因是 `[IsCancelMulZero M]`（`Algebra/Prime/Defs.lean:156-159`） |
| `Zsqrtd` 环可直接用 | `Zsqrtd 2/3/-2` 的 `IsDomain` **开箱全部失败**——`Zsqrtd.Nonsquare` 只对 `ℕ` 定义（`Basic.lean:718`），负 d 无实例；真实题面会在 `hp.irreducible` 处断掉 |

**唯一的好消息**（探针 D，`GoldbachCheck/AlgProbe10.lean`，`Build completed successfully`）：
用范数自己搭 `NoZeroDivisors`（**每环 4–6 行**）后，三个 `Zsqrtd` 环上
`Prime` / `irreducible` / `not_isUnit` 全部可用。
**底座可控，卡点纯粹是命题本身的解析内容。**

### 路 C：66 道 brief 空题，技术引理 0 道

先修正口径：`brief` 为 `null` 的 42 道恰好全是被排除的 `cut-*`，
所以"brief 空非 cut 非代数环"实际是 **66 道**，不是 51。

分类：渐近估计 64（双素数型 34 / 元组平移 15 / 加性能量 5 / 指数和弧积分 4 / 显式 GRH 3 / Maier 2 / 单素数 Λ 矩 1）、
开放或真值可疑 2、**技术引理 0**。66 道全以 `by classical exact` 开头。

**根本原因（Lean 级验证）：**

单素数侧 Mathlib 很齐全——
```lean
Nat.isEquivalent_primeCounting                    -- PNT
Chebyshev.tendsto_theta_div_atTop                 -- θ ~ x
Chebyshev.theta_le_log4_mul_x
ArithmeticFunction.vonMangoldt_sum
Nat.tendsto_card_prime_modEq_mul_log_div_atTop    -- AP-PNT
```

双素数侧**完全为零**——
```
grep -ril goldbach Mathlib/  →  只有 NumberTheory/Fermat.lean（Fermat 数互素）
grep "Prime p.*Prime q" NumberTheory  →  无输出
```
没有 Goldbach、孪生、素数元组、Chen 任何一条。L 函数只有 `Re ≥ 1` 与 `Re ≤ 0`，
条带内零点/密度/显式公式全无 → 3 道 GRH 条件题给了假设也做不出。

**一个 Lean 反例**：`pythagorean-shift-mid-edge-overlap`(#48) 的中间不等式不能由子集关系推出——
`mid={0..3}, L={0,1}, R={2,3}` 代入得 `4 ≤ 0`，编译通过。实质仍是"mid 内 p 与 N−p 同时素"的下界。

## 三、两条新线索（本轮唯一可能的价值出口）

### 线索 1：两道疑似假题（证伪同奖）

- `fixed-target-incomplete-fermat-kernel`：需 `∏gcd(m−1,q−1) ≳ N^{5/6}` 的平均**下界**，
  方向与已知 Fermat 伪证人上界相反；
- `ternary-two-channel-polynomial-deconvolution`：`A₀(0)=log3≠0` 时逆系数满足
  `|b_n| ≤ (M/|a₀|)∑|b_j|` 即指数增长，却断言"存在多项式增长 D"。

**注意：是"可疑"，不是"确定假"。** 证伪要构造性反例 + Lean 证明，
且平台禁枚举式证明（守禁 `native_decide`/`bv_decide`/`reduceNat`）。

### 线索 2：一道"数学上可证、形式化成本过高"

`polylog-prime-window-majority`(#39)：数值满足率 **0.967 / 0.966 / 0.984 / 0.946**（阈值 0.75），
很可能为真。路径是均值恰为 H + 短区间 Λ 二阶矩 + Markov。但 Mathlib 无该矩估计，
形式化数千行。**不是开放问题，是工程量问题。**

## 四、数值打靶（纯 Python，仅对无未知常数的题有效）

| 题 | 结果 | 能否否证 |
| --- | --- | --- |
| `fixed-wheel-renewal-gap-drift` | 19993 偶数样本 14 次违反，最后一次 N=5282 | 否（与 `∃N₀` 相容） |
| #52 | 最后违反 N=44 | 否 |
| #53 | 最后违反 N=242 | 否 |
| #48 | N ≤ 1500 零违反 | 否 |
| `ternary-witness-prime-midpoint-insertion` | 违反率 0.61→0.03（N<6000），随 N 下降 | 否（初判恒假已纠正） |

**没有一道能被数值否证或确证**——`∃N₀` 之后的余地足够大。

## 五、结论

**123 道"最像能做"的题，0 道可做。这不是保守估计，是三路独立复核 + Lean 编译证据的一致结论。**

根因不是"题太难"，而是**Mathlib 的双素数侧是空的**：
- PNT、Chebyshev、AP 素数计数都在，可以拿来用；
- Goldbach / 孪生 / 素数元组 / Chen / 圆法 / Selberg 筛（数域版）/ 显式公式 / 零点表，一个都没有。

所以每道题都不是"引用一条定理"，而是"先把那条定理形式化出来"。

## 六、未做 / 风险

- 302 道含明确渐近量词的题**未逐题复核**，只做了统计归类（68% 含 `∃N₀`/`∃C`/`∀ε`）；
- 三路的"不可做"判断混合了 **Lean 编译验证**（A 的天花板、B 的探针 D、C 的反例）与
  **读代码 grep 推断**（如"重建需要半个解析数论库"），后者不是编译证明；
- 两道假题只做了数学推理，**没有 Lean 反例**，不构成证伪；
- `polylog-prime-window-majority` 的"可证"是数学论证 + 数值，**没有形式化尝试**。

## 七、下一步

1. **攻线索 1**：对两道疑似假题做构造性反例搜索。证伪同奖，且反例是有限对象，
   不受"禁枚举"约束（只要反例本身是有限构造并给出闭式验证）；
2. **量化线索 2**：`polylog-prime-window-majority` 先写 200 行骨架，看卡在哪一步——
   如果只缺一个短区间二阶矩估计，值得单独形式化那个估计；
3. **反馈平台**：`verified-imports.json` 在 `www.goldbach.tech` 与 `jenkins-hook.goldbach.tech`
   两个域名上分别 404 / 502，而 `prepare`/`tasks`/`report` 全部正常——
   **本地预检链路是断的**，`submit` 走同一 preflight 同样受影响。

## 八、入口

- 三份 agent 报告：`D:\goldbach-work\reports\agent-cut.md` / `agent-algebra.md` / `agent-rest.md`
- 中间产物：`reports/_sel_full.txt`（66 题全文）、`_table.md`、`numcheck*.py`、
  `leancheck/RevEvidence.lean`、`GoldbachCheck/AlgProbe10.lean`
- 编译辅助：`reports/lcheck.sh`（本机 `lake env lean` 不注入 `LEAN_PATH`，需显式串路径）
