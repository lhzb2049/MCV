# Phase 8：HITL 认知摩擦 / 人类任务派发 / 反向教学

## 目标与背景

任务书（DSH 侧 Phase 7 编号，与仓库现有 Phase 7「原生子 Agent 委派」撞车，本轮按 Phase 8 落地）
要求重构 HITL，防止人类沦为「无脑审批机器」。核心是让人类承担决策、纠偏与感知角色。

## 做了什么

### 一、强制认知摩擦（`core/hitl.py`、`agents/HITL_RULES.md`）

- `Decision` 新增 `deny_category` / `annotation` / `experience_id`（默认值向后兼容）
- `source=human` 的 deny 必须选理由分类（安全红线/成本过高/方向不对/信息不足/时机不对/其他）
  或直接输入自由文本；选「其他」必须写一句说明
- 新增 `MACHINE_DENY_REASON`：`auto-deny` / `non-tty` / `asker-error` 三类无人可问，
  用机器可推导理由，**不追问不阻塞**
- 追问时 EOF / Ctrl-C / 直接回车 → 记「未说明」并保持拒绝
- 批准路径不追问理由
- 审计 jsonl 落 `deny_category` / `annotation` / `experience_id`
- `require()` 新增 `experience_id` 关键字参数

### 二、拒绝理由统计（`core/meta_agent.py`）

- `inspect_system()` 新增 `hitl_reason`：输出「过去 N 次 denied，原因分布：安全红线 4 次，成本过高 1 次」
- 新增 `hitl_rule_review`：主导理由重复 ≥3 次时点名涉及规则并给可执行建议
- **边界：只产出建议，不自动修改 `agents/HITL_RULES.md`**

### 三、人类任务派发（`core/delegation.py`、`core/types.py`）

- `Step` 新增 `type` 字段（`agent_task` 默认 | `human_task`）
- `build_plan()` 对 human_task 步骤：`model=None`、`budget_tokens=0`、`assign_to=human`、
  生成 `dispatch_prompt` 与 `reply_protocol`，`system_constraints` 明确禁止派给 AI 子 Agent
- 新增 `human_tasks()` / `submit_human_reply()` / `parse_human_reply()`
- `complete()` 并入人类已回填报告；**AI 通道交 human_task 报告直接拒绝**

### 四、反向教学 Teach_Me（`core/meta_agent.py`）

- `LLMSkillGenerator.revise()`：按人类意见调模型重构（分层正确，generator 才持有 llm）
- `MetaAgent.teach()`：只做校验与封装，**不写盘不注册**
- `MetaAgent.parse_teach_reply()`：只认 `teach:` 前缀，不改变原有 y/N 语义
- `MetaAgent.install_with_teach()`：闭环，轮数上限 `MAX_TEACH_ROUNDS=3`
- `install_skill()` 审批参数加 `teach_me` 说明

## 证据

### 测试

```
python -m unittest discover -s tests
Ran 226 tests in 18.163s
OK
```

新增 27 个用例（199 → 226），4 个测试类：
`TestHitlDenyReason`(10) / `TestDenyReasonStats`(3) / `TestHumanTaskDispatch`(7) / `TestTeachMe`(7)

### verify

```
== 3/4 文档漂移检查 ==
文档检查通过（16 个文件，测试数量 226，主测试 217）
== 4/4 隔离自检（memory 内容哈希） ==
隔离自检通过（8 个用例类，memory/ 内容哈希未变）
✅ 全部通过
```

### 实测分支（真实命令输出）

HITL 7 个分支：human deny 选分类 / 选其他+说明 / 自由文本 / 回车=未说明 / EOF 不卡死 /
auto-deny 机器理由 / 批准不追问 —— 全部符合预期。

Teach_Me 6 个边界：空意见 / 意见不能改技能名 / 源码无变化 / 非 JSON / 缺 source /
生成器不支持 revise —— 全部拦住。

Teach_Me 3 个闭环场景：一轮意见后通过（审批 2 次、落盘）/ 拒绝不给意见（审批 1 次、不重构）/
一直给意见从不批准（审批 3 次 = MAX、不落盘）。

