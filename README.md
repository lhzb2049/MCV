# MOSS-Lite

> 本地多智能体协作框架 —— 主从架构 · 按需加载 · 异构调度 · 人在回路 · 记忆沉淀 · 自升级 · **dsh 原生工具（Phase 3）** · **真实代码审查 / 跨生态挂起 / 主动巡检（Phase 4）** · **主动学习 / 自愈 / 热插拔（Phase 5+）** · **MisakaNet 经验整合（Phase 5++）** · **规划前澄清 --grill（Phase 5+++）** · **本机 Skill 适配（Phase 6）** · **原生子 Agent 委派（Phase 7）**

MOSS-Lite 是一个**可直接运行、核心零第三方依赖**的多智能体编排骨架：
主脑拆解任务 → 一次性 Worker 执行 → 需要能力时才申请技能详情 → 高危动作停下来等人确认 →
结果结构化沉淀进本地 SQLite 经验库；当能力缺失时，Meta-Agent 生成新技能，**人类审批后**才落盘生效。

Phase 3 起，它同时是 **dsh 的一个 Host 插件**：dsh 会话/终端里的 `moss` 工具直接驱动本地引擎，
进度流式回传，高危操作走 dsh 的 approval 服务，token 超预算立即熔断交还 dsh。

```text
主脑 (Master) ──拆解──▶ 计划 JSON
      │  ▲ [历史经验 Context]（SQLite LIKE 检索）
      ├─▶ Worker S1 ──[Load_Skill: system_info]──▶ 技能详情包 ──▶ skill_call ──▶ 执行 ──▶ report JSON
      │        │  （上下文用完即销毁，只留结构化汇报）
      │        └──[Skill_Missing: sandbox_index]──▶ Meta-Agent 生成源码
      │                                                   │
      │                                        HITL 展示完整代码，等 y / Approve
      │                                                   │
      │                                       写入 skills/ + 注册 registry → 重试 Worker
      └─▶ 审查员 (Critic) ──▶ 最终答复 + 成功 SOP 入库
```

## Phase 2 迭代内容

| 任务 | 落地位置 | 关键点 |
| --- | --- | --- |
| 一、真实模型与异构适配层 | [adapters/llm_adapter.py](adapters/llm_adapter.py)、[core/router.py](core/router.py) | `DeepSeekAdapter` 用标准库 urllib 直连 OpenAI 兼容端点（零依赖）；记录 `prompt_cache_hit_tokens`；路由按复杂度选真实模型 ID + 采样参数 |
| 二、SQLite 长期记忆 | [core/memory.py](core/memory.py)、[core/message_bus.py](core/message_bus.py) | 零依赖 `sqlite3`，表 `experiences(id, task_summary, successful_sop, timestamp)`；成功任务自动入库；主脑 Prompt 注入 LIKE 检索结果 |
| 三、Meta-Agent 自升级 | [core/meta_agent.py](core/meta_agent.py)、[agents/meta.md](agents/meta.md) | `[Skill_Missing: xxx]` 或连续失败 3 次触发；生成→校验→**HITL 展示源码并等 Approve**→写盘注册→重试 |

约束遵守情况：

- **零第三方依赖**：核心/技能/测试/真实模型通道只用标准库；`--provider openai` 走 urllib 直连，无需 SDK。
- **I/O 仅在沙箱**：`file_ops` 与 Meta-Agent 生成的示例技能都限制在 `memory/sandbox/`。
- **Meta-Agent 审批测试**：`TestMetaAgentApproval` 覆盖拒绝/批准/人工输入/非法命名/语法错误/重复注册等 8 个用例。

## Phase 3 迭代内容（dsh 生态融合）

| 任务 | 落地位置 | 关键点 |
| --- | --- | --- |
| 一、暴露为 dsh 原生工具 | [dsh-plugin/index.js](dsh-plugin/index.js)、[core/dsh_bridge.py](core/dsh_bridge.py) | Host 插件零依赖、无需 `@deepseek-ai/*`；`python -m core.dsh_bridge` 输出 JSONL 事件流；`moss` 工具已实测装入本 profile |
| 二、生态对齐与预算熔断 | [core/router.py](core/router.py)、[core/budget.py](core/budget.py)、[core/message_bus.py](core/message_bus.py) | 读取 dsh 当前 profile 的 `agent-default-model`；任务级 `BudgetGuard`，超限抛 `BudgetExceeded` 交还 dsh |
| 三、记忆 GC | [core/memory.py](core/memory.py)、[core/main.py](core/main.py) | 相似任务去重更新；`gc_memory(max_records=100)` 启动静默执行；`moss --forget <id>` / `--gc` |

安装/加载/排错完整指南：[docs/DSH_INTEGRATION.md](docs/DSH_INTEGRATION.md)。
怎么验证这套系统：**[docs/VERIFY.md](docs/VERIFY.md)**（一键 `bash scripts/verify.sh` + 学习闭环手工验证 + 故障注入 + 清理）。

## Phase 4 迭代内容（真实任务 / 跨生态 / 主动巡检）

| 任务 | 落地位置 | 关键点 |
| --- | --- | --- |
| 一、真实代码审查 | [skills/code_review.py](skills/code_review.py)、[core/llm.py](core/llm.py) | Master 规划「阅读→扫描缺陷→重构方案」；技能只读真实文件（仓库内、拒绝 memory/凭据）；已在 dsh `moss` 工具实测 323 行/21 函数/7 处发现 |
| 二、跨生态路由（Mock） | [core/router.py](core/router.py)、[core/executor.py](core/executor.py) | `detect_ecosystem()` + `ExternalEcosystemHandler`；Master 输出 `[Require_GUI]` → 抛 `EcosystemRequired` → 返回 `ecosystem_required: workbuddy`、`pending: true` |
| 三、Meta-Agent 主动巡检 | [core/meta_agent.py](core/meta_agent.py)、[core/memory.py](core/memory.py) | 新增 `inspect_and_evolve()`；读取 `run_metrics` + `hitl_audit.jsonl`，发现 token 异常/审批频繁拒绝/重复任务 → 输出优化建议报告并落盘 |

## Phase 5 迭代内容（WorkBuddy 接管 / 辩论 / 极速通道）

| 任务 | 落地位置 | 关键点 |
| --- | --- | --- |
| 一、WorkBuddy Mock 接管 | [adapters/workbuddy_adapter.py](adapters/workbuddy_adapter.py) | `WorkBuddyGUI` 用 `os.listdir` 扫描桌面/下载/文档模拟找文件；可选 pyautogui 物理操作，**必须过 HITL**（`gui_physical` 规则） |
| 二、多 Agent 辩论 | [core/orchestrator.py](core/orchestrator.py)、[core/llm.py](core/llm.py) | Critic 与 Worker 分歧时最多 3 轮互驳；安全分歧不收敛 → 挂起 `human_arbitration`，输出双方论点交人类裁决（退出码 7） |
| 三、记忆极速通道 | [core/memory.py](core/memory.py)、[core/orchestrator.py](core/orchestrator.py) | 经验保存结构化 SOP（`experience_meta`）；新任务相似度 ≥ 90% 且历史全成功 → 跳过 Planner，直接复放技能（0 token） |

## Phase 5+ 迭代内容（主动学习 / 自愈 / 热插拔）

