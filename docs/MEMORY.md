# 教训总结机制 与 记忆机制

> 这两套机制是从**外部成熟方案里抽出来的、独立实现**的（零第三方依赖、零宿主硬接线）：
> 借鉴 MisakaNet 的**教训总结 / 证据阶梯**，借鉴 dsh-brain-framework 的**记忆模型**。
> 抽出来是为了让 MCV 自己就有「失败记忆」与「会话记忆」，而不是把重引擎整个搬回来。

## 1. 两套机制的分工

| | 教训总结机制 | 记忆机制 |
| :--- | :--- | :--- |
| 存什么 | **跨任务复用**的失败教训（SOP / 反例） | **本工作区**的事件流（发生了什么） |
| 存哪 | `lessons.jsonl`（基因库，跟 Git 走） | `memory/events.jsonl`（运行态，不入库） |
| 唯一真相 | 只追加的条目流 | 只追加的事件流（事实 / 程序是派生视图） |
| 谁写 | 人 / agent 拍板写入 | agent 或人随手 `remember` |
| 检索 | `mcv lesson search`（按证据等级过滤） | `mcv memory recall` / `mcv memory brief` |
| 会不会忘 | **不会**（证据等级只升不降） | **会**（衰减 → 休眠），但**事故与教训永不遗忘** |

## 2. 教训总结机制（证据阶梯 + intake）

### 2.1 证据阶梯

借鉴 [MisakaNet](https://github.com/Ikalus1988/MisakaNet)（Apache-2.0）的 evidence ladder，
独立实现在 `mcv/lesson_ladder.py`：

| 等级 | 含义 | 谁能给 |
| :--- | :--- | :--- |
| `E0` | intake：原始上报，未复核 | 机器（检索未命中时自动起草） |
| `E1` | reviewed：内容复核过 | 人 / agent |
| `E2` | reproduced：在本机复现过 | 人 / agent |
| `E3` | verified：门禁 / CI 验证过 | 人 / agent |
| `E4` | reused：**两个及以上不同 client** 复用过 | **不能自写** |

三条硬规则（`mcv/lesson_ladder.py`）：只能逐级晋级、不能跳级；`E4` 必须有 ≥2 个不同 client 的复用记录；
每次晋级都留痕。

`lessons.jsonl` 保持**只追加**——晋级与复用写成新条目，不回头改旧行：

| 条目类型 | 含义 |
| :--- | :--- |
| `lesson` | 一条教训 |
| `intake` | 一次落空（未命中的上报），等级 `E0` |
| `promotion` | 晋级记录（引用教训 id） |
| `usage` | 复用记录（solved / partial / miss + client） |

### 2.2 未命中 → intake（不是死路）

借鉴 MisakaNet 的 `no_match + intake` 约定：检索没命中时，**返回一条可直接登记的 intake**，
让这次落空变成下一条教训的原料。

```powershell
# 检索；没命中会返回 intake 草案
python -m mcv --json --root <root> lesson search "database is locked"

# 登记一次落空（level=E0）
python -m mcv --json --root <root> lesson intake --cause "pip 在代理后超时" --domain "network"

# 复核后逐级晋级
python -m mcv --json --root <root> lesson promote --lesson <les-xxx> --to E1 --who "me" --reason "内容核对过"

# 记录复用；两个不同 client 之后才能升 E4
python -m mcv --json --root <root> lesson usage --lesson <les-xxx> --outcome solved --client "agent-a"
```

### 2.3 谁来判「值不值得记」

机器只做三件事：从门禁证据挖候选（`mcv lesson suggest`）、检索、按阶梯挡晋级。
**写什么、算不算教训、该不该毕业**——仍然由人和 agent 协商（见 `docs/CONVENTIONS.md`）。

## 3. 记忆机制（事件唯一真相，遗忘是设计）

借鉴 [dsh-brain-framework](https://github.com/1luoyun/dsh-brain-framework)（AGPL-3.0，机制借鉴、代码独立实现）：

* **唯一真相** = `memory/events.jsonl`（只追加）；事实 / 程序都是**派生视图**，读时算，坏了可重建；
* **遗忘是设计**：条目按时间衰减（默认 λ=0.05/天），强度跌破阈值就休眠（不再参与检索）；
* **事故与教训永不遗忘**（`kind=accident` / `kind=lesson` 不衰减、不可显式休眠）；
* **动手前简报** `brief`：把禁令、同类事故、相关教训、程序摆到面前；
* 排序不是「像不像」，而是 **相关度 × 强度**——先看找不找得到，再看该不该信。

### 3.1 事件类型

| kind | 含义 | 会不会衰减 |
| :--- | :--- | :--- |
| `accident` | 事故（踩过的坑） | **不会** |
| `learn` | 学到的教训 | **不会** |
| `correction` | 被纠正 / 禁令 | 会 |
| `decision` | 决定 | 会 |
| `done` | 做完的事 / SOP | 会 |

### 3.2 命令

```powershell
python -m mcv --json --root <root> memory remember --kind accident --title "改端口把网关弄挂了" --weight 95
python -m mcv --json --root <root> memory recall "网关 端口"
python -m mcv --json --root <root> memory brief --about "我要改生产配置"   # 动手前必查
python -m mcv --json --root <root> memory stats
python -m mcv --json --root <root> memory consolidate                        # 合并重复事件成事实视图
python -m mcv --json --root <root> memory forget --id <evt-xxx>             # 显式休眠（不物理删）
```

`brief` 的输出分四类：**prohibitions**（禁令）、**incidents**（同类事故）、**lessons**（相关教训）、
**steps**（程序），外加 **risks**（可能重复踩的坑）。

### 3.3 和 lessons 的关系

`memory/` 是**工作区运行态**（`.gitignore` 里，不入库）；`lessons.jsonl` 是**跨任务基因库**（跟 Git 走）。
把一条 memory 事件变成 lesson，是「人 / agent 判断 + `mcv lesson add`」的**显式动作**，MCV 不自动搬。

## 4. 与外部记忆源的边界

| 外部方案 | MCV 的关系 |
| :--- | :--- |
| MisakaNet（社区失败记忆库，MCP） | **可选外部源**：装了它的宿主可以查；MCV 自带的是等价机制（本地、可离线、零依赖），两者不冲突 |
| DSH `moss-collab` skill | **已过时**（指向旧仓库与已删除的 `moss` 工具），别照它跑 |
| dsh-brain / deepseek-brain | 机制参考；MCV 取其「事件唯一真相 + 遗忘设计 + 动手前简报」三点，不引第三方依赖 |

**不硬接线**：MCV 不写任何宿主的私有存储，也不在没有该能力时假装有。
宿主侧记忆的交接约定见 `docs/CONVENTIONS.md` §3。

## 5. 零依赖与安全边界

* 纯标准库：`sqlite3` 不用、向量库不用、嵌入模型不用；检索是本地词法；
* `memory/events.jsonl` 是运行态，已 gitignore；`lessons.jsonl` 跟 Git 走；
* 外部检索内容仍是不可信输入；召回的教训只是**线索**，执行前必须自行核对（这也是 MisakaNet 的安全提醒）。
