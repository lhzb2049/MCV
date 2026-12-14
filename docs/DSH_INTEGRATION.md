# 把 MOSS-Lite 挂载进 dsh（Phase 3 安装/加载指南）

本目录 `D:\MOSS-Lite` 同时是：

1. 一个独立的 Python 多智能体框架（CLI：`moss "..."`）；
2. 一个 **dsh Host 插件 bundle**（`dsh-plugin/`），把引擎暴露为 dsh 原生工具 `moss`。

```text
dsh 会话 / dsh 终端
   │  工具调用 moss{task, provider, budget_tokens, hitl, max_records}
   ▼
dsh-plugin/index.js（Node，Host 插件，无第三方依赖）
   │  spawn: python -m core.dsh_bridge
   ▼
core/dsh_bridge.py  ──stdout JSONL 事件流──▶ 插件（进度 + 最终结果）
   │  hitl_request ⇄ stdin 审批回执
   ▼
core/orchestrator.py（主脑 / Worker / 技能 / Meta-Agent / SQLite 记忆 / 预算熔断）
```

## 1. 安装（已验证方式）

插件包：`D:\MOSS-Lite\dsh-plugin\`（`package.json` 声明 `dsh.bundle.patch`）。

### 方式 A：GUI（推荐给人类）

dsh → **Plugins** → **Add plugin** → 选择目录 `D:\MOSS-Lite\dsh-plugin`。

### 方式 B：让 Agent 安装（本机已验证）

```text
plugin_manager(action="install_bundle", target="D:\MOSS-Lite\dsh-plugin")
```

返回 `"application": "applied"`、`bundle: @local/moss-lite` 即安装成功。
安装会把该目录 link 进当前 profile 的 `node_modules`，并写入 profile 的 bundle 列表；
不需要手工编辑 `$DSH_HOME/cordis.patch.yml`。

### 方式 C：命令行

```bash
dsh plugin --profile <profile> add "D:\MOSS-Lite\dsh-plugin"   # 若你的 dsh CLI 可用
```

## 2. 验证加载

- **新会话**的工具表里应出现 `moss`（当前会话若通过 HMR 加载，可能需要新开一个会话）。
- 让 Agent 调用一次：

  ```text
  moss(task="获取本地系统信息并生成一句话健康摘要", provider="mock")
  ```

  预期返回一段摘要 + 「执行过程」轨迹。
- 只读检查插件行：

  ```text
  cordis_inspect_query(platform="host", provider="Config", method="listConfigs", input={"name": "@local/moss-lite"})
  # → entry id "moss-lite"
  ```

## 3. 使用方式

### 3.1 在对话里让 dsh 调用（推荐）

直接对 Agent 说：

- 「用 moss 统计沙箱里的文件」
- 「用 moss 获取系统信息，provider 用 mock，预算 5 万 token」
- 「用 moss 删除沙箱里的 demo.txt，HITL 用 ask」

Agent 会调用 `moss` 工具，参数如下：

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `task` | string（必填） | 任务描述 |
| `provider` | `mock` / `openai` | 默认取插件配置（`mock`） |
| `budget_tokens` | int | 任务级 token 预算；超限直接中断 |
| `hitl` | `ask` / `approve` / `deny` | 高危操作审批模式，默认 `ask` |
| `max_records` | int | 运行前记忆 GC 上限（默认 100） |

### 3.2 终端直连 CLI（不经模型）

仓库根目录已带启动器：

```bash
moss "获取本地系统信息并生成一句话健康摘要"
moss --budget 50000 "统计沙箱里的文件"
moss --memory
moss --gc
moss --forget 3
```

`moss` / `moss.cmd` 只是 `python -m core.main "$@"` 的薄包装，没有 REPL。

### 3.3 HITL 在 dsh 里如何生效

- `hitl="ask"`：Python 桥发 `hitl_request` 事件 → 插件调用 dsh 的
  `approval` 服务（`ctx.get('approval').request({agent, toolName:'moss', reason})`）→
  用户在 dsh 审批 UI / 终端决定 → 结果通过 stdin 回执给桥。
- 审批服务不可用、无应答、应答非法 → **fail-closed（拒绝）**。
- `hitl="deny"`：任何高危操作直接拒绝，并如实汇报 `need_human`。
- `hitl="ask"`（默认）/ `hitl="deny"`：逐次走 dsh approval / 直接拒绝；
- **`approve` 不对模型开放**：只能由人工在插件配置里设 `hitl: 'approve'`（受控环境/测试），
  模型传参会被降级为 `ask`，避免一次工具调用就关掉审批。

沙箱仍然生效：`file_ops` 与生成技能只能操作 `memory/sandbox/`（可用 `MOSS_SANDBOX` 覆盖），
越界返回 `path_escape`。Meta-Agent 写新技能必须过 `meta.write_skill` 审批。

### 3.4 预算熔断

```text
moss(task="...", budget_tokens=5)   → 工具调用失败：moss budget_exceeded：任务 token 消耗 623 已超过阈值 5…
```

桥会在超过阈值时立即停止编排并回报 `{"type":"error","error":"budget_exceeded"}`，
插件把异常抛回 agent loop，控制权回到 dsh 主脑，不再继续消耗 token。

### 3.5 真实代码审查

```text
moss(task="审查 dsh-plugin/index.js：阅读代码、找出缺陷并给出重构方案", provider="mock")
```

Master 会规划「阅读 → 扫描缺陷 → 重构方案」三步，Worker 通过 `code_review` 技能
只读真实文件（拒绝 memory/、.git/、node_modules/ 与凭据文件），结果里的 trace 会显示
行数、函数数、按规则统计的真实发现与重构建议。

### 3.6 WorkBuddy 接管与跨生态挂起

```text
moss(task="用 GUI 在文件管理器里找到 report.pdf", provider="mock")
```

- 配置 `workbuddy.enabled: true` 时，插件内的 `WorkBuddyGUI` 会扫描桌面/下载/文档目录，
  找到文件后把结果回灌成一次成功步骤（trace 里出现 `[WorkBuddy] locate_file ok`）；
- 找不到、或任务超出 mock 能力时，回退挂起：

```json
{"ok": true, "pending": true, "ecosystem_required": "workbuddy", "summary": "已挂起：等待 workbuddy 接管…"}
```

桥发出 `{"type":"ecosystem_required", ...}`，等待外部调度程序接管；CLI 退出码 `6`。
物理操作（pyautogui）默认关闭，开启前必须通过 HITL 规则 `gui_physical`。

### 3.7 Meta-Agent 主动巡检

- 每次 `moss` 运行开始时自动巡检（默认冷却 1 小时）；发现异常会在 trace 里出现
  `[巡检] ...` 行，并写入 `memory/meta_inspection.json`。
- 手动触发：`moss --inspect`，输出 JSON 报告；三类信号见 README「主动巡检」。

### 3.8 多 Agent 辩论与人类裁决

```text
moss(task="审查 core/router.py：辩论它是否存在安全漏洞")
```

Worker 与 Critic 最多互驳 3 轮（trace 里 `[辩论 n/3]`）。若涉及安全且未收敛，
工具返回挂起：

```json
{"ok": true, "pending": true, "human_arbitration": true, "rounds": 3,
 "positions": {"worker": "…", "critic": "…"}, "question": "…请人类裁决"}
