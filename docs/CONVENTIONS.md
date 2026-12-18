# 约定与 How-to：机器管事实，人和 agent 管语义

> 这份文档是 `docs/DESIGN.md` §9.1（空转清单）的配套，也是**声明字段机械面的唯一权威清单**：
> **哪些已经变成机械约束、怎么用；哪些注定要人来拍板、该怎么谈。**

## 0. 分界线

| 层 | 谁负责 | 例子 |
| :--- | :--- | :--- |
| **事实层** | 机器（确定性、可复现） | 引用指向的文件是否存在、门禁是否绿、路径是否越界、检索是否带出处 |
| **语义层** | 人 + agent（协商） | 「这个任务做完算不算完成」「高危到什么程度」「这条经验能不能毕业」 |

机器不该替人做语义判断。所以本轮的补全是：**给语义字段补上事实层校验，把语义层留给协商**，
而不是把「怎么写、写多细」写死成模板。

## 1. 语义字段的机械面

| 字段 | 现在的机械面 | 不归机器管的部分 |
| :--- | :--- | :--- |
| `deliverable` | 声明里点名的产物路径会被核对存在性 | 「做到什么程度算交付」 |
| `read_scope` | 声明的路径 / glob 会被核对存在性（缺失写进 `read_scope_missing`） | 「读哪些上下文才够」 |
| `constraints` | 非空时给出 `risk_hints` 提醒逐条对照 | 「约束怎么措辞、冲突时谁让步」 |
| `risk_notes` | 非空时提醒走宿主 approval、可用 `handoff --reason high_risk` | 「什么算高危」 |
| `context_refs` | **并入检索查询**（`retrieve --task` 自动扩展 query） | 「该取材什么」 |
| `retrieval.require_citations` | 命中必须带 `citation`；**事实里引用的路径必须真实存在**，否则拒绝提升事实 | 「该不该引用、引用到什么粒度」 |
| `retrieval.max_retrieval_rounds` | **限制检索分层推进**（internal=1 / skills=2 / external=3），超出的层被跳过并写进 `rounds.skipped` | 「该查几层」 |

对应实现：`mcv/claims.py`（核对与提示）、`mcv/retrieval/retrieve.py`（轮次与引用）、
`mcv/board.py`（事实提升时的引用校验）、`mcv/warden.py`（read_scope 与风险提示）。

## 2. How-to：几条常用路径

### 2.1 写一条能被检索到的事实

```powershell
# 事实里点名的文件要真实存在，否则 promote-fact 拒绝（fact_rejected，exit 2）
python -m mcv --json --root <root> promote-fact --task T-005 --text "见 docs/DESIGN.md §9.1" `
  --evidence evidence/T-005-20260101-000000.json --gate-exit 0
```

没有引用的事实仍然允许入库（事实条目里 `citations.cited` 为空）；
**引用了却不存在的路径**会被拒绝——这是防伪造引用，不是逼你写引用。

### 2.2 让检索带上合同的取材关键词

```powershell
# context_refs 会自动并入查询；max_retrieval_rounds 会限制分层推进
python -m mcv --json --root <root> retrieve --task T-005 --scope all "空输入"
```

返回里会看到 `query_expanded_with`（并入了哪些词）、`rounds`（上限 / 实际用了几层 / 跳过了哪层）、
`citations`（是否要求引用、有多少条命中没有出处）。

### 2.3 让 `lessons.jsonl` 不再永远是空

```powershell
# 机器挖候选（只读，不写盘）
python -m mcv --json --root <root> lesson suggest --limit 10
# 人 / agent 确认措辞后落库
python -m mcv --json --root <root> lesson add --gate "python scripts/verify.py" `
  --result fail --cause "候选里的失败原因" --fix "候选里的修复动作" --scope "verify"
```

分工：**机器负责从门禁证据里挖候选，人和 agent 负责判断这句话值不值得写进基因库。**

### 2.4 让 `toolbox/INDEX.md` 不再永远是空

```powershell
# 看毕业候选与阈值（只读）
python -m mcv --json --root <root> toolbox candidates
# 拍板后落库（同名则替换）
python -m mcv --json --root <root> toolbox graduate --name "verify-green" `
  --summary "改完先跑 verify.py" --entry "python scripts/verify.py"
```

默认阈值：出现次数 ≥ 3、通过率 ≥ 0.6、必须带修复动作（见 `mcv/toolbox.py` 的 `THRESHOLDS`）。
阈值只是默认值，**毕业与否仍然是协商出来的**——机器只负责把证据摆到桌面上。

### 2.5 什么时候该叫人类

| 场景 | 动作 |
| :--- | :--- |
| 门禁连续失败超过 `retry_limit` | 自动生成 `handoff/T-XXX.json`（`retry_exceeded`），不用手动 |
| 需求本身有两条路都成立 | `mcv handoff --reason ambiguous --ask "选 A 还是 B？" --option A --option B` |
| 合同写了 `risk_notes` 且动作不可逆 | 先走宿主 approval；确实需要人类拍板时 `mcv handoff --reason high_risk` |
| 约束之间冲突 | `mcv handoff --reason ambiguous`，别自己放宽约束 |

## 3. 与宿主记忆能力的对接（约定，不是硬接线）

MCV 只保证自己的 `lessons.jsonl` / `toolbox/INDEX.md` 是**可追溯、可回读、可毕业**；
记忆放在哪、怎么同步，由宿主决定。约定如下：

| 宿主能力 | 约定用法 | 本机（2026-12-18）实测状态 |
| :--- | :--- | :--- |
| MisakaNet（社区失败记忆库，MCP） | **可选外部源**：宿主装了它就多一路查询；MCV 自带等价机制（本地可离线、证据阶梯 + intake），见 `docs/MEMORY.md` | ⚠️ 只查到资料与安装方式，**未接入验证**（需宿主装 `misakanet` 插件） |
| MisakaNet 教训 CLI（`moss_brain.py knowledge/recall/remember`） | 若宿主提供该 CLI：`lessons.jsonl` 可作为镜像 / 种子 | ❌ 不在：`D:\MOSS-Lite` 的 scripts 目录里没有它 |
| DSH `moss-collab` skill | 指向旧仓库与已删除的 `moss` 工具，**已过时**，不要再照它的命令跑 | ⚠️ 过时：`D:\.dsh\skills\moss-collab\SKILL.md` 仍写 `D:/MOSS-Lite` 与 `moss(task=…)` |
| DSH 侧记忆落点 | `lessons.jsonl`（基因库）+ DSH 自己的 `token-optimizer-spill` / `storages/dsh-context`（宿主会话记忆） | ✅ 存在，但归宿主所有，MCV 不自动写入 |

**约定**：宿主提供更完整的记忆时，MCV 只负责把「门禁绿的事实 + 候选经验」交出去；
不要在 MCV 里硬接某个宿主的私有存储，也不要在没有该能力时假装有。

## 4. 明确不做的事

* 不自动生成 Handoff：什么时候该打断人类，属于协商范畴；MCV 只在 `retry_exceeded` 这一个确定条件下自动生成。
* 不自动写 `lessons.jsonl` / `toolbox/INDEX.md`：机器出候选，落库要有人点头。
* 不把「写得多详细」写死成模板：`deliverable` / `constraints` 的措辞由人和 agent 商量。
* 不替宿主做高危审批：审批永远在宿主侧。
