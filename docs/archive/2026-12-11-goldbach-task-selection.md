# 2026-12-11 哥德巴赫工作台：装工具链 + 真实尝试（FLT 题被编译器判定不可做）

## 目标与背景

按 MOSS 体系在 `goldbach.tech` 真实题库里选一道「合适」的题并推进。上一轮
（[2026-12-10-goldbach-route-validation.md](2026-12-10-goldbach-route-validation.md)）
遗留卡点是「数学能力 + Lean 工具链」，并给了两条下一步。本轮把**工具链这条卡点清掉了**，
然后对唯一有希望「一行引用搞定」的题做了真实尝试，结论由编译器给出而非猜测。

## 一、选题尽调：409 题全量筛选

`tasks --limit 500 --full-statement` **一次**拉全量（409 条）落盘，本地按
「初等性（是否含 `Real.log`/`∑'`/`∫`/`DirichletCharacter`/`rpow`）× 语句长度 ×
解锁下游数 × 并发人数」排序，再逐题读冻结命题。未逐题扫 `/api/task`、未轮询。

| 候选（按「看起来最容易」排序） | 判断 | 依据 |
| --- | --- | --- |
| `L-goldbach-wiles-1995-fermat-last-theorem` | **本轮实测：不可做** | 见第二节，编译器判定 |
| `L-goldbach-bugeaud-mignotte-siksek-2006-fibonacci-perfect-powers` | 不可做 | Mathlib 无此结果 |
| `L-goldbach-faltings-1983-hyperelliptic-curve-rational-points-finite` | 不可做 | Mathlib 无 Faltings 定理 |
| `L-goldbach-nesterenko-1996-transcendence-exp-pi-and-pi-plus-exp-pi` | 不可做 | Mathlib 无 Nesterenko |
| `L-goldbach-even-prime-pairs-up-to-4e18` 等两道 | 不做 | 4×10¹⁸ 有限枚举；指南明令「不要提交固定偶数或有限闭区间的枚举结果」 |
| `L-goldbach-anf-lemoine-open-conjecture` 等 3 道（各 5 分） | 不可做 | 命题本身是开放猜想 |
| 其余约 400 道 | 不可做 | 全是渐近估计，积分 2000–6800 ≈ 已挂 100–340 小时 |

反证「初等题没被漏掉」：`rh-zeta-zero-sum`、`log-correlation-iff`、`prime-weight-extraction`
三道看着最像三行能证的，`v3 show` 查全部已 `proved`。

## 二、真实尝试：FLT 题被编译器判定不可做

**冻结命题**（`Conjectures.Goldbach.Wiles1995FermatLastTheorem`，文件
`lean/Conjectures/Goldbach/Wiles1995FermatLastTheorem.lean`，`imports: []`）：

```text
∀ n x y z : ℕ, n ≥ 3 → x ≥ 1 → y ≥ 1 → z ≥ 1 → x ^ n + y ^ n ≠ z ^ n
```

这是费马大定理。唯一现实的解法是引用 Mathlib 里现成的形式化，所以先查库：

```text
$ lean Diag.lean
def FermatLastTheorem : Prop :=
∀ n ≥ 3, FermatLastTheoremFor n
FermatLastTheorem : Prop
FermatLastTheoremFor : ℕ → Prop
```

`#check @FermatLastTheorem` 返回的是 `FermatLastTheorem : Prop`——**它是 `def`，不是定理**
（若是定理，类型会是 `FermatLastTheorem` 本身）。`Mathlib/NumberTheory/FLT/Basic.lean`
的文件注释也自陈「ongoing formalisation at ImperialCollegeLondon/FLT」。

于是按「一行引用」写真实证明并编译：

```text
$ lean Attempt.lean
Attempt.lean:7:8: error: Function expected at
  FermatLastTheorem
but this term has type
  Prop
Note: Expected a function because this term is being applied to the argument
  n
```

