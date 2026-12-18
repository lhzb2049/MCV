# MCV 设计文档

**MCV = Misaka-CentralDogma-Vehicle（御坂-中央教条-基地车）**
**副标题：可验证格式塔 Harness / 数字蜂群基地车**
**入口：** `mcv`（唯一入口）。旧 `moss` 兼容别名与 MOSS-Lite 引擎已彻底移除。

> 一台可迁移的基地车：展开后是项目 Geofront；工蜂是可替换的 Misaka Network；铁律是 Central Dogma 死命令门禁与 AT Field 边界；最高禁区是 Terminal Dogma（人类 HITL）；统合记忆是极简黑板 + 经验索引；人类是唯一合法外部接口与品味 Oracle。

本仓库已按 2026-12-16 分享对话的 MCV 主设计 + 检索增强补充完成改造。旧 MOSS-Lite 重型引擎、旧测试、旧文档与历史记录已移除；`core/`、`adapters/`、`agents/`、`skills/`、`config/`、`memory/`、`records/` 等不再存在。`moss` 只剩目录名 `moss/INDEX.md`（导航文件），不再是命令或工具名。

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
│  ├─ locking.py           # 黑板单写者文件锁（POSIX flock / Windows msvcrt）
│  ├─ rooting.py           # 根解析：.mcv-root 标记 + 代码根 / 数据根分离
│  ├─ warden.py            # AT Field：write_scope 边界检查
│  ├─ lessons.py           # lessons.jsonl
│  ├─ onboarding.py        # 6 步展开清单（数据在 assets/checklist.json）/ doctor / 首检点亮 / OS 通知
│  ├─ branding.py          # 横幅 / 音频彩蛋 / 每用户 FIFO 交付队列，TTY / JSON / CI 安全
│  ├─ util.py              # 通用小工具（utf8 stdio / 时间戳 / 原子写 / JSONL）
│  ├─ cli.py / __main__.py # `python -m mcv`
│  └─ retrieval/           # internal / skills；external 为可选模块（external.py）；sources.yaml
├─ gates/run_gate.py       # 门禁脚本入口（复用 mcv.gate）
├─ contracts/              # TEMPLATE.md
├─ blackboard/             # STATE.md、FACTS.jsonl、tasks/（运行态 gitignore）
├─ handoff/                # TEMPLATE.json；具体 T-XXX.json 运行态 gitignore
├─ evidence/               # 门禁 / 越权证据（运行态 gitignore）
├─ toolbox/INDEX.md        # 稳定尺规索引（摘要 + full_ref 全文）
├─ moss/                   # 导航 INDEX.md（入口导航）
├─ lessons.jsonl           # 成功 SOP / 失败反例，一行一条
├─ assets/                  # mcv_deploy.wav + voice/*.mp3 + checklist.json（清单事实源）+ *.ps1（彩蛋助手）
├─ docs/                   # ONBOARDING（教程）/ DESIGN / HUMAN_PROTOCOL / RETRIEVAL / VERIFY / DSH_INTEGRATION
├─ dsh-plugin/             # 注册 mcv 工具（Node 内置模块）；可选件：宿主非 DSH 可整个不要
├─ tests/                  # test_mcv.py、test_mcv_retrieval.py、test_mcv_onboarding.py、test_mcv_rooting.py
├─ scripts/                # verify.py（跨平台硬门禁）、verify.sh（兼容入口）、check_docs.py、check_isolation.py
├─ bin/mcv                 # POSIX 启动器；Windows：mcv.cmd
├─ .mcv-root               # 根标记：代码根 / 数据根的锚点
├─ AGENTS.md
└─ README.md
```

- 不建数据库、不做常驻看板 / Eye 服务、不做辩论。
- `evidence/`、`blackboard/tasks/`、具体 `handoff/T-*.json`、`mcv/retrieval/evidence_store/` 不入 Git（见 `.gitignore`）。
- 入口只有 `mcv`：`python -m mcv`、`mcv.cmd`、`bin/mcv`；旧 `moss` 系列已删除（不再维护兼容面）。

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

解析只读第一个 `## ` 之前的 `- key: value` 顶层字段；`retrieval` 支持缩进子列表或单行 `key=value; ...`。非法 task_id、缺 goal / gate_cmd / write_scope、超时 / 重试 / 轮数非法、`allow_external=true` 但无 `trigger_explicit` 一律 `ContractError`（fail-closed）。CR 为可选人类制度，仓库不提供 CR 模板（见 `docs/HUMAN_PROTOCOL.md`）。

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