```

CLI 退出码 `7`。非安全分歧不会强制挂起。两种不升级的情况：论据是在**否认**漏洞
（“不构成/未发现/不存在…”）；或所有步骤都被 HITL 拦下（没有可争的已执行结论）。

### 3.9 主动学习（GitHub 寻源 → 简报 → 吸收）

```text
moss(task="学习 LLM agent memory", offline=true)
```

- 首次调用返回 `pending + learning_selection`，trace 里是完整 Markdown 简报与 1-N 候选；
- 再次调用并传 `learn_pick=1`（配合 dsh 人工审批；受控环境可在插件配置里设 approve）会：
  写学习笔记 `agents/learned/<slug>.md` → Meta-Agent 生成并注册新技能 → `SkillRegistry.reload()`；
- 新技能无需重启 dsh 插件即可被下一次 `moss` 调用使用；
- `offline=true` 使用明确标注 simulated 的演示数据；网络可用时走真实 GitHub API
  （可设 `GITHUB_TOKEN` 提高限额）。

### 3.10 代码体检与自愈

```bash
moss --heal                 # 语法 + 顶层导入检查，输出 JSON 与 memory/health_report.md
moss --heal-apply --yes     # 经 HITL 审批后自动把缺失依赖追加到 requirements.txt
```

dsh 侧没有单独工具参数，巡检发现 `health` 类异常时会提示运行 CLI 自愈。

### 3.11 MisakaNet 经验整合

`moss` 任务里出现 `MisakaNet` / `教训` 时，主脑会自动规划一步经验检索，
按需加载 `misakanet_lessons` 技能（只读、离线快照）：

```bash
moss --knowledge            # 列出全部已整合经验与落地状态
moss --knowledge gbk        # 关键词检索
```

```text
moss(task="查询 MisakaNet 里关于 GBK 与 subprocess 的教训")
→ 命中 3 条已整合经验：…（最终答复直接给出条目）
```

条目数据在 `agents/knowledge/misakanet.json`，逐条落地说明见
[docs/MISAKANET.md](MISAKANET.md)。在线检索与投稿仍走 dsh 的 misakanet MCP，
本仓不会自动对外发布。

### 3.12 规划前澄清（grill）

`moss` 工具新增两个参数：`grill`（布尔）与 `grill_answers`（`"1,2,?,1"`）。
打开后会先按「影响 × 不确定性」问最多 N 个关键问题，再执行**精炼后的任务**：

```text
moss(task="整理 memory 目录并给出报告", grill=true, grill_answers="1,2,1,1")

