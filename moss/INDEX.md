# MCV Index

> 初始只读这个导航，不注入全量资料。`moss` 只是 `mcv` 的兼容别名。

- `contracts/`: 每个任务的目标、write_scope、gate_cmd 与完成回执要求；模板 `TEMPLATE.md`；变更请求 `CR-TEMPLATE.md`
- `gates/run_gate.py`: 确定性门禁脚本入口（实现位于 `mcv/gate.py`）
- `blackboard/`: `STATE.md` / `FACTS.jsonl` / `tasks/T-XXX.json`
- `handoff/`: 仅超限 / 歧义 / 高危时的人工交接包（`TEMPLATE.json` 是格式）
- `lessons.jsonl`: 成功 SOP / 失败反例，一句话一条，只追加
- `toolbox/INDEX.md`: 稳定尺规索引（一级摘要；入围后用 `full_ref` 回读全文）
- `mcv/retrieval/`: 统一检索入口（internal / skills / external）
- `mcv/cli.py`: `mcv` 命令入口（`python -m mcv` / `moss` 别名同用）
- `mcv/onboarding.py`: 6 步展开清单 `mcv checklist`、环境检查 `mcv doctor`、彩蛋点火器 `mcv celebrate <step>`（语音 + 系统通知）
- `AGENTS.md` 第 0 节：新用户完整教程与 6 步任务清单；所有彩蛋语音在 `assets/voice/`
- `docs/DESIGN.md`: 设计总览与边界
- `docs/HUMAN_PROTOCOL.md`: 人类协议（CR / 异步 Handoff / 拒绝带理由）
- `docs/RETRIEVAL.md`: 检索子系统、证据链与失败回退
- `docs/DSH_INTEGRATION.md`: dsh 原生工具与别名
- `AGENTS.md`: 硬约束与验收口径

## 最小闭环

1. `python -m mcv new-task ...` → `contracts/T-XXX.md` + `blackboard/tasks/T-XXX.json`
2. 工蜂在宿主沙箱 / `write_scope` 内干活
3. `python -m mcv gate --task T-XXX` → 绿则更新黑板并交付；红则带 evidence 尾部重试（≤ retry_limit）
4. 只有门禁绿证据才能 `mcv promote-fact`；超限 / 歧义 / 高危才 `mcv handoff`
5. 交付前 `mcv check-scope --task T-XXX`；按需 `mcv retrieve`

`moss`、`moss.cmd`、`bin/moss`、`python -m moss` 均为同一 CLI 的兼容入口。
