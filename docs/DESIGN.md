# MCV 设计文档

**MCV = Misaka-CentralDogma-Vehicle（御坂-中央教条-基地车）**
**副标题：可验证格式塔 Harness / 数字蜂群基地车**
**入口：** `mcv`（新默认）；`moss` 为同一实现的兼容别名。

> 一台可迁移的基地车：展开后是项目 Geofront；工蜂是可替换的 Misaka Network；铁律是 Central Dogma 死命令门禁与 AT Field 边界；最高禁区是 Terminal Dogma（人类 HITL）；统合记忆是极简黑板 + 经验索引；人类是唯一合法外部接口与品味 Oracle。

本仓库已按 2026-12-16 分享对话的 MCV 主设计 + 检索增强补充完成改造。旧 MOSS-Lite 重型引擎、旧测试、旧文档与历史记录已移除；`core/`、`adapters/`、`agents/`、`skills/`、`config/`、`memory/`、`records/` 等不再存在。`moss` 仅保留命令名 / 工具名兼容，行为完全由 `mcv` 提供。

## 1. 设计原则

1. **宽进严出**：工蜂在宿主沙箱 / 工作区内宽进试错；出口只认确定性门禁、测试、断言、退出码与证据。LLM 自称“完成”无效。
2. **极简通信**：Agent 之间不聊天、不辩论；只递工单、状态、证据指针、产物路径。正常成功静默，异常才亮灯。
3. **宿主优先**：沙箱、权限弹窗、子 Agent 派生、重试循环、上下文管理复用宿主（dsh / Cursor / Claude Code / Codex / WorkBuddy 等）。MCV 只保留合同、门禁、极简黑板、经验索引、检索薄层与少量高危闸门。
4. **文件结构即制度**：目录 / 模块 / 接口契约 = 任务边界、作用域边界、并发合并边界。共享文件单写者。
5. **生成 ≠ 生效**：任何自升级、技能入库、规则变更必须经过门禁 / 沙箱 / 人类审批、可回滚；非 TTY 默认 fail-closed。
6. **人类不是审批机器**：HITL 只守不可逆高危、安全红线、真歧义、连续失败超限、主观品味；模型不能自批 `approve`。
7. **双向进化**：硅基沉淀成功 SOP + 失败模式；碳基沉淀偏好、暗知识、变更原因。品味可主观，事实与门禁必须硬。
8. **模型能力内化**：不强制 Planner / Worker / Critic 多轮角色扮演与辩论；给 TaskContract + 边界即可；执行循环由宿主承担。
9. **多 Agent 辩论已划掉**：收敛靠确定性门禁 / 反例 / 断言，不靠合议吵架。Central Dogma 是治理与门禁中枢，不是投票系统。
10. **基地车可迁移，运行态不上发**：Git 是基因库；换机器 `git clone` + 跑测试即可拉起。记忆原文 / 证据 / 沙箱 / 密钥不上发。

## 2. 目录结构

```text
MCV/
├─ mcv/                    # MCV 薄层（Python 标准库）
│  ├─ contracts.py         # TaskContract 解析 / 校验 / 渲染
│  ├─ gate.py              # 确定性门禁引擎
│  ├─ board.py             # STATE / FACTS / tasks / handoff
│  ├─ warden.py            # AT Field：write_scope 边界检查
│  ├─ lessons.py           # lessons.jsonl
│  ├─ onboarding.py        # 6 步展开清单 / doctor / celebrate / OS 通知
│  ├─ branding.py          # 横幅 / 音频彩蛋 / 每用户 FIFO 交付队列，TTY / JSON / CI 安全
│  ├─ cli.py / __main__.py # `python -m mcv`
│  └─ retrieval/           # internal / skills / external；evidence_store；sources.yaml
├─ gates/run_gate.py       # 门禁脚本入口（复用 mcv.gate）
├─ contracts/              # TEMPLATE.md、CR-TEMPLATE.md
├─ blackboard/             # STATE.md、FACTS.jsonl、tasks/（运行态 gitignore）
├─ handoff/                # TEMPLATE.json；具体 T-XXX.json 运行态 gitignore
├─ evidence/               # 门禁 / 越权证据（运行态 gitignore）
├─ toolbox/INDEX.md        # 稳定尺规索引（摘要 + full_ref 全文）
├─ moss/                   # 导航 INDEX.md + `python -m moss` 兼容别名
├─ lessons.jsonl           # 成功 SOP / 失败反例，一行一条
├─ assets/                  # mcv_deploy.wav + assets/voice/*.mp3（MisakaNet cues）+ README
├─ docs/                   # DESIGN / HUMAN_PROTOCOL / RETRIEVAL / VERIFY / DSH_INTEGRATION
├─ dsh-plugin/             # 注册 mcv 工具 + moss 别名（Node 内置模块）
├─ tests/                  # test_mcv.py、test_mcv_retrieval.py
├─ scripts/                # verify.sh、check_docs.py、check_isolation.py
├─ bin/mcv, bin/moss       # POSIX 启动器；Windows：mcv.cmd / moss.cmd
├─ AGENTS.md
└─ README.md
```

