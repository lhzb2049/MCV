# 2026-12-08 · 记忆去重/自动交接 + MisakaNet 可评估化

## 目标与背景

pipeline 分析指出两处断点：主脑同时从 MessageBus 与 preflight 拿历史经验（重复占 token）；
`run()` 结束不写交接，跨会话续做靠人自觉。MisakaNet 则缺新鲜度、检索粗糙、没有命中证据。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| 经验注入去重 | `core/orchestrator.py` | preflight 移除 memory 源；历史经验只由 MessageBus 注入主脑 |
| 自动交接 | `core/orchestrator.py`、`config/settings.json` | run 结束若 `memory/handoff.md` 缺失/为空则写“进度/下一步/卡点”；**不覆盖人类内容**；`handoff.auto_write=false` 可关 |
| 快照统计 | `core/knowledge.py` | `stats()`：version/synced_at/age_days/条目/状态/严重级/家族 |
| 加权检索 | `core/knowledge.py` | 整词全命中 → 纯中文查询用 2-gram OR 兜底；domain/severity/tag/applied 加权 |
| 命中埋点 | `core/knowledge.py`、`skills/misakanet_lessons.py`、`core/main.py` | 命中追加 `memory/knowledge_hits.jsonl`（保留最近 400 行） |
| CLI | `core/main.py` | `--knowledge-stats`；`--knowledge` 检索后记录命中 |
| 文档 | `README.md`、`docs/VERIFY.md`、`docs/MISAKANET.md` | 计数 177、preflight 语义、MisakaNet 命令与 51 PASS |

## 证据

```text
$ python -m core.main --knowledge-stats
{"path":"agents/knowledge/misakanet.json","version":1,
 "synced_at":"2026-12-07T21:15:00+08:00","age_days":0,"entries":8,"families":2,
 "by_status":{"applied":3,"compliant":2,"partial":1,"reference":2},
 "by_severity":{"high":5,"medium":3}}

$ python -m core.main --knowledge 中文编码
→ 命中 win-subprocess-hidden-decode-error（2-gram 兜底生效）

$ wc -l memory/knowledge_hits.jsonl
19     # CLI 检索后追加

$ bash scripts/verify.sh
Ran 177 tests OK · 插件冒烟 51 PASS · 文档检查通过（测试数量 177）
```

## 未做 / 风险

- 交接自动写入仅在文件缺失/为空时生效；如果人类写了但过期，不会自动刷新；
- `knowledge_hits.jsonl` 只保留最近 400 行，未做跨机聚合；
- MisakaNet 快照仍是手工维护（8 条、2026-12-07），没有自动同步 MCP 的流程；
- 检索权重是启发式（domain/severity/tag/applied），没有用埋点数据回归调参。

## 下一步与入口

1. 用 `knowledge_hits.jsonl` + `usage_events` 决定是否扩展快照条目与权重；
2. 写“MCP 检索 → 人工筛选 → 更新 `agents/knowledge/misakanet.json` → 测试校验 applied 路径”的刷新 SOP；
3. 记忆侧下一步：经验版本化（去重不再覆盖历史）与 usage GC。