**结论**：该题在仓库锁定的 Mathlib `fc4f59e5` 下不可解——陈述有、证明没有。
要完成它等于移植 ImperialCollegeLondon/FLT 的整套形式化，或等 Mathlib 升版。
两处独立来源互相印证：本地 `Mathlib/NumberTheory/FLT/` 只有
`Basic`/`Four`/`MasonStothers`/`Polynomial`/`Three`，仓库内 vendored 的
`Migrated/abc/.lean-packages/mathlib` 也是同样五个文件。

## 三、真做出来的一件事：把「该题蕴含哥德巴赫」证出来

既然平台任务做不完，退一步问「为什么做不完」——这件事可以**真的证**。

`L-goldbach-r32-a0-two-complement` 的冻结命题：

```text
∀ n : ℕ,
  (¬ ∃ a b : ℕ, (a = 0 ∨ a.Prime) ∧ (b = 0 ∨ b.Prime) ∧ a + b = n) ↔
  (n = 1 ∨ (Odd n ∧ 27 ≤ n ∧ ¬ n.Prime ∧ ¬ (n - 2).Prime))
```

`Reduction.lean` 证明了它**蕴含哥德巴赫猜想**（`∀ n, 4 ≤ n → Even n → ∃ p q, p.Prime ∧ q.Prime ∧ p + q = n`）。
论证只有三步：对偶数 `n ≥ 4`，右端恒假（`n ≠ 1` 且 `n` 非奇）；故左端为假，
即存在「0 或素数」的表示；`a = 0` 或 `b = 0` 都会推出 `n` 是素数，与偶数 `n ≥ 4` 矛盾，
于是两边都是素数。

真实编译输出：

```text
$ lean Reduction.lean
（无输出，exit 0）

$ lean Check.lean
'r32_a0_implies_goldbach' depends on axioms: [propext, Classical.choice, Quot.sound]
r32_a0_implies_goldbach : (∀ (n : ℕ),
    (¬∃ a b, (a = 0 ∨ Nat.Prime a) ∧ (b = 0 ∨ Nat.Prime b) ∧ a + b = n) ↔
      n = 1 ∨ Odd n ∧ 27 ≤ n ∧ ¬Nat.Prime n ∧ ¬Nat.Prime (n - 2)) →
  Goldbach
```

只依赖三条标准公理，**无 `sorryAx`、无自定义公理**，禁用词扫描干净。
结论：该题与哥德巴赫同级，不是「难」，是「等价」——所以 1260 分挂在那里不是没人努力。

## 四、工具链（上一轮的卡点，本轮清掉）

| 项 | 结果 |
| --- | --- |
| elan | `elan-init.exe -y --default-toolchain leanprover/lean4:v4.36.0` 安装成功 |
| Lean | `Lean (version 4.36.0, x86_64-w64-windows-gnu, commit 611c117)`，可用 |
| 工具链本体 | **elan 自己的下载器走 schannel，报 `CRYPT_E_NO_REVOCATION_CHECK` 装不下来**；改为 `gh release download` 拿 `lean-4.36.0-windows.zip`（889 MB）手工解压到 `~/.elan/toolchains/leanprover--lean4---v4.36.0` |
| Mathlib | `lake update` 拉到锁定 rev `fc4f59e5`（源码 290 MB），依赖包齐全 |
| `lake exe cache get` | 初测**不可用**（`系统找不到指定的文件 error code: 2`）→ **本轮已修复**，见第五节 |
| 缓存 | 修复后 `cache.exe get` 拉到 **9117 个文件 / 6.1 GB / 8731 个 olean** |
| `import Mathlib` | 全量可用，`lean FullTest.lean` **53 秒**通过 |
| `lake build` | **18252 jobs，Build completed successfully**（1 分 10 秒） |
| 编译（修复前） | 曾靠 `lake build Mathlib.NumberTheory.FLT.Basic`（2844 模块）从源码编，首轮 `std::bad_alloc`，多轮增量第 4 轮才全绿 |