## 与任务书的偏离（判断，非事实）

| 任务书原文 | 实际做法 | 理由 |
| --- | --- | --- |
| 「deny 时必须要求人类选 reason」 | 只对 `source=human` 强制；其余三类用机器理由 | 4 种 deny 来源里 3 种无人可问。强制追问会让 CI 挂死，或迫使实现者伪造审批（`AGENTS.md` 硬约束第 2 条） |
| 「Meta-Agent 必须去修改对应的 .md 规则」 | 只产出建议，不自动改 | `HITL_RULES.md` 是安全边界本身，让被监督者自动改监督规则等于权限提升 |
| 新建 `human_task` + 终端 `input()` | 复用 `need_human` 语义 + `delegate_results` 回填协议 | 避免造第三条人类通道；`grill` 已花 400 行处理非交互兜底，新机制绕开会重踩 |
| — | `__skipped__` 哨兵被拒 | 宿主无法问人时不得替人类拍板 |

## 未做 / 未验证 / 风险

1. **`human_task` 未接入 CLI / 桥**：`core/main.py` 与 `core/dsh_bridge.py` 没有暴露
   `--human-reply` 或对应插件工具。API 层已就绪并有测试，但宿主侧还没入口。
2. **`teach:` 未接入交互审批**：`parse_teach_reply()` 与 `install_with_teach()` 已实现，
   但 `hitl.require()` 的交互分支还不认 `teach:` 前缀 —— 需要宿主或 CLI 层调用闭环入口。
3. **理由分类是固定 6 类**：写在 `DENY_REASONS` 常量里，未做成配置。
4. **未验证真实模型下的 Teach_Me 重构质量**：只用 MockLLM / 假 LLM 验证了流程与边界。
5. **未改 `debate`**：核实发现 main 上 `_debate()` 的对喷循环仍在（844/863 行 `call_agent`），
   lead 合入时只采纳了 token 优化、未采纳 B 档删除。本轮未动。

## 下一步与入口

1. CLI / 桥接入：`human_task` 的 `--human-reply <session> <step> <text>`，
   入口 `core/delegation.py:submit_human_reply`
2. 交互审批接 `teach:`：`core/hitl.py:require()` 的 interactive 分支
   → 调 `MetaAgent.install_with_teach()`
3. 真实模型验证 Teach_Me 重构质量（需 `MOSS_API_KEY`）

## 边界

未改 `D:/MOSS-Lite` 工作区；未提交 main；未引入依赖；未绕过 HITL；
未改外部契约（exit code / 工具 schema / 事件名，新增事件 `human_task_reply`）；
全仓无 Key 落盘。


---

## lead 复核与合并（2026-12-08）

- 分支 `feat/phase8-hitl-cognitive`（`0077020`）基于 main 变基，合并为 fast-forward；
- 合并后 `bash scripts/verify.sh`：228 用例 / 219 主测试 / 51 插件 PASS / 18 文件文档检查 / 隔离自检通过；
- 抽查的安全语义：
  - `core/hitl.py`：只有 `AFFIRMATIVE` 才批准；人工拒绝必须选理由，EOF/回车 → 「未说明」且保持拒绝；
    非人工来源（auto-deny/non-tty/asker-error）用机器理由，不阻塞 fail-closed；
  - `core/delegation.py`：`complete()` 对 human_task 步骤直接抛错，禁止 AI 用 `delegate_results` 代答；
    人类回填走 `submit_human_reply()`（task_complete/task_blocked），并入报告；
  - `core/meta_agent.py`：`install_with_teach()` 每轮都完整走 `install_skill()` 的校验+审批，
    意见不等于批准；上限 3 轮；重构失败/超限均不落盘；`Teach_Me` 不改技能名。
- 未做/未验证：`human_task` 目前主要靠程序化构造（planner 解析是否透传 `type` 未验证），
  CLI/桥没有专门的“人类回填”子命令；`--json` 的 `RecursionError` 兜底仍在待办。