→ [澄清] 4 个问题，0 个默认假设（会话 …）
→ [计划] 整理 memory 目录并给出报告 / 【Grill 已确认】…
```

- 返回结构里多一个 `grill` 字段：`questions / answers / assumptions /
  open_questions / refined_task`；
- 不传 `grill_answers` 时，第一次调用返回 `pending` 与 `grill_plan`（问题 + 会话 id）；
- Agent 用 `ask_user_question` 逐题询问（选项来自 `grill_plan.questions`），
  再带 `grill_session` + `grill_answers` 进行第二次调用，执行精炼后的任务；
- 未回答/取消的题按推荐值记为**默认假设**，不静默拍板；
- 会话落盘在 `memory/grill/`，CLI 可用 `--grill-resume latest` 续问。

协议与边界见 [docs/GRILL.md](GRILL.md)。

### 3.13 原生子 Agent 委派

```text
moss(task="审查 dsh-plugin/index.js：找出缺陷并给出重构方案", delegate=true)
→ pending + subagent_plan（每步含 model / budget_tokens / hitl_rules / system_constraints）
→ 宿主用原生 subagent 执行每步
moss(task=同上, delegate=true, delegate_session="dlg-…",
     delegate_results='[{"id":"S1","status":"ok","summary":"…"}]')
     # status 词表：ok / done / completed / success / passed 均视为成功（会归一成 ok）
     #             failed / error → failed；need_human / input_required → 需人类
     # 用错词（例如只写 completed 而 MOSS 不认）曾导致「代码已修好但委派判 failed」
     # 嵌套委派（Sub-lead 再拆）：moss(task=…, delegate=true, parent_session="dlg-父会话")
     #   台账写入 parent_session，moss_delegations 列表可见；观察者据此建树
     # 只读观察者（Eye）快照：docs/COLLAB_TOPOLOGY.md（scripts/eye_status.py → memory/eye/status.json）
→ Critic 审查通过后写入 SQLite 经验库
```

组合语义：`grill=true` 与 `delegate=true` 同时出现时，**先澄清再拆解**——第一次调用只返回
`grill_plan`；带 `grill_session + grill_answers` 再次调用时，桥先跑澄清、再用 `refined_task`
生成 `subagent_plan`（不再静默丢弃 grill）。

委派会话持久化 `provider / hitl / budget_tokens / preflight / events / lease_until`：
续跑（`--delegate-session`）复用原会话设置，不退回 mock/deny/0；`--delegate-start <id>`
把会话标为 `working` 并写租约，台账显示 `stale/last_event`。

子 Agent 的约束通过 `system_constraints` 注入：遇到删/写/外发/执行必须返回
`need_human`，由 MOSS 的 HITL 走 dsh approval，不允许自行决断。

### 3.14 台账与交接工具

```text
moss_delegations(limit=20)
  → {ok, summary:"委派 3 条，未回执 1 条", count, pending,
     items:[{session_id,status,task,age_hours,attempts}]}
  状态为 A2A 对齐：submitted/working/input_required/completed/failed/rejected/canceled/expired

