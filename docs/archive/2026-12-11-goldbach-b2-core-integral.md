# (b2) 核心基础证通：`∫₀¹ e(kt)dt = δ_{k0}`（2026-12-11 深夜）

> 目标：判定路线 (b) 的 (b2) `∫₀¹|S|² = ∑|aₙ|²` 是否可行。
> 结论：**可行**。最关键的初等积分已真证，其余全部 API 确认存在，只剩重写工作量（150–250 行）。

## 一、已证通

`D:\goldbach-work\leancheck\B2a.lean`，**exit 0 / 0 error / 0 warning / 0 sorry**：

```lean
noncomputable def e (x : ℝ) : ℂ := Complex.exp (2 * Real.pi * x * Complex.I)

lemma e_int (m : ℤ) : e (m : ℝ) = 1

/-- 核心：`∫₀¹ e(k t) dt = δ_{k0}`。 -/
theorem integral_e_int (k : ℤ) :
    ∫ t in (0:ℝ)..1, e ((k:ℝ) * t) = if k = 0 then 1 else 0
```

证明路线（`k ≠ 0` 分支）：
- 设 `c = 2πik`，则 `e(k t) = exp(c·t)`；
- 原函数 `F t = exp(c t)/c`，`F' t = exp(c t)`（`HasDerivAt.cexp` + `div_const` + `field_simp`）；
- `intervalIntegral.integral_eq_sub_of_hasDerivAt` 给 `∫ = (exp c - 1)/c`；
- `exp(c·1) = exp(k·2πi) = 1`（`Complex.exp_int_mul_two_pi_mul_I`），故为 0。

`k = 0` 分支：被积函数恒等于 1，`integral_const` 给 `(1-0)•1 = 1`。

## 二、技术可行性清单（全部已确认存在）

| 需要的部件 | Mathlib 位置 | 状态 |
|---|---|---|
| `intervalIntegral.integral_finsetSum` | `IntervalIntegral/Basic.lean:785` | ✅ 存在 |
| 逐点恒等 `‖z‖² = (z * conj z).re` | `Complex.mul_conj'`：`z * conj z = ↑‖z‖²` | ✅ 存在 |
| `‖z‖² = normSq z` | `Complex.sq_norm` | ✅ 存在 |
| `∫ (f x).re = (∫ f).re` | `MeasureTheory.integral_re`（`Bochner/ContinuousLinearMap.lean:165`） | ✅ 存在，需经 `intervalIntegral.integral_of_le` 转换 |
| `star (e x) = e (-x)` | `L12_done.lean:83` `star_e` | ✅ 已证 |
| `e x * e y = e (x+y)` | `L12_done.lean:75` `e_add` | ✅ 已证 |
| `∫ e(kt) = δ` | 本文件 `integral_e_int` | ✅ 已证 |

**没有任何缺失的底层能力。** 这与 L3 的 Schur 情况不同（那里是数学上做不到），这里是纯工作量。

## 三、剩余工作（主定理）

目标：
```lean
theorem integral_normSq_poly (N : ℕ) (a : ℕ → ℂ) :
    ∫ t in (0:ℝ)..1, ‖∑ n ∈ Finset.range N, a n * e ((n:ℝ) * t)‖^2
      = ∑ n ∈ Finset.range N, ‖a n‖^2
```

展开路线（已推演，未写）：
1. `‖S t‖² = (S t * conj (S t)).re`（`Complex.mul_conj'`）
2. `S t * conj (S t) = ∑_m ∑_n (a_m · conj(a_n)) · e((m−n)t)`
   （`map_sum` + `sum_mul_sum` + `e_add` + `star_e`）
3. 两次 `intervalIntegral.integral_finsetSum` 交换
4. 每项 `∫ (c · e(kt)) = c · δ_{k0}`（`integral_e_int` + `integral_const_mul`）
5. 只剩 `m = n`：`∑_n a_n conj(a_n) = ∑_n ↑(normSq a_n)`
6. 两端取 `re`（`integral_re`），用 `Complex.sq_norm` 落回 `∑‖a n‖²`

**难点排序**：第 2 步（双重和展开，`Finset` 引理链最啰嗦）> 第 6 步（`re` 与 intervalIntegral 桥接）> 其余机械。
估算 **150–250 行，5–10 轮编译迭代**。

## 四、(b) 路线整体态势

| 子步 | 内容 | 状态 |
|---|---|---|
| (b2) 核心积分 | `∫₀¹e(kt)dt = δ` | ✅ **本轮证通** |
| (b2) 主定理 | `∫₀¹‖S‖² = ∑‖aₙ‖²` | ✅ **已完成** |
| (b1) | `∑_j ∫_{I_j}\|S\|² ≤ ∫₀¹\|S\|²`（区间不交） | 1–2 人日，靠 `farey_intervals_disjoint` |
| (b3) | 误差项汇总（用 `norm_poly_sub_le'`） | 0.5–1 人日 |

**判定：(b2) 无根本障碍，(b) 路线成立。** 但整体仍需 3–6 人日。

## 四之二、主定理证通（同轮完成）

`B2a.lean` 追加后**零 error / 零 warning**，`#print axioms` 只依赖 `propext`/`Classical.choice`/`Quot.sound`：

