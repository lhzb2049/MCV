# 2026-12-11 哥德巴赫研究台：一次完整的真实尝试（选题 → 报备 → 停在哪）

## 一、执行了什么（按参与者指南的真实流程）

| 步骤 | 命令 | 结果 |
| --- | --- | --- |
| 读指南 | `join-zh.txt` | 拿到完整规则（心跳、静态守卫、提交、申报） |
| 更新 CLI | `gh api` tarball 覆盖 | 本地 `a178a41` → 最新（新增 `flag-hard`） |
| 选题 | `tasks --limit 20` | **423 道可用**，全部 `readiness=ready` |
| 取命题 | `prepare L-goldbach-ant-qneg11-quadrant-binary-conjecture` | 拿到模块名、文件路径、模板、`imports=[]` |
| 报备 | `report <ID>` | `lease_id=25459`，`reported_users=1`，`expires_at=19:53:48` |
| 续约 | `renew-report 25459 --problem goldbach` | 通道正常，`elapsed_seconds=6` |

选题理由：423 道里它题面最短（**191 字符**）、积分最低（129）。
事后看，这个判断是错的——见第四节。

## 二、拿到的冻结命题

```lean
theorem Conjectures.Goldbach.AntQneg11QuadrantBinaryConjecture :
    (by
      classical
      exact ∀ a b : ℤ,
        20 ≤ a → 20 ≤ b →
        ∃ p q : QuadraticAlgebra ℤ (-3) 1,
          Prime p ∧ Prime q ∧
          0 < p.re ∧ 0 < p.im ∧ 0 < q.re ∧ 0 < q.im ∧
          p + q = ⟨a, b⟩) := by
  sorry
```

文件路径 `lean/Conjectures/Goldbach/AntQneg11QuadrantBinaryConjecture.lean`，
模块 `Conjectures.Goldbach.AntQneg11QuadrantBinaryConjecture`。

含义：在 ℤ[(1+√-11)/2]（`QuadraticAlgebra ℤ (-3) 1`，ω² = -3 + ω）里，
每个 a+bω（a,b ≥ 20）都是两个**第一象限素元**之和。

## 三、本地 Lean 实测（不是推断）

工具链：Lean `v4.36.0` + Mathlib 锁 `fc4f59e5`（本机已装，见 task-selection 归档）。

**① 命题合法，能通过编译器：**

```
$ lean Q11Probe.lean
Q11Probe.lean:3:8: warning: declaration uses `sorry`
```

只有 `sorry` 警告，无类型错误 —— 说明 `QuadraticAlgebra`、`Prime`、`.re`/`.im`、
`⟨a, b⟩` 构造在本版 Mathlib 里全部可用。**命题本身没问题，缺的只是证明。**

**② 相关 API 确认存在：**

```
QuadraticAlgebra : (R : Type u_1) → R → R → Type u_1
@QuadraticAlgebra.re : {R} → {a b} → QuadraticAlgebra R a b → R
@QuadraticAlgebra.im : {R} → {a b} → QuadraticAlgebra R a b → R
@QuadraticAlgebra.instCommRing : {R} → {a b} → [CommRing R] → CommRing (QuadraticAlgebra R a b)
```

**③ 一个附带发现**：`Prime p → Irreducible p` 会失败，报
`failed to synthesize instance of type class IsCancelMulZero`。即这个环上
`Prime` 可用，但部分通用引理需要额外的整环实例——写证明时得自己补。

## 四、为什么停在这里（硬证据，不是判断）

### 1. 平台自己标注它是开放猜想

`prepare` 返回的 `brief.zh` 原文：

> 该命题目前属于**尚未被证明的开放猜想**。

`brief.en`：`Not known to be true globally`。
本地穷举只覆盖 `20 ≤ a,b ≤ 239` 的 48,400 个格点，**零反例不等于已证明**。

### 2. 没有可引用的现成结果

- `gap.imports = []` —— 平台不推荐任何社区模块；
- `gap.assumptions = []` —— 无 GRH 之类的条件可用；
- `gap.source = https://arxiv.org/abs/1606.05958`（Knill 2016）。

查原文摘要：Knill 2016 只讨论 **Gaussian、Hurwitz、Octavian、Eisenstein** 四类素数，
**完全没有 ℤ[(1+√-11)/2]**。而且该文本身也是 "We formulate Goldbach type questions"
——**提出问题**，不是证明。所以连"部分情形已证"都借不到。

### 3. 证伪这条路也堵死

证伪需要给出 `∃ a b ≥ 20, ∀ p q, ¬(素元条件)`。障碍有两层：

- **找反例**：20–239 已穷举无零反例，要往更大范围搜；
- **证不可表**：即使搜到候选，也要在 Lean 里证明"所有可能的 p 都不满足"，
  而指南明确禁止「固定偶数或有限闭区间的枚举结果」，且守卫禁
  `native_decide` / `bv_decide` / `reduceNat` / `reduceBool`。
  即**枚举式证伪不被接受**。

### 4. 我的选题判断错在哪

我用「题面最短 + 积分最低」当排序键。这是错的：

- **题面短 ≠ 简单**。191 字符恰恰因为它是干净的标准猜想陈述（`∀ a b ≥ 20, ∃ p q`）；
- **积分低 ≠ 好做**。129 分说明它**刚上架约 6 小时**（1 分起步 + 每 3 分钟 +1），
  不是"没人愿意做"。真正难做的题反而积分高（3600+），因为挂了几天没人拿下。

平台的默认排序是「并发少 → 前置齐备 → 归约进度 → 下游解锁 → 积分」，
**没有"难度"维度**。想找能做的题，得自己按 brief 里的「难度：研究级」筛。

## 五、租约怎么处理的

`lease_id=25459`，`reported_users=1`（全程只有我一人，不挤占他人）。
最后一次续约后**主动停止**，`expires_at=2026-12-11 19:53:48`，
超过 180 秒未续会自动从在线人数移除。

**没有为了刷心跳保底（每小时 +1 分）而虚假续约**——那需要连续 1 小时不间断，
而我判断这题在平台规则内做不完，维持租约只是占位。

## 六、结论

**走完了全流程，卡在能力边界，不是流程边界。**

- 流程侧全部可用：CLI 最新、选题、prepare、report、renew、本地 Lean 编译，一条龙没有阻塞；
- 命题侧：合法、可编译、有明确数学含义；
- 能力侧：它是开放猜想，正向无已知证明，反向受"禁枚举"限制。

这与此前对 423 道的全量筛选结论一致：**这个题库里没有一道是当前会话能攻克的**。
本次是第一次把「走流程」和「做题」分开验证——流程是通的，题是难的。

## 七、下一步（如果要继续）

1. **换选题策略**：按 `brief` 里的「难度：研究级」反向排除，优先找
   `brief` 为空、无 `depends_on`、题面含具体构造的题（这类更可能是技术引理）；
2. **假题路线**：找题面本身写错的（平台有「已证伪题归档」栏目），
   但证伪同样受"禁枚举"约束，需要非枚举的构造性反例；
3. **`flag-hard`**：本次更新的 CLI 新增了这个命令，可给确认无解的题打标记
   （审核通过 +15 分）。但那是"承认做不了"的收益，不是解题。

## 八、入口

- CLI：`D:\goldbach-work\goldbach-proofs-cli\goldbach_cli.py`（已是最新）
- 题库 checkout：`D:\goldbach-work\goldbach-proofs`
- 本地 Lean 工程：`D:\goldbach-work\leancheck`（`import Mathlib` 53 秒可用）
- 本次探针文件：`D:\goldbach-work\leancheck\Q11Probe.lean`