moss_handoff()                       # 读 L1 交接
moss_handoff(content="进度：…")       # 写（硬上限 4KB，超限报错）
moss_handoff(clear=true)             # 清空
```

`moss_delegations` 的 `pending` 只统计 `planned/expired`，用来发现"派了没回执"的委派；
`moss_handoff` 写的是 `settings.paths.memory` 下的 `handoff.md`（默认 `memory/handoff.md`），开工前情报会自动注入。

**交接约定（收尾必写）**：每个任务结束前用 `moss_handoff` 写一次「进度 / 下一步 / 卡点」。
人工内容优先：自动写入只在文件缺失或为空时发生，之后反复运行也不会覆盖人写的内容；
人工要改就整份覆盖（`moss_handoff(content=...)` 或 `--handoff-write`）。4KB 是硬上限，超限报错而不是静默截断。

使用埋点保留策略：`python -m core.main --usage-gc`（默认保留最近 2000 条 ∪ 最近 30 天；
`--usage-keep/--usage-days` 覆盖单次，`config/settings.json` 的 `usage` 段改默认值）。


```text
GET /moss-ledger    → 台账 JSON（items 含 status / next_action / resume_with）
GET /moss-handoff   → 交接 JSON（meta + body）
```

两个接口在 `webServer` 服务就绪后才挂载（`ctx.inject(['webServer'])`），避免插件先于服务激活时静默丢路由。
委派报告可携带实际技能调用，才能被极速通道复用：

```json
{"id":"S1","status":"ok","summary":"已完成",
 "data":{"calls":[{"skill":"system_info","params":{}}]}}
```

有 `calls` → 写入经验库 metadata，下次同任务命中 bypass 直接复放；缺 `calls` 只存经验不盲放。

`resume_with` 给“复制参数”路径用；真正的续跑是写接口：```text
POST /moss-resume
{"session_id":"dlg-YYYYMMDD-HHMMSS-xxxxxx","reports":[{"id":"S1","status":"ok","summary":"..."}]}
→ {"ok":true,"delegation":{"status":"completed","attempts":2,"experience_id":7,...}}
校验：session 正则、reports 1-100 条、body ≤64KB、HTTP 方法必须 POST；provider 取原会话。
```

`{"tool":"moss","arguments":{"delegate":true,"delegate_session":"dlg-…"}}`。

### 3.15 宿主 LLM 后端（provider=host）

```text
moss(task="获取本地系统信息并生成一句话健康摘要", provider="host")
```

插件把 MOSS 的每次模型调用转成 `llm_request`，用 `ctx.llm.stream` 按当前会话的
默认 provider/model 执行（本机为 `deepseek-account/deepseek-flash`），
把 text 与 usage（input/output/cacheRead）回填。实测一次任务：

```text
[宿主LLM] deepseek-flash in=176 out=445 cache=1280
…
token: prompt=5804 completion=4818 cache_hit=10624（约 64%）
```

不需要 `MOSS_API_KEY`，也不需要 `openai` SDK；真实 DeepSeek 的 token 与缓存命中
由宿主 usage 提供。

### 3.16 Agent Teams 混合流程（可选）

DSH 0.2.1 起，根会话可在「模型 / 推理等级」菜单打开**使用智能体团队**（按 Session 保存，
新会话默认关闭）。开启后根会话获得共享任务板与 `team_task_*` 工具；队员仍是标准 subagent，
通信走 `send_message` / `list_agents`。

定位：**Team = 协调与可视化；MOSS = 审计、恢复与沉淀**。两边都写同一任务状态会漂移，
因此约定 MOSS 台账是唯一事实源，Team 板只反映“谁在干什么、谁还没交”。

```text
1. moss(task=..., delegate=true, provider="host")   → session_id + steps
2. 每个 step：team_task_create(subject, description=instruction+验收标准,
                               write_scopes=[...], blocked_by=[...])
   · owner 留空，由队员自己 claim（根也可 reassign）
