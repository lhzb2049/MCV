# 记忆快照 2026-12-14（清理后）

这是 2026-12-14 清理后的 **有用记忆** 快照，手工确认后入库（私有仓库）；同日又从 110 个 DSH 会话里挖掘并新增了 13 条经验（id 59–71）。

## 包含了什么

| 文件 | 内容 |
| --- | --- |
| `experience.sqlite3` | SQLite 经验库：清理后 experiences 58→9、experience_meta 58→9、usage_events 825→29、run_metrics 812→25；session 挖掘后 **experiences 22 / meta 22**；`integrity_check=ok` |
| `handoff.md` | L1 交接（2026-12-14 21:46 UTC 更新） |
| `delegation/` | 保留的 5 条真实委派台账（1 completed host、3 failed host、1 working openai） |

## 清理规则（2026-12-14）

删掉的是测试/基准/插件冒烟留下的 mock 产物：

- 委派台账 1286 → 5：删除 1281 条 mock 垃圾（`部署前确认环境` 1182、`获取本地系统信息…` 90、`审查 dsh-plugin/index.js <uuid>` 9）；
- 经验库删 49 条 mock 测试经验（如 `查询 MisakaNet 经验里的编码教训`、`查看 docs/VERIFY.md 的 verify 步骤说明…`、`获取本地系统信息 <uuid/时间戳>`、`审查 dsh-plugin/index.js <uuid>`、`删除沙箱里的 demo.txt`）；
- 保留的 9 条经验：本机系统信息 3 条（host/openai）、审查 send_email 1 条、统计 dsh-plugin 1 条、goldbach_desk 4 条（openai）。
- 新增 13 条（id 59–71）：从其他 DSH 会话挖掘（PowerShell 5.1 / Godot 4 / MC 1.20.1 / MD09 / Luna 通道 / Folia / 测试隔离 / CI cp1252），来源见 `experience_meta.payload.from_session`；档案 `docs/archive/2026-12-14-session-mining.md`。

## 相关

- 当天体检报告：[CHECKUP/report.md](../../CHECKUP/report.md)、`CHECKUP/report.json`
- 清理记录：`docs/archive/2026-12-14-cleanup-sync.md`
- 清理后 `scripts/eye_memory.py`：experiences=9 → 挖掘后 22、usage=29、delegations=5、anomalies=0

> 注意：这是快照；实时数据仍在 `memory/`（gitignored，运行时会继续写入）。
