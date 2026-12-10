# 2026-12-10 试装评估 roboticforce/sugar（队列 / 证据链 / 看板）

## 目标与背景

用户发现 `roboticforce/sugar`（v3.11.4，AGPL-3.0-or-later + 商业双授权）并要求「试装评估，最好把可视化加上」。
在隔离环境装一遍，验证它宣称的三层能力（持久队列 / 证据链 / 看板），并判断哪些机制值得搬进 MOSS-Lite。

## 隔离方式（不碰现有 DSH profile 与真实 home）

- venv：`%LOCALAPPDATA%\sugar-eval\venv`（449 MB，36 个包；`sugarai[mcp,dashboard]`）
- 隔离 home：`%LOCALAPPDATA%\sugar-eval\home`（`USERPROFILE` 指向它）；演示项目：`...\proj`
- 安装源：PyPI 直连 `ReadTimeoutError`，改用清华镜像（1.5 MB/s）
- 教训：`export HOME=A USERPROFILE="$HOME"` 中 `$HOME` 展开的是旧值，首轮 `events.db` 落进真实 home；
  已用 sqlite backup 收回隔离目录并删除真实 home 的 `.sugar`（校验后确认干净）

## 已验证（事实 + 命令输出）

| 能力 | 实测结果 |
| --- | --- |
| CLI v3.11.4 | `init / add / list / status / update / evidence record / emit / dashboard / mcp / audit` 均可用 |
| 队列领取 | `get_next_work()`：`BEGIN IMMEDIATE` + `ORDER BY priority ASC, created_at ASC` + `lease_expires_at`（默认 900s） |
| 崩溃回收 | 伪造 `claimed_by=crashed-worker` 且 lease 过期 → 30s 内任务回 `pending`（`claimed_by` 清空、`attempts` 保留、lease 清空），事件 `task.lease_expired`（`reason: lease expired without heartbeat`） |
| 事件哈希链 | `GET /api/spine/chain` → `checked: 11, first_bad_id: null`；`sugar audit checkpoint` 生成 Merkle root；`verify-chain` ✅ |
| 篡改检测 | 改写 DB 里某条事件 payload 后 `sugar audit verify-chain --db ...` → **exit 1**，`First bad id: 3`（hash mismatch） |
| 记忆 MCP | stdio 握手 5 个工具（`search_memory / store_learning / get_project_context / recall / list_recent_memories`）；store→search 回读成功 |
| 看板 | REST + SSE，`127.0.0.1:7331`；Overview / Tasks / Activity / Traces / Audit 5 个 tab；SSE 实时刷新 |
| 证据门控 | 标一个任务 completed 却无验证证据 → Overview「Needs attention」自动列出 `unverified_evidence` |
| 成本归集 | `usage.reported` 事件 → Overview/Activity 按 harness 聚合出 tokens 与 USD |
| doctor | dashboard health ✅ / coverage ✅ / installed adapters ❌（未跑 `connect`） |

截图（隔离目录 `%LOCALAPPDATA%\sugar-eval\shots\`）：`overview.png`、`tasks.png`、`activity.png`、`audit.png`、`final-*.png`。

## 汉化（看板，客户端层）

sugar 上游没有 i18n，看板是单文件 `sugar/dashboard/static/index.html`（255 KB，内联 JS）。
做法：**不动后端**，在 `</body>` 前注入一段运行时汉化脚本，靠精确词表 + 正则 + MutationObserver
覆盖静态文案、CSS 大写后的文本（`dashboard` → `看板`）、相对时间（`8m ago` → `8 分钟前`）、
计数（`3 pending` → `3 待处理`）、事件类型（`task.lease_expired` → `租约过期`）与若干服务端固定句式
（`Task completed without verification: X` → `任务已完成但缺少验证：X`）。

- 脚本与注入器：`%LOCALAPPDATA%\\sugar-eval\\localize\\zh-i18n.js`、`apply_zh.py`（幂等，自动备份 `index.html.orig`）；
- 还原：`python apply_zh.py --restore`；重装 sugar 后需重跑一次；
- 覆盖范围：顶栏/计数/tab/筛选器/表头/按钮/空状态/事件类型/审计页标题与徽标/证据与覆盖率徽标；
- **未覆盖**（客户端层做不了）：后端生成的长句（AIBOM 限制条目、coverage 明细行、
  审计包下载说明段落）仍为英文；任务标题/描述是数据，随数据语言；
- 验证：Playwright 打开 4 个 tab 无 page error；截图见 `shots/zh-final-*.png`、`zh5-*.png`。

## 发现的问题（均可复现）

1. **中文 Windows 控制台直接崩**：`sugar init` 输出 emoji，GBK 编码抛 `UnicodeEncodeError`；必须 `PYTHONUTF8=1`。
2. **优先级语义与文档相反**：`--priority` 帮助写「1=low, 5=urgent」，队列却 `ORDER BY priority ASC`；
   实测同一队列 `P1_low` 先于 `P5_urgent` 被领取。
3. **路由与能力声明不一致**：看板有 `/api/tasks/{id}/claim|complete|comment` 路由，sugar 源却返回
   `400 unsupported`（`/api/meta` 的 capabilities 已声明 claim/complete=false），客户端容易误判。
4. **FTS5 兜底的 score 恒为 0.0**：没有 `sentence-transformers` 时语义检索降级，命中项无排序信号。
5. **DSH 插件**：`dsh-plugin/cordis.patch.yml` 结构正确（单条 `@deepseek-ai/dsh-mcp-client` stdio patch +
   `failOnStartupError: true`，无 JS）；但本机 profile 里该包是悬空符号链接（目标 `D:\npm-global\...` 已不存在），
   `app.asar` 内则含该包（151 处命中）。**未在真实 profile 激活**（需改用户 profile + 重启 DSH），只做静态核对。

## 对 MOSS-Lite 的借鉴结论（与上次评估一致）

1. **事件哈希链 + Merkle checkpoint**：可直接搬（stdlib `hashlib`/`json`），对应 `core/delegation.py` 的事件台账；
2. **lease + reaper + `task.lease_expired` 事件**：补「崩溃的 Agent 永久占位」缺口；
3. **看板形态**：REST + SSE 单页 + 4 个 tab，比 `moss_delegations` 的纯 JSON 直观得多；
4. **声明式 DSH 插件**（MCP 形态零 JS）：省维护，但我们依赖 exit code 与桥事件，暂不替换；
5. **反面成本**：449 MB 依赖树（claude-agent-sdk / mcp / cryptography）+ AGPL 双授权 → 只抄机制、不抄代码。

## 未做 / 未验证 / 风险

- `sugar run` 自主执行未验证（本机无 Claude CLI，`init` 已提示；`run` 只认 claude 系 agent）；
- DSH 插件未真正激活（未改 profile、未重启），悬空链接问题只做了只读核对；
- macOS app、traces、AIBOM、审计包导出、多 worker 并发抢单的原子性均未压测；
- 看板无鉴权（v1 设计上只绑 loopback），局域网暴露风险未评估；
- 演示数据是人工造的（4 个任务 + 5 条活动事件 + 1 条 usage），不代表真实负载。

## 下一步与入口

- 复现入口：`%LOCALAPPDATA%\sugar-eval`（venv / proj / home / shots），看板 `http://127.0.0.1:7331`；
- 建议：先把「哈希链」落到 `core/delegation.py`（另开单），再看看板形态是否值得给 `moss_delegations` 加一个只读 HTML 视图。
