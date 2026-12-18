# MCV — Misaka-CentralDogma-Vehicle（御坂-中央教条-基地车）

> **副标题：可验证格式塔 Harness / 数字蜂群基地车** —— 宿主优先 · TaskContract · 确定性门禁 · 极简黑板 · 证据链 · 按需检索。

MCV 是一层薄的、可迁移的工作制度：宿主（dsh / Cursor / Claude Code / Codex / WorkBuddy 等）负责沙箱、权限审批、子 Agent 与执行循环；工蜂在 `write_scope`（AT Field）内宽进试错；出口只认**确定性门禁退出码 + 证据**；只有绿证据才能追加事实；只有重试超限 / 真歧义 / 高危才生成 Handoff 叫醒人类（Terminal Dogma）。

**入口：** `python -m mcv` / `mcv.cmd` / `bin/mcv`（同一 CLI）。dsh 插件是**可选件**（宿主不是 DSH 时不需要；`python -m mcv host` 会探测并给出安装建议）。旧 MOSS-Lite 重型引擎与 `moss` 兼容别名已彻底移除。

**新用户从这里开始：** [docs/ONBOARDING.md](docs/ONBOARDING.md) 是完整教程与 6 步展开清单（步骤文字的事实源是 `assets/checklist.json`；每步首次达成点亮一次语音 + 通知彩蛋，`python -m mcv onboarding` 可随时查看进度）。

## 快速开始（零依赖）

```bash
python -m mcv --version
python -m mcv --json --root . status

# 新项目可幂等初始化骨架（仓库本身已带骨架）
python -m mcv --json --root . init --project demo

# 立合同 → 跑确定性门禁（绿 exit 0 / 红 exit 1）→ 只凭绿证据追加事实 → 越界检查
python -m mcv --json --root . new-task \
  --goal "修好 parser 空输入报错" \
  --write-scope "src/parser/**, tests/test_parser.py" \
  --gate-cmd "python -m unittest tests.test_parser -q" \
  --retry-limit 3
python -m mcv --json --root . gate --task T-001
python -m mcv --json --root . promote-fact --task T-001 \
  --text "pytest tests/parser 通过" \
  --evidence evidence/T-001-YYYYMMDD-HHMMSS.json --gate-exit 0
python -m mcv --json --root . check-scope --task T-001
```

所有命令输出 JSON；`--json` 同时关闭 TTY 彩蛋 / 横幅；门禁可选 `--no-record` 只运行不改黑板。Windows 用 `mcv.cmd`，PowerShell 建议统一 `python -m mcv`。检索、Handoff、教训 / 记忆与完整闭环示例见 [docs/ONBOARDING.md](docs/ONBOARDING.md)、[docs/RETRIEVAL.md](docs/RETRIEVAL.md) 与 [docs/HUMAN_PROTOCOL.md](docs/HUMAN_PROTOCOL.md)。

## 目录与核心约定

完整目录树与模块职责见 [docs/DESIGN.md](docs/DESIGN.md) §2。顶层：`mcv/`（薄层实现）、`gates/`（门禁入口）、`contracts/`、`blackboard/`、`handoff/`、`evidence/`、`toolbox/`、`assets/`、`docs/`、`tests/`、`scripts/`；`dsh-plugin/` 是可选件。

| 概念 | 一句话 | 详见 |
| --- | --- | --- |
| TaskContract | `contracts/T-XXX.md`：goal、write_scope、gate_cmd、retry_limit、检索策略等 | [DESIGN §3.1](docs/DESIGN.md) |
| 死命令门禁 | 只认 exit 0 + `evidence/*.json`（超时 124 / 启动异常 125），不做智能判断 | [DESIGN §3.2](docs/DESIGN.md) |
| 极简黑板 | `STATE.md` / `tasks/T-XXX.json` / `FACTS.jsonl`（只追加）；写路径持 `.mcv.lock`，拿不到锁 fail-closed | [DESIGN §3.3](docs/DESIGN.md) |
| AT Field | `check-scope` 比对 `write_scope`；越界 `path_denied`（exit 2）+ scope 证据 | [DESIGN §3.6](docs/DESIGN.md) |
| 根解析 | 数据根：`--root` > `MCV_ROOT` > 向上最近的 `.mcv-root` > 当前目录；代码根由 import 位置决定 | [DESIGN §3.7](docs/DESIGN.md) |
| 检索 / 教训 / 记忆 | 三层检索 + `full_ref` 回读；教训证据阶梯 E0–E4；会话记忆会遗忘但事故永不遗忘 | [RETRIEVAL](docs/RETRIEVAL.md) · [MEMORY](docs/MEMORY.md) |
| HITL | 模型不能自批 `approve`；`handoff` 是结构化人类裁决单，不是审批替代品 | [HUMAN_PROTOCOL](docs/HUMAN_PROTOCOL.md) |
| 硬约束 / 默认工作方式 | 零第三方依赖、不提交运行产物、不伪造验证等 | [AGENTS.md](AGENTS.md) |
| 彩蛋 | 6 步清单首次达成各响一次（按工作区记账）；`MCV_EASTER_EGG=0` 全关，`MCV_EGG_FORCE=1` 允许非 TTY 触发 | [ONBOARDING](docs/ONBOARDING.md) |

> 硬性约束与默认工作方式只在 [AGENTS.md](AGENTS.md)；数据契约字段只在 [docs/DESIGN.md](docs/DESIGN.md) §3；声明字段的事实层 / 语义层分界只在 [docs/CONVENTIONS.md](docs/CONVENTIONS.md)。

## 文档

- [docs/ONBOARDING.md](docs/ONBOARDING.md)：新用户教程、6 步展开清单与彩蛋触发时机
- [docs/CONVENTIONS.md](docs/CONVENTIONS.md)：约定与 how-to——事实层 / 语义层的分界、经验与尺规的候选-拍板流程、与宿主记忆能力的对接
- [docs/MEMORY.md](docs/MEMORY.md)：教训总结机制（证据阶梯 + intake）与记忆机制（事件唯一真相 + 遗忘设计）
- [docs/DESIGN.md](docs/DESIGN.md)：设计原则、目录与模块、数据契约、闭环、边界、落地 / 未落地
- [docs/RETRIEVAL.md](docs/RETRIEVAL.md)：三层检索、预算、provenance、外部策略、回读、限制
- [docs/HUMAN_PROTOCOL.md](docs/HUMAN_PROTOCOL.md)：CR、异步 Handoff、拒绝带理由、双向上发
- [docs/DSH_INTEGRATION.md](docs/DSH_INTEGRATION.md)：dsh 插件 `mcv` 工具、安装路线、参数、加载验证
- [docs/VERIFY.md](docs/VERIFY.md)：一键验收、命令输出、故障排查
- [moss/INDEX.md](moss/INDEX.md)：工作入口导航
- [AGENTS.md](AGENTS.md)：硬约束、默认工作方式与验收口径

## 验证

```bash
python scripts/verify.py      # 唯一硬门禁（跨平台，纯标准库）；bash scripts/verify.sh 为兼容入口
```

预期：Python 单元测试 + 插件冒烟 + 文档检查 + MCV 运行态隔离全部通过（实际数字与分阶段命令见 [docs/VERIFY.md](docs/VERIFY.md)）。

## 彩蛋 / 版本

```text
mcv --version
MCV 1.0.0 — answer=42, towel=onboard
```

运行产物不入 Git；换机器 `git clone` + 跑测试即可拉起基地车。
