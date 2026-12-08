# 规划前澄清（`--grill`）

在「拆解任务」之前，先把**关键决策**问清楚。灵感来自
[grill-me](https://github.com/RobMitt/grill-me-skill)（一次一问、2-4 个具体选项、
能查就不问），但补齐了它缺的工程化：问题排序、数量上限、答案落盘、可恢复、
以及**非交互环境下的诚实兜底**。

## 用法

```bash
# 交互：每题给序号/回车(推荐)/?(先调研)/自定义文本
python -m core.main --grill "整理 memory 目录并给出报告"

# 只看决策，不执行任务
python -m core.main --grill-only "整理 memory 目录并给出报告"

# 非交互（CI/管道）：按顺序给出答案，空项=推荐，?=先调研
python -m core.main --grill-only "整理 memory 目录并给出报告" --grill-answers "1,2,?,1"

# 续问：加载最近一次会话，只问没答过的题
python -m core.main --grill-resume latest

# 最多问 3 个（默认取 config/settings.json → grill.max_questions）
python -m core.main --grill-only "..." --grill-max 3
```

dsh 原生工具是**两段式**（真正的弹窗由 Agent 调 `ask_user_question` 完成）：

```text
① moss(task="整理 memory 目录并给出报告", grill=true)
   → pending=true，返回 grill_plan.session_id 与 questions（含选项/代价/推荐）

② Agent 用 ask_user_question 逐题询问用户（选项直接来自 ①）

③ moss(task=同上, grill=true,
        grill_session="<①的 session_id>", grill_answers="1,2,1,1")
   → 按答案生成精炼任务并执行；结果带 grill.answers / assumptions / refined_task
```

`grill_answers` 的每一项对应一道题：序号（1-based）、空（接受推荐）、`?`（先调研）。
未回答的题按推荐值记为**默认假设**，不会伪装成“用户已确认”。

> **为什么不让插件内部直接调 `userQuestions.ask`？** 试过：从 `moss` 工具的
> `execute` 里直接调该服务，请求没有绑定到可作答的 tool call，界面不出卡片，
> 客户端也不回包，最终 600s 超时。平台给 Agent 的正规通道就是
> `ask_user_question` 工具，因此改成“工具挂起 → Agent 弹窗 → 带答案续跑”的两段式。

## 协议

1. **先列分支，再排序**：覆盖范围 / 验收标准 / 失败策略 / 交付形态四个基础分支；
   任务提到数据、写删、批量等关键词时追加数据源 / 危险动作 / 执行规模分支。
   按「影响 × 不确定性」降序，最多问 `max_questions` 个。
2. **每题 2–4 个具体选项**，每个选项带一行**代价**，并且**恰有一个推荐项**（★）。
3. **`?` = 先调研再定**：记为未决项，本轮按推荐项暂跑，而不是假装做了决定。
4. **能查就不问**：问题尽量由任务文本收敛（例如任务明确"只读"就不问权限分支）。
5. **即时落盘**：每答一题就写 `memory/grill/<id>.json` 与 `.md`，中断后
   `--grill-resume latest` 继续。
6. **非交互不静默拍板**：管道/CI 下未回答项按推荐值记录，并在摘要里明明
   白白写成「默认假设」，同时打印一行提示。
7. **产出精炼任务**：原任务 + `【Grill 已确认】`（人工确认项）+ `【默认假设】`
   + `【未决/待调研】`，交给规划器使用。
8. **弹窗通道（dsh，两段式）**：`moss(grill=true)` 先返回 `pending` 与
   `grill_plan{ session_id, questions }`；Agent 用 `ask_user_question` 逐题弹窗，
   再带 `grill_session` + `grill_answers` 调第二次，桥加载会话、套用答案并执行。

## 产物

`memory/grill/<会话 id>.md` 形如：

```text
# Grill 澄清：整理 memory 目录并给出报告
## 决策
| # | 分支 | 问题 | 选择 | 来源 |
| 1 | 范围 | …做到什么边界？ | 只做最小闭环（代价：可能留下后续返工） | 人工确认 |
| 2 | 验收标准 | 什么算完成？ | 再补端到端验证（代价：更慢） | 人工确认 |
## 默认假设（非交互/未回答）
- 失败策略：立即中止并如实报告
## 未决项（先调研再定）
- 数据来源：…（暂按推荐项）
## 精炼后的任务
```

`memory/grill/latest.json` 指向最近一次会话，供 resume 使用。

## 和 grill-me 的差异

| 维度 | grill-me | 本实现 |
| --- | --- | --- |
| 交互 | 硬绑定 AskUserQuestion 弹窗 | dsh 两段式（ask_user_question）+ CLI 交互 + `--grill-answers`，三层兜底 |
| 问题来源 | 模型临场决定，可能漏/重复 | 先列分支、按影响×不确定性排序、有上限 |
| 选项 | 只要求"具体" | 必带代价 + 恰一个推荐项 |
| 不知道 | 只能自定义文本 | `?` 正规化为未决项 + 默认假设 |
| 产物 | 只在对话里 | JSON + Markdown 落盘，可 resume |
| 决策去向 | 无 | 精炼任务注入规划器；会话文件可审阅 |

## 边界

- **问题树 v1 是规则式的**（确定性、离线可测），接口是
  `core.grill.plan_questions(task, max_questions)`；接真实模型时替换这个函数即可，
  其余（排序/落盘/resume/精炼）不变。
- **决策文件是运行期产物**（`memory/` 已 gitignore），不自动写进源码或配置；
  要把某条决策固化进代码，仍需正常改代码与测试。
- **它不是 HITL**：grill 解决"需求不清"，HITL 解决"高危动作要不要执行"，
  两者可以叠加（先澄清，再执行时逐次审批）。
- **不替用户拍板**：非交互下的默认假设会写进摘要与精炼任务，方便回查；
  但不会伪装成"用户已确认"。
