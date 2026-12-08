# 2026-12-08 Agent Teams 混合流程

## 目标与背景

用户发现 DSH 0.2.1 的「智能体团队协作」开关。先弄清它是什么，再实测一轮团队协作，
最后把「MOSS 委派 + Team 任务板」的混合流程写成可复用清单。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| 集成文档 | `docs/DSH_INTEGRATION.md` §3.16 | 团队模式定位、step→team task 映射、约束表、可复制清单 |
| 规范 | `AGENTS.md` §4 | 委派可选走 Team 板做可视化，结果仍回填 `delegate_results`，MOSS 台账唯一事实源 |
| README | `README.md` Phase 7 表 | 加「十一、Agent Teams 混合流程」行；交接路径说明改为跟随 `settings.paths.memory` |

## 证据（真实运行）

团队模式实测（3 任务 → 2 队员 + 根）：

| 任务 | owner | 终态 |
| --- | --- | --- |
| task-1 core/ 文件数与测试方法数 | team-a | completed（22 个 .py / 179 个 `def test_`） |
| task-2 README 与 VERIFY 计数 | team-b | completed（README:643 / VERIFY:25 / VERIFY:52 均为 188） |
| task-3 汇总（blocked_by 1,2） | lead | completed（前两项完成前 ready=false） |

核对：179（test_smoke）+ 9（test_negative）= 188，与 `bash scripts/verify.sh` 一致；
`team_task_list` 三条终态 completed、revision 3、owner 正确。

反例记录：team-a 曾报告 `test_unknown_skill` 重名导致“只跑 178 个”。核对后是**误报**——
同名方法在两个不同测试类（`TestSkillRegistry` 第 102 行、`TestExecutor` 第 251 行），
unittest 按类隔离，都会执行。

## 未做 / 未验证 / 风险

- Team 任务只存状态、不存结果；结果仍靠消息 + `delegate_results` 回填，未做结果落板。
- 未验证：子会话视图、重启后恢复、关闭再开启任务恢复、多 profile 行为。
- 未实现自动化：step→team task 的创建/回填目前是根 Agent 手工流程，无脚本。
- Team 与 MOSS 双写状态会使视图漂移，文档已明确“MOSS 台账唯一事实源”。

## 下一步与入口

- 入口：`docs/DSH_INTEGRATION.md` §3.16 的 6 步清单。
- 可选增强：写一个 team_from_plan 脚本，读 `moss --delegations` 的 plan
  自动建 team task（需要 dsh 工具通道，暂不划算）。
