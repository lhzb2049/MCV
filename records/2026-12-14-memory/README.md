# 记忆快照 2026-12-14（清理后）

这是 2026-12-14 清理后的 **有用记忆** 快照，手工确认后入库（私有仓库）。同日从 110 个 DSH 会话挖掘的 13 条最终**没有**留在 SQLite（曾临时写入 id 59–71，已按 Owner「下沉到教训，不作为下发记忆」移除）→ 落在教训快照 `agents/knowledge/misakanet.json`（21 条，见 `docs/MISAKANET.md` §六）。

## 包含了什么

| 文件 | 内容 |
| --- | --- |
| `experience.sqlite3` | SQLite 经验库：清理后 experiences 58→9、experience_meta 58→9、usage_events 825→29、run_metrics 812→25；`integrity_check=ok`（会话挖掘的 13 条已下沉到教训层，不在这里） |
| `handoff.md` | L1 交接（2026-12-14 21:46 UTC 更新） |
| `delegation/` | 保留的 5 条真实委派台账（1 completed host、3 failed host、1 working openai） |

## 清理规则（2026-12-14）

删掉的是测试/基准/插件冒烟留下的 mock 产物：

- 委派台账 1286 → 5：删除 1281 条 mock 垃圾（`部署前确认环境` 1182、`获取本地系统信息…` 90、`审查 dsh-plugin/index.js <uuid>` 9）；
- 经验库删 49 条 mock 测试经验（如 `查询 MisakaNet 经验里的编码教训`、`查看 docs/VERIFY.md 的 verify 步骤说明…`、`获取本地系统信息 <uuid/时间戳>`、`审查 dsh-plugin/index.js <uuid>`、`删除沙箱里的 demo.txt`）；
- 保留的 9 条经验：本机系统信息 3 条（host/openai）、审查 send_email 1 条、统计 dsh-plugin 1 条、goldbach_desk 4 条（openai）。
- 会话挖掘的 13 条 → **教训层**：`agents/knowledge/misakanet.json`（version 2，21 条；applied 5 / compliant 2 / partial 1 / reference 13；source.lesson=session:<…>，evidence=S1）；见 `docs/MISAKANET.md` §六 与 `docs/archive/2026-12-14-session-mining.md`。

## 相关

- 当天体检报告：[CHECKUP/report.md](../../CHECKUP/report.md)、`CHECKUP/report.json`
- 清理记录：`docs/archive/2026-12-14-cleanup-sync.md`
- 清理后 `scripts/eye_memory.py`：experiences=9、usage=29、delegations=5、anomalies=0

> 注意：这是快照；实时数据仍在 `memory/`（gitignored，运行时会继续写入）。
