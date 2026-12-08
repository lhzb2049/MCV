# 2026-12-08 初始基线、usage GC 与真实任务压测

## 目标与背景

把「能用」推进到「敢长期用」：落 git 基线、用 `provider=host` 跑真实任务、
给使用埋点加保留策略、固化交接与提交前钩子，并顺带测量 MOSS 委派模式的效率。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| git 基线 | `.gitignore` | 新增 `memory/delegation/`、`memory/handoff.md` 忽略；运行产物不入库 |
| 使用埋点 GC | `core/memory.py`、`core/main.py`、`config/settings.json` | `gc_usage(keep=2000, days=30)` 保留「最新 N 条 ∪ 最近 D 天」；CLI `--usage-gc`、`--usage-keep`、`--usage-days` |
| 提交前钩子 | `.githooks/pre-commit`、`.github/workflows/verify.yml`、`docs/VERIFY.md` | commit 前跑完整 `scripts/verify.sh`；CI 同一条命令（windows-latest + bash） |
| 交接约定 | `AGENTS.md`、`docs/DSH_INTEGRATION.md` | 收尾必写；人工内容优先，自动写入仅当交接为空；4KB 硬上限 |
| 代码审查分页 | `skills/code_review.py` | 新增 `start/end`（默认 60 行、单次上限 400 行）+ `range`/`hint`，能读进函数深处而不是只看前 60 行 |
| HITL 误判修复 | `core/hitl.py`、`agents/HITL_RULES.md` | 参数子串匹配跳过路径类键：审查 `skills/send_email.py` 不再被当成“对外发邮件” |
| 辩论不再空转 | `core/orchestrator.py`、`docs/DSH_INTEGRATION.md` | 否认漏洞（“不构成/未发现”）不升级；全部步骤被 HITL 拦下时不发起人类裁决 |
| 交接路径同源 | `core/handoff.py`、`core/orchestrator.py`、`core/main.py` | 交接文件跟随 `settings.paths.memory`，不再硬编码仓库 `memory/`；测试/冒烟不再覆盖真实交接 |
| 冒烟隔离 | `dsh-plugin/test/tool_smoke.mjs` | smoke 先复制代码到临时目录再跑，避免污染真实经验库/委派台账/交接 |
| 通道同源校验 | `core/orchestrator.py`、`core/delegation.py` | 经验 metadata 记 `provider`；mock 经验不再被真实模型任务复放 |
| 文档 | `README.md`、`docs/VERIFY.md` | 新命令、测试计数、钩子/CI 说明 |

## 证据（真实命令输出）

- `bash scripts/verify.sh`：`Ran 188 tests ... OK`；插件冒烟 `all plugin smoke checks passed`（51 项）；文档检查通过（测试数量 185）。
- 初始基线提交：`06570ad`（82 个文件，运行产物已排除）。
- 真实任务 1（系统信息，`provider=host`）：`token: prompt=12084 completion=3269 cache_hit=7680（0.6356）`，预算 15353/20000，审查 pass，经验库 id=31。
- 真实任务 2（审查 `skills/send_email.py`，`provider=host`）：`token: prompt=18777 completion=6330 cache_hit=12416（0.6612）`，审查 pass，经验库 id=32；修复前同一任务因 HITL 误判 + 安全辩论挂起（exit 7）。
- 真实任务 3（委派 `delegate=true`）：会话 `dlg-20261208-120548-62ddfe`，子 Agent 回传 8 文件 / 57948 字节 / 最大 `index.js` 43477 字节，MOSS 收敛为 3 行报告，经验库 id=33。
- 成本教训（负样本）：代码审查预算 25k/30k/45k 连续熔断（最高消耗 48,937 token 仍未完成）；同任务在修复 HITL/仲裁后 25,107 token 通过——审查成本约 2～4 万 token。

## 未做 / 未验证 / 风险

- 审查类任务仍然贵：一次 2～4 万 token，且依赖 `--budget` 给足；未做按步骤裁剪上下文的优化。
- 辩论仍可能在“真正声称漏洞 + 有 ok 报告”时升级到人类裁决（设计如此），未加自动收敛。
- `openai` 通道仍未用真实 Key 验证；本轮只用 `provider=host`。
- 使用埋点 GC 只手动触发，未做启动时自动裁剪。
- 未提交/未推送远端；CI 工作流未在 GitHub 上实际跑过（本机无远端）。
- 经验库去重仍是覆盖旧 SOP，无版本历史。

## 下一步与入口

- 入口：`bash scripts/verify.sh`；真实任务用 `moss(task=..., provider="host")`。
- 建议先做：审查成本优化（只把相关片段给 Worker）、`--usage-gc` 加入启动静默执行、
  给经验库加 history 字段。