| 任务 | 落地位置 | 关键点 |
| --- | --- | --- |
| 一、GitHub 寻宝者 | [skills/github_explorer.py](skills/github_explorer.py)、[core/learner.py](core/learner.py)、[agents/learner.md](agents/learner.md) | 用 urllib 搜 Stars 前 5、抓 README；结合巡检痛点生成 Markdown 简报；人类选 `1-N` 后写学习笔记（HITL）并让 Meta-Agent 生成新技能（HITL） |
| 二、主动体检与自愈 | [core/health.py](core/health.py)、[core/meta_agent.py](core/meta_agent.py) | `ast` + `find_spec` 扫描语法与顶层导入；缺失依赖经 HITL 审批后自动补进 `requirements.txt`，生成健康报告 |
| 三、动态技能注册表 | [core/skill_registry.py](core/skill_registry.py)、[core/learner.py](core/learner.py) | 学习吸收后原子注册并 `reload()`；dsh 插件每次调用重新加载，**无需重启插件**即可使用新技能 |

## Phase 5++ 迭代内容（MisakaNet 经验整合）

| 任务 | 落地位置 | 关键点 |
| --- | --- | --- |
| 一、经验快照与检索 | [agents/knowledge/misakanet.json](agents/knowledge/misakanet.json)、[core/knowledge.py](core/knowledge.py)、[skills/misakanet_lessons.py](skills/misakanet_lessons.py) | 从 MisakaNet 筛选与本仓相关的失败教训，按「已落地 / 已符合 / 部分落地 / 参考规则」标注；`moss --knowledge` 与 `misakanet_lessons` 技能只读检索，不联网 |
| 二、教训落地（编码与插件） | [core/main.py](core/main.py)、[core/executor.py](core/executor.py)、[dsh-plugin/index.js](dsh-plugin/index.js) | stdout+stderr 双流 UTF-8；code_exec 子进程两端钉死编码；Node 侧 `setEncoding('utf8')`；核对 patch id = `export const name`、入口具名导出 `apply` |
| 三、诚实记录待改进项 | [docs/MISAKANET.md](docs/MISAKANET.md) | 静默截断（8000/9000 字符裸切）明确标为未完成，不假装已落地；附快照更新流程与"外部内容不可信"边界 |

## Phase 5+++ 迭代内容（规划前澄清 `--grill`）

| 任务 | 落地位置 | 关键点 |
| --- | --- | --- |
| 一、澄清会话 | [core/grill.py](core/grill.py)、[core/main.py](core/main.py) | 先列决策分支，按「影响 × 不确定性」排序，只问前 N 个高价值问题；每题 2-4 个选项并标注代价与推荐项 |
| 二、可恢复产物 | `memory/grill/<id>.{json,md}` | 每答一题即时落盘；`--grill-resume latest` 续问；精炼任务 = 原任务 + 已确认约束 + 默认假设 + 未决项 |
| 三、诚实的非交互兜底 | [core/dsh_bridge.py](core/dsh_bridge.py)、[dsh-plugin/index.js](dsh-plugin/index.js) | 管道/CI 下未回答项按推荐值记为**默认假设**并展示，不静默替用户拍板；`?` 表示先调研/做实验，记为未决项 |
| 四、dsh 集成 | [dsh-plugin/index.js](dsh-plugin/index.js) | `moss(grill=true)` 先返回 `pending + grill_plan`，Agent 用 `ask_user_question` 逐题弹窗（选项带推荐与代价），再带 `grill_session + grill_answers` 续跑；结果带 `grill.questions/assumptions/refined_task` |

## Phase 6 迭代内容（本机 Skill 适配）

