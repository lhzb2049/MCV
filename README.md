# MCV — Misaka-CentralDogma-Vehicle（御坂-中央教条-基地车）

> **副标题：可验证格式塔 Harness / 数字蜂群基地车** —— 宿主优先 · TaskContract · 确定性门禁 · 极简黑板 · 证据链 · 按需检索。

MCV 是一层薄的、可迁移的工作制度：宿主（dsh / Cursor / Claude Code / Codex / WorkBuddy 等）负责沙箱、权限审批、子 Agent 与执行循环；工蜂在 `write_scope`（AT Field）内宽进试错；出口只认**确定性门禁退出码 + 证据**；只有绿证据才能追加事实；只有重试超限 / 真歧义 / 高危才生成 Handoff 叫醒人类（Terminal Dogma）。

**入口：** `python -m mcv` / `mcv.cmd` / `bin/mcv`；兼容别名 `moss`（`moss.cmd` / `bin/moss` / `python -m moss`）转到同一 CLI。dsh 插件提供 `mcv` 工具与 `moss` 别名工具。旧 MOSS-Lite 重型引擎已移除。

**新用户从这里开始：** [AGENTS.md](AGENTS.md) 第 0 节是完整教程与 6 步任务清单（拉取仓库 → 本机环境 → 系统自检 → 正式展开 → 第一条任务 → 子代理派遣）。每一步都有语音 + 系统通知彩蛋；`python -m mcv checklist` 可打印机器可读清单。

## 快速开始（零依赖）

```bash
python -m mcv --version
python -m mcv --json --root . status

# 1) 新项目可幂等初始化骨架（仓库本身已带骨架）
python -m mcv --json --root . init --project demo

# 2) 立合同 + 任务黑板
python -m mcv --json --root . new-task \
  --goal "修好 parser 空输入报错" \
  --write-scope "src/parser/**, tests/test_parser.py" \
  --gate-cmd "python -m unittest tests.test_parser -q" \
  --retry-limit 3

# 3) 工蜂干活后跑确定性门禁（绿 exit 0 / 红 exit 1），自动回写黑板
python -m mcv --json --root . gate --task T-001
python -m mcv --json --root . status --task T-001

# 4) 只凭门禁绿证据追加事实；AT Field 越界 fail-closed（exit 2）
python -m mcv --json --root . promote-fact --task T-001 \
  --text "pytest tests/parser 通过" \
  --evidence evidence/T-001-YYYYMMDD-HHMMSS.json --gate-exit 0
python -m mcv --json --root . check-scope --task T-001

# 5) 检索 / 回读 / 获取人类裁决
python -m mcv --json retrieve "空输入" --scope internal
python -m mcv --json retrieve --full "lessons.jsonl#L1"
python -m mcv --json handoff --task T-001 --reason ambiguous \
  --ask "选 A 还是 B？" --option A --option B
```

所有命令输出 JSON；`--json` 同时关闭 TTY 彩蛋 / 横幅。门禁可选 `--no-record` 只运行不改黑板。Windows 用 `mcv.cmd`，PowerShell 建议统一 `python -m mcv`。

## 目录结构

```text
.
├─ mcv/                    # MCV 薄层（纯标准库）
│  ├─ contracts.py         # TaskContract 解析 / 渲染 / 校验
│  ├─ gate.py              # 确定性门禁引擎
│  ├─ board.py             # STATE / FACTS / tasks / handoff
│  ├─ warden.py            # AT Field：write_scope 边界检查
│  ├─ lessons.py           # lessons.jsonl
│  ├─ onboarding.py        # 6 步展开清单、doctor、步骤彩蛋、OS 通知
│  ├─ branding.py          # 横幅 / 音频彩蛋（TTY / JSON / CI 安全）
│  ├─ cli.py / __main__.py # `python -m mcv`
│  └─ retrieval/           # 检索薄层：internal / skills / external
├─ gates/run_gate.py       # 门禁脚本入口（复用 mcv.gate）
├─ contracts/              # TEMPLATE.md、CR-TEMPLATE.md
├─ blackboard/             # STATE.md、FACTS.jsonl、tasks/（运行态 gitignore）
├─ handoff/                # TEMPLATE.json；具体 T-XXX.json 运行态 gitignore
├─ evidence/               # 门禁 / 越权证据（运行态 gitignore）
├─ toolbox/INDEX.md        # 稳定尺规索引（摘要 + full_ref 全文）
├─ moss/                   # 导航 INDEX.md + python -m moss 兼容别名
├─ lessons.jsonl           # 成功 SOP / 失败反例，一行一条
├─ assets/                  # mcv_deploy.wav + assets/voice/*.mp3（MisakaNet voice cues）
├─ docs/                   # DESIGN / HUMAN_PROTOCOL / RETRIEVAL / VERIFY / DSH_INTEGRATION
├─ dsh-plugin/             # 注册 mcv 工具 + moss 别名（Node 内置模块）
├─ tests/                  # test_mcv.py、test_mcv_retrieval.py、test_mcv_onboarding.py
├─ scripts/                # verify.sh、check_docs.py、check_isolation.py
├─ bin/mcv, bin/moss       # POSIX 启动器；Windows：mcv.cmd / moss.cmd
└─ AGENTS.md
```

