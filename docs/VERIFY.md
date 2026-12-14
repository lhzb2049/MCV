# MOSS-Lite 验证指南

三层验证，从「30 秒自动化」到「亲手跑一遍学习闭环」：

| 层级 | 命令 | 是否写文件 | 用时 |
| --- | --- | --- | --- |
| A 自动化自检 | `bash scripts/verify.sh` | 否（临时数据在系统临时目录，`memory/` 内容哈希不变） | ~60s |
| B 只读功能演示 | `moss --heal` / `--inspect` / `--memory` 等 | 只写 `memory/` 运行期产物（已 gitignore） | ~5s |
| C 学习闭环 | `moss --learn ... --offline` | 写技能/笔记/注册表（HITL 审批） | ~10s |

前置：Python 3.11+、Node.js、在 `D:\MOSS-Lite` 下执行；默认 `mock` provider，**不需要网络和 API Key**。

---

## A. 一键自检

```bash
bash scripts/verify.sh
```

预期输出（关键行）：

```
== 1/4 Python 单元测试 ==
Ran 296 tests in 24.3s
OK
== 2/4 dsh 插件冒烟（Node） ==
...
all plugin smoke checks passed
== 3/4 文档漂移检查 ==
文档检查通过（48 个文件，测试数量 296，主测试 256）
== 4/4 隔离自检（memory 内容哈希） ==
隔离自检通过（全量测试，memory/ 内容哈希未变）
✅ 全部通过
```

也可以分开跑：

```bash
python -m unittest discover -s tests -v      # 296 个用例
node dsh-plugin/test/tool_smoke.mjs          # 56 项 PASS
python scripts/check_docs.py                 # 链接/代码路径/计数/归档索引
python scripts/check_isolation.py            # 内容哈希兜底：全量测试不写真实 memory

# token 性价比基准（真实模型，Key 只从环境变量读）
MOSS_API_KEY=sk-... python scripts/token_bench.py --label baseline
```

**提交前钩子**（一次配置，之后每次 commit 自动跑）：

```bash
git config core.hooksPath .githooks
```

钩子就是 `bash scripts/verify.sh`；不想跑时用 `git commit --no-verify`（仅限明确知道风险时）。
CI 同一条命令：`.github/workflows/verify.yml`（windows-latest + `bash scripts/verify.sh`）。

**这 296 个用例验证了什么**（`tests/test_smoke.py` + `tests/test_negative.py` + `tests/test_goldbach_desk.py` + `tests/test_asset_recon.py` + `tests/test_topology.py`）：

| 测试类 | 验证点 |
| --- | --- |
| `TestHitlDenyReason` | 人工拒绝强制给理由分类；auto-deny/non-tty 用机器理由不阻塞；审计落 reason + experience_id |
| `TestDenyReasonStats` | 巡检按理由聚合分布；主导理由重复给建议但**不自动改** HITL_RULES.md |
| `TestHumanTaskDispatch` | human_task 步骤无模型/预算；回填只认 task_complete/task_blocked；AI 代答被拒 |
| `TestTeachMe` | teach: 意见重构后必须重新审批；不改技能名；轮数上限不落盘 |
| `TestPtcBridge` | PTC 只读桥：中间结果不进上下文、写技能被拒、循环聚合、超时、调用上限 |
| `TestAssertionGate` | 机器可判断言闸门：覆盖面/状态诚实/HITL 越权/数字溯源/重复步骤；命中即短路 Critic（附 evidence）；否定语境（`未完成`/`尚未通过`）与标识符数字（`S3`/`step_2`）不误报 |
| `TestSkillRegistry` | 两级加载、按需检索、token 节省估算 |
| `TestExecutor` | 技能调用、未知技能、异常包装 |
| `TestHITL` | 规则匹配、fs_delete/fs_write/email/gui 拦截、审批超时、审计落盘 |
| `TestMemory` | SQLite 存取、去重、GC、遗忘、极速通道（≥90% 直接复用 SOP，0 次 LLM） |
| `TestOrchestrator` | 正常任务、Critic 打分、失败重试、自升级触发、辩论与仲裁 |
| `TestDshBridge` | JSONL 事件流、HITL 往返、预算熔断、生态挂起、人类裁决、**UTF-8 输出** |
| `TestMetaAgent` | 语法/入口校验、重复技能拒绝、`heal_code` 检测与修复（HITL 通过/拒绝） |
| `TestLearningLoop` | 简报生成、吸收注册、拒绝零写入、**重复吸收幂等** |
| `TestGrill` | 问题排序/上限、选项约束、条件分支、答案落盘、resume、非交互默认假设 |
| `TestImportedSkills` | 磁盘审计（阈值/禁止清单/快照对比/源码目录不建议）、依赖审计、文档同步 |
| `TestLedgerAndHandoff` | 台账 submitted/completed/expired、input_required 中断后续跑、交接 4KB + front-matter、preflight 注入、记忆分层 |
| `TestDebateConvergence` | 无新论据提前收敛、安全分歧仍升级、开工前情报三源 |
| `TestHostLLM` | host 后端 roundtrip、usage 回填与缓存率、错误应答抛 LLMError |
| `TestStdlibDeepSeekAdapter` | openai 兼容端点契约：HTTP 往返、usage/缓存解析、401 错误不含 Key、缺 Key 报错（本地假服务，不联网） |
| `TestDelegation` | 计划含模型/预算/约束、回收报告跑 Critic 并写经验、未知会话拒绝 |
| `TestDelegationBridge` | 桥的 delegate-plan → delegate-results 两段式 |
| `TestContextCompaction` | 小结果不变、大结果压缩到上限、完整结果可回读 |
| `TestSkillScaffold` | preview 不落盘、write 生成可编译模块并登记、重复拒绝、HITL 拦截 write |
| `TestEcosystemManifest` | workbuddy/codex/dsh 聚合、MCP 标记、include 过滤 |
| `TestSecurityHardening` | 字符串 "false" 不当批准、action 不能绕过规则、env 不压过宿主审批、快照/脚手架越界拒绝、会话 id 校验 |
| `TestGoldbachDesk*` | goldbach_desk 只读动作可用；submit 命中 `goldbach_submit` 规则被拒且**一次子进程都不起**；申报元数据缺失即拒绝；dry_run 只回显 |

