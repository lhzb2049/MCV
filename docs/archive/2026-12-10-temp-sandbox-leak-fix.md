# 2026-12-10 修复 %TEMP% 运行沙箱泄漏（BUG-2026-12-10-01）

## 目标与背景

WorkBuddy 报 BUG-2026-12-10-01：`tests/test_smoke.py` 99 处 `tempfile.mkdtemp()` 只有
2 处清理，3 天在 `%TEMP%` 累积 43,002 个目录 / 3.78 GB。按缺陷单修复并加回归门禁。

## 根因（比缺陷单多一层）

1. **表面**：测试创建临时目录后不登记清理，进程退出也不回收；
2. **深层**：`MemoryStore._connect()` 返回的 `sqlite3.Connection` 用 `with` 包裹，
   但 `with sqlite3.Connection` **只管理事务、不关闭连接**。Windows 下句柄悬着，
   清理时 `rmtree` 报 `WinError 32`，`ignore_errors=True` 又把失败吞掉 → 目录残留；
3. 测试里还有两处直接 `with sqlite3.connect(...)` 同样不关连接。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| 临时目录统一收口 | `tests/test_smoke.py` | 新增 `_mkdtemp(case)`：`prefix="moss-test-"` + `addCleanup(rmtree)`；99 处调用替换；模块级 `_audit_path()` 用 `_TEMP_DIRS` + `tearDownModule` 兜底 |
| 连接真正关闭 | `core/memory.py` | `_connect()` 改为 `@contextmanager`：退出时 `commit` 并 `close()` |
| 测试连接关闭 | `tests/test_smoke.py` | 两处 `with sqlite3.connect(...)` 改为显式 `try/finally close()` |
| 回归测试 | `tests/test_smoke.py::TestMemoryConnections` | 用完连接后 Windows 上能 `unlink` 掉 db 文件 |
| 门禁 | `scripts/verify.sh` | Python 测试前后统计 `%TEMP%/moss-test-*`，增加即失败 |

## 证据（真实命令输出）

- 清理旧残留后跑一次全量：`Ran 233 tests ... OK`，`%TEMP%/moss-test-*` 剩余 **0**；
- verify 输出：`临时目录自清：moss-test-* 0 -> 0`；
- `bash scripts/verify.sh` 4 步全绿（233 用例 / 224 主测试 / 19 文件文档 / 隔离自检通过）。

## 未做 / 未验证 / 风险

- 缺陷单建议的“运行沙箱持久化到 `%LOCALAPPDATA%` + LRU + 启动自清 + 巡检告警”未做（另开单）；
- 生产链路是否有会建临时沙箱的入口未确认（本 worktree 的 `core/` 无 `mkdtemp` 调用）；
- 修复只覆盖 `moss-test-*` 前缀；其他测试工具（如 node 冒烟的 `moss-smoke-*`）未纳入门禁。

## 下一步与入口

- 入口：`bash scripts/verify.sh`（第 1 步自带临时目录自清检查）。
- 建议：把门禁扩展到 `moss-smoke-*`；按缺陷单第 3 条做运行沙箱持久化。