## 核心约定

| 概念 | 实现 |
| --- | --- |
| TaskContract | `contracts/T-XXX.md`：goal、write_scope、gate_cmd、retry_limit、retrieval 策略等；CLI 生成 / 校验 |
| 死命令门禁 | `mcv gate --task` 只认 exit 0 + `evidence/*.json`；超时 124、启动异常 125；不做智能判断 |
| 极简黑板 | `STATE.md`（单写者）、`tasks/T-XXX.json`、`FACTS.jsonl`（只追加）；重试超限自动 Handoff 并 `blocked` |
| 证据入事实 | `promote-fact` 只接受同任务、`passed=true && exit_code=0` 且位于 `evidence/` 内的 JSON；伪造 / 越界 / 不匹配拒绝 |
| AT Field | `check-scope` 比对 `write_scope` 与显式路径或 `git status`；越界 `path_denied`（exit 2）+ scope 证据 + 人类日志 |
| 检索 | internal BM25-like（CJK bigram + ASCII）；skills 索引摘要 → `full_ref` 全文；external 单源抓取落盘、标记 `untrusted`、带预算 / provenance |
| HITL | 模型不能自批 `approve`；MCV 不执行高危动作，宿主 approval 负责；`handoff` 是结构化的人类裁决单，不是审批替代品 |
| 彩蛋 | 6 步展开清单见 [AGENTS.md](AGENTS.md)：`mcv celebrate <step>` 播放 `assets/voice/*.mp3` + 系统通知；首次 `mcv init` 自动横幅 + `mcv_deploy.wav` + 通知；`verify.sh` 成功自动 `lesson-found.mp3`；`MCV_EASTER_EGG=0` 全关；agent / 非 TTY 可显式 `MCV_EGG_FORCE=1` 触发语音 + 通知（横幅仍只在 TTY 打印）；语音 + 通知经每用户 FIFO 队列逐个交付，并发 / 连续触发不重叠（自动触发后不要重复手动 `celebrate` 同一步） |

## 文档

- [docs/DESIGN.md](docs/DESIGN.md)：设计原则、数据契约、闭环、边界、当前落地 / 未落地
- [docs/RETRIEVAL.md](docs/RETRIEVAL.md)：三层检索、预算、provenance、外部策略、回读、限制
- [docs/HUMAN_PROTOCOL.md](docs/HUMAN_PROTOCOL.md)：CR、异步 Handoff、拒绝带理由、双向上发
- [docs/DSH_INTEGRATION.md](docs/DSH_INTEGRATION.md)：dsh 插件 `mcv` 工具与 `moss` 别名、参数、加载验证
- [docs/VERIFY.md](docs/VERIFY.md)：一键验收、命令输出、故障排查
- [moss/INDEX.md](moss/INDEX.md)：工作入口导航

## 验证

```bash
bash scripts/verify.sh                    # 唯一硬门禁
python -m unittest discover -s tests -v
node dsh-plugin/test/tool_smoke.mjs
python scripts/check_docs.py
python scripts/check_isolation.py
```

预期：Python 测试 + 插件冒烟 + 文档检查 + MCV 运行态隔离全部通过（实际数字见 [docs/VERIFY.md](docs/VERIFY.md)）。

## 彩蛋 / 版本

```text
mcv --version
MCV 1.0.0 (MOSS-Lite compatible) — answer=42, towel=onboard
```

运行产物不入 Git；换机器 `git clone` + 跑测试即可拉起基地车。