- 不建数据库、不做常驻看板 / Eye 服务、不做辩论。
- `evidence/`、`blackboard/tasks/`、具体 `handoff/T-*.json`、`mcv/retrieval/evidence_store/` 不入 Git（见 `.gitignore`）。
- `moss` 入口：`moss.cmd`、`bin/moss`、`python -m moss`，全部转发到 `mcv.cli.main`。

## 3. 核心数据契约

### 3.1 TaskContract（`contracts/T-XXX.md`）

模板见 `contracts/TEMPLATE.md`。字段：

| 字段 | 说明 |
| :--- | :--- |
| `task_id` | `T-XXX`，也是证据 / 黑板文件名的一部分 |
| `goal` / `deliverable` | 一句话目标、产物路径或摘要要求 |
| `write_scope` | 必填；可写 glob（逗号分隔），AT Field 的边界 |
| `read_scope` | 可选只读依赖 |
| `gate_cmd` | 必填；确定性命令，退出码 0 才算通过 |
| `gate_timeout_sec` / `retry_limit` | 门禁超时与允许的重试次数 |
| `trigger_explicit` | GUI / CUA / 联网搜索等显式声明；`allow_external=true` 时必填 |
| `constraints` / `risk_notes` | 正式书面约束、高危说明（高危仍交宿主审批） |
| `context_refs` | 可选检索关键词 / 索引 |
| `retrieval` | `allow_external`、`allowed_sources`、`require_citations`、`max_retrieval_rounds` |

解析只读第一个 `## ` 之前的 `- key: value` 顶层字段；`retrieval` 支持缩进子列表或单行 `key=value; ...`。非法 task_id、缺 goal / gate_cmd / write_scope、超时 / 重试 / 轮数非法、`allow_external=true` 但无 `trigger_explicit` 一律 `ContractError`（fail-closed）。CR 模板在 `contracts/CR-TEMPLATE.md`。

### 3.2 Gate Runner（`gates/run_gate.py` / `mcv.gate`）

```bash
python gates/run_gate.py --cmd "python -m unittest -q" --task-id T-001 [--cwd .] [--timeout 300] [--evidence-dir evidence] [--root .]
python -m mcv gate --task T-001               # 命令 / 超时来自合同，跑完写回黑板
python -m mcv gate --cmd "..." --task-id T-000 # 无合同直接运行（不写黑板）
```

输出 JSON：`task_id, passed, exit_code, timed_out, duration_ms, evidence, stdout_tail, stderr_tail`。
证据文件：上述字段 + 完整 `cmd / cwd / stdout / stderr / created_at`。

- 只认 `passed == true` 且 `exit_code == 0` 且未超时；超时 124；启动异常 125；脚本退出码 0 / 1，调用错误 2。
- 不做智能判断；文件名 `evidence/T-XXX-YYYYMMDD-HHMMSS.json`，同秒冲突加 `-2`。
- 对 `mcv gate --task`：绿 → 任务 `done`、STATE `gate_status=green`；红 → `retry_count += 1`、`gate_status=red`；`retry_count > retry_limit` 自动写 `handoff/T-XXX.json`、任务 `blocked`、STATE `blocked=true`。