**单写者从约定升级为机制**：所有写路径（`STATE.md` 读-改-写、`tasks/*.json`、`FACTS.jsonl` 追加、handoff）都持 `<root>/blackboard/.mcv.lock` 排他锁（POSIX `fcntl.flock` / Windows `msvcrt.locking`，纯标准库）。拿不到锁 → `LockBusy`（CLI 返回 `blackboard_busy`，exit 2），绝不静默丢更新；同一线程可重入，避免内部调用死锁。默认等待 10s（短暂占用排队即可），超时才 fail-closed。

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
- 系统路径除运行态目录外还包括工作区骨架：`.mcv-root`、`mcv.cmd`、`bin/mcv`（根标记与启动器不是任务产物）。
- 省略 `--path` 时读 `git status`；当前 root 不是 git 仓库 → `{"ok":false,"error":"scope_check_unavailable"}`（CLI exit 2），提示改用 `--path` 或先 `git init`，不抛裸 traceback。

### 3.7 根解析（代码根 / 数据根）

MCV 明确区分两个根：

- **代码根（code root）**：`mcv` 包所在目录，由 import 位置决定；`python -m mcv` 只能在代码根下运行，所以工作区里的启动器会先 `cd` 到代码根再执行。
- **数据根（data root）**：工作区（合同 / 黑板 / 证据所在）。解析优先级：`--root` > 环境变量 `MCV_ROOT` > 从当前目录向上最近的 `.mcv-root` 标记 > 当前目录。

`.mcv-root` 是 JSON 标记（`mcv_version / project / code_root / created_at`），`code_root` 尽量写相对路径，目录整体搬家后仍有效。`mcv init` 负责创建它，并在工作区生成 `mcv.cmd` 与 `bin/mcv` 启动器（钉住代码根与数据根）——因此「在工作区目录里直接跑 mcv」不再依赖 cwd 恰好是代码根，也不再有 `No module named mcv` 的坑。

dsh 插件同理拆分：`codeRoot` 向上找含 `mcv/__main__.py` 的目录（spawn 的 cwd，可用 `codeRoot` 配置或 `MCV_CODE_ROOT` 覆盖），`projectDir` 向上找 `.mcv-root`（工作区）；不再猜「已安装插件目录的上一级」。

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
2. 共享文件单写者：`STATE.md`、`FACTS.jsonl` 提升、`tasks/T.json` 主更新只由主控写；工蜂默认只读。机制上由黑板文件锁兜底（并发写会拿不到锁并 fail-closed，而不是互相覆盖）。
3. 依赖与契约先冻结：跨模块任务拆成“契约变更 → 分模块实现 → 集成门禁”。
4. 并行子 Agent 隔离：独立 worktree / 沙箱 / 输出目录；禁止同文件并发写；共享文件提交 patch，由主控合并。
5. 换班只带目标、状态、门禁失败证据、`write_scope`、剩余重试、黑板摘要；不带旧聊天全文。
6. 草稿脚本用完即弃；候选级需固定契约才登记；稳定尺规需通过率 / 复用 / 跨项目达标 + HITL 才进 `toolbox/`。

## 7. 人类侧协议与 Git 分级