冒烟测试另外覆盖：dsh 工具参数、`pending` 挂起、学习选择、GUI 接管、辩论仲裁。

---

## B. 只读功能验证（不碰源码）

```bash
python -m core.main --list-skills
# → system_info / file_ops / http_fetch / github_explorer / code_review / send_email /
#   misakanet_lessons / disk_audit / dependency_audit / doc_sync

python -m core.main --heal
# → {"ok": true, "scanned": 29, "syntax_errors": [], "missing_imports": [], "proposals": []}

python -m core.main --inspect
# → 巡检 finding 列表（HITL 拒绝、重复任务、缺失导入…）

python -m core.main --usage
# → 埋点聚合（runs / by_provider / by_kind / tokens / cache）

python scripts/moss_brain.py knowledge "UnicodeDecodeError"   # 外部大脑检索（不启动编排）
python -m core.main --usage-gc
# → {"deleted": 0, "before": N, "remaining": N, "keep": 2000, "days": 30, "cutoff": "..."}

python -m core.main --memory
# → 历史经验记录（首次运行是空表，正常）

python -m core.main --knowledge
# → [MisakaNet 经验整合] 快照 2026-12-07 · 8 条（已落地 3 / 已符合 2 / 部分落地 1 / 参考规则 2）

python -m core.main --list-skills | grep -E "disk_audit|dependency_audit|doc_sync"
# → 本机适配的三个只读技能

python -m core.main "审计仓库的依赖风险"
# → 发现 N 项问题（high=0 / medium=0 / low=1）  exit=0

python -m core.main "盘点本机外部生态"
# → 本机外部生态：workbuddy … 个（… 技能）、codex … 个、dsh … 个

# dsh 原生委派（两段式）：第一次返回 subagent_plan，宿主用 subagent 执行后带报告续跑
moss(task="审查 dsh-plugin/index.js", delegate=true)
moss(task="…", delegate=true, delegate_session="dlg-…", delegate_results='[{...}]')

python -m core.main --knowledge gbk
# → 命中编码相关教训，并显示“落地：core/... ”

python -m core.main --grill-only "整理 memory 目录并给出报告" --grill-answers "1,2,1,1"
# → 打印 Grill 决策表 + 精炼任务，退出 0；会话写入 memory/grill/

# dsh 里：moss(task="整理 memory 目录并给出报告", grill=true)
# → 返回 pending + grill_plan；Agent 用 ask_user_question 逐题弹窗，
#   再带 grill_session + grill_answers 续跑；未答项记为默认假设

python -m core.main "获取本地系统信息"
# → [技能] system_info ... + ===== 最终答复 ===== + 运行统计行
#   exit=0
```

`--inspect` 的发现会写 `memory/meta_inspection.json`，`--heal` 会写 `memory/health_report.md`，均为运行期产物，已在 `.gitignore`。

---

## C. 学习闭环验证（会写文件，验证后请清理）

### 1. 生成简报并选择项目

```bash
printf '1\n' | python -m core.main --learn "LLM agent memory" --offline --yes
```

预期结尾：

```
[HITL] [通过] learn.write_rule（规则 learn_write_rule / auto-approve）
[HITL] [通过] meta.write_skill（规则 meta_skill_write / auto-approve）
[Meta-Agent] 已注册技能 learn_demo_agent_memory_kit → D:\MOSS-Lite\skills\learn_demo_agent_memory_kit.py
{
  "ok": true,
  "project": "demo/agent-memory-kit",
  "skill": "learn_demo_agent_memory_kit",
  "registered": true,
  "hot_reload": "SkillRegistry.reload() 已执行，无需重启 dsh 插件"
}
```

要点：