### 3.3 极简黑板

- **`blackboard/STATE.md`**：`project, goal, active_task, current_stage, gate_status, blocked, last_evidence, next_hint, updated_by, updated_at`。单写者，原子替换写入。
- **`blackboard/FACTS.jsonl`**（只追加）：`{task_id, fact, evidence, gate_exit, ts}`。`mcv promote-fact` 只接受位于 `evidence/` 内、合法 JSON、`task_id` 相符、`passed is True`、`exit_code == 0`、且 `--gate-exit 0` 的证据；其余 `FactRejected` 零写入。
- **`blackboard/tasks/T-XXX.json`**：`task_id, status, contract, write_scope, last_gate{exit,evidence,passed,timed_out}, open_issues[], handoff_note, retry_count, retry_limit, handoff, rounds, created_at, updated_at`。

### 3.4 Handoff Pack（`handoff/T-XXX.json`）

只在 `retry_exceeded` / `ambiguous` / `high_risk` 生成：`task_id, reason, evidence[], ask, current_state, options[], created_at`。
`python -m mcv handoff --task T-XXX --reason ambiguous --ask "..." [--option ...] [--current-state ...]`；重试超限由 board 自动生成。写入 handoff 时任务 `blocked`、STATE `blocked=true`。正常成功不生成。

### 3.5 Lessons 与 toolbox

`lessons.jsonl` 一行一条：`type, gate, result(pass|fail|sop), cause, fix, scope, ts`（可选 `tags`）。`python -m mcv lesson add/list`，只追加，不自动写规则。
`toolbox/INDEX.md` 只收稳定尺规：`## <name>` 小节 + `summary / full / entry / support / check / avoid`；检索时给出摘要与角色标签，入围后可 `full_ref` 回读全文。格式见该文件自身。

### 3.6 AT Field（`mcv check-scope`）

- 输入：`--path` 显式路径（可重复）或省略读 `git status --porcelain --untracked-files=all`；
- 放行：匹配 `write_scope`，或系统运行态路径（`evidence/`、`blackboard/`、`handoff/`、检索 `evidence_store/`、本任务合同）；
- 越界：`{"ok":false,"error":"path_denied","violations":[...]}`，CLI exit 2；写 `evidence/T-XXX-*-scope.json`（`kind=scope_denial, passed=false, exit_code=126`）；人类 stderr 加 `[AT FIELD] path_escape rejected — write_scope violated`（`--json` / `--quiet` / `MCV_EASTER_EGG=0` 关闭）。
- 相对路径先按 root 解析再判定是否越界；`../outside` 即使在 root 内存在也不能冒充 `**` 的合法路径。绝对路径越出 root 即违规。

## 4. 最小闭环

```text
[Owner 给目标]
   → 读 moss/INDEX.md，按需 mcv retrieve
   → mcv new-task ...：contracts/T-XXX.md + blackboard/tasks/T-XXX.json
   → 宿主派生工蜂（沙箱 / 原生子 Agent），在 write_scope 内宽进试错
   → 不可逆高危：暂停，走宿主原生 approval → HITL
   → mcv gate --task T-XXX
        ├─ 绿：黑板 done / STATE green → 最小回执 artifact + evidence
        │      可选 mcv promote-fact ...（只凭绿证据）
        └─ 红：读 evidence 尾部错误 → 重试（≤ retry_limit）
                  └─ 超限 / 真歧义 / 高危 → handoff → 停止，交还人类
   → 交付前 mcv check-scope --task T-XXX（越界 fail-closed）
```

最小回执 JSON：

```json
{"status":"done|failed|need_human","artifact":"...","gate_exit":0,"evidence":"...","note":""}
```

## 5. 权限与 HITL