- 人类协议见 `docs/HUMAN_PROTOCOL.md`：CR 显式化（**可选制度**：仓库不提供模板与状态机，需要时由人类自建）、异步 Handoff、拒绝必须带理由 / 选项、偏好库与审批噪声控制。
- **可进 Git（基因）**：`mcv/`、`gates/`、合同模板、`toolbox/`、`docs/`、测试、脚本、`moss/INDEX.md`、脱敏 `lessons.jsonl`。
- **不进 Git（运行态 / 隐私 / 大文件）**：`.env` / Key；`evidence/`、`blackboard/tasks/`、具体 `handoff/T-*.json`、检索 `evidence_store/`、缓存、日志；单文件 >100MB 二进制 / 模型 / 音频。彩蛋音频 `assets/mcv_deploy.wav` 仅 83KB（1.88s），已随仓库提交。
- 分支：`main` 稳定基因（可打 `known-good-YYYYMMDD`）；`lab/*` 本地试验田不上发；`project/<id>` 项目办公室，结束只合入脱敏教训与毕业尺规。

## 8. 彩蛋

- **首检即任务，之后不重复**：彩蛋不再是「每次运行都响一遍」的噪声，而是**展开清单每一步的完成反馈**。`mcv onboarding` 逐条判定 6 步的完成情况（判据探针在 `mcv/onboarding.py`，步骤文字在 `assets/checklist.json`），**首次达成的步骤各入队一次**；已响过的步骤自动跳过并返回 `skipped:true`（按工作区记账，标记写在系统临时目录，不污染仓库）。`scripts/verify.py` 末尾自动调用它，所以「第一次自检」就是整个仪式的点火时刻；`mcv init` 首次创建骨架时也走同一路径（`unfold` 步）。要重响显式 `--force`。
- 队列语义不变：条目写入每用户 FIFO 队列（默认系统临时目录 `mcv-eggs-<user>`，可用 `MCV_EGG_QUEUE_DIR` 覆盖），由单个 detached 后台工人持有目录锁按 ticket 序号逐条交付（先完整播放语音，再弹通知），父 CLI 不等待；连续 / 并发触发不会重叠或乱序。
- 跨平台脚本外置：语音播放与通知的 PowerShell 实现放在 `assets/play_cue.ps1` / `assets/notify.ps1`，Python 侧只负责调度（`-File` + base64 参数），不再把脚本文本塞进命令行。重复 `init`、普通命令、`--json` / `--quiet` 均不打印横幅 / 不自动播放；`--root` 指向新文件夹时音频素材仍取自 MCV 基础仓库的 `assets/`。
- 音频文件缺失时仅 Windows 用 `winsound.Beep` 短序列；其他平台静默；不阻塞主流程。
- 环境：`MCV_EASTER_EGG=0` 全关；`MCV_EGG_FORCE=1` 允许 agent / 非 TTY 触发语音 + 通知（仍尊重 `--quiet` / `--json` 与 `MCV_EASTER_EGG=0`；三行横幅仍只在真实 TTY 打印，避免污染 JSON / 管道）。
- `[AT FIELD] path_escape rejected — write_scope violated`：越界人类 stderr（`mcv/branding.py` 的 `log_path_denied`）。
- `mcv --version`：`MCV 1.0.0 — answer=42, towel=onboard`。
- **6 步展开清单（完整教程在 `docs/ONBOARDING.md`）**：`repo → env → verify → unfold → task → subagent`。每步成功对应语音 + 文字通知：`connect-success.mp3`（仓库 / 子代理）、`pair-success.mp3`（环境 / 第一任务）、`lesson-found.mp3`（系统自检）、`mcv_deploy.wav`（正式展开）；任何一步失败可用 `--failed` 触发 `failure-warning.mp3`。`python -m mcv onboarding checklist` 列出清单，`python -m mcv onboarding celebrate <step> [--failed] [--detail ...] [--force]` 手动点火，`python -m mcv onboarding doctor` 只读检查 repo / Python / Node / Git / Bash；`python scripts/verify.py` 全绿后自动跑 `mcv onboarding`（首检即任务），首次 `init` 自动点亮 `unfold` 的横幅、音频与通知。语音素材与 Apache-2.0 许可见 `assets/voice/README.md`。文字彩蛋通过 Windows Toast（Linux `notify-send`）通知展示。

## 9. 落地状态与未落地

