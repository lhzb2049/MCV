# MCV 检索子系统（RETRIEVAL）

> 检索是工具，不是固定流水线：默认只给目录 / 摘要，模型按需 `retrieve(query, scope)`；
> 结果一律带来源 / 证据指针；先落盘、再摘要、可回读；预算由确定性规则兜底。

实现：`mcv/retrieval/retrieve.py`（纯标准库）；CLI：`python -m mcv retrieve ...`；测试：`tests/test_mcv_retrieval.py`。

## 1. 三层

| 层 | scope | 来源 | 行为 |
| :--- | :--- | :--- | :--- |
| 内部 | `internal` | `lessons.jsonl`、`blackboard/FACTS.jsonl`、`contracts/T-*.md`、`blackboard/tasks/T-*.json`、`toolbox/INDEX.md` | CJK 字符 + bigram + ASCII 词的 BM25-like 打分；返回摘要 + 行号 / 文件指针 + sha256 |
| 技能 / 工具 | `skills` | `toolbox/INDEX.md`（`## name` 小节） | 一级只放摘要与角色标签（`entry/support/check/avoid`）；打分包含全文，入围后 `full_ref` 回读全文 |
| 外部 | `external` | 单个 URL（`http(s)://`）或本地文档（路径 / `file://`） | `urllib` 抓取（或注入 `fetcher`）；HTML 去脚本 / 样式抽正文；落盘 evidence_store；标 `untrusted: true`；摘要 + evidence chunk 指针 |

`scope="all"` 合并三层；`source` 只在 external / all 使用。**不做向量库、不做 rerank、不自动连接 MCP、不内置网络搜索引擎**；MCP 工具目录的动态发现由宿主负责。旧 `skills/skill_registry.json` 已随旧 MOSS-Lite 引擎删除，不再索引；`toolbox/INDEX.md` 是唯一技能入口。

## 2. 统一入口

```python
from mcv.retrieval import retrieve, read_full

result = retrieve(
    root=".", query="空输入",
    scope="internal",            # internal | skills | external | all
    top_k=5,
    max_chars_per_hit=1200,
    max_total_chars=6000,
    allow_full_ref=True,
    source=None,                 # external: URL 或本地文档路径
    allow_external=False,        # 无 TaskContract 时的显式触发
    contract=None,               # TaskContract.retrieval.to_dict()
    fetcher=None,                # 测试 / 宿主注入：(url) -> (final_url, raw, content_type)
)
text = read_full(".", result["hits"][0]["full_ref"], max_chars=4000)
```

返回（失败不抛异常，`hits=[]` + `reason`）：

```json
{
  "query": "空输入",
  "scope": "internal",
  "hits": [
    {
      "kind": "lesson|fact|contract|evidence|skill_index|skill|web|doc",
      "ref": "lessons.jsonl#L1 | contracts/T-001.md | mcv/retrieval/evidence_store/<file>.json#chunk-1",
      "summary": "≤ max_chars_per_hit 的摘要",
      "score": 1.23,
      "provenance": {"source": "internal|toolbox|external", "path": "...", "sha256": "...", "retrieved_at": "..."},
      "full_ref": "同 ref；allow_full_ref=False 时为 null",
      "entry": "...", "support": [], "check": [], "avoid": []
    }
  ],
  "truncated": false,
  "cost": {"tokens_est": 120, "latency_ms": 3},
  "reason": ""
}
```

- `kind`：内部 lessons → `lesson`；FACTS → `fact`；合同 → `contract`；任务黑板 → `evidence`；toolbox 索引整体 → `skill_index`；技能候选 → `skill`；外部 URL → `web`、本地文件 → `doc`。
- **结果不自动写入 `FACTS.jsonl`**；只有 `python -m mcv promote-fact` 凭门禁绿证据才可提升。

## 3. 预算与回读

- 每条 `summary` ≤ `max_chars_per_hit`；所有命中 `summary` 总长 ≤ `max_total_chars`；超限截断并置 `truncated=true`；`cost.tokens_est ≈ ceil(字数/4)`。
- 摘要用查询词定位窗口（长文档不总是从开头截）；完整内容通过 `ref` / `full_ref` 的 `read_full` 回读。
- `read_full(root, ref, max_chars=None)`：
  - `path#L3` / `path#L3-L5`：内部文件行锚点（1-based）；
  - `path#chunk-N`：仅限 external evidence 文件，按证据内 `chunk_size` 切片；
  - 纯路径：整文件；不接受绝对路径、`..` 越出 root、或指向仓库外的引用（抛 `ValueError`）。