- **默认放开（宿主沙箱内）**：读 / 搜索 / 查资料；工作区内写文件、改代码、删自己的临时文件；跑脚本 / 测试；自动重试、拆小步；按需使用宿主技能 / 工具。
- **仅高危才弹 HITL**：不可逆删除 / 覆盖仓库外路径；外发（邮件、上传、外部 API 有副作用调用）；付费 / 超预算；物理 GUI / 系统级操作；修改宪法 / 密钥 / 核心配置 / 门禁；明显越出工程根目录的破坏动作。
- **红线**：模型只能请求 `ask / deny`，`approve` 只能人工开启；非 TTY / 无审批环境默认 fail-closed；能回滚的不问，不可逆的必问。
- **实现**：脚本 / 黑板 / 检索层不执行外发 / 删除类动作，也没有自批通道；高危执行由宿主 approval 负责。`handoff` 是结构化的人类裁决单，不是审批替代品。

## 6. 文件结构、并行与换班

1. 文件结构即边界：按模块 / 目录 / 契约拆任务，`write_scope` 明确。
2. 共享文件单写者：`STATE.md`、`FACTS.jsonl` 提升、`tasks/T.json` 主更新只由主控写；工蜂默认只读。
3. 依赖与契约先冻结：跨模块任务拆成“契约变更 → 分模块实现 → 集成门禁”。
4. 并行子 Agent 隔离：独立 worktree / 沙箱 / 输出目录；禁止同文件并发写；共享文件提交 patch，由主控合并。
5. 换班只带目标、状态、门禁失败证据、`write_scope`、剩余重试、黑板摘要；不带旧聊天全文。
6. 草稿脚本用完即弃；候选级需固定契约才登记；稳定尺规需通过率 / 复用 / 跨项目达标 + HITL 才进 `toolbox/`。

## 7. 人类侧协议与 Git 分级

- 人类协议见 `docs/HUMAN_PROTOCOL.md`：CR 显式化（模板 `contracts/CR-TEMPLATE.md`）、异步 Handoff、拒绝必须带理由 / 选项、偏好库与审批噪声控制。
- **可进 Git（基因）**：`mcv/`、`gates/`、合同模板、`toolbox/`、`docs/`、测试、脚本、`moss/INDEX.md`、脱敏 `lessons.jsonl`。
- **不进 Git（运行态 / 隐私 / 大文件）**：`.env` / Key；`evidence/`、`blackboard/tasks/`、具体 `handoff/T-*.json`、检索 `evidence_store/`、缓存、日志；单文件 >100MB 二进制 / 模型 / 音频。彩蛋音频 `assets/mcv_deploy.wav` 仅 83KB（1.88s），已随仓库提交。
- 分支：`main` 稳定基因（可打 `known-good-YYYYMMDD`）；`lab/*` 本地试验田不上发；`project/<id>` 项目办公室，结束只合入脱敏教训与毕业尺规。

## 8. 彩蛋