```lean
theorem integral_mul_conj_self (N : ℕ) (a : ℕ → ℂ) :
    (∫ t in (0:ℝ)..1,
        (∑ n ∈ Finset.range N, a n * e ((n:ℝ) * t)) *
        starRingEnd ℂ (∑ n ∈ Finset.range N, a n * e ((n:ℝ) * t)))
      = ((∑ n ∈ Finset.range N, Complex.normSq (a n)) : ℂ)
```

证明分五步（calc）：
1. `step1`：逐点展开 `S·conj S = ∑_m ∑_n (a_m · conj a_n) · e((m−n)t)`
   （`map_sum` → `Finset.sum_mul` → `Finset.mul_sum` → `map_mul` → `star_e` → `e_add`）
2. 两次 `intervalIntegral.integral_finsetSum` 交换积分与求和
3. `hinner`：内层换序
4. `Finset.sum_eq_single m` 提取对角（非对角项 `∫ e(kt)=0`）
5. 对角项 `a_m · conj a_m = ‖a_m‖²`（`Complex.mul_conj'` + `Complex.sq_norm`）

**踩到的三个坑**：
- `IntervalIntegrable.sum` 给的是函数和 `∑ i, fun t => …`，需 `funext` + `Finset.sum_apply` 转成 `fun t => ∑ i, …`；
- `integral_finsetSum` 的 `μ` 是隐式 metavariable，用 `exact` 比 `rw` 稳；
- 相位 `↑((m:ℤ)−(n:ℤ))` 与 `↑m − ↑n` 是两种形式，`Int.cast_sub` 统一后 `rw` 才匹配。

**性能**：需 `set_option maxHeartbeats 1600000`（默认 200000 不够，elaboration 超时）。

## 四之三、实值收口完成（(b2) 全部收官）

`B2a.lean` 现在三条主定理全绿（零 error / 零 warning），`#print axioms` 均为三条标准公理：

```lean
theorem integral_e_int (k : ℤ) :
    ∫ t in (0:ℝ)..1, e ((k:ℝ) * t) = if k = 0 then 1 else 0

theorem integral_mul_conj_self (N : ℕ) (a : ℕ → ℂ) :
    (∫ t in (0:ℝ)..1, S t * starRingEnd ℂ (S t)) = ((∑ n ∈ range N, Complex.normSq (a n)) : ℂ)

theorem integral_normSq_poly (N : ℕ) (a : ℕ → ℂ) :
    ∫ t in (0:ℝ)..1, ‖∑ n ∈ Finset.range N, a n * e ((n:ℝ) * t)‖^2
      = ∑ n ∈ Finset.range N, ‖a n‖^2
```

### `.re` 过求和的三种通法（都实测 exit 0）

| 方法 | 代码 | 评价 |
|---|---|---|
| **裸 `simp`** | `have hre : (∑ n, ((normSq (a n) : ℝ) : ℂ)).re = ∑ n, normSq (a n) := by simp` | 最短 |
| **显式 hom** | `map_sum Complex.reAddGroupHom`（`Complex.reAddGroupHom : ℂ →+ ℝ` 存在）+ `Complex.coe_reAddGroupHom` | 最稳，不依赖 simp 集合 |
| 归纳 | 对 `range N` 归纳 + `Complex.add_re` | 最笨但可行 |

### 四个已排除的错误方向（别再试）

1. `rw [map_sum]` —— `.re` 是投影，不以函数形式出现，`map_sum` 要求 `f (∑ …)` 且 `f : AddMonoidHomClass`；
2. `rw [← map_sum Complex.ofReal]` —— `Complex.ofReal` 是**函数**不是 hom；本 rev 里环同态叫 **`Complex.ofRealHom`**（`ofRealRingHom` 不存在）；
3. `simp only [map_sum, Complex.ofReal_re]` —— `map_sum` **不是 simp 引理**；
4. `rw [← Complex.ofReal_pow, Complex.ofReal_re]` —— 方向反，`ofReal_pow` 的模式是 `↑(r^n)`，出现形态是 `(↑r)^n`。

### 最关键的坑：顺序

**`simp` 与 `normSq_eq_norm_sq` 不能混在一次 `simp` 里。** 混用会先把 `normSq → ‖·‖²` 移进 cast 内，
得到 `(↑‖a i‖ ^ 2).re`，此时 `ofReal_re` 与 `ofReal_pow` 都匹配不上。
**正确顺序：先 `simp` 只把 `.re` 推入求和（此时项是 `(↑(normSq (a n))).re`），再逐项 `normSq_eq_norm_sq`。**

另一处必需修正：`rw [integral_mul_conj_self]` 之后目标**不是** `(↑(∑ normSq)).re`，
而是 `(∑ n, ↑(normSq (a n))).re`（coercion 被推进了 `Finset.sum`），
所以 `rw [Complex.ofReal_re]` 必然报 `Did not find an occurrence of the pattern (↑?r).re`。
另外 `change` 只进不退，用了 `reCLM` 之后必须 `rw [Complex.reCLM_apply]` 才回到 `.re`。

## 五、未做

- 实值收口 ✅ **已完成**（见第四之三节）；
- (b1)(b3) 未动；
- 未提交平台。

## 六、复现

```bash
cd /d/goldbach-work/leancheck
export PATH="$HOME/.elan/bin:$PATH" LC_ALL=C LANG=C
export LEAN_PATH=$(lake env 2>/dev/null | grep '^LEAN_PATH=' | cut -d= -f2-)
lean B2a.lean      # exit 0, 零 warning
```
