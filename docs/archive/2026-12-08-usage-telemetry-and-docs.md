# 2026-12-08 · 真实使用埋点 + 文档漂移检查

## 目标与背景

三份子 Agent 分析的共同结论是：MOSS 的功能取舍目前靠猜（真实使用证据近零），且文档与代码已经出现漂移。
本任务加“真实使用埋点”和“文档漂移检查”，让后续取舍有数据、验证可信。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| usage 埋点表 | `core/memory.py` | 新增 `usage_events`（kind/task/provider/skills/llm_calls/tokens/elapsed/status/bypass/experience_id）与 `record_usage` / `usage_summary` |
| 主链路埋点 | `core/orchestrator.py` | 正常结束与极速通道各写一行，失败不影响任务 |
| 委派埋点 | `core/delegation.py` | `complete` 写 `kind=delegation`，状态映射 completed→ok、input_required→interrupted |
| CLI | `core/main.py` | 新增 `--usage`（聚合视图） |
| 文档检查 | `scripts/check_docs.py`（新） | 链接存在性 + 测试数量一致性 + 已删除文件引用；接入 verify 第 3 步 |
| 漂移修复 | `README.md`、`docs/VERIFY.md`、`docs/MISAKANET.md` | 删除旧路径引用、示例路径改为占位、测试计数 169→172、去掉历史数字 |
| 归档指令 | `AGENTS.md` | 新增 §5“任务归档”，要求每个任务收尾写归档 + 索引 |

## 证据

```text
$ python -m core.main --usage
{"runs": 1, "by_provider": {"mock": 1}, "by_status": {"ok": 1},
 "by_kind": {"run": 1}, "bypass": 0, "tokens": 4691, "llm_calls": 5,
 "avg_elapsed_ms": 40.0, "top_skills": [["system_info", 1]], "latest": "…"}

$ bash scripts/verify.sh
== 1/3 Python 单元测试 ==  Ran 172 tests  OK
== 2/3 dsh 插件冒烟 ==      all plugin smoke checks passed（51 PASS）
== 3/3 文档漂移检查 ==      文档检查通过（7 个文件，测试数量 172）
✅ 全部通过
```

文档检查第一次运行实际抓到 3 类漂移：已删除的 `distributed.py` / `distributed_review.py` 引用、
README 里的示例技能路径被当成真实路径、测试数量 169 与实际的差异 —— 均已修复。

## 未做 / 风险

- `usage_events` 没有 GC，会随运行增长；
- 委派的 `llm_calls` 用 attempts 近似，不是子 Agent 内部真实调用数；token 依赖子 Agent 回传；
- 文档检查会再跑一遍测试，verify 总耗时从 ~9s 涨到 ~15s；
- 埋点只写本地 SQLite，未做跨机聚合。

## 下一步与入口

1. usage GC：保留最近 N 天/条（入口 `core/memory.py::usage_summary` 旁新增）；
2. 用埋点数据决定裁剪学习/生态/自愈等低使用率元能力（先看 `--usage` 的 `by_kind/top_skills`）；
3. 把 `Delegation` 并入 `run()` 骨架，消除第二套语义（见 `docs/DSH_INTEGRATION.md` 的委派章节）。
