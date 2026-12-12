# 2026-12-12 技能治理（否决登记 + 技能自检 + 子代理规则落地）

## 目标与背景

评估 `cursor/plugins/pstack` 与 `mattpocock/skills` 后，挑出三条对 MOSS 立刻有用的机制并落地：
把「被否决的想法」记账、把「技能本身的错误」变成机器可判、把「规则怎么送到子代理」写死。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| 否决登记册 | `docs/OUT_OF_SCOPE.md` | 准入三条件（真实失败 / 不违反硬约束 / 不是单机特调）+ 10 条已否决条目（HITL 自动批准、给 Critic 隐藏 data、引入第三方依赖、运行时改 core、%TEMP% 当沙箱、Team 板当事实源、整体照搬 pstack、错误的方差判据、Schur 行和路线、带 sorry 提交） |
| 技能自检 | `scripts/check_skills.py` | 校验每个 SKILL.md：frontmatter 齐全、name 与目录一致且 kebab-case、description ≥20 字符、体积 ≤16KB、无 TODO/FIXME 占位符；技能目录不存在时**跳过并返回 0**（CI 安全） |
| 接入验证 | `scripts/verify.sh` | 第 3 步由「文档漂移」扩为「文档与技能检查」，跑 `check_docs.py` + `check_skills.py` |
| 子代理规则 | `D:\\.dsh\\skills\\moss-collab\\SKILL.md` | kickoff 第一行固定「先读 AGENTS.md 与本技能绝对路径」；并写明没有 `moss` 工具/DSH 会话时不许用 `python -m core.main` 冒充执行 |

## 证据（真实命令输出）

- `python scripts/check_skills.py` → `技能自检通过（22 个技能：frontmatter / 命名 / 体积 / 占位符）`；
- `bash scripts/verify.sh` → 4/4 全绿：`Ran 285 tests … OK`、插件冒烟 56 项、文档检查通过、隔离自检通过；
- `python scripts/check_docs.py` → `文档检查通过（38 个文件…）`（含本文件与并行工作的归档）。

## 未做 / 未验证 / 风险

- **AGENTS.md 的准入指针未加**：worktree 里有另一批未提交改动（goldbach，285 用例），
  直接编辑 AGENTS.md 会把两批改动混在一起；准入条款目前只在 `docs/OUT_OF_SCOPE.md` 里，
  `verify.sh` 不检查它是否被引用。
- 技能自检只覆盖**形式**（名字/体积/占位符），不覆盖内容质量与触发准确率；
- `check_skills.py` 默认读 `$DSH_HOME/skills`；换机器且没有 DSH 时它会跳过（这是有意为之）；
- 本次提交的 `docs/archive/INDEX.md` 里同时带上了并行工作（goldbach）已写好的 12 行索引，
  那些归档文件本身尚未提交——是同一个 worktree 的未完成批次，不是本次遗漏。

## 下一步与入口

1. 等 goldbach 批次提交后，把准入条款指针补进 `AGENTS.md` §2；
2. 可选：给 `check_skills.py` 加一项「技能名被 `moss-collab` 引用但不存在」的反向检查；
3. 入口：`bash scripts/verify.sh` 第 3 步。
