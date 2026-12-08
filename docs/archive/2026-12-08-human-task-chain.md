# 2026-12-08 human_task 全链路接通

## 目标与背景

Phase 8 已支持 `human_task` 步骤类型，但 planner 解析不传 `type`、桥没有人类回填入口，
所以“派活给人”只能程序化构造。本轮补齐：planner 解析 → 计划落盘 → 桥命令/工具 → complete 合并。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| planner 透传 type | `core/orchestrator.py` | 计划步骤解析 `type`，只接受 `agent_task` / `human_task`，非法值回退 `agent_task` |
| 委派目录跟随 settings | `core/delegation.py` | `Delegation.dir` 取 `orchestrator.memory_dir`（与交接/学习一致），桥与进程内写同一目录 |
| 桥命令 | `core/dsh_bridge.py` | `--human-tasks --human-task-session <id>` 列待回填；`--human-reply --human-task-session <id> --human-step <id> --human-text "<...>"` 提交回填 |
| 新 dsh 工具 | `dsh-plugin/index.js` | `moss_human({action:"list"|"reply", session_id, step_id?, text?})`（新增 schema，向后兼容） |
| 测试 | `tests/test_smoke.py` | planner 类型解析（含非法值回退）、human_task 派发/回填/拒绝 AI 代答、桥端到端（列→回填→complete 合并） |
| 文档 | `docs/DSH_INTEGRATION.md` §3.18、`README.md`、`dsh-plugin/README.md` | 全链路命令、约束、工具说明 |

## 证据（真实命令输出）

- `python -m unittest discover -s tests`：`Ran 231 tests ... OK`（新增 3 条）；
- 桥端到端（测试内真实子进程）：
  `--human-tasks` 返回 `count=1, items[0].id=S2`；
  `--human-reply ... task_complete: 已装好` 返回 `kind=completed`；
  AI 通道提交 S2 报告 → 退出码 1；
  只提交 S1 报告 → 会话 `completed`，最终答复包含“已装好”；
- `bash scripts/verify.sh`：文档检查 231/222；隔离自检通过；
- `node dsh-plugin/test/tool_smoke.mjs`：55 PASS（新增 `moss_human` 注册/列表/AI 代答拒绝）。

## 补充：回填后直接给下一步（2026-12-08）

`moss_human` 的 list/reply 现在返回 `next`：
`{pending_agent_steps, pending_human_steps, ready_to_complete, next_action, hint}`。
桥事件 `human_tasks` / `human_task_reply` 带同字段；插件工具 summary 直接给 hint。
实测：reply 后 `next.pending_agent_steps=["S1"]`、`next_action=delegate_results`；
收口后再 list，`ready_to_complete=true`。

## 补充：人类 blocked 不再被最终答复吞掉（2026-12-08）

`complete()` 计算最终答复后，若存在 `data.human_task=true` 且 `status=failed` 的报告，
追加 `[人类阻塞] <step>：<原因>`。新增测试：`task_blocked: 做不了` → 会话 `failed`，
`final_answer` 含“做不了”。

## 未做 / 未验证 / 风险

- 真实模型 planner 是否稳定输出 `human_task` 未验证（提示词未改；只有显式要求“让人来做”时才会用）；
- `human_task` 只在委派链路可用，普通 `run()` 主链路不会派活给人；
- 桥/工具只是“列 + 回填”，没有把回填自动打包进 `delegate_results` 的便捷封装（仍需宿主再调一次 moss）；
- `moss_human` 是新增工具 schema：旧客户端不受影响，但工具列表变化会让缓存前缀失效一次。

## 下一步与入口

- 入口：`moss(task=..., delegate=true)` → `moss_human` → `moss(delegate_session=...)`；
- 若要更顺：让 `moss_human(reply)` 直接返回“还缺哪些 AI 报告 / 下一步调用什么”，减少宿主判断。
