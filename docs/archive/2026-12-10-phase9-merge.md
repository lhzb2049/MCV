# 2026-12-10 整合 WorkBuddy Phase 9 到 main（断言闸门 / PTC 只读桥）

## 目标与背景

WorkBuddy 在分支 `feat/phase8-hitl-cognitive`（HEAD `76064bb`）交付了 Phase 9 的三个提交
（机器可判断言闸门、Critic 证据锚点、PTC 只读桥），基线停在 main 的泄漏修复之前。
本任务把这条分支整合进 main，解决冲突，并复核它对既有链路的影响。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| 合并分支 | `git merge --no-ff feat/phase8-hitl-cognitive` | 引入 `core/assertions.py`、`core/ptc.py`、`core/orchestrator.py` 的闸门接线、`agents/critic.md` 证据锚点、`config/settings.json` 的 `assertions.enabled` |
| 冲突解决（4 文件） | `AGENTS.md`、`README.md`、`docs/VERIFY.md`、`docs/archive/INDEX.md` | 计数取合并后真实值；INDEX 按日期追加 Phase 9 行并保留泄漏修复行 |
| 复核缺陷修复 | `core/assertions.py` | 新增 `_first_claim`/`_NEGATIONS`：宣称词带否定前缀（未完成/尚未通过/没有成功/无法完成）不再判 `status_mismatch`，避免「诚实失败」被二次判 fail |
| 回归测试 | `tests/test_smoke.py::TestAssertionGate` | +2 例：否定语境不误报；真造假仍 fail |
| 文档计数 | 三个文档 | 257 用例 / 248 主测试 / 21 个归档文件 |

## 证据（真实命令输出）

- `python -m unittest discover -s tests`：`Ran 255 tests ... OK`（合并后、修缺陷前）；
- 修缺陷后：`Ran 257 tests ... OK`；
- `bash scripts/verify.sh`：`== 1/4` `Ran 257 tests` `OK`、`临时目录自清：moss-test-* 0 -> 0`、
  `all plugin smoke checks passed`（56 项）、`文档检查通过（21 个文件，测试数量 257，主测试 248）`、
  `隔离自检通过`、`✅ 全部通过`；提交时 pre-commit 钩子同样全绿；
- 真实宿主模型端到端（`moss` 工具，`provider="host"`，任务「获取本地系统信息并生成一句话摘要」）：
  两步 plan → `system_info ok` → `[审查] pass`，**未触发断言闸门误报**；
  `token: prompt=11507 completion=2219 cache_hit=5632`，`预算 13726/80000`，经验库 `id=31`；
- 接线确认：`grep -rn "core.ptc" core/ scripts/ dsh-plugin/` 无命中 → PTC 仅由测试引用，未进主链路；
  断言闸门接在 `Orchestrator.review()` 前置（`core/orchestrator.py:1170`）。

## 未做 / 未验证 / 风险

- PTC 未接主链路（WorkBuddy 自述与 grep 一致）：`core/ptc.py` 目前只是可运行模块 + 22 条测试，
  真实模型从未通过它执行过代码；
- 断言闸门默认开启（`settings.assertions.enabled=true`），但只验证了 1 次真实两步骤任务；
  长任务（多步、含失败步骤、数字密集）的误报率未测量；
- 数字溯源只查 `summary`，`TRIVIAL_NUMBERS` 硬编码（0/1/2/10/100）属于经验口径，未做统计校准；
- 否定判定用 4 字符窗口 + 词表，属启发式：英文 `didn't finish`、中文「并未全部完成」等
  组合未逐条验证；
- PTC 隔离强度弱于容器（子进程可读写工作区），只靠白名单；该风险已写在模块 docstring，但未做渗透测试；
- WorkBuddy worktree 仍有未跟踪文件（它自己的泄漏复盘 md、`memory/experience.sqlite3.bak-20261210`），
  未合并、未删除。

## 下一步与入口

- 入口：`bash scripts/verify.sh`（4 步）；分支已并入 main（`ff1eba3`），
  WorkBuddy 侧可 `git reset --hard main` 后继续。
- 建议：① 把断言闸门接到委派路径（`Delegation.complete`）并观察真实多步任务的误报；
  ② PTC 先做「只读技能 + 单次调用」灰度，再谈进主链路；③ 给 `assertions` 加统计开关
  （记录命中率/误报反馈）后再谈默认值。