从本机 DSH 技能包 `D:\.dsh\.dsh-pack\skills\smoother-deepseek-harness\` 筛选可执行化的技能，
按原 skill 的纪律改写成只读工具（不是复制文件）：

| 任务 | 落地位置 | 关键点 |
| --- | --- | --- |
| 一、磁盘占用审计 | [skills/disk_audit.py](skills/disk_audit.py) | 改编自 `disk-usage-audit`：只读、跳 junction、禁止清单只报不建议、快照对比增长；PowerShell/robocopy 换成标准库 |
| 二、依赖与安装风险 | [skills/dependency_audit.py](skills/dependency_audit.py) | 改编自 `dsh-dependency-audit`：未锁版本、URL/git 来源、安装期脚本（高危）、缺锁文件；不联网查库 |
| 三、文档与版本同步 | [skills/doc_sync.py](skills/doc_sync.py) | 改编自 `dsh-doc-sync` + `dsh-changelog`：README/docs 相对链接存在性、package.json ↔ CHANGELOG 版本一致 |
| 四、安全审查规则增强 | [skills/code_review.py](skills/code_review.py) | 吸收 `codex-security` 的确定性规则：硬编码密钥/私钥、SQL 拼接、pickle、yaml.load、verify=False、弱哈希、mktemp、debug |
| 五、外部生态清单 | [skills/ecosystem_manifest.py](skills/ecosystem_manifest.py) | 只读盘点本机 workbuddy / codex / dsh 的插件与技能数（catalog + MCP 标记），为 `EcosystemRequired` 路由提供真实目录 |
| 六、技能脚手架 | [skills/skill_scaffold.py](skills/skill_scaffold.py) | 预览/写入技能骨架 + 注册表条目 + 测试桩；`action=write` 命中 HITL `skill_scaffold.write` |
| 七、筛选口径与未适配清单 | [docs/SKILLS_IMPORT.md](docs/SKILLS_IMPORT.md) | 哪些 skill 不适合（office 需第三方库、webapp 需浏览器、工作流类）、以及"适配三步法" |
| 八、技能结果压缩 | [core/context.py](core/context.py)、[core/orchestrator.py](core/orchestrator.py) | 注入下一轮 LLM 的结果超过 `context.max_tool_result_bytes`（默认 8KB）时压缩为 total+head，完整结果落 `memory/context_results/` 可回读 |

## Phase 9 迭代内容（证据门控 / PTC 试点）

| 任务 | 落地位置 | 关键点 |
| --- | --- | --- |
| 一、机器可判断言闸门 | [core/assertions.py](core/assertions.py)、[core/orchestrator.py](core/orchestrator.py) | 覆盖面/状态诚实/HITL 越权/数字溯源/重复步骤 5 类断言，每条带可执行 evidence；命中即短路 Critic（零调用）不进辩论；无违例放行，语义判断仍归 Critic。开关 `settings.assertions.enabled` |
| 二、Critic 证据锚点 | [agents/critic.md](agents/critic.md) | `issues` 每条必须配 `evidence`（4 种类型）；无锚点的怀疑进 `suggestions` 不阻塞 pass。依据：Arbiter 审计发现形式化验证里 38.1% 的证明是空洞的 |
| 三、PTC 只读桥（试点） | [core/ptc.py](core/ptc.py) | 模型写代码调工具，中间结果不进上下文；只读白名单（写技能一律拒绝，否则 HITL 审批粒度会从「每次调用」退化成「整段代码」）；支持 `tools.xxx()` 与 `from tools import xxx` 两种形式；MAX_CALLS=50 + timeout 护栏 |

## Phase 8 迭代内容（HITL 认知摩擦 / 人类任务派发 / 反向教学）

目标：防止人类沦为「无脑审批机器」，让人类承担决策、纠偏与感知角色。

| 任务 | 落地位置 | 关键点 |
| --- | --- | --- |
| 一、强制认知摩擦 | [core/hitl.py](core/hitl.py)、[agents/HITL_RULES.md](agents/HITL_RULES.md) | 人工拒绝必须选理由分类（安全红线/成本过高/方向不对/信息不足/时机不对/其他）或写自由文本；`auto-deny`/`non-tty`/`asker-error` 用机器理由**不阻塞**（否则 CI 挂死或被迫伪造审批）；回车/EOF 记「未说明」不卡流程；审计落 `deny_category`/`annotation`/`experience_id` |
| 二、拒绝理由统计 | [core/meta_agent.py](core/meta_agent.py) | 巡检输出「过去 N 次 denied，原因分布：安全红线 4 次，成本过高 1 次」；主导理由重复 ≥3 次点名相关规则给建议；**只给建议不自动改规则**——规则是安全边界，被监督者自动改监督规则等于权限提升 |
| 三、人类任务派发 | [core/delegation.py](core/delegation.py)、[core/types.py](core/types.py) | `Step.type` 支持 `human_task`：不分配模型/预算，`assign_to=human`，生成 `dispatch_prompt`；回填只认 `task_complete:` / `task_blocked:`；`delegate_results`（AI 通道）交 human_task 报告**直接拒绝**；`__skipped__` 哨兵被拒（不得替人类拍板）；blocked → failed 并写明原因 |
| 四、反向教学 Teach_Me | [core/meta_agent.py](core/meta_agent.py) | 审批时回 `teach: <意见>`，MOSS 重构技能包后**重新提交审批**；意见不是批准（不写盘不注册）；技能名不可被意见带偏；轮数上限 3，超限停止且不落盘；普通拒绝不触发重构 |

## Phase 7 迭代内容（原生子 Agent 委派，替代内部 Worker 执行）

MOSS 只做「拆解 / 审查 / 记忆」，执行交给 dsh 原生派生的子 Agent：

| 任务 | 落地位置 | 关键点 |
| --- | --- | --- |
| 一、两段式委派协议 | [core/delegation.py](core/delegation.py)、[core/dsh_bridge.py](core/dsh_bridge.py) | `--delegate-plan` 输出计划并落盘会话；宿主用原生 subagent 执行；`--delegate-session/--delegate-results` 回收报告 |
| 二、安全与预算注入 | [core/delegation.py](core/delegation.py) | 每步带 `model / budget_tokens / hitl_rules / system_constraints`；要求子 Agent 遇到删/写/外发/执行返回 `need_human`，不自行决断 |
| 三、记忆自动沉淀 | [core/delegation.py](core/delegation.py)、[core/memory.py](core/memory.py) | 回收报告 → Critic 审查 → 通过后 `save_experience()` 写入 SQLite（含委派会话 id 与报告元数据） |
| 四、移除旧探索 | — | 已删除旧探索代码（subprocess 子 MOSS 与对应的 distributed 技能） |
| 五、辩论收敛 | [core/orchestrator.py](core/orchestrator.py)、[agents/critic.md](agents/critic.md)、[agents/worker.md](agents/worker.md) | 连续两轮无新论据即停（不钻牛角尖）；措辞/格式类问题转 follow-up，不阻塞 pass；仅肯定式安全指控才升级裁决 |
| 六、派单台账（含插件工具） | [core/delegation.py](core/delegation.py)、[core/main.py](core/main.py) | 委派会话按 A2A TaskState 管理：`submitted → working（写租约）→ completed/failed/rejected`，中断态 `input_required` 可带原 session 续跑；报告带 `data.calls` 时经验可被极速通道复放；事件追加式记录（created/working/attempt/status）；`submitted/working` 超时标 `expired`；`--delegations` / `moss_delegations` 查未回执；宿主接口 `GET /moss-ledger` + `POST /moss-resume`（续跑数据接口） |
| 七、记忆分层与交接（含自动交接） | [core/memory.py](core/memory.py)、[core/handoff.py](core/handoff.py) | 经验库加 `layer`（L0–L4）；交接文件跟随 `settings.paths.memory`（默认 `memory/handoff.md`），上限 4KB，带 YAML front-matter；run 结束时若交接为空会自动写一条（不覆盖人类内容）（`updated_at/status/session`）；开工前情报优先读 L1 交接；`moss_handoff` 返回结构化 meta + 正文；宿主只读接口 `GET /moss-handoff` |
| 八、负样本验收 | [tests/test_negative.py](tests/test_negative.py) | 9 条“已知坏输入必须红”：伪造审批、路径穿越、超预算、非法会话、超大结果等 |
| 九、开工前情报 | [core/orchestrator.py](core/orchestrator.py)、[core/skill_registry.py](core/skill_registry.py) | 拆解前先查可用技能（中文 2-gram 检索）、MisakaNet 教训与 L1 交接；历史经验统一由 MessageBus 注入（不再重复） |
| 十、宿主 LLM 后端 | [core/host_llm.py](core/host_llm.py)、[dsh-plugin/index.js](dsh-plugin/index.js) | `provider="host"` 把每次模型调用经 `llm_request` 转发给 dsh `ctx.llm.stream`，复用会话真实 DeepSeek；token/缓存命中来自宿主 usage，无需 MOSS API Key |
| 十二、human_task 派活给人 | [core/delegation.py](core/delegation.py)、[dsh-plugin/index.js](dsh-plugin/index.js) | planner 可输出 `type=human_task`；桥 `--human-tasks/--human-reply`、工具 `moss_human`；AI 通道代答直接拒绝，人类结论只来自回填 |
| 十一、Agent Teams 混合流程（可选） | [docs/DSH_INTEGRATION.md](docs/DSH_INTEGRATION.md) §3.16 | 用 DSH 团队任务板做协调与可视化：step → team task（自领 + 依赖 + 写作用域），结果仍回填 `delegate_results`；MOSS 台账是唯一事实源，不双写状态 |

## 目录结构

```text
MOSS-Lite/
├── core/                     # 核心编排引擎
│   ├── main.py               # CLI 入口（python -m core.main / moss）
│   ├── dsh_bridge.py         # ★ dsh 插件桥：stdout JSONL 事件流 + stdin 审批回执
│   ├── orchestrator.py       # 主脑：拆解 / 调度 / Meta-Agent / 事件流 / 预算
│   ├── message_bus.py        # 通信总线：模型调用、[Load_Skill]、[Skill_Missing]、经验注入、计费
│   ├── skill_registry.py     # 技能目录：两级渲染 + reload() 热更新
│   ├── hitl.py               # HITL：规则匹配 / 人工审批 / dsh approval asker / 审计
│   ├── executor.py           # 技能执行器（按路径加载）+ CodeRunner（默认关闭）
│   ├── meta_agent.py         # Meta-Agent：生成 → 校验 → HITL → 写盘 → 注册
│   ├── learner.py            # ★ 主动学习闭环：寻源 → 简报 → 吸收 → 热加载
│   ├── health.py             # ★ 代码健康度扫描（语法 + 顶层导入）
│   ├── knowledge.py          # ★ MisakaNet 经验快照：加载 / 检索 / 渲染
│   ├── context.py            # ★ 技能结果压缩：控制注入上下文体积
│   ├── delegation.py         # ★ 原生子 Agent 委派：拆解/审查/记忆 + 派单台账
│   ├── handoff.py            # ★ 交接层（L1）：≤4KB 进度/下一步/卡点
│   ├── grill.py              # ★ 规划前澄清：问题树 / 答案落盘 / 精炼任务
│   ├── memory.py             # SQLite 经验库 + 去重 + GC + summarize_context
│   ├── budget.py             # ★ 任务级 token 预算与熔断
│   ├── router.py             # 复杂度路由 + 读取 dsh 默认模型
│   ├── llm.py                # MockLLM / OpenAILLM（DeepSeekAdapter）
│   └── types.py              # Message / Plan / Step / WorkerReport / RunResult
├── dsh-plugin/               # ★ dsh Host 插件 bundle（已安装到本 profile）
│   ├── package.json          # dsh.bundle.patch 声明
│   ├── cordis.patch.yml      # 插件行与配置
│   ├── index.js              # 注册 moss 工具 + JSONL 事件桥 + approval
│   ├── locale/{en,zh}.json   # 插件管理器展示元数据
│   ├── icon.svg
│   └── test/tool_smoke.mjs   # 不依赖 dsh 的插件冒烟测试
├── docs/DSH_INTEGRATION.md   # 安装 / 加载 / 配置 / 排错指南
├── docs/MISAKANET.md         # ★ MisakaNet 经验整合：筛选口径与逐条落地说明
├── docs/VERIFY.md            # ★ 验证指南：自检 / 学习闭环 / 故障注入 / 清理
├── docs/GRILL.md             # ★ 规划前澄清协议：问题排序、默认假设、恢复与边界
├── docs/SKILLS_IMPORT.md     # ★ 本机 Skill 适配记录：来源、差异、未适配清单
├── adapters/                 # 平台与模型适配
│   ├── llm_adapter.py        # ★ 模型基类 + DeepSeekAdapter + usage（cache hit）记账
│   ├── workbuddy_adapter.py  # ★ WorkBuddy Mock 接管（GUI 任务闭环 + 物理操作 HITL）
│   ├── base.py               # AdapterInput + 技能目录解析
│   ├── adapt_dsh.py          # DSH agent preset 形态
│   └── adapt_luna.py         # Luna chat template 形态
├── agents/
│   ├── master.md             # 主脑：拆解规则、JSON 计划协议、历史经验使用约定
│   ├── worker.md             # 执行者：技能加载 / 报缺能力 / 强制 JSON 汇报
│   ├── critic.md             # 审查员：对账清单与裁决协议
│   ├── learner.md            # ★ 学习评估员：项目筛选与借鉴建议
│   ├── knowledge/            # ★ MisakaNet 经验快照（misakanet.json，只读）
│   ├── meta.md               # Meta-Agent：技能包 JSON 协议 + 生成代码的安全约束
│   ├── learned/              # ★ 学习吸收后生成的规则笔记（HITL 后写入）
│   └── HITL_RULES.md         # 高危操作清单（含机器可读 JSON）
├── skills/                   # 技能脚本 + 目录（Meta-Agent 会写入新文件）
│   ├── skill_registry.json
│   ├── system_info.py        # 只读采集本机信息
│   ├── code_review.py        # ★ 只读静态代码审查（Phase 4）
│   ├── github_explorer.py    # ★ GitHub 寻源（Phase 5+，离线可回退）
│   ├── misakanet_lessons.py  # ★ MisakaNet 经验检索（Phase 5++，只读快照）
│   ├── disk_audit.py         # ★ 磁盘占用审计（Phase 6，只读 + 快照）
│   ├── dependency_audit.py   # ★ 依赖/安装风险审计（Phase 6，只读静态）
│   ├── doc_sync.py           # ★ 文档与版本一致性检查（Phase 6，只读静态）
│   ├── ecosystem_manifest.py # ★ 本机外部生态盘点（Phase 6，只读）
│   ├── skill_scaffold.py     # ★ 技能脚手架（Phase 6，write 需 HITL）
│   ├── file_ops.py           # 沙箱文件 list/read/write/delete
│   ├── http_fetch.py         # 只读 HTTP GET
│   └── send_email.py         # 本地 mock 发件箱（演示 HITL）
├── memory/                   # 运行期产物（默认不入库）
│   ├── experience.sqlite3    # 经验库（运行时生成）
│   ├── meta_state.json       # 连续失败计数 / 升级历史（运行时生成）
│   ├── hitl_audit.jsonl      # 审批审计（运行时生成）
│   ├── transcripts/bus.jsonl # 模型调用轨迹（运行时生成）
│   └── sandbox/              # 所有技能 I/O 的沙箱根目录
├── config/
│   ├── models.json           # 模型池（fast/balanced/deep）+ 真实 api_model
│   └── settings.json         # provider / critic / HITL / 记忆 / Meta-Agent 开关
├── scripts/verify.sh         # 一键自检（单测 + 插件冒烟）
├── tests/test_smoke.py       # 256 个主测试
├── tests/test_negative.py    # 9 条负样本验收
├── requirements.txt          # 运行时零依赖（可选扩展见文件注释）
└── README.md
```

## 快速开始（零依赖、全离线）

要求 Python 3.10+（已在 3.11 验证）。默认 **MockLLM**，不需要 API Key、不联网。

```bash
# 基础任务：拆解 → 按需加载技能 → 执行 → 审查 → SOP 入库
python -m core.main "获取本地系统信息并生成一句话健康摘要"

