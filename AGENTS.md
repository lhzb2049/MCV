# MOSS-Lite 工作区规范（AGENTS.md）

> 任何进入本工作区的 Agent（主会话 / 子 Agent / 委派 Agent）都必须按本文件行事。
> 与 `README.md`、`docs/VERIFY.md` 冲突时，以本文的硬性约束为准。

## 1. 硬性约束（违反即失败，不要协商）

1. **零第三方运行时依赖**：Python 只用标准库；dsh 插件只用 Node 内置模块。新增依赖必须事先获得人类同意。
2. **HITL 不可绕过**：不得伪造审批、不得把 `"false"` 当批准、不得自行选择 `approve` 模式；高危操作必须走 `core/hitl.py` / dsh approval。
3. **不提交运行产物**：`memory/*.sqlite3`、`memory/hitl_audit.jsonl`、`memory/transcripts/`、`memory/delegation/`、`memory/grill/`、`.tmp-tests/` 都是运行时数据，保持未跟踪。
4. **不打印、不写入密钥**：API Key 只从环境变量读取；日志与提交里不得出现真实 token。
5. **不改契约不说明**：工具的 exit code、dsh 工具 schema、bridge 事件名是外部契约，改动必须同步文档与测试。
6. **不伪造验证**：不许为了让测试变绿而删除/放宽断言；没跑过的验证必须如实说“未验证”。

## 2. 改动前

1. 先读：`README.md` → `docs/VERIFY.md` → 相关模块与测试；
2. 先跑基线：`bash scripts/verify.sh`，确认改动前是全绿的；
3. 先判断能否复用：`moss_delegations` 查历史委派、`moss_handoff` 读交接、`core/memory` 查相似经验、`skills/` 查现成技能；
4. 复杂任务先拆解：明确验收标准与失败回滚方式，再动手。

## 3. 改动后（必须）

```bash
bash scripts/verify.sh          # Python 201 个用例 + dsh 插件冒烟，必须全绿
```

- 新增行为必须带测试（正向 + 负样本）；
- 文档同步：`README.md`、`docs/VERIFY.md`、`docs/DSH_INTEGRATION.md` 中受影响的部分；
- 在最终答复里给出：改了什么、真实测量结果、没做什么/未验证什么。

## 4. 项目结构与边界

| 目录 | 职责 |
| --- | --- |
| `core/` | 编排、记忆、HITL、预算、桥、委派、交接 |
| `skills/` | 技能（只读优先；高风险走 HITL） |
| `agents/` | 主脑/Worker/Critic 的 prompt 与辩论纪律 |
| `dsh-plugin/` | dsh 原生工具（moss / moss_delegations / moss_handoff） |
| `docs/` | 验证、集成、技能导入、澄清协议 |
| `tests/` | 离线单测 + 负样本（不依赖网络/真实 Key） |

- **真实网络与 mock 必须可区分**：学习/审查结果要标明来源（`simulated` / `source=github`）；
- **委派执行**遵循 `docs/DSH_INTEGRATION.md`：`subagent_plan → delegate_results`，状态以 A2A 语义为准；
  可选：用 DSH Agent Teams 共享任务板做协调与可视化（`docs/DSH_INTEGRATION.md` §3.16），
  但结果仍回填 `delegate_results`，MOSS 台账是唯一事实源，不双写状态；
- **交接**：每个任务收尾必用 `moss_handoff` 写一次“进度 / 下一步 / 卡点”，上限 4KB；
  人工内容优先——自动写入只在文件缺失/为空时发生，人工写入直接整份覆盖；

## 5. 任务归档（完成即可交付的一部分）

每个任务在收尾时**必须**做一次归档，不是可选动作：

1. 归档文件：`docs/archive/YYYY-MM-DD-<slug>.md`，包含
   - 目标与背景（一句话）
   - 做了什么（文件 + 行为变化）
   - 证据（真实命令输出/测试数量/测量值，区分事实与判断）
   - 未做/未验证/风险（诚实列出）
   - 下一步与入口（谁接手、从哪开始）
2. 索引：在 `docs/archive/INDEX.md` 追加一行（日期 / 任务 / 状态 / 证据链接）；
3. 长期或跨会话任务：用 `moss_handoff` 写“进度 / 下一步 / 卡点”，并在 dsh 任务板用
   `record-external-outcome` 记录结论；
4. 归档里不得写密钥、真实 token、私人路径。

## 6. 明确禁止

- 直接 kill 用户启动的 dsh / Godot / 编辑器进程；
- 未经确认重装、禁用用户正在使用的插件或改 profile 组合；
- 大范围重写核心文件而不先立测试基线；
- 把“自测通过”当作验收——必须是真实命令输出。
