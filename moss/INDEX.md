# MCV Index

> 初始只读这个导航，不注入全量资料。

- `contracts/`: 每个任务的目标、write_scope、gate_cmd 与完成回执要求；模板 `TEMPLATE.md`
- `gates/run_gate.py`: 确定性门禁脚本入口（实现位于 `mcv/gate.py`）
- `blackboard/`: `STATE.md` / `FACTS.jsonl` / `tasks/T-XXX.json`（单写者 + 文件锁 `blackboard/.mcv.lock`）
- `handoff/`: 仅超限 / 歧义 / 高危时的人工交接包（`TEMPLATE.json` 是格式）
- `lessons.jsonl`: 成功 SOP / 失败反例，一句话一条，只追加
- `toolbox/INDEX.md`: 稳定尺规索引（一级摘要；入围后用 `full_ref` 回读全文）
- `mcv/retrieval/`: 统一检索入口（internal / skills / external；external 是可选模块 `external.py`）
- `mcv/cli.py`: `mcv` 命令入口（`python -m mcv`）
- `mcv/rooting.py`: 根解析（`.mcv-root` 标记；代码根 / 数据根分离）
- `mcv/hostenv.py`: 宿主探测（DSH / 其他）+ dsh 插件安装建议（插件是可选件）
- `mcv/claims.py`: 声明字段的事实层核对（引用真实性 / 路径存在性 / 风险提示）
- `mcv/memory.py`: 会话记忆（事件唯一真相 / 遗忘设计 / 动手前简报）
- `mcv/lesson_ladder.py` + `mcv/intake.py`: 教训的证据阶梯 E0–E4 与未命中转 intake
- `mcv/toolbox.py`: 尺规毕业机制（候选统计 + 落库，人 / agent 拍板）
- `mcv/locking.py`: 黑板单写者文件锁（跨进程排他，拿不到就 fail-closed）
- `mcv/onboarding.py`: 展开清单 `mcv onboarding`、环境检查、彩蛋点火器（语音 + 系统通知）
- `assets/checklist.json`: 6 步展开清单的唯一事实源；`assets/*.ps1`: 彩蛋的 PowerShell 助手
- `docs/ONBOARDING.md`: 新用户完整教程与 6 步任务清单
- `docs/CONVENTIONS.md`: 约定与 how-to（事实层 / 语义层分界、协商流程）
- `docs/MEMORY.md`: 教训总结机制与记忆机制
- `docs/DESIGN.md`: 设计总览与边界
- `docs/HUMAN_PROTOCOL.md`: 人类协议（CR / 异步 Handoff / 拒绝带理由）
- `docs/RETRIEVAL.md`: 检索子系统、证据链与失败回退
- `docs/DSH_INTEGRATION.md`: dsh 原生工具
- `AGENTS.md`: 硬约束与验收口径

## 最小闭环 / 根解析 / 彩蛋

- 最小闭环（new-task → gate → promote-fact / handoff → check-scope）：见 `docs/DESIGN.md` §4。
- 根解析（数据根优先级、代码根与启动器）：见 `docs/DESIGN.md` §3.7。
- 6 步展开清单与彩蛋：文字在 `assets/checklist.json`，判据与触发见 `docs/ONBOARDING.md`。