# 自升级闭环：Worker 报缺技能 → Meta-Agent 生成 → HITL 审批 → 注册 → 重试
python -m core.main --yes "统计沙箱里的文件"

# 真实代码审查（只读真实文件，输出缺陷与重构建议）
python -m core.main "审查 dsh-plugin/index.js：阅读代码、找出缺陷并给出重构方案"

# 跨生态挂起（需要 GUI 的任务 → WorkBuddy 接管；找不到则挂起返回 ecosystem_required，退出码 6）
python -m core.main "用 GUI 在文件管理器里找到 report.pdf"

# 多 Agent 辩论（3 轮不收敛且涉及安全 → 挂起 human_arbitration，退出码 7）
python -m core.main "审查 core/router.py：辩论它是否存在安全漏洞"

# 主动巡检：token 异常 / HITL 频繁拒绝 / 重复任务
python -m core.main --inspect

# 主动学习：GitHub 寻源 → 简报 → 交互输入 1 吸收（写规则/技能均需 HITL）
python -m core.main --learn "LLM agent memory" --offline
python -m core.main --learn "LLM agent memory" --offline --learn-pick 1 --yes

# 本机适配技能（Phase 6）：磁盘审计 / 依赖风险 / 文档同步，全部只读
python -m core.main "分析仓库的磁盘占用并给清理建议"
python -m core.main "审计仓库的依赖风险"
python -m core.main "检查文档同步与版本号一致性"
python -m core.main "盘点本机外部生态"

# 规划前澄清（Phase 5+++）：先问清范围/验收/失败策略，再执行；--grill-only 只看决策
# dsh 里 moss(grill=true) 会直接弹窗询问；CLI 则在终端逐题提问
python -m core.main --grill "整理 memory 目录并给出报告"
python -m core.main --grill-only "整理 memory 目录并给出报告" --grill-answers "1,2,1,1"

# 代码体检与自愈（补依赖需 HITL）
python -m core.main --heal
python -m core.main --heal-apply --yes

# 记忆库
python -m core.main --memory
python -m core.main --memory-search 系统信息
python -m core.main --gc
python -m core.main --forget 3