- 简报里每个候选项目都带 `（离线演示数据）`，且 JSON 里 `simulated: true`——**不会伪装成真实仓库**；
- `--yes` 只是让 HITL 自动通过，去掉它就是在终端里逐个确认（输入 `y`）；
- 上面用管道喂了 `1`，`learn.write_rule` 那条 HITL 日志会紧接在 `选择要吸收的项目编号…` 提示后面（终端里正常换行）。所以 grep 时别用 `^` 锚定，用 `grep HITL` 即可；两次审批都应显示 `[通过]`。

### 2. 确认技能已注册且可执行

```bash
python -m core.main --list-skills | grep learn_
# - learn_demo_agent_memory_kit: 学习摘要：demo/agent-memory-kit ...

python -c "from skills import learn_demo_agent_memory_kit as m; print(m.run()['data'])"
# {'project': 'demo/agent-memory-kit', 'stars': 18420, 'simulated': True, ...}
```

### 3. 确认重复吸收是幂等成功（不是报错）

```bash
printf '1\n' | python -m core.main --learn "LLM agent memory" --offline --yes
```

预期：仍然 `ok: true` / `registered: true`（原因 `技能已存在，幂等跳过`），不会出现 `task_failed`。

### 4. 清理本次演示产物

```bash
rm -f skills/learn_*.py
rm -rf agents/learned memory/learning
rm -f memory/experience.sqlite3 memory/health_report.md memory/meta_inspection.json
python - <<'PY'
import json, pathlib
p = pathlib.Path("skills/skill_registry.json")
data = json.loads(p.read_text(encoding="utf-8"))
data["skills"] = [s for s in data["skills"] if not s["name"].startswith("learn_")]
p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
```

清理后再跑一次 `bash scripts/verify.sh`，应恢复全绿。

---

## D. 在 dsh 里验证（原生 `moss` 工具）

在 dsh 会话里直接让 Agent 调这个工具，或自己构造调用：

1. **出简报并挂起**：`moss(task="学习 LLM agent memory", offline=true, budget_tokens=0)`
   预期返回 `pending: true` + 5 个候选项目 + 「输入 1-N 采纳」。
2. **采纳第 1 个**：`moss(task="学习 LLM agent memory", learn_pick=1, hitl="ask", offline=true)`，在 dsh 里点批准
   预期「已吸收 demo/agent-memory-kit …无需重启 dsh 插件」。
3. **幂等复跑**：同样的 `learn_pick=1` 再调一次，仍成功。
4. **拒绝不落盘**：`moss(task=..., learn_pick=1, hitl="deny")` → 返回拒绝，`skills/`、`agents/learned/` 无新增。

说明：`hitl` 参数只接受 `ask` / `deny`；`approve` 只能由人工在插件配置里开启（模型传参会被降级为 ask）。
`hitl="deny"` 用来验证 fail-closed。

> 加载机制：Python 侧改动（含新注册的技能）**即时生效**；只有改了 `dsh-plugin/index.js`（工具参数/schema）才需要用 `plugin_manager` 重装插件或重启 dsh。

---

## E. 故障注入（验证边界行为）

```bash
# 1) HITL 拒绝：危险操作不执行，退出码 3（need_human）
python -m core.main "删除 sandbox/verify.txt" --deny
# → exit=3，文件仍存在

# 2) 预算熔断：退出码 5
python -m core.main "获取本地系统信息" --budget 1
# → [熔断] ... exit=5

# 3) 网络/API 不可用：自动回退并明确标注
printf '0\n' | python -m core.main --learn "vector database" --offline
# → 简报含「离线演示数据（simulated）」与 warning，exit=0（0 表示本次不吸收）
```

| 退出码 | 含义 |
| --- | --- |
| 0 | 成功 |
| 1 | 任务失败 |
| 3 | 需要人类介入（HITL 拒绝/待确认） |
| 4 | 模型配置错误 |
| 5 | token 预算熔断 |
| 6 | 需要外部生态（如 GUI 接管）挂起 |
| 7 | 需要人类裁决（安全辩论死锁） |

---

## F. 结果判读：这些不是 bug

- **出现「离线演示数据」**：当前环境访问不了 GitHub（或你加了 `--offline`），是设计好的回退，`simulated: true` 字样就是诚实标注。
- **HITL 被拒绝**：规则里 `fs_delete` / `fs_write` / `outbound_email` 等默认要人确认，`--deny` 下必然拒绝并零副作用。
- **`--memory` 为空**：记忆只保存「Review 通过」的任务；被拒绝或被驳回的运行不会写入。
- **重复吸收不再报错**：已按幂等处理（本次修复）。
- **中文乱码**：`dsh_bridge` 已强制 UTF-8 输出（本次修复），Windows 管道下也不会再出现 `UnicodeDecodeError`。
- **测试失败先清场**：若仓库里残留 `skills/learn_*.py` 或注册表残留 `learn_` 条目，测试用的迷你仓库会照抄它们，按 C-4 清理后重跑即可。

---

## G. 一句话验收

> `bash scripts/verify.sh` 全绿 + C 段学习闭环能走通（简报 → 选 1 → 技能注册 → 清理后仍全绿），即视为 Phase 5+ 验收通过。