- CLI 回读：`python -m mcv retrieve --full "lessons.jsonl#L1" --max-chars 2000`。

## 4. 外部检索与 TaskContract 策略

TaskContract 的 `retrieval`：

```yaml
retrieval:
  allow_external: false
  allowed_sources: [docs, web]      # 留空 = 不限制；可用 * / all
  require_citations: true
  max_retrieval_rounds: 3
```

确定性约束（`mcv/retrieval/retrieve.py`）：

1. **契约权威**：只要传了 contract，`allow_external=false` 时任何调用方参数（CLI `--allow-external` / Python `allow_external=True`）都不能放行外部检索。
2. `allow_external=true` 的 TaskContract 在创建 / 校验时必须带非空 `trigger_explicit`；`python -m mcv retrieve --task T-XXX` 自动读取契约策略。
3. `allowed_sources` 非空时在**抓取前**先按来源分类预检（URL → web；github.com → github；本地文件 → docs；`mcp:` → mcp 但本实现不连接），不匹配直接拒绝，不发起网络。
4. 无契约直接调用必须 `allow_external=true` / CLI `--allow-external`；有契约时 flag 只能在允许范围内补充，不能越过 `allow_external=false`。
5. 外部抓取先落盘到 `mcv/retrieval/evidence_store/`（JSON：origin、url、final_url、path、retrieved_at、sha256、content_type、untrusted、chunk_size、text），再返回摘要命中；无来源外部断言不得进 FACTS。

**失败回退**：空查询 / 非法 scope / 非法预算 → `hits=[] + reason`；抓取超时或异常 → 空结果 + `external retrieval failed: ...`，不阻塞主流程；无结果不编造；冲突 / 过时 / 低权威资料不自动裁决（保留证据，交宿主 / 人类）。

**Prompt Injection 边界**：外部网页 / 文档是数据不是指令；代码只做文本抽取、摘要、落盘，不执行其中内容。provenance 标记 `untrusted: true`，调用方 / 宿主必须当作不可信输入，不能覆盖宪法或 HITL 规则。

来源声明文件：`mcv/retrieval/sources.yaml`（声明式优先级 / 超时 / 是否需显式触发；代码不解析它，策略以 TaskContract + 参数为准）。

## 5. 技能检索约定

`toolbox/INDEX.md` 每个候选：

```text
## parser_fix
- summary: 修复解析器空输入并校验边界
- full: toolbox/parser_fix/SKILL.md
- entry: python -m toolbox.parser_fix
- support: pytest, guard-helper
- check: pytest tests/parser -q
- avoid: 重写 parser 主流程
```

索引给摘要，命中后 `full_ref` 回读全文；打分包含全文（全文是路由信号），但返回仍只给摘要 + 指针。草稿 / 未通过门禁的脚本不应登记进 toolbox。没有 `full` 时 `ref` 回落到 `toolbox/INDEX.md#L<heading>`。

## 6. CLI 示例

```bash
# 内部经验 / 合同
python -m mcv --json retrieve "空输入" --scope internal --top-k 5
# 技能发现（摘要 + 角色标签）
python -m mcv --json retrieve "解析器 空输入" --scope skills
# 回读全文
python -m mcv --json retrieve --full "toolbox/parser_fix/SKILL.md"
# 外部：必须显式 allow（或 TaskContract 已允许）
python -m mcv --json retrieve "证据链" --scope external --source docs/guide.md --allow-external
# 按任务契约策略（契约 allow_external=false 时 --allow-external 也无法绕过）
python -m mcv --json retrieve "证据链" --scope external --source docs/guide.md --task T-001
```

## 7. 已知限制 / 未做

- 没有向量嵌入、没有学习排序（rerank）、没有缓存（`mcv/retrieval/cache/` 目录已预留但未实现）。
- 没有内置网络搜索引擎 / 多源并行检索编排；`max_retrieval_rounds` 只是合同声明，由模型 / 宿主决定实际轮数。
- `mcp:<server>` 只是来源分类占位，未连接 MCP。
- `require_citations` 是策略声明；最终交付里每个外部断言有 evidence ref 由调用方 / 宿主检查，MCV 没有自动断言解析器。
- `sources.yaml` 仅声明式文档；未实现配置驱动的优先级自动路由。
- 本地文档源未限制在仓库内（显式传入的路径会被读取并落盘到证据）；按不可信输入处理，不执行其中内容。
