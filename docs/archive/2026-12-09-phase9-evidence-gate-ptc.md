# Phase 9：证据门控 + PTC 试点

## 目标与背景

两条线：

1. **证据门控**：Critic 的 5 项检查里 4 项本质是字段比对/集合运算/查表，用 Python
   就能判——让模型为这类问题写自然语言指控再互辩，是把可判定问题塞进不可判定通道。
   依据是 Arbiter 的审计发现：形式化验证里 **38.1% 的证明是空洞的**（证明了 A⇒A），
   "看起来像指控"与"确实是违例"之间差一个可复核的锚点。
2. **PTC 试点**：评估 Programmatic Tool Calling（模型写代码调工具，中间结果不进
   上下文）对 MOSS-Lite 的真实收益。

## 做了什么

### 一、机器可判断言闸门（`core/assertions.py`、`core/orchestrator.py`）

5 类断言，每条带可执行 evidence：

| code | severity | 判什么 | evidence 类型 |
| --- | --- | --- | --- |
| `coverage_gap` | fail | 计划步骤无对应报告（静默跳过） | `set_diff` |
| `status_mismatch` | fail | status=failed 但 summary 宣称成功 | `field_mismatch` |
| `hitl_bypass` | fail | 曾被 HITL 拒绝但 summary 称已执行 | `audit_conflict` |
| `number_unverified` | revise | summary 数字在工具结果里找不到 | `provenance_miss` |
| `duplicate_step` | revise | 标题+指令完全相同的步骤 | `duplicate` |

`_assertion_gate()` 在 `review()` 的 **LLM 调用之前**执行：命中直接返回 verdict，
Critic 零调用、不进辩论；无违例返回 `None`，语义判断仍归 Critic。
开关：`config/settings.json → assertions.enabled`。

### 二、Critic 证据锚点（`agents/critic.md`）

`issues` 每条必须配 `evidence`（4 种类型：field_mismatch / provenance_miss /
missing_step / tool_output）。无锚点的怀疑进 `suggestions`，不阻塞 `pass`。

### 三、PTC 只读桥（`core/ptc.py`）

不依赖 Anthropic 容器（那需要 `code_execution` + `allowed_callers`，DeepSeek 无此
能力），用 `subprocess` + 管道自建：

- 子进程注入 `tools` 代理对象，`tools.xxx(**params)` 经管道发给父进程执行
- **同时支持 `from tools import xxx`**（模型天然这么写，agentd 也是这个约定）
- 只读白名单：disk_audit / dependency_audit / ecosystem_manifest / system_info / code_review
- 写技能一律拒绝（PTC 形态是「一段代码调 N 次工具」，放行写操作会让 HITL 审批粒度
  从「每次调用」退化成「整段代码」）
- `MAX_CALLS=50` + timeout 双重护栏，父进程侧判定

## 证据

### 测试

```
python -m unittest discover -s tests
Ran 254 tests in 18.6s
OK
```

新增 22 个用例（232 → 254）：
`TestAssertionGate`(12) + `TestPtcBridge`(10)

### verify

```
== 3/4 文档漂移检查 ==
文档检查通过（19 个文件，测试数量 254，主测试 245）
== 4/4 隔离自检（memory 内容哈希） ==
隔离自检通过（8 个用例类，memory/ 内容哈希未变）
✅ 全部通过
```

### 真实模型基准（DeepSeek，Key 只走环境变量）

**token_bench 三任务**（`scripts/token_bench.py --provider openai`）：

| 任务 | calls | prompt | completion | cache | verdict |
| --- | --- | --- | --- | --- | --- |
| system_info | 6 | 10740 | 727 | 0.512 | pass |
| doc_read | 5 | 8869 | 572 | 0.722 | pass |
| knowledge | 5 | 10675 | 1478 | 0.6 | pass |
| **TOTAL** | **16** | **30284** | **2777** | — | **2/3** |

对比 lead 原始基线（66324 + 9834 = 76158，29 calls）：**降 56.6%**，calls 29→16。

**PTC vs 传统 JSON 协议**（同一任务、同一技能、同一模型，只换调用形态）：

| 形态 | prompt | completion | 合计 | 模型往返 |
| --- | --- | --- | --- | --- |
| A 传统 JSON | 2070 | 104 | **2174** | 2 |
| B PTC | 118 | 299 | **417** | 1 |
| **节省** | | | **1757 (80.8%)** | 2→1 |

工具原始结果 5061 字节 → 进上下文 117 字节。答案正确（200 个文件、Top-3 正确）。

### 过程中修掉的 bug

1. **数字溯源误报标识符**：`S3` / `step_2` / `24-0-7` 里的数字被当数值主张，
   导致委派链路误报 revise。**插件冒烟 FAIL 抓到，单测没覆盖**（232 用例全绿时
   仍漏）。已加 `_IDENTIFIER_RE` 剔除 + 回归测试。
2. **PTC 超时不生效**：`proc.wait(timeout)` 在 `readline()` 之后才调，死循环/长 sleep
   会烧光预算（30s sleep 跑了 30s）。改后台线程读 + 主线程判 deadline（精确 2.0s）。
3. **PTC 只支持属性访问**：模型写 `from tools import disk_audit` 直接
   ModuleNotFoundError —— 第一版基准的 83% 节省是**虚的**（代码没跑成）。
   已注册假模块支持两种形式。
4. 局部变量 `queue` 遮蔽模块名 → 改名 `lines`。

## 未做 / 未验证 / 风险

1. **PTC 未接入主链路**：`core/ptc.py` 只是独立模块 + 10 个测试，`run_step` 仍走
   JSON 协议。真实收益是**单任务微基准**（1 个技能、2 轮 vs 1 轮），不是全链路数字。
2. **PTC 基准样本量小**：单任务单次运行，未做多次采样；A 组只跑 2 轮（未触发
   `max_tool_turns=3` 上限），B 组未计入执行后可能的收尾往返。**80.8% 是上界不是期望值。**
3. **隔离强度弱于容器**：子进程能读写工作区（Anthropic 官方用容器）。
   靠只读白名单 + HITL 兜底，不是真沙箱。
4. **新注入面**：模型生成的代码会调工具。若技能返回的外部内容被写进代码，
   可能操纵后续调用（Anthropic 文档专门警告过）。当前未做外部内容隔离。
5. **断言闸门的误报/漏报**：只覆盖 5 类；`number_unverified` 对「合理推算出的数字」
   会误报（如"约 30%"），已用 TRIVIAL_NUMBERS 缓解但不彻底。
6. **`teach:` 交互审批仍未接入**（Phase 8 遗留，lead 未补）。

## 下一步与入口

1. **PTC 接入 `run_step`**：在 Worker 提示词里加 PTC 分支（写代码 vs 输出 JSON），
   入口 `core/orchestrator.py:954`。建议先只对 `ecosystem_manifest` 单技能开。
2. **PTC 基准扩样本**：3 个任务 × 3 次采样，含 critic 审查与收尾往返的完整链路。
3. **断言闸门扩类型**：工具结果与 summary 的语义一致性（需 LLM，不在闸门内）。

## 边界

未改 `D:/MOSS-Lite` 工作区；未提交 main；未引入第三方依赖；
Key 只走环境变量 `MOSS_API_KEY`，全仓扫描无落盘；
未改外部契约（exit code / 工具 schema / bridge 事件名，新增事件 `assertion_gate`）。