| 阶段 | 状态 |
| :--- | :--- |
| P1 合同 + 门禁 + 导航 | ✅ TaskContract、`gates/run_gate.py`、`lessons.jsonl`、`moss/INDEX.md` |
| P2 极简黑板 | ✅ STATE / FACTS / tasks / handoff；单写者 = 流程约定 + 黑板文件锁（`<root>/blackboard/.mcv.lock`，跨进程排他）+ 原子替换 |
| P3 经验与换班 | ✅ lessons 读写、检索、超限自动 Handoff；自动把检索结果注入宿主上下文未接管（由宿主 Agent 调用闭环） |
| P4 稳定工具箱 | 🟡 INDEX 两级检索 + 全文回读已落地；毕业统计 / HITL 自动化未做 |
| P5 可选加法 | 🟡 AT Field、检索薄层、6 步展开清单（语音 + 通知彩蛋）已落地；下列未做 |

**未落地（不宣称完成）**：ResourceGuard（准入 / 背压 / 硬熔断 / 临时目录 delta 门禁）、常驻 Eye、Secretary、CR 状态机自动化、MCP 动态工具连接、向量 / rerank、内置外部搜索引擎、cache 实现、技能毕业统计自动化、人类回填自动消费、长期成熟线指标实测。

### 9.1 空转清单（哪些环节实际不产生作用）

本节是审计结果，**如实标注**：MCV 里有一部分环节只写下来、不产生机械效果。
审计之后已给其中几项补上**事实层**机械约束（语义层仍由人和 agent 协商，见 `docs/CONVENTIONS.md`）。

| 环节 | 实际状态 | 证据 |
| :--- | :--- | :--- |
| `write_scope` / `goal` / `gate_cmd` / `gate_timeout_sec` / `retry_limit` | **有机械约束** | AT Field 判定、门禁超时、超限自动 Handoff |
| `trigger_explicit` / `allow_external` / `allowed_sources` | **有机械约束** | 外部检索授权与来源白名单，不满足直接拒绝 |
| `evidence` → `promote-fact` | **有机械约束** | 只接受绿证据，伪造 / 越界 / 任务不符一律拒绝 |
| `deliverable` / `read_scope` | **有了事实层校验**：声明里点名的路径会被核对存在性（`read_scope_missing`） | `mcv/claims.py`；「做到什么程度算完成」仍由人和 agent 协商 |
| `constraints` / `risk_notes` | **只提示、不阻断**：非空时给出 `risk_hints`（逐条对照 / 走宿主 approval / `handoff --reason high_risk`） | `mcv/claims.py`；什么算高危由人和 agent 协商 |
| `context_refs` | **有机械约束**：`retrieve --task` 自动把这些词并入查询 | `mcv/retrieval/retrieve.py` |
| `retrieval.require_citations` | **有机械约束（部分）**：命中必须带 `citation`；**事实里引用的路径必须真实存在**，否则拒绝提升事实（`fact_rejected`） | `mcv/board.py` + `mcv/claims.py`；该不该引用、引用多细仍由人和 agent 协商 |
| `retrieval.max_retrieval_rounds` | **有机械约束**：限制检索分层推进（internal=1 / skills=2 / external=3），超出的层被跳过并写进 `rounds.skipped` | `mcv/retrieval/retrieve.py` |
| `lessons.jsonl` | **不再是「永远空」**：机器能从门禁证据挖候选（`mcv lesson suggest`），落库仍要人 / agent 点头 | `mcv/lessons.py` 的 `suggest_candidates` |
| `toolbox/INDEX.md` | **不再是「永远空」**：有毕业候选与阈值（`mcv toolbox candidates`），落库要人 / agent 点头（`mcv toolbox graduate`） | `mcv/toolbox.py` |
| handoff 的 `ambiguous` / `high_risk` 理由 | **只能手动触发**：`ambiguous` 是 CLI 的 `--reason` 默认值，`high_risk` 也只能显式指定。只有 `retry_exceeded` 是自动的（门禁连续失败 > `retry_limit`） | `mcv/board.py` 里 `_write_handoff` 的自动调用只有 `retry_exceeded` 一处；`ambiguous` / `high_risk` 只能由 `mcv handoff --reason` 产生 |
| `branding.play_deploy_audio` / `log_terminal_dogma` | **已删除**：无生产调用点，只被自测引用 | 本轮清理 |
| `Blackboard.read_handoff` | **无生产调用点**（只有自测在用），保留为读回交接包的公开 API | 保留但标注 |
| `mcv/retrieval/cache/` | **没有任何实现**：全仓库 0 处代码引用，只在 `.gitignore` 里留过规则 | 本轮已删目录 + 删规则 |
| `mcv/retrieval/evidence_store/` | 目录**不在库里**（无 .gitkeep），由 `mcv/retrieval/external.py` 运行时 `mkdir` 创建 | `.gitignore` 只忽略目录内容，不留死例外 |

