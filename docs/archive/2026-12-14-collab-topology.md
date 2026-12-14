# 2026-12-14 协作拓扑改造：Owner / Lead / Sub-lead / Eye（可被拉取）

## 目标与背景

按用户提出的分工（Owner=人类、Lead=本会话、Sub-lead=Lead 派出的子 Agent、Eye=人类另开的只读观察会话）
把 MOSS 体系改造为**可被拉取**的形态：各部件只在被调用/被读取时生效，不写“什么时候该用/该开”的规则
（时机由人类判断）。关键记忆与技能按用户要求后置，本轮只动拓扑契约与观测件。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| 拓扑契约 | `docs/COLLAB_TOPOLOGY.md` | 四角色职责 / 数据流 / 6 条铁律（台账唯一事实源、Eye 只读不阻塞、嵌套必须带 parent_session、预算随层、回执词表、快照新鲜度）/ `moss-eye-v1` 字段表 / Eye 会话提示词模板 |
| Eye 快照生成 | `scripts/eye_status.py` | 只读台账 → 原子写 `memory/eye/status.json`；`overall=ok/warn/alert`；异常 kind：`status_failed`/`lease_expired`/`session_expired`/`needs_human`/`submitted_stale`；支持 `--note/--recommendation/--now/--stdout` |
| 嵌套委派关联 | `core/delegation.py`、`core/dsh_bridge.py`、`dsh-plugin/index.js` | `moss(delegate=true, parent_session="dlg-父")` → 台账新增 `parent_session`，`moss_delegations` 列表返回；`DELEGATION_RULES` 告诉 Sub-lead 再拆时要带这个字段；bridge 新增 `--parent-session`（附加参数，向后兼容） |
| 回归测试 | `tests/test_topology.py` | +3：parent_session 落台账且列表可见；Eye 快照抓 failed + lease_expired 并按窗口排除旧会话；空台账 overall=ok |
| 文档同步 | `docs/DSH_INTEGRATION.md` §3.13 | 注明 parent_session 与 Eye 快照入口；计数 259→262（HEAD 基线） |

## 证据（真实命令输出）

- `python -m unittest tests.test_topology -v` → `Ran 3 tests … OK`；
- `bash scripts/verify.sh`（工作树，含并行 goldbach 批次的 288 用例）→ 4/4 全绿：
  288 用例 OK、插件冒烟 56 项、`文档检查通过（40 个文件，测试数量 288，主测试 256）`、技能 22 个、隔离自检通过；
- HEAD 干净基线口径：259 + 3 = 262 用例（`AGENTS.md`/`README.md`/`docs/VERIFY.md` 按 HEAD 干净版本同步）。

## 未做 / 未验证 / 风险

- **技能与关键记忆未动**（用户明确后置）：`moss-collab` 技能里还没写拓扑与“阶段边界读 eye.json”；
- **未真实验证“另开会话做 Eye”**：只验证了脚本能生成快照与 JSON 契约；Eye 会话自身的提示词模板未经实跑；
- 嵌套委派只验证了台账字段与列表，没有跑一次完整的“Lead → Sub-lead → Sub-subagent”三层真实链路；
- 异常检测只看台账字段，**不看验证结果（verify 红）与 token 消耗**（后者在 usage_events，未接进快照）；
- worktree 有并行未提交批次（goldbach，含 tests/test_goldbach_desk.py、test_asset_recon.py 等），
  本轮提交只含拓扑改动；`AGENTS.md/README/VERIFY` 的工作树版本保留了并行批次的 288 计数。

## 下一步与入口

- 入口：`python scripts/eye_status.py --out memory/eye/status.json`；契约见 `docs/COLLAB_TOPOLOGY.md`；
- 下一步（后置项）：把拓扑与 eye 读取写进 `moss-collab` 技能；把 usage/verify 归属接进快照。
