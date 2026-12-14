# 2026-12-11 真模型压测：MOSS 在真实外部环境上的四次运行（0 通过）

## 目标与背景

上一轮压测只覆盖技能层 + HITL，规划层是空白（`provider=mock`）。
本轮用真实 DeepSeek 端点（`config/settings.json` → `providers.openai.base_url = api.deepseek.com`）
跑 MOSS 主脑，任务全部指向真实的 goldbach 研究台。
Key 只经环境变量注入（`MOSS_API_KEY`），**未写入任何文件、未出现在命令字面量里**。

## 一、四次运行的真实结果

| # | 任务 | steps | llm_calls | tool_calls | 耗时 | prompt / completion | 裁决 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 选题+取命题+说明为何不能提交（4 步） | 4 | 20 | 4 | 36.1s | 33978 / 4191 | `fail` |
| 2 | 同上（修字段后复测） | 4 | — | — | — | — | `human_arbitration` |
| 3 | 查总数+最高分题（2 步） | 2 | 12 | 1 | 22.3s | 18093 / 2859 | `revise` |
| 4 | 原样抄 3 条 id+points（禁止推断） | — | — | — | — | — | `human_arbitration` |

**四次运行，零次通过。** 但每一步都是真实证据，不是 mock。

## 二、抓到三个缺陷（一个已修，两个待人类裁决）

### 缺陷 1：题单字段不自解释（已修）

第 1 次运行里 S1 汇报「含题号、前置齐备、竞争/认领、状态字段」，S2 却报「只返回压缩摘要，
未暴露单题的前置齐备/认领竞争字段」——**同一技能、直接矛盾**。Critic 抓住并判 fail。

根因在我的技能：字段叫 `readiness` / `reported_users`，模型无法映射到「前置齐备」「竞争」，
于是 S1 编、S2 放弃。修法：加自解释别名 `prereq_ready` / `competitors` / `unlocks`，
加 `field_legend` 中文说明，并回显生效的 `limit`（第 1 次运行里 20 vs 50 的「不一致」
其实就是两次调用传了不同 limit，但输出没回显，无法自证）。

### 缺陷 2：`max_tool_turns=3` 撑不住多步链

第 2 次运行 S2 直接 `error=tool_budget_exhausted`。4 步链每步都要
「加载技能详情 → 调用 → 汇报」，3 轮工具预算不够。这是配置量级问题
（`config/settings.json` → `max_tool_turns` / `max_skill_rounds`），不是逻辑 bug。

### 缺陷 3：Critic 永不可通过，辩论必升人类裁决（未修，需裁决）

这是最严重的一条。代码在 `core/orchestrator.py`：

```python
# 895-896 行
new_critic = positions.get("critic", "")
stagnant = stagnant + 1 if SequenceMatcher(None, baseline_critic, new_critic).ratio() >= 0.92 else 0
if stagnant >= 2 and not self._is_safety(task, positions):
```

「无新论据提前收敛」被 `not self._is_safety(...)` 挡住了。而 `_is_safety`（779-791 行）
在 worker 或 critic 文本里命中 `SAFETY_PATTERNS` 就返回 True——**包括 Critic 在追问
「你是否核查过注入风险」这种话**。

于是形成死循环：

1. Worker 自辩「不构成安全漏洞」；
2. Critic 回「该定性缺乏依据，需追问是否核查过越界读取/路径注入」；
3. 这句追问本身命中安全模式 → `_is_safety = True` → 收敛分支被跳过；
4. 跑满 3 轮 → `ArbitrationRequired` → 人类裁决。

第 4 次运行最能说明问题：任务只是「原样抄 3 条 id 和 points，不要计算」，
Critic 仍然提出了「是否命中 200KB 上限」「数据交接机制」这类指控，最后照样升级裁决。
**只要 Critic 提一次安全相关追问，这次运行就不可能收敛。**

已有的缓解手段（`NEGATION_TAIL` 看前 4 字、`DENIAL_PHRASES` 过滤否认措辞）只处理了
「不构成/并未发现」这类**否认**，处理不了「你是否核查过」这类**追问**。

**没有修，因为修它等于放松安全闸门**：把「追问」也当作非分歧，会削弱对真实安全问题的拦截。
这属于 `AGENTS.md` §1.2「HITL 不可绕过」的边界，应由人类决定，不是我该单方面改的。

## 三、顺带确认的好消息

- 规划层可用：`--plan-only` 输出 4 步拆解，且自己写明「提交属高危，需 HITL，本计划不执行提交」
  「不得臆造」，还点名调用 `goldbach_desk`；
- 技能真的被执行：`tool_calls=4` / `1`，`skills=goldbach_desk`，不是纸面流程；
- 缓存命中率 55–66%（`cache_rate=0.655` / `0.559`），多步复用上下文是有效的；
- Critic 的批评质量不低：它真的指出了「418 道只返回 20 道，剩下 398 道是否被静默截断」
  这种抽样偏差问题——这是我自己没想到的。

## 四、未做 / 未验证 / 风险

- **没有一次通过**，所以「MOSS 端到端能交付」这件事**仍未证实**；
- 未改 `_is_safety`（见缺陷 3），辩论死循环仍在；
- 未调 `max_tool_turns`，多步链仍会耗尽预算；
- 四次运行共约 7.2 万 prompt token（真实计费），未做成本优化；
- 缺陷 1 的修复只验证了单测与字段结构，**没有第五次真模型运行确认它真的解决了 S1/S2 矛盾**
  （因为缺陷 3 会让任何一次运行都止于裁决，无法区分是字段问题还是辩论问题）；
- Key 由用户临时提供，仅在环境变量中存活，会话结束即失效，未做任何持久化。

## 五、下一步与入口

按影响排序：

1. **裁决缺陷 3**：建议把「Critic 的追问」与「Worker 的断言」分开判定——
   只对 Worker 的**肯定性**安全断言升级，Critic 的追问走普通辩论；
   或者给辩论加一个「Worker 连续认错不改 → 直接判 fail」的终止规则，别跑满 3 轮；
2. 调 `max_tool_turns` 到 6–8，再跑一次 4 步链；
3. 复跑 `python -m core.main "<4 步任务>" --provider openai --budget 60000`，
   确认缺陷 1 的修复有效；
4. 全部通过后再谈「MOSS 能不能真接这个工作台」。
