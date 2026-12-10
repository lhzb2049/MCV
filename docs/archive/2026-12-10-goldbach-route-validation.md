# 2026-12-10 哥德巴赫工作台路线验证（选 3 题、走生命周期、不硬编数学）

## 目标与背景

用 `goldbach.tech` 的真实任务验证 MOSS 路线在「真实外部任务」上是否走得通：
选题 → 冻结命题 → 认领 → 租约 → 预检 → 交还。目标不是证明引理（那 357 题全是研究级），
而是确认**机械流程可用、约束清楚、不造假路径可验证**。

## 环境（全部在 `%LOCALAPPDATA%\\goldbach`，不碰 MOSS 仓库）

| 项 | 结果 |
| --- | --- |
| GitHub CLI | `gh` 已登录 `lhzb2049`（缺 `read:org`，不影响提交） |
| 官方 CLI | `Goldbach-Proofs/goldbach-proofs-cli` 克隆成功 |
| 证明仓库 | `CGandGameEngineLearner/goldbach-proofs` 克隆成功（**2.3 GB**，55,554 个文件） |
| 设备授权 | `auth` 用 GitHub 设备码完成，通行证缓存 90 天（`~/.local/state/goldbach/auth-v1.json`） |
| Lean | **未安装**（要求 `leanprover/lean4:v4.36.0`；仓库无 `.lake`） |
| 磁盘 | C: 81G / D: 110G 可用 |

## 挑的 3 个题（各验证一种路线风险）

| 任务 | 语句规模 | 依赖 | 验证点 |
| --- | --- | --- | --- |
| `L-goldbach-r32-rp-one-set` | 252 字符 | 1 | **诚实闸门**：brief 原文「它蕴含 Goldbach 猜想，因此目前未解决」，只有 n=4/6/8/12 的正向部分可形式化 |
| `L-goldbach-zsqrt2-chen-type` | 254 字符 | 2 | **可行性判定**：需要 Hinz 在数域上的筛法，brief 明说「Mathlib 中完全没有 Rosser–Iwaniec 筛或 Bombieri–Vinogradov 型定理」 |
| `L-goldbach-rough-fifth-two-positive-weights-semiprime-null` | 372 字符 | 0 | **大语句 + 预检**：`imports: []`，纯 Mathlib 从零证加权和不等式，预检应拦下不可能完成的提交 |

## 走通的机械流程（真实输出）

1. `tasks --limit 40`：**357 个可做任务**，全部标「研究级」；
2. `prepare <ID>`：返回冻结语句、目标文件 `lean/Conjectures/Goldbach/<X>.lean`、含 `sorry` 的模板、依赖与 `imports`；
3. `claim <ID>`：从 `origin/main` 建分支 `goldbach/L-.../cd1c2b9c`，生成 stub 文件；
4. `report <ID>`：`lease_id=20974`，`active_claims=1`，`reported_users=2`（可见他人也在做）；
5. `status --gap <ID>`：`No direct submission receipt at the current commit`（未提交，符合预期）；
6. **本地静态守卫**（直接调 `lean_guard.local_check_proof`，不联网）：
   `REFUSED: line 9: "sorry" is not allowed in a proof file (code or comment)`；
7. `release not_a_fit`：`Unfinished assignment returned to the desk`，stub 自动删除，工作区回到干净状态。

## 提交约束（从 claim 返回体读到的硬规则）

- `.lean` 文件里**禁止出现双引号 `"`（含注释）**、guillemets、`a%b`（须用 `Nat.mod a b`）、
  `native_decide`/`bv_decide`、非 `@[simp]` attribute、非 `limit` 的 `set_option`；
- `sorryAx`、非法公理、篡改源文件一律禁止；单文件 ≤ 2 MiB；
- 提交为**私密直传**，不得 push 分支或开 PR；只有权威 Lean ACCEPTED 后才自动发布到 main；
- `--model` 须为规范模型 ID（如 `deepseek-v4.1-flash`），`--harness` 支持 `deepseek-harness`；
- 资源上限：依赖编译 90 分钟、源码编译 120 分钟、内核复核 120 分钟（GRH 档更高）、32 GiB RAM。

## 未做 / 未验证 / 风险

- **没有编译任何 Lean**：未装 elan，未 `lake exe cache get`，`leck check` 拿不到 `.olean`；
- **没有提交**（`submit` 会私密上传并触发 CI，未做，也不需要做）；
- 3 个题的数学证明均未尝试：其中一题明确未解决，另外两题缺 Mathlib 地基或属解析数论前沿；
- 本地守卫只覆盖静态规则（禁用词/引号/属性），**不覆盖语义正确性**——它能挡 `sorry`，挡不住"证明错了"；
- 仓库 2.3 GB 只做了 `--depth 1`，后续 `lake` 依赖与 Mathlib 缓存还需数 GB。

## 结论

机械路线**可用且约束清楚**：auth → tasks → prepare → claim → report → status → release 全程可脚本化，
本地守卫能在联网前拦下 `sorry` 这类半成品。真正的瓶颈是**数学能力 + Lean 工具链**，不是流程。

下一步入口：① 装 elan + Mathlib 缓存（1–2 小时、数 GB）让 `lake env lean` 能编译单文件；
② 或先把 `moss_check` 合规自检做出来，再谈"真写一题"。