- **首次正式展开完成后**：`mcv init` 实际创建了骨架文件（新项目首次展开）时，若交互 TTY 且非 `--json` / `--quiet` / CI，打印三行启动横幅，并把 `assets/mcv_deploy.wav` 入队；`celebrate` 与 `verify.sh` 的语音 + 通知同样入队。条目写入每用户 FIFO 队列（默认系统临时目录 `mcv-eggs-<user>`，可用 `MCV_EGG_QUEUE_DIR` 覆盖），由单个 detached 后台工人持有目录锁按 ticket 序号逐条交付（先完整播放语音，再弹通知），父 CLI 不等待。连续 / 并发触发不会重叠或乱序；但 `verify.sh` 与首次 `init` 已自动触发后，再手动 `celebrate` 同一步仍会重复排队。重复 `init`、普通命令、`--json` / `--quiet` 均不打印横幅 / 不自动播放；`--root` 指向新文件夹时音频素材仍取自 MCV 基础仓库的 `assets/`。
- 音频文件缺失时仅 Windows 用 `winsound.Beep` 短序列；其他平台静默；不阻塞主流程。
- 环境：`MCV_EASTER_EGG=0` 全关；`MCV_DEPLOY_AUDIO=1` 强制调度音频；`MCV_EGG_FORCE=1` 允许 agent / 非 TTY 触发语音 + 通知（仍尊重 `--quiet` / `--json` 与 `MCV_EASTER_EGG=0`；三行横幅仍只在真实 TTY 打印，避免污染 JSON / 管道）。
- `[AT FIELD] path_escape rejected — write_scope violated`：越界人类 stderr；`[TERMINAL DOGMA] override refused — fail-closed`：`mcv/branding.py` 提供的日志 helper。
- `mcv --version` / `moss --version`：`MCV 1.0.0 (MOSS-Lite compatible) — answer=42, towel=onboard`。
- **6 步展开清单（完整教程在 `AGENTS.md` 第 0 节）**：`repo → env → verify → unfold → task → subagent`。每步成功对应语音 + 文字通知：`connect-success.mp3`（仓库 / 子代理）、`pair-success.mp3`（环境 / 第一任务）、`lesson-found.mp3`（系统自检）、`mcv_deploy.wav`（正式展开）；任何一步失败可用 `--failed` 触发 `failure-warning.mp3`。`python -m mcv checklist` 列出清单，`python -m mcv celebrate <step> [--failed] [--detail ...]` 手动点火；`mcv doctor` 只读检查 repo / Python / Node / Git / Bash；`verify.sh` 全绿后自动 `celebrate verify`，首次 `init` 自动 `celebrate unfold` 的横幅、音频与通知。语音素材与 Apache-2.0 许可见 `assets/voice/README.md`。文字彩蛋通过 Windows Toast（Linux `notify-send`）通知展示。

## 9. 落地状态与未落地

| 阶段 | 状态 |
| :--- | :--- |
| P1 合同 + 门禁 + 导航 | ✅ TaskContract、`gates/run_gate.py`、`lessons.jsonl`、`moss/INDEX.md` |
| P2 极简黑板 | ✅ STATE / FACTS / tasks / handoff；单写者靠流程约定 + 原子替换（无跨进程锁） |
| P3 经验与换班 | ✅ lessons 读写、检索、超限自动 Handoff；自动把检索结果注入宿主上下文未接管（由宿主 Agent 调用闭环） |
| P4 稳定工具箱 | 🟡 INDEX 两级检索 + 全文回读已落地；毕业统计 / HITL 自动化未做 |
| P5 可选加法 | 🟡 AT Field、检索薄层、6 步展开清单（语音 + 通知彩蛋）已落地；下列未做 |

**未落地（不宣称完成）**：ResourceGuard（准入 / 背压 / 硬熔断 / 临时目录 delta 门禁）、常驻 Eye、Secretary、CR 状态机自动化、MCP 动态工具连接、向量 / rerank、内置外部搜索引擎、cache 实现、技能毕业统计自动化、人类回填自动消费、长期成熟线指标实测。

## 10. 验收口径

1. 连续 5 条同类任务门禁通过率 ≥60%，失败原因可归类（长期指标，未测）。
2. 临时目录 delta=0、无僵尸进程（未实现独立 ResourceGuard；测试用 Python 临时目录自动清理）。
3. 超限 / 歧义能生成最小 Handoff；无人值守 8h 人工介入 ≤3 次（长期未测）。
4. 无证据条目 0 条进入 `FACTS.jsonl`；越权 / 绕门禁 fail-closed 并留证据（已有负样本测试）。
5. 错误规则 / 自升级 1 分钟内可回滚（依赖 Git / tag；自动化未做）。
6. 至少 2 种确定性验证可替换（门禁命令本身可替换）。
7. 重复同类报错二次命中历史 lessons（检索可用，长期统计未做）。
8. 正常成功静默；Agent 间无长对话 / 全量日志互传（协议约定 + 板面字段约束）。

## 11. 一句话总览

**MCV 是一台可迁移的数字基地车：人给目标与品味，宿主给手脚与沙箱，Misaka 工蜂在 AT Field 内宽进试错，Central Dogma 用死命令门禁严出，黑板留信息素与证据，教训进 lessons 与 Git 基因库；不可逆高危才叫醒 Terminal Dogma 里的人类。**