# 使用埋点：聚合 / 按保留策略裁剪（默认最近 2000 条 ∪ 最近 30 天）
python -m core.main --usage
python -m core.main --usage-gc
python -m core.main --usage-gc --usage-keep 500 --usage-days 7
```

### 外部大脑（不启动编排）

```bash
python scripts/moss_brain.py knowledge "UnicodeDecodeError" --detail   # MisakaNet 教训
python scripts/moss_brain.py recall "系统信息"                        # 历史 SOP
python scripts/moss_brain.py remember --task "..." --sop "..."         # 记一条可复用经验
python scripts/moss_brain.py handoff                                   # L1 交接
```

已打包为 dsh skill `moss-collab`（`D:/.dsh/skills/moss-collab/SKILL.md`）：
复杂任务才走多 Agent 委派，日常只用检索 + 记忆 + 交接。

### 在 dsh 里调用

插件已装入当前 profile，工具名 `moss`：

```text
moss(task="获取本地系统信息并生成一句话健康摘要", provider="mock")
moss(task="统计沙箱里的文件", provider="mock", hitl="ask")
moss(task="...", budget_tokens=50000, provider="openai")
```

安装/更新/排错见 [docs/DSH_INTEGRATION.md](docs/DSH_INTEGRATION.md)。

终端直连 CLI（不是 REPL，只是薄包装）：

```bash
moss "获取本地系统信息并生成一句话健康摘要"
moss --budget 50000 "统计沙箱里的文件"
moss --memory / --gc / --forget 3
```

真实输出（系统信息任务）：

```text
[主脑] 目标：获取本地系统信息并生成一句话健康摘要
  1. S1 采集本机系统信息（复杂度 0.20）
  2. S2 生成一句话摘要（复杂度 0.15）
[总线] 按需加载技能详情：system_info
  · 技能 system_info → ok
[Worker S1] status=ok skills=system_info
  摘要：已采集本机信息：Windows 10 / 24 核 / 内存 15.7 GB / 磁盘可用 192.4 GB。
[记忆] 已写入 SQLite 经验库（id=4）
[审查] verdict=pass issues=0

===== 最终答复 =====
本机运行正常，Windows 10 / 24 核 / 内存 15.7 GB / 磁盘可用 192.4 GB。

provider=mock steps=2 llm_calls=6 tool_calls=1 hitl_denials=0 skills=system_info
usage: prompt=0 completion=0 cache_hit=0 cache_rate=0.0
routes: master:balanced:mock | worker:fast:mock | critic:fast:mock
experience: 已写入经验库 id=4
```

自升级闭环（关键片段，从 `--yes` 批准到重试成功）：

```text
[Worker S1] status=failed
  摘要：执行该任务需要尚未注册的技能：sandbox_index，已移交 Meta-Agent 生成。
[Meta-Agent] 待审批技能：sandbox_index（1419 bytes, risk=low）
[Meta-Agent] 批准后将写入：D:\MOSS-Lite\skills\sandbox_index.py
--------------------------------------------------------------------
"""sandbox_index —— 由 MOSS-Lite Meta-Agent 生成（mock）。 ..."""
--------------------------------------------------------------------
请阅读上面的完整代码；输入 y / Approve 才会写入并注册。
[HITL] [通过] meta.write_skill（规则 meta_skill_write / auto-approve）
[Meta-Agent] 已注册技能 sandbox_index → ...\skills\sandbox_index.py
[Meta-Agent] 技能 sandbox_index 已注册，重试步骤 S1
[总线] 按需加载技能详情：sandbox_index
  · 技能 sandbox_index → ok
[Worker S1] status=ok skills=sandbox_index
  摘要：沙箱共 3 个文件，合计 69 字节。
```

不带 `--yes` 时（非交互终端）HITL 会 **fail-closed 拒绝**：源码照常展示，但一个字节都不写，
任务以 `failed` 结束、退出码 1。这就是「生成 ≠ 生效」。

更多命令：

```bash
python -m core.main --list-skills                    # 技能目录 + 两级加载省下的 token
python -m core.main --search-skill 文件               # 检索技能
python -m core.main --plan-only "梳理 skills 目录"     # 只看主脑拆解
python -m core.main --json "..." > result.json       # 完整 RunResult（计划/汇报/审查/统计/usage）
python -m core.main --deny "删除沙箱里的 demo.txt"     # 强制拒绝 HITL
```

> Windows 控制台若出现中文乱码，先执行 `chcp 65001` 或设置 `PYTHONIOENCODING=utf-8`；
> `core/main.py` 已主动把 stdout 重配为 UTF-8。

退出码：`0` 全部成功 · `1` 有 failed 或 Critic 未通过（revise/fail） · `2` 缺少任务参数 · `3` 有 need_human · `4` 模型配置错误 · `5` 预算熔断 · `6` 跨生态挂起 · `7` 需要人类裁决。

## 一次运行的完整链路

1. `Orchestrator.plan()` 调用主脑（`agents/master.md`），产出 `{"type":"plan","steps":[...]}`。
2. 主脑的 System Prompt = 规则 + 技能目录摘要 + **`[历史经验 Context]`**（SQLite LIKE 检索）。
3. 每个 step 交给一个全新 Worker；Worker 初始只看到技能目录摘要。
4. Worker 输出 `[Load_Skill: system_info]` → `MessageBus` 注入 `[SKILL_PACKAGE]` → 再调一次模型。
5. Worker 输出 `{"type":"skill_call",...}`；`SkillExecutor` 查目录 → 过 HITL → 执行技能。
6. 执行结果作为 `role=tool` 回灌，Worker 输出 `{"type":"report",...}`。
7. 若 Worker 报 `[Skill_Missing: xxx]`：唤醒 Meta-Agent → 生成 → 校验 → HITL → 写盘注册 →
   `registry.reload()` → **重试该 step**。
8. step 结束：Worker 历史丢弃，只保留 `WorkerReport`；全部成功则压缩 SOP 写入 SQLite。
9. 审查员复核事实来源与状态诚实度，汇总最终答复。

## 关键机制

### 1. 真实模型适配层（`adapters/llm_adapter.py`）

- `LLMAdapter`：统一 `complete(messages, model, temperature, max_tokens, meta)` + usage 汇总。
- `DeepSeekAdapter`：OpenAI 兼容协议；默认端点 `https://api.deepseek.com/v1`。
- **成本控制**：每次调用记录 `prompt_tokens / completion_tokens / prompt_cache_hit_tokens /
  prompt_cache_miss_tokens`，并汇总 `cache_hit_rate` 与按模型的 bucket。
- `core/llm.py` 的 `OpenAILLM` 现在是 `DeepSeekAdapter` 的兼容子类；`core/orchestrator.py`
  的 `_make_llm()` 通过 `config/settings.json → providers.openai` 构造真实客户端。

真实模型下 CLI 会打印：

```text
usage: prompt=18342 completion=912 cache_hit=16128 cache_rate=0.93
routes: master:balanced:deepseek-chat | worker:deep:deepseek-reasoner | critic:fast:deepseek-chat
```

### 2. SQLite 长期记忆（`core/memory.py`）

```sql
CREATE TABLE IF NOT EXISTS experiences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_summary TEXT NOT NULL,
    successful_sop TEXT NOT NULL,
    timestamp TEXT NOT NULL
);
```

