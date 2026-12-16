# 把 MCV 挂载进 dsh

本仓库的 dsh Host 插件（`dsh-plugin/`）注册两个工具：

| 工具 | 定位 |
| :--- | :--- |
| `mcv` | **新默认**：TaskContract / 确定性门禁 / 极简黑板 / 证据事实 / Handoff / 检索 / AT Field；不启动重型多 Agent 循环。 |
| `moss` | **兼容别名**：与 `mcv` 同 schema、同实现。旧 MOSS-Lite 引擎及其子工具已移除；旧参数 `task/provider/hitl` 返回 `legacy_api_removed`。 |

```text
dsh 会话 / dsh 原生 subagent（宿主提供沙箱 / approval / 上下文 / 重试）
   │  mcv 工具（action=status|new_task|gate|promote_fact|handoff|retrieve|check_scope）
   ▼
dsh-plugin/index.js（Node，仅内置模块）
   │  spawn: python -u -m mcv --json --root <projectDir> <command> ...
   ▼
mcv/cli.py → contracts / gate / board / warden / retrieval
   ├─ gates/run_gate.py 只认退出码 + evidence/*.json
   ├─ blackboard/STATE.md + FACTS.jsonl + tasks/T-XXX.json（单写者）
   └─ mcv/retrieval/（internal / skills / external，provenance + 预算）
```

## 1. 安装 / 重载

插件包在 `dsh-plugin/`（`package.json` 声明 `dsh.bundle.patch`）。

- GUI：**Plugins → Add plugin** → 选择目录 `<仓库目录>\dsh-plugin`；
- Agent / CLI：`plugin_manager(action="install_bundle", target="<仓库目录>\dsh-plugin")`（已安装时沿用现有安装）；
- 配置模板：`dsh-plugin/cordis.patch.yml`（`projectDir` 留空自动取仓库根；`python` 默认 `python`；`timeoutMs` 默认 600000）。

> 2026-12-16 在 Web GUI 会话中验证：通过 `plugin_manager` 从本地 `dsh-plugin/` 安装后，工具表出现 `mcv` 与 `moss`，`mcv(action="status")` 与 `moss(action="status")` 均可调用并返回 `ok:true`。dsh Host 插件与 client bundle 不同，没有自动 HMR；改动插件后仍需重载插件或新开 dsh 会话再按第 2 节确认。

> **多 clone 注意：** 插件默认 `projectDir` 是**已安装插件目录的上一级**，不是当前会话工作目录。若 profile 仍链接旧 clone，`mcv` 工具读写的就是旧 clone 的黑板；在新 clone 里请用 CLI `python -m mcv --root <新clone>`，或从新 clone 重新 install 插件 / 配置 `projectDir`。本次展开从当前 clone 的 `dsh-plugin/` 安装，并已确认 `mcv(action="status")` 读取当前 clone；换 clone 后需重新安装或配置 `projectDir`。

## 2. 验证加载

- 新会话 / 重载后的工具表应出现 `mcv` 与 `moss`（且不再有旧 `moss_delegations` / `moss_human` / `moss_handoff`）。
- 在 dsh 里调用一次：

```text
mcv(action="status")
```

预期返回 `{ok:true, summary:"MCV 状态：…", data:{state:…, tasks:…}}`。

- 不依赖 dsh 的仓库内冒烟（当前 28 PASS）：

```bash
node dsh-plugin/test/tool_smoke.mjs
```

## 3. `mcv` 工具参数

`schema` 的真实来源是 `dsh-plugin/index.js` 的 `mcvTool`；改动 schema 必须同步本表和冒烟测试。

