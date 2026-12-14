# 2026-12-11 辩论永不收敛的修复（哥德巴赫真模型压测暴露）

## 一、目标与背景

上一轮真模型压测（`2026-12-11-goldbach-real-model-stress.md`）四次运行 **0 通过**，
其中两次止于 `human_arbitration`。定位到根因：`core/orchestrator.py` 的辩论收敛分支被
`not self._is_safety(...)` 挡死，而 `_is_safety` 会把 Critic 的**追问**判成安全分歧。

本轮目标：让辩论能正常收敛，**同时不放松安全闸门**。

## 二、做了什么（文件 + 行为变化）

### `core/orchestrator.py`

| 改动 | 行为变化 |
| --- | --- |
| 拆出 `_safety_hit(text, *, skip_questions=False)` | 新增“疑问不算安全结论”：`你是否核查过注入风险` 不再触发升级 |
| 新增 `_safety_denied(text)` | 区分**明确否认**（`不构成安全漏洞`）与**未确认**（`文件未读取，无法确认`） |
| `_is_safety` 改为分角色扫描 | **task 用严格模式**（`辩论它是否存在安全漏洞` 里的“是否”是待判命题，不能跳过）；worker/critic 用宽松模式 |
| 新增 `UNFIXED_PHRASES` + `unfixed_streak` | Worker 连续两轮承认缺陷却标“未修复”→ 直接判 `fail`，不跑满轮次 |
| `stagnant` 改为与**上一轮**比 | 旧写法与固定初始基线比，Critic 从第 2 轮起逐字重复也永远数不到停滞 |
| 停滞阈值 `>=2` → `>=1`，第 1 轮不计数 | 第 2 轮重复即收敛，不必等第 3 轮 |
| 收敛分支改为三种收场 | ① task 安全 / 双方都认风险 → 仍升人类裁决；② Worker 明确否认 + Critic 重复追问 → `fail`（`safety_repeated`）；③ 其余 → `no_new_arguments` |
| `max_tool_turns` 默认 `3` → `6` | 4 步链不再撞 `tool_budget_exhausted` |

### `config/settings.json`
`max_tool_turns: 3 → 6`。

### `skills/skill_registry.json`
`params.action` 补中文动作说明，明确 **`prepare` 就是「取冻结命题」**。
真模型压测中 Worker 报“goldbach_desk 无 frozen_statement 动作”，根因是动作名没解释。

### 测试
`tests/test_smoke.py` +5、`tests/test_goldbach_desk.py` +1。

| 用例 | 钉住什么 |
| --- | --- |
| `test_safety_question_is_not_a_verdict` | 追问不升级；同一句改成断言仍升级 |
| `test_repeated_safety_question_fails_instead_of_arbitrating` | Worker 否认 + Critic 断言重复 → `fail` / `safety_repeated` |
| `test_unconfirmed_safety_keeps_revise` | “无法确认”不是否认 → 保持 `revise` |
| `test_worker_admitting_unfixed_fails_fast` | 连续两轮“未修复” → `fail`，critic 调用 ≤2 |
| `test_stagnation_compares_with_previous_round` | 停滞与上一轮比，critic 调用 ≤2 |
| `test_registry_explains_prepare_means_frozen_statement` | `action` 说明必须含“冻结命题” |

## 三、证据（真实命令输出）

### 修复前（上一轮，4 次运行）

| # | 裁决 | 原因 |
| --- | --- | --- |
| 1 | `fail` | 技能字段不自解释 |
| 2 | `human_arbitration` | `tool_budget_exhausted` |
| 3 | `revise` | Critic 判 worker 编造 |
| 4 | `human_arbitration` | 任务仅“原样抄 3 条”仍升裁决 |

### 修复后（本轮，3 次运行，DeepSeek 真实端点）

**运行 A**（只改了 `_safety_hit`，未改 `stagnant`）：

```
[辩论 3/3] ... → revise
[记忆] 本次未通过（steps_ok=False, review=revise），连续失败计数 = 1
provider=openai steps=2 llm_calls=12 tool_calls=1 elapsed=19.86s
usage: prompt=17397 completion=2837 cache_hit=11136 cache_rate=0.64
```

→ 不再升裁决，但仍跑满 3 轮。暴露 `stagnant` 与固定基线比的问题。

**运行 B**（改完 `stagnant` + `unfixed_streak`，同一任务）：

```
[辩论 2/3] Worker：... 当前状态：未修复。
[辩论] 第 2 轮 Worker 连续认错未修复，判 fail（不升级裁决）
[记忆] 本次未通过（steps_ok=True, review=fail），连续失败计数 = 1
provider=openai steps=2 llm_calls=12 tool_calls=2 elapsed=17.5s
usage: prompt=20799 completion=2044 cache_hit=13696 cache_rate=0.658
```

→ 第 2 轮判 `fail`，不再跑满、不再升裁决。

**运行 C**（4 步链，验证 `max_tool_turns`）：

```
[辩论] 第 3 轮无新论据，提前收敛（no_new_arguments，不升级为人类裁决）
[记忆] 本次未通过（steps_ok=False, review=revise），连续失败计数 = 2
provider=openai steps=4 llm_calls=22 tool_calls=7 elapsed=36.76s
usage: prompt=38691 completion=4736 cache_hit=28160 cache_rate=0.728
```

→ `steps=4`、`tool_calls=7`，**无 `tool_budget_exhausted`**；辩论正常收敛。

### 自检

```
$ bash scripts/verify.sh
Ran 275 tests in 23.6s
OK
文档检查通过（28 个文件，测试数量 275，主测试 255）
隔离自检通过（8 个用例类，memory/ 内容哈希未变）
✅ 全部通过
```

## 四、一个真实发现：平台的 points 是动态的

运行 B 里 Critic 指出「S2 的 points 相对 S1 原始返回**逐条 +1**，属加工而非原样抄录」。

这不是 MOSS 的 bug——平台计分是「初始 1 分 + 每 3 分钟未解 +1 分」，
两次调用同一批题，points 必然不同。**任何「两次调用结果应完全一致」的验收标准在这个平台上都不成立。**

这也是 `fail` 判定的正确性证据：Critic 抓的是真问题。

## 五、未做 / 未验证 / 风险

- **三次运行仍是 0 通过**。`fail` 是正确判定，不是修复目标；「MOSS 端到端能交付」**仍未证实**。
- `safety_repeated` 分支只有单测覆盖，**没有真实模型触发记录**。
- `max_tool_turns=6` 只验证了 4 步链；更长链（>6 步）未测。
- 安全语义变化未穷举：task 用严格模式、立场用宽松模式，这个边界只测了 4 个用例。
- 改动涉及安全闸门，虽经人类点头，但**没有第二人复核**。

## 六、下一步与入口

1. 复跑一个**能真正通过**的任务（当前所有任务都因数据问题判 fail，需要构造可收敛的验收标准）；
2. 若 `safety_repeated` 长期不触发，考虑是否还需要这条分支；
3. 入口：`core/orchestrator.py::_debate`（收敛三分支）、`_safety_hit` / `_safety_denied`。