> 结论：MCV 的机械约束集中在 **门禁 + AT Field + 证据链 + 黑板锁 + 声明核对** 五处；
> 剩下的语义判断（做到什么程度算完成、什么算高危、这条经验能不能毕业、什么时候该叫人类）
> **仍然是人和 agent 协商的事**——机器只提供事实与候选，不替人拍板。

### 9.2 dsh 插件是可选件（宿主检测 → 可执行安装动作）

插件**不是 MCV 的必需部件**：宿主不是 DSH 时，CLI + 黑板 + 门禁闭环完整可用；
仓库里没有 `dsh-plugin/` 时，`python scripts/verify.py` 的插件阶段 **SKIP 而不是 FAIL**。

| 能力 | 实现 | 说明 |
| :--- | :--- | :--- |
| 宿主探测 | `python -m mcv host` | 只读：`DSH_*` 环境变量 / PATH 上的 dsh / dsh 配置目录；`--host dsh` 可显式声明（agent 看得见宿主工具表，CLI 看不见） |
| 已装判定 | `mcv/hostenv.py` | 插件目录存在，或各 profile 的 `cordis.patch.yml` 里出现插件 id |
| 安装动作 | `next_action` + `plugin.install_routes` | agent 路线：`plugin_manager(action="install_bundle", target="<仓库>/dsh-plugin")`；GUI 路线：`Plugins → Add plugin` |
| 改名兼容 | `LEGACY_PLUGIN_IDS = ("moss-lite",)` | bundle 已从 `@local/moss-lite` 改名为 `@local/mcv`；旧 id 仍算「已装」，避免重复安装 |

**CLI 自己不做安装**：它看不到宿主的工具表，硬装等于绕过宿主的审批与版本管理。
agent 在 DSH 会话里读到 `mcv host` 的输出后，直接执行它给出的 `plugin_manager(...)` 即可；
**装完必须重载插件或新开宿主会话**（dsh Host 插件没有自动 HMR）。

### 9.3 声明字段的「事实层」补齐（T-005）

审计发现的空转位里，有几项可以补上**确定性**的事实校验，本轮已做：

| 环节 | 补上的机械面 | 实现 |
| :--- | :--- | :--- |
| 引用真实性 | 事实里点名的路径必须真实存在，否则拒绝提升事实 | `mcv/claims.py` + `mcv/board.py` |
| 交付物 / 只读依赖 | 声明路径存在性核对（缺失只提示） | `mcv/claims.py` + `mcv/warden.py` |
| 风险提示 | `constraints` / `risk_notes` 非空时给 `risk_hints` | `mcv/claims.py` |
| 取材关键词 | `context_refs` 并入检索查询 | `mcv/retrieval/retrieve.py` |
| 检索轮次 | `max_retrieval_rounds` 限制分层推进 | `mcv/retrieval/retrieve.py` |
| 引用标注 | 命中带 `citation`（文件 ref 或 URL + sha） | `mcv/retrieval/retrieve.py` |
| 经验 / 尺规不再永远空 | `lesson suggest` 挖候选、`toolbox candidates` + `graduate` 走毕业流程 | `mcv/lessons.py` + `mcv/toolbox.py` |

**仍然不自动的**：不自动写 `lessons.jsonl` / `toolbox/INDEX.md`，不自动生成 Handoff，不替宿主审批。
语义怎么定、何时该叫人类——见 `docs/CONVENTIONS.md`（含与宿主记忆能力的对接约定）。