| 参数 | 类型 | 说明 |
| :--- | :--- | :--- |
| `action` | enum（必填） | `status` / `new_task` / `gate` / `promote_fact` / `handoff` / `retrieve` / `check_scope`；缺省 `status` |
| `task_id` | string | 任务 ID，如 `T-001` |
| `goal` / `deliverable` | string | `new_task`：一句话目标 / 产物要求 |
| `write_scope` | string | `new_task`：可写 glob，逗号分隔（必填） |
| `read_scope` | string | `new_task`：可选只读依赖 |
| `gate_cmd` | string | `new_task`：门禁命令；`gate`：ad-hoc 命令（与 `task_id` 二选一） |
| `gate_timeout` / `retry_limit` | int | 门禁超时秒数 / 重试上限 |
| `trigger_explicit` | string | GUI / CUA / 外部检索的显式触发；`allow_external=true` 时必填 |
| `constraints` / `risk_notes` | string | 正式约束 / 高危说明（高危仍走宿主 approval） |
| `allow_external` | bool | 显式允许外部检索 / 设置合同 retrieval 策略 |
| `allowed_sources` | string | 允许来源：`docs, web, github, …`（留空不限制） |
| `require_citations` | bool | 外部断言引用要求（默认 true）；传 `false` 生成 `--no-require-citations` |
| `max_retrieval_rounds` | int | 最大检索轮数（默认 3） |
| `no_record` | bool | `gate`：只运行 + 写证据，不改黑板 |
| `query` / `scope` / `top_k` / `source` | string / enum / int / string | `retrieve`：查询、`internal|skills|external|all`、条数、外部来源 |
| `full_ref` / `max_chars` | string / int | `retrieve`：回读 `full_ref` 全文及最大字符数 |
| `full_ref` 相关 | `allow_full_ref` / `max_chars_per_hit` / `max_total_chars` | 是否隐藏指针 / 单条摘要预算 / 总摘要预算 |
| `fact` / `evidence` / `gate_exit` | string / string / int | `promote_fact`：事实、`evidence/*.json`、门禁退出码（必须 0） |
| `reason` / `ask` / `current_state` / `options` | enum / string / string / string[] | `handoff`：`ambiguous|retry_exceeded|high_risk`、人类问题、现状、选项 |
| `paths` / `no_evidence` | string[] / bool | `check_scope`：显式路径（省略读 git status）、是否抑制 scope 证据 |

约定：
- `gate` 的 `task_id` 与 `gate_cmd` 二选一；有合同走合同，无合同 ad-hoc（证据 task_id 默认 `T-000`）。
- `retrieve(scope=external)` 的 `allow_external` 不能越过 TaskContract 的 `allow_external=false`；外部抓取为不可信输入。
- `moss` 工具共用同一 schema；如果传入旧式 `task/provider/hitl` 而无 `action`，返回 `{ok:false,error:"legacy_api_removed"}`。

## 4. 返回形状

工具返回 `{ok, summary, data?, error?}`；`data` 是 `python -m mcv --json` 的完整 JSON。工具失败（gate 红、越界、校验失败）以 `ok:false` + `error` 返回，由宿主 Agent 读取 evidence / handoff 后继续。`output.render` 输出 summary + 截断的 data JSON。

最小交互示例：

```text
mcv(action="new_task", task_id="T-001", goal="修好 parser 空输入", write_scope="src/parser/**", gate_cmd="python -m unittest tests.test_parser -q")
mcv(action="retrieve", query="空输入", scope="internal", top_k=5)
mcv(action="gate", task_id="T-001")
mcv(action="promote_fact", task_id="T-001", fact="pytest tests/parser 通过", evidence="evidence/T-001-....json", gate_exit=0)
mcv(action="check_scope", task_id="T-001", paths=["src/parser/parser.py"])
mcv(action="handoff", task_id="T-001", reason="ambiguous", ask="选 A 还是 B？", options=["A", "B"])
```

等价 CLI：`python -m mcv --json --root . <command>`；`moss.cmd` / `bin/moss` / `python -m moss` 是同一 CLI 的兼容别名。

## 5. HITL / 安全边界

- `mcv` 自身不执行删除 / 外发 / 付费 / 物理 GUI 等动作；高危执行必须由宿主工具在 approval 下完成。
- 脚本 / 黑板 / 检索层没有自批通道；模型不能传 `approve`。
- `handoff` 只是把需要人类裁决的问题结构化写入 `handoff/T-XXX.json`，不是审批替代品。
- 运行态默认不入 Git；插件不上发任何密钥；`python` 路径可用配置或 `MCV_PYTHON` 指定。

## 6. 排错

| 现象 | 检查 |
| --- | --- |
| 工具表还是旧 `moss` 参数 | 重载插件 / 新开会话；本次未重启 dsh |
| `mcv` 执行失败 / `invalid_json` | 在仓库根手动跑 `python -m mcv --json status`，检查 Python 3.11+ 与 `projectDir` |
| 门禁总红 | `python -m mcv --json status --task T-XXX` 看 `last_gate` / `open_issues`，读 evidence 尾部 |
| 外部检索被拒 | 合同 `allow_external=true` 且 `trigger_explicit` 非空；来源在 `allowed_sources` 内 |
| 插件冒烟失败 | `node dsh-plugin/test/tool_smoke.mjs`；`dsh-plugin/` 需要能复制仓库 `mcv`、合同 / 黑板 seed |