3. subagent(description, prompt)：
   要求队员 team_task_get → team_task_update(claim, expected_revision)
   → 执行 → 再 get → team_task_update(complete, 新 revision)
4. 收集队员回执（结果在消息里，任务本身不存结果）→ assemble delegate_results
   → moss(task, delegate_session, delegate_results)
5. 汇总/收尾任务由根认领完成；最后 moss_delegations 确认 completed
```

映射与约束：

| 概念 | 约定 |
| --- | --- |
| step → team task | 一个 step 一个任务；`owner` 留空自领 |
| 依赖 | 用 `blocked_by`，不要靠 prompt 里写“等别人先做” |
| 写作用域 | 每个任务声明 `write_scopes`；同文件只允许一个 owner（advisory，不是锁） |
| 结果 | **任务不存结果**，`delegate_results` 必须回填，否则经验/审查丢失 |
| 状态 | MOSS 台账为准；Team 的 completed 只表示执行结束 |
| 关闭团队 | 只停新操作；已开始的操作继续，排队中操作开始时检查模式 |
| 子会话 | 不显示共享任务板，只有根会话能看全树 |
| 规模 | 受 profile 的 `subagent.maxDepth` / `maxActiveSubagents` 限制 |

注意：开启/关闭 Team 会改变工具列表，KV cache 失效一次，第一次调用变慢属正常。

**可复用清单**（照抄执行）：

```text
[ ] moss(delegate=true) 拿到 session_id + steps
[ ] 每个 step 建 team task（owner 空 / write_scopes / blocked_by）
[ ] 启动 subagent，prompt 里写明 claim → 执行 → complete 的流程
[ ] 收集回执，组装 delegate_results 回填 moss
[ ] 根认领并完成汇总任务
[ ] moss_delegations 确认状态 completed、经验已入库
```

### 3.17 轻量外部大脑与 skill 打包

`scripts/moss_brain.py` 提供不启动编排的四个动作：`knowledge`（MisakaNet 检索）、
`recall`（经验库回忆）、`remember`（写 SOP）、`handoff`（L1 交接），数据目录跟随
`settings.paths`，可用 `MOSS_MEMORY_DIR` / `MOSS_MEMORY_DB` 临时隔离。

它已包装成 dsh skill `moss-collab`（安装于 `D:/.dsh/skills/moss-collab/`）：
description/whenToUse 让模型在“复杂、多步、需独立复核”时才启用 MOSS 委派；
日常问答只走检索与记忆。重模式流程仍按 §3.13/§3.14，任务板映射见 §3.16。

### 3.18 human_task 全链路（派活给人）

当计划里某步 `type="human_task"`（planner 可输出，非法值回退 `agent_task`）：

```text
moss(task=..., delegate=true)          # subagent_plan 里该步 model=null、budget=0、assign_to=human
moss_human(action="list", session_id="dlg-...")
  → 待回填步骤 + dispatch_prompt + reply_protocol
moss_human(action="reply", session_id="dlg-...", step_id="S2",
           text="task_complete: <结果>")   # 或 task_blocked: <原因>
moss(delegate_session="dlg-...", delegate_results=[...AI 步骤报告...])
  → complete() 合并人类回填；AI 通道提交 human_task 报告会被直接拒绝
```

桥层等价命令（`core.dsh_bridge`）：`--human-tasks --human-task-session <id>`、
`--human-reply --human-task-session <id> --human-step <id> --human-text "<回填>"`。

`moss_human` 的 list/reply 都会带回 `next`：
`{pending_agent_steps, pending_human_steps, ready_to_complete, next_action, hint}`，
宿主照 `hint` 一次调用即可收口（如 `next_action=delegate_results` → 收集这些 AI 步骤报告后调 moss）。

约束：human_task 步骤只能由人类回填（`submit_human_reply`），不接受 AI 代答；
人类结论只来自回填文本，不进模型；未回填的会话保持 `input_required` 语义。

## 4. 配置

bundle 自带 `cordis.patch.yml`：

```yaml
- insert:
    - id: moss-lite
      name: '@local/moss-lite'
      config:
        projectDir: ''      # 留空 = 插件所在仓库根目录
        python: 'python'
        provider: 'mock'
        budgetTokens: 120000
        hitl: 'ask'
        timeoutMs: 600000
        maxRecords: 100