### 9.4 抽出来的两套机制（教训总结 / 记忆）

从外部成熟方案里**抽出机制、独立实现**（零第三方依赖、不硬接线宿主）：

| 机制 | 借鉴自 | 独立实现 | 关键设计 |
| :--- | :--- | :--- | :--- |
| 教训总结 | MisakaNet（Ikalus1988/MisakaNet，Apache-2.0） | `mcv/lesson_ladder.py` + `mcv/intake.py` + `mcv/lessons.py` | 证据阶梯 E0→E4（E4 需 ≥2 个不同 client 复用，不能自写）；未命中 → intake（落空变成原料）；`lessons.jsonl` 只追加（lesson / intake / promotion / usage 四类条目） |
| 记忆 | dsh-brain-framework（1luoyun/dsh-brain-framework，AGPL-3.0） | `mcv/memory.py` | 事件是唯一真相（`memory/events.jsonl`），事实 / 程序是派生视图；遗忘是设计（衰减 → 休眠），**事故与教训永不遗忘**；动手前简报 `brief`；排序 = 相关度 × 强度 |

详见 `docs/MEMORY.md`。**边界**：不自动写基因库、不自动搬记忆、不引第三方依赖、不写宿主私有存储。

### 9.5 CI 红灯的定位与「测试暂存根」（本轮）

CI（`windows-latest`，Python 3.12 + Node 20）连续两次红，而本机门禁全绿——差别在**环境**，不在代码：

| 差异 | 本机 | CI | 后果 |
| :--- | :--- | :--- | :--- |
| 临时目录 | `tempfile` 判定系统 `%TEMP%` 可写 | 系统临时目录不可写时 `tempfile` **回退到 cwd** | 测试暂存区落进仓库 |
| 解释器 | Python 3.11 | Python 3.12 | 临时目录候选的判定行为不同 |

暂存区落进仓库会引出两个**与代码逻辑无关**的假故障：仓库根的 `.mcv-root` 被「向上找标记」命中（根解析优先级用例红）、
git 工作树把测试自己写的文件算成变更（git 不可用报错用例红）。

修法（只动事实层，不改产品语义）：测试暂存根由 `tests/scratch.py` 显式挑一个「仓库外 + 没有 git 祖先」的目录，
不再依赖系统临时目录位置；`tests/test_mcv_rooting.py` 的 `TestScratchIsolation` 锁住这个不变量。

顺带补的可观测性：`scripts/verify.py` 末行输出机器可读结论 `MCV-VERIFY result=... stages=...`，
CI 把它写进**步骤名**——job logs 需要 admin 权限，没有它时也能从公开 API 读到红在哪一阶段、哪些用例。

**续修（同一轮第三次 CI 红）**：`tests/scratch.py` 修完暂存根位置后，CI 上仍红一条
`TestRooting.test_launcher_pins_code_root_and_data_root`，本机却不复现。日志显示 CI 的 `%TEMP%` 是
`C://Users//RUNNER~1//AppData//Local//Temp`（8.3 短路径），`Path.resolve()`（以及产品代码 `write_launchers`）
把它展开为 `C://Users//runneradmin//...`，而断言拿未解析的 `str(self.tmp)` 做子串比较。这是**测试路径未规范化**，
不是产品逻辑错。修法：`tests/scratch.py` 的候选暂存根统一 `.resolve()` 成规范长路径；断言改用
`self.tmp.resolve()`；新增 `test_launchers_use_canonical_data_root`（非规范根含 `alias/..` 也写成解析后路径）与
`test_temp_root_is_canonical`（短路径/别名会让 `str(tempdir) != resolve()`）。本机用目录 junction 模拟别名复现，修复后全绿。

**仍然未修**：`mcv/warden.py` 的 `git_changed_paths` 返回的是**相对 git 仓库根**的路径，
而 `check_scope` 按**数据根**解释它；数据根落在 git 仓库内但不是仓库根时（如仓库子目录工作区）会误判 `path_denied`。
已入档为教训，本轮未改。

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