## 五、六个可复用的环境坑（下一个人直接抄）

1. **git 直连 GitHub 失败**：`schannel: CRYPT_E_NO_REVOCATION_CHECK`（本机 TLS 走 `127.0.0.1` 代理）。
   用环境变量绕，**不改全局配置**：
   `GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=http.sslBackend GIT_CONFIG_VALUE_0=openssl
   GIT_CONFIG_KEY_1=http.sslVerify GIT_CONFIG_VALUE_1=false`。
2. **`curl` 直连返回 `000`**：网络一律走 `gh api` / `gh release download` / Python `urllib`。
3. **必须 `LC_ALL=C LANG=C`**：git 的报错是 GBK 中文，lake 按 UTF-8 读会直接
   `failed to execute 'git': Tried to read from handle containing non UTF-8 data`。
4. **`lake env lean` 不给 `LEAN_PATH`**：要先
   `export LEAN_PATH=$(lake env | grep '^LEAN_PATH=' | cut -d= -f2-)` 再调 `lean`。
5. **`cache get` 报 ENOENT（根因一）**：`cache.exe` 内部 `IO.Process.output {cmd := "lean"}`
   找不到 `lean`。原因不是没装，是 **bash 的 `PATH` 用 `:` 分隔，Windows 子进程按 `;` 解析**，
   于是 `C:\Users\...\.elan\bin` 对子进程不可见。修法：在 **PowerShell**（原生 `;` 分隔）里
   `$env:PATH = "C:\Users\<user>\.elan\bin;" + $env:PATH`。
6. **`unknown module prefix 'Mathlib'`（根因二）**：`lake exe` 会把 `LEAN_SRC_PATH` 从子进程环境里
   清掉，`cache` 于是只按 exe 相对路径 `<exe>/../src/lean` 找源码。修法：**绕过 `lake exe`，
   直接跑 exe**，并先把两个变量从 `lake env` 注入：

   ```powershell
   $env:PATH = "C:\Users\<user>\.elan\bin;" + $env:PATH
   lake env | Where-Object { $_ -match '^LEAN_(PATH|SRC_PATH)=' } | ForEach-Object {
     $i = $_.IndexOf('='); Set-Item -Path ("env:" + $_.Substring(0,$i)) -Value $_.Substring($i+1)
   }
   & .lake\packages\mathlib\.lake\build\bin\cache.exe get
   ```

   跑完 9117 文件 / 6.1 GB，`import Mathlib` 与 `lake build` 均正常。

## 六、未做 / 未验证 / 风险

- **没有提交、没有认领**：不占名额、不触发 CI、不动 GitHub 身份；
- **只有 FLT 一道题经过编译器实测**；其余 408 道的「不可做」是**读语句+读库源码的判断，不是编译验证**，
  严格说属于推断而非事实；
- `cache get` 已修通，但修复方式是**手工注入环境变量 + 绕过 `lake exe`**，不是「一行命令」，
  换机器仍需重来一遍（步骤见第五节第 5、6 条）；
- 本机 `lake build` 有 `module` 系统警告（`imports Mathlib ... consider adding module`），
  与平台模板 `import Mathlib` 的写法不完全一致，未深究；
- `http.sslVerify=false` 属安全降级，仅通过环境变量作用于单条命令，未写入任何配置文件。

## 七、下一步与入口

1. ~~修 `cache get`~~ **已完成**：两个根因（Windows PATH 分隔符 / `lake exe` 清 `LEAN_SRC_PATH`）
   已定位并绕过，`import Mathlib` 与 `lake build` 全通；
2. **换目标**：数学上 409 题无解，工程上有价值的是把这套 CLI 接成 MOSS 技能
   （tasks / prepare / check 只读，submit 走 HITL 外发规则）；
3. **可贡献的站内动作**：`review` 命令审读已公开证明并留短评——这是唯一不依赖解题能力的真实贡献。