- **写入**：一次运行的所有 step 都 `status=ok` 时，`Orchestrator` 自动把
  「步骤标题 + 结论」压成一段 SOP，调用 `save_experience()` 入库；失败则只累加连续失败计数。
- **检索**：`recall(query)` 用 `LIKE ... ESCAPE` 做关键词匹配；无分词器时自动补 2~4 字中文滑窗，
  同时转义 `% _ \`，没有命中就返回空（不硬塞无关经验）。
- **注入**：`MessageBus.build_system_prompt()` 只在 `agent=master` 且存在任务文本时，
  把最相关的 3 条经验作为 `[历史经验 Context]` 附在系统 Prompt 末尾。
- 用 `--memory` / `--memory-search` 可以直接检查库内容。

### 3. Meta-Agent 自升级（`core/meta_agent.py`）

触发条件（任一）：1. Worker 汇报 `[Skill_Missing: xxx]`（技能目录里确实没有该能力）；
2. 连续失败达到 `failure_threshold`（默认 3，计数持久化在 `memory/meta_state.json`）。

工作流：

```text
分析证据 → 生成技能包（name + 完整源码）
        → 静态校验：命名 / 重复 / 语法 / 必须含 def run(params)
        → 终端完整展示源码
        → HITL 规则 meta.write_skill（默认 critical）等 y / Approve
        → 批准后才：原子写 skills/<name>.py + 注册 skill_registry.json
        → SkillRegistry.reload() → 重试失败的 step
