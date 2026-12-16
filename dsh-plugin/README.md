# MCV for dsh

把本地仓库暴露为 dsh 原生工具：**`mcv`（新默认）** + **`moss`（同实现的兼容别名）**。旧 MOSS-Lite 多智能体引擎及其 `moss_delegations` / `moss_human` / `moss_handoff` 工具已移除；旧参数 `task/provider/hitl` 会返回 `legacy_api_removed`。

## 能力

- `mcv(action="status"|"new_task"|"gate"|"promote_fact"|"handoff"|"retrieve"|"check_scope", …)`；
- `new_task` 写入 `contracts/T-XXX.md` 与 `blackboard/tasks/T-XXX.json`；
- `gate` 只认退出码 0 + `evidence/*.json`，跑完回写黑板；超限自动生成 `handoff/T-XXX.json`；
- `promote_fact` 只接受 `passed=true & exit_code=0` 的同任务证据；
- `retrieve`：internal / skills / external，摘要 + provenance + `full_ref` 回读；external 为不可信输入，受 TaskContract 策略约束；
- `check_scope`：AT Field 路径边界，越界 `path_denied` 并留 scope 证据。

## 安装 / 重载

GUI：**Plugins → Add plugin** → 选择本目录。Agent：`plugin_manager(action="install_bundle", target="<仓库目录>\dsh-plugin")`。

已在重启后的 Web GUI 会话中验证：`mcv(action="status")` 与 `moss(action="status")` 均可调用并返回 `ok:true`。改动插件后仍需重载插件或新开 dsh 会话。

> `projectDir` 默认取**已安装插件目录的上一级**（不是当前会话工作目录）。如果 profile 仍链接旧 clone，`mcv` 工具读写的就是旧 clone 的黑板；在新 clone 里请用 CLI `python -m mcv --root <新clone>`，或从新 clone 重新 install 插件 / 配置 `projectDir`。

## 配置

见 [cordis.patch.yml](cordis.patch.yml)（`projectDir` / `python` / `timeoutMs`）。完整参数与示例见 [docs/DSH_INTEGRATION.md](../docs/DSH_INTEGRATION.md)；设计见 [docs/DESIGN.md](../docs/DESIGN.md) 与 [docs/RETRIEVAL.md](../docs/RETRIEVAL.md)。

## 冒烟

```bash
node dsh-plugin/test/tool_smoke.mjs
```