```

- 修改配置：编辑 `dsh-plugin/cordis.patch.yml` 后重新安装（`install_bundle` 同一目录）或重启 dsh；
  也可以在你的 profile patch 里用同一行 id `moss-lite` 覆盖 `config`（整行替换）。
- 环境变量兜底：`MOSS_PYTHON`（Python 可执行文件）、`MOSS_DSH_MODEL`（覆盖 dsh 默认模型）、
  `MOSS_SANDBOX`（沙箱目录）、`MOSS_API_KEY`（真实模型 Key）。

## 5. 真实模型与模型对齐

```text
moss(task="...", provider="openai")     # 需设置 MOSS_API_KEY
```

- `core/router.py` 会读取 dsh 当前 profile 的 `cordis.patch.yml`（含
  `agent-default-model` 行）与环境变量 `MOSS_DSH_MODEL`：
  本机实测读到 `D:\.dsh\profiles\desktop\cordis.patch.yml → deepseek-flash`，
  `balanced` 池会使用该模型；
- `fast` / `deep` 池可在 `config/models.json → dsh.fast_model / dsh.deep_model` 覆盖；
- 真实调用会记录 `prompt_cache_hit_tokens`，CLI 统计里可见 `cache_rate`。

## 6. 更新与卸载

- 改代码后：重新 `install_bundle` 同一目录；**JavaScript 新代码需要重启 dsh** 才生效
  （插件管理器会提示 `restart-required`）。
- 卸载：

  ```text
  plugin_manager(action="remove_bundle", target="@local/moss-lite")
  ```

## 7. 故障排查

| 现象 | 处理 |
| --- | --- |
| 工具表没有 `moss` | 确认安装返回 `application: applied`；新开会话；检查 profile 的 bundle 列表 |
| `moss 无法启动 Python` | 设置 `config.python` 为真实 python 路径（不要用 Windows 应用商店 alias） |
| `bad_project_dir` | `projectDir` 指向的目录必须有 `core/orchestrator.py` |
| `moss internal` | 看返回里的 stderr 尾部；或直接跑 `python -m core.dsh_bridge --task "..."` |
| HITL 一直拒绝 | dsh 审批服务不可用/未应答是 fail-closed 设计；完成审批，或由人工在插件配置里设 `hitl: approve`（模型传参不生效） |
| 记忆被污染 | `moss --forget <id>`；`moss --gc` 可合并相似记录 |
| 预算误伤长任务 | 调大 `budget_tokens`，或传 0 关闭 |
| 任务返回 `ecosystem_required: workbuddy` | 这是设计内的挂起：WorkBuddy 无法接管该 GUI 任务，等待外部调度器 |
| 任务返回 `human_arbitration: true` | 安全分歧 3 轮未收敛，需要你裁决（双方论点在结果里） |
| 巡检没有输出 | 数据不足（<3 次运行 / 无异常）或仍在冷却期；用 `moss --inspect` 强制查看 |
| 学习简报全是「暂不内化」 | 当前无巡检痛点；先跑几次任务或 `moss --inspect` 生成痛点数据 |
| GitHub 寻源失败 | 设置 `GITHUB_TOKEN`，或加 `offline=true` 使用明确标注的演示数据 |

## 8. 安全边界

- 插件不引入第三方 Node 依赖，不 import `@deepseek-ai/*`，工具定义与 dsh ToolDefinition 同形；
- Python 桥只通过 JSONL 与插件通信，不监听网络端口；
- 高危操作统一走 HITL；审批故障 fail-closed；
- 技能与生成代码的 I/O 限制在 `memory/sandbox/`；Meta-Agent 生成代码必须人类批准后才写盘。