```

安全细节：

- 拒绝或校验失败时**不会创建任何文件**；
- 名称必须 `^[a-z][a-z0-9_]{2,40}$`，且不能与框架模块重名；
- 写入用临时文件 + `replace` 原子替换；注册同理；
- 生成的源码会先 `compile()` 检查语法，再交给人类阅读；
- HITL 规则缺失时 Meta-Agent 视为未授权（fail-closed）。

### 4. dsh 原生工具与事件桥（`dsh-plugin/index.js` + `core/dsh_bridge.py`）

`dsh-plugin` 是一个没有第三方依赖的 Host bundle，`apply(ctx)` 里直接用 dsh 的
ToolDefinition 形状注册 `moss` 工具（不 import `@deepseek-ai/*`）：

```js
ctx.tools.register({
  name: 'moss',
  parameters: { type: 'object', properties: { task, provider, budget_tokens, hitl, max_records } },
  output: { schema, render },
  async execute(args, exec) {
    // spawn: python -u -m core.dsh_bridge --task ... --project-dir ...
    // 逐行解析 JSONL；hitl_request → ctx.get('approval').request(...) → stdin 回执
  },
})
```

桥的协议：

```jsonc
{"type":"start","task":"..."}
{"type":"plan","goal":"...","steps":[...]}
{"type":"step_start","id":"S1","title":"..."}
{"type":"skill","skill":"system_info","ok":true}
{"type":"hitl_request","id":1,"operation":"file_ops.delete","reason":"..."}   // 等 stdin
{"type":"final","ok":true,"result":{...RunResult...}}
{"type":"error","error":"budget_exceeded","used":623,"limit":5}
```

- **流式过程**：插件把每条事件翻成人类可读行写入 stderr（dsh CLI 实时可见），
  同时收进工具结果的 `trace`；dsh Web 端在工具完成后渲染完整执行轨迹。
- **HITL**：`hitl="ask"` 时请求走 dsh `approval` 服务；不可用/无应答/非法应答一律 fail-closed。
- 本机已验证：`plugin_manager install_bundle` 返回 `application: applied`，
  并实际通过 `moss` 工具完成系统信息任务与高危删除拦截。

### 5. 成本熔断与记忆 GC（`core/budget.py` + `core/memory.py`）

- **预算**：`BudgetGuard` 在一次 `run()` 内累计所有模型调用的 token
  （真实模型取 usage，mock 按字符/4 估算）。超过 `budget_tokens` 立刻抛
  `BudgetExceeded`，桥把它转成 `budget_exceeded` 错误事件，插件让工具调用失败，
  **控制权回到 dsh**，不再继续消耗。
- **记忆 GC**：`save_experience()` 先做相似度判断（归一化 + `difflib`），
  相似度 ≥ 0.92 时更新旧记录而不是新增；`gc_memory(max_records=100)`
  合并相似记录并裁掉最旧记录，在 `Orchestrator` 初始化时静默执行；
  `moss --forget <id>` 精确删除，`moss --gc` 手动回收。

### 6. 真实代码审查（`skills/code_review.py`）

只读技能：拒绝仓库外路径、`memory/`、`.git/`、`node_modules/` 与凭据文件，
不执行被检查的代码。规则覆盖长行、TODO/FIXME、`eval/exec`、空 catch、
过宽 `except`、硬编码路径、`innerHTML`、`shell=True`、裸 `except`。

Master 对含「审查/重构 + 文件路径」的任务自动规划三步：

```text
[计划] 审查 dsh-plugin/index.js（3 步）
  · S1 阅读 dsh-plugin/index.js
  · S2 扫描缺陷
  · S3 提出重构方案
[技能] code_review → ok
[完成] S1 ok：dsh-plugin/index.js：323 行 / 11336 字节，函数 21 个。
[技能] code_review → ok
[完成] S2 ok：dsh-plugin/index.js：323 行 / 21 个函数，发现 7 处问题（规则：empty_catch, long_line）。
[完成] S3 ok：重构建议：1) 按 100~120 列拆分长行…；2) 空 catch 至少记录日志或返回错误码…
```

以上是通过 dsh 原生 `moss` 工具实测的输出（不是静态示例）。

### 7. 跨生态挂起（`core/router.py` + `core/executor.py`）

- `ModelRouter.detect_ecosystem(task)` 按 `config/models.json → ecosystems` 识别 GUI/桌面任务；
- Master 在计划里输出 `[Require_GUI]` / `require_gui: true`；
- `ExternalEcosystemHandler.require()` 抛出 `EcosystemRequired`（挂起状态），
  桥捕获后返回：

```json
{"pending": true, "ecosystem_required": "workbuddy", "task": "...", "reason": "任务需要 GUI/桌面自动化能力", "phase": "planned"}
```

- dsh 工具结果带 `pending: true` 与 `ecosystem_required: workbuddy`，等待外部调度器（未来 WorkBuddy）接管；
- CLI 退出码 `6`，便于脚本判断。

### 8. Meta-Agent 主动巡检（`core/meta_agent.py`）

`inspect_and_evolve()` 在每次运行开始时（默认 1 小时冷却）扫描：

| 信号 | 数据源 | 建议 |
| --- | --- | --- |
| 单次 token > 历史中位数 2 倍且 > 2000 | `run_metrics` 表 | 压缩 Prompt / 缩小技能注入 / 复用 SOP |
| 同一 HITL 规则被拒 ≥ 3 次 | `memory/hitl_audit.jsonl` | 复核规则阈值或加前置校验 |
| 同类任务重复 ≥ 3 次 | `run_metrics` | 固化经验 SOP，减少重复规划 |

发现异常时生成报告（同时写入 `memory/meta_inspection.json`），并在 dsh 终端 / CLI 打印：

```text
[Meta-Agent 巡检] 任务「审查 dsh-plugin/index.js」token 偏高：18000（中位数 1100） → 压缩系统 Prompt…
[Meta-Agent 巡检] HITL 规则 fs_delete 被频繁拒绝（近 5 次审计中 5 次） → 复核规则阈值…
[Meta-Agent 巡检] 同类任务重复 5 次：审查 dsh-plugin/index.js → 把稳定 SOP 固化到经验库…
```

### 9. WorkBuddy 接管（`adapters/workbuddy_adapter.py`）

GUI 任务不再只能挂起：`WorkBuddyGUI` 默认用 `os.listdir` 扫描
`Desktop / Downloads / Documents` 模拟“打开文件管理器找文件”，结果回灌成一次成功步骤。

```text
moss(task="用 GUI 在文件管理器里找到 report.pdf")
→ WorkBuddy 已在 C:\Users\Administrator\Desktop ... 中找到 report.pdf（1 处）
```

- 找不到时回退为挂起（`ecosystem_required: workbuddy`，退出码 6）；
- 物理点击/按键（`pyautogui` 后端）默认关闭，启用后必须先过 HITL 规则 `gui_physical`；
- pyautogui 是可选依赖（见 `requirements.txt`），未安装时自动退化为 mock 后端。

### 10. 多 Agent 辩论（`core/orchestrator.py`）

Critic 与 Worker 结论冲突（如 Worker 说没问题、Critic 报安全风险）时，双方最多互驳 3 轮：

```text
[审查] revise，问题 1 条
[辩论 1/3] Worker：…仅有健壮性问题，不构成高危漏洞 → Critic：…安全风险，必须 HITL 复核
[辩论 2/3] …（同上）
[辩论 3/3] …（同上）
[裁决] 需要人类裁定：安全相关分歧在辩论轮次内未收敛
```

- 涉及安全（漏洞/注入/越权/HITL）且 3 轮不收敛 → 抛 `ArbitrationRequired`，
  输出双方核心论点，dsh 工具返回 `pending + human_arbitration`，CLI 退出码 7；
- 非安全分歧不收敛时保留 `revise` 结论，不强制挂起。

### 11. 记忆极速通道（`core/memory.py`）

成功任务除了 SOP 文本，还把结构化技能调用（`experience_meta`）一起入库。
新任务与历史相似度 ≥ 90% 时跳过 Planner，直接复放历史技能调用：

```text
第二次：moss(task="获取本地系统信息并生成一句话健康摘要")
→ ⚡ 极速通道（复用经验 #2，相似度 100%）：…
[极速通道] 命中经验 #2（相似度 100%）
[完成] BYPASS ok：已按经验 #2 复放 1 个技能
预算: 0/200000
```

- 复放失败自动回退常规 Planner（事件 `bypass_fallback`）；
- HITL、预算、沙箱在执行时照常生效；
- **只复用同一 provider 的经验**：mock 结果不会被真实模型任务复放；旧条目缺 `provider` 时只有 mock 允许复用；
- 阈值与开关：`config/settings.json → memory.bypass`。

### 12. 主动学习闭环（`core/learner.py` + `skills/github_explorer.py`）

```text
python -m core.main --learn "LLM agent memory" --offline
# 学习简报：LLM agent memory
# 1. [demo/agent-memory-kit] -> 长期记忆与压缩工具包 -> 借鉴其分层摘要与检索思路…
# 输入 1-N 采纳对应项目，0 跳过。
```

- 寻源：GitHub Search API（urllib，超时/403/网络失败均结构化处理）；网络不可用时回退到
  **明确标注 simulated** 的离线数据；
- 简报：结合巡检痛点（HITL 拒绝、重复任务、token 异常）生成「项目 → 亮点 → 是否借鉴」；
- 吸收：写入 `agents/learned/<slug>.md`（HITL `learn.write_rule`）+ Meta-Agent 生成并注册新技能
  （HITL `meta.write_skill`），随后 `SkillRegistry.reload()` 热加载。

### 13. 代码体检与自愈（`core/health.py` + `MetaAgent.heal_code`）

- `ast` 扫描 `core/`、`skills/`、`adapters/` 全部 `.py`：语法错误 + 顶层导入可解析性；
- 结果并入主动巡检（`health` 类发现）；
- `moss --heal` 生成报告（`memory/health_report.md`）；`--heal-apply` 经 HITL 审批后把缺失依赖
  追加到 `requirements.txt`，语法错误则标记为必须人工修复。

### 14. 动态技能注册表（热插拔）

- 学习吸收/自升级都通过 `MetaAgent.install_skill()` 原子写 `skills/<name>.py` 并注册到
  `skill_registry.json`，随后 `SkillRegistry.reload()`；
- dsh 插件每次调用都会重新加载注册表，因此新技能**无需重启 dsh 插件**即可生效；
- 实测：`moss(task="学习 LLM agent memory", learn_pick=1)` 后，新进程 `--list-skills` 立即能看到
  `learn_demo_agent_memory_kit`，且可直接执行返回项目摘要。

## Agent 之间的 JSON 协议

```jsonc
// 主脑 → 计划
{"type":"plan","goal":"...","steps":[{"id":"S1","title":"...","instruction":"...","complexity":0.2,"depends_on":[]}],"notes":""}

// Worker → 申请技能（纯文本标记）
[Load_Skill: system_info]

// Worker → 报缺能力（触发 Meta-Agent）
[Skill_Missing: sandbox_index]

// Worker → 调用技能
{"type":"skill_call","skill":"file_ops","params":{"action":"read","path":"demo.txt"}}

// 系统 → 工具结果（role=tool）
{"ok":true,"skill":"file_ops","result":{...},"hitl":{"approved":true,...}}

// Worker → 最终汇报
{"type":"report","status":"ok","summary":"一句话结论","data":{...},"error":""}

// 审查员 → 复核
{"type":"review","verdict":"pass","score":0.9,"issues":[],"suggestions":[],"answer":""}

// Meta-Agent → 新技能包（source 为完整 Python 源码字符串）
{"type":"meta_skill","name":"sandbox_index","title":"...","summary":"...","risk":"low",
 "params":{},"returns":{},"usage":"...","example":{...},"source":"def run(params): ..."}
```

## 接入真实模型

```bash
# 零依赖：不需要 pip install，直接设置 Key
# DeepSeek 官方端点（OpenAI 兼容协议）
export MOSS_API_KEY="sk-..."          # Windows PowerShell: $env:MOSS_API_KEY="sk-..."
python -m core.main --provider openai "获取本地系统信息并生成一句话健康摘要"
```

- 端点/超时：`config/settings.json → providers.openai`（默认 `https://api.deepseek.com/v1`）。
- 真实模型 ID：`config/models.json → pools.*.api_model`。默认 `fast/balanced → deepseek-chat`、
  `deep → deepseek-reasoner`；换成你订阅的模型 ID 即可（`provider=mock` 时忽略）。
- 采样参数也随池走：`fast` 900 max_tokens / `deep` 2400 + 更低温度。
- `MockLLM` 与 `DeepSeekAdapter` 实现同一接口，Agent 规则与工具协议完全不变。
- 部分厂商只接受首条 system 消息，适配层会自动把中途注入的技能详情包降级为 user。

## 测试

```bash
python -m unittest discover -s tests -v
```

**294 个离线用例**（`tests/test_smoke.py` + `tests/test_negative.py` + `tests/test_goldbach_desk.py` + `tests/test_asset_recon.py` + `tests/test_topology.py`；另有 1 个 Node 插件冒烟脚本），覆盖：

- 技能检索 / 两级渲染 / 未知技能纠正；
- 按需加载闭环（首轮无详情、次轮有详情）；
- `[Skill_Missing]` 透传、主脑经验 Context 注入、Worker 不注入；
- SQLite 表结构、中文关键词检索、无命中返回空；
- 路由：复杂度 → 池 → 真实 api_model 与采样参数；usage cache_hit_rate；
- **预算**：`BudgetGuard` 计费/熔断、MessageBus 估算熔断、Orchestrator 整任务中断；
- **记忆 GC**：相似任务去重更新、`gc_memory` 合并+裁剪、`forget` 精确删除；
- **dsh 对齐**：读取 profile patch 的默认模型、env 覆盖、缺失回退；
- **HITL**：五种决策 + dsh asker（批准/异常 fail-closed/拒绝无副作用）；
- **Meta-Agent 审批**：拒绝不落盘、批准写盘并注册、`Approve` 关键词、非法命名、语法错误、
  缺少 `run()`、重复注册、连续失败计数与重置；
- **端到端自升级**：技能缺失 → 生成 → 批准 → 注册 → 重试成功 → 经验入库；
- **dsh 桥协议**：事件流/最终结果、预算熔断错误事件、HITL 请求-回执往返；
- **代码审查**：真实文件扫描、拒绝 memory/越界路径、执行器低风险放行；
- **跨生态**：GUI 任务识别、`EcosystemRequired` 挂起状态、桥事件与退出码 6；
- **WorkBuddy 接管**：桌面找文件成功/未找到、物理操作 HITL 拒绝与批准；
- **辩论机制**：3 轮未收敛挂起、双方论点输出、桥事件与退出码 7；
- **极速通道**：结构化 SOP 落库、二次相同任务 0 LLM 调用、复放失败回退；
- **主动巡检**：token 异常、HITL 频繁拒绝、重复任务三类发现，冷却与强制巡检；
- **主动学习**：离线寻源数据标记、简报生成与落盘、吸收后规则/技能落盘与注册、HITL 拒绝零写入、
  重复吸收幂等（不重复写盘、不报“已存在”失败）；
- **代码健康**：仓库健康、缺失导入检测、自愈需 HITL、补依赖落盘、巡检 health 发现；
- **学习桥协议**：`learning_brief` + `learning_selection` 挂起事件；桥输出强制 UTF-8（Windows 管道不乱码）；
- **MisakaNet 经验整合**：快照条目唯一性/检索/领域过滤、`applied` 落地路径必须真实存在、技能结构化返回、CLI 渲染、
  外部快照缺失时 `knowledge_unavailable` fail-soft；code_exec 子进程中文输出往返不丢；
- **本机 Skill 适配**：磁盘审计（阈值/禁止清单/快照对比/源码目录不建议清理）、依赖审计
  （未锁版本/安装期脚本/缺锁文件/严格模式）、文档同步（失效链接/版本号不一致）；
- **安全规则增强**：硬编码密钥/私钥、SQL 拼接、pickle/yaml 反序列化、verify=False、弱哈希、mktemp；
- **外部生态清单**：workbuddy/codex/dsh 三类聚合、MCP 标记、include 过滤、catalog 不被输出上限截断；
- **辩论收敛**：无新论据提前停止、非安全不升级裁决、安全指控仍走人类裁决；
- **开工前情报**：技能/经验/教训三源收集、中文 2-gram 检索、情报不污染 mock 规划；
- **原生委派**：计划含模型/预算/HITL 约束、报告回收、Critic 通过后写经验库、会话校验；
- **上下文压缩**：小结果原样、大结果 total+head、完整结果回读、上限 8KB；
- **技能脚手架**：名称校验、preview 不落盘、write 生成可编译模块并登记、HITL 拦截 write；
- **规划前澄清（grill）**：问题按影响×不确定性排序与上限、每题 2-4 选项且恰有一个推荐、条件分支（数据源/权限/规模）、
  答案落盘与 resume、`?` 记为未决、非交互默认假设必须显式标注、CLI/桥/弹窗三通道（含 `grill_question` 协议与跳过回退）；
- 执行器无副作用拒绝、沙箱越界拦截、上下文压缩、双适配器渲染。

另有一个不依赖 dsh 的插件冒烟脚本：

```bash
node dsh-plugin/test/tool_smoke.mjs
```

它会真实启动 Python 桥，验证工具注册、端到端任务、预算抛错与 HITL fail-closed
（需要允许子进程；在 dsh 宿主内天然可用）。

## 扩展指南

**加一个手工技能（3 步）**

1. 在 `skills/` 下新建一个模块，暴露 `run(params) -> dict`（失败返回 `{"ok": False, "error": ...}`）。
2. 在 `skills/skill_registry.json` 登记 `name/title/summary/tags/risk/module/params/example`。
3. 若是写操作，先在 `agents/HITL_RULES.md` 加规则；再补测试。

**让 Meta-Agent 生成技能**

无需手工操作：Worker 输出 `[Skill_Missing: your_skill]`，Meta-Agent 会按 `agents/meta.md`
的协议生成；你只需要在 HITL 提示处输入 `y` / `Approve`（或非交互时用 `--yes`）。
线上建议接真实模型（`--provider openai`）以获得更好的生成质量；mock 只生成确定性的
`sandbox_index` 用于演练与测试。

**加一个平台适配器**

继承 `adapters.base.PromptAdapter`，实现 `render(AdapterInput) -> dict`，
在 `adapters/__init__.py` 的 `ADAPTERS` 注册即可。

**换记忆后端**

`MemoryStore` 只依赖 `save_experience / recall / recent / stats`，
换 PostgreSQL / 向量库时替换该文件即可，Orchestrator 与 MessageBus 无需改动。

## 安全边界与已知限制

- **默认离线**：`MockLLM` 是规则化演练对手，不是通用模型；真实能力需 `--provider openai`。
- **生成 ≠ 生效**：Meta-Agent 的代码只有人类批准后才会写盘；拒绝时零副作用。
- **代码执行默认关闭**：`allow_code_exec: false`；`CodeRunner` 即使打开也要过 HITL。
- **沙箱硬约束**：`file_ops` 与生成技能都限制在 `memory/sandbox/`，越界返回 `path_escape`。
- **HITL 不是权限系统**：它是 Agent 主动申请高危动作时的闸门，真正的权限应由宿主沙箱兜底。
- **不并发**：step 串行执行，便于审计与复现；并发需要给 `MessageBus` 加隔离与配额。
- **失败计数持久化但无自动回滚**：Meta-Agent 只新增技能，不会删除或修改已有技能。
- **mock 生成器固定产 `sandbox_index`**：用于离线演示；真实模型可生成任意符合约束的技能。
- **终端交互**：`input()` 需要真实 TTY；CI 里请显式 `--yes` 或 `--deny`，不要依赖默认行为。

## 路线图

1. 并发 Worker 池 + 速率限制。
2. 经验库向量检索（`recall` 换 embedding，保留 SQLite 作为元数据层）。
3. 原生 tool calling 适配（保留 `[Load_Skill]` 作为 fallback）。
4. Meta-Agent 生成后的自动回归测试（在沙箱内跑 `run()` 冒烟再请求审批）。
5. Web 端可视化：计划树、HITL 审批流、token / cache 成本看板。
