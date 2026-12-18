# MCV for dsh

把本地仓库暴露为 dsh 原生工具：**只注册 `mcv` 一个工具**。旧 MOSS-Lite 多智能体引擎、`moss` 兼容别名与 `moss_delegations` / `moss_human` / `moss_handoff` 已彻底移除。

本 bundle 是**可选件**：宿主不是 DSH 时不用装，MCV 的 CLI + 黑板 + 门禁闭环已经完整。
bundle 名 `@local/mcv`（旧名 `@local/moss-lite`）。

## 能力

- `mcv(action="status"|"new_task"|"gate"|"promote_fact"|"handoff"|"retrieve"|"check_scope", …)`；
- `new_task` 写入 `contracts/T-XXX.md` 与 `blackboard/tasks/T-XXX.json`；
- `gate` 只认退出码 0 + `evidence/*.json`，跑完回写黑板；超限自动生成 `handoff/T-XXX.json`；
- `promote_fact` 只接受 `passed=true & exit_code=0` 的同任务证据；
- `retrieve`：internal / skills / external，摘要 + provenance + `full_ref` 回读；external 为不可信输入，受 TaskContract 策略约束；
- `check_scope`：AT Field 路径边界，越界 `path_denied` 并留 scope 证据。

## 安装 / 重载

| 路线 | 动作 |
| :--- | :--- |
| Agent（推荐） | `plugin_manager(action="install_bundle", target="<仓库目录>\dsh-plugin")`（`python -m mcv host` 会原样给出这一行） |
| GUI | **Plugins → Add plugin** → 选择本目录 |

改动插件后需**重载插件或新开 dsh 会话**（Host 插件没有自动 HMR）。

> 插件分别解析两个根：`codeRoot`（`python -m mcv` 可导入的位置，向上找含 `mcv/__main__.py` 的目录，也可用 `MCV_CODE_ROOT` 覆盖）与 `projectDir`（工作区，向上找 `.mcv-root` 标记目录）。进程 cwd 是 `codeRoot`，命令始终带 `--root <projectDir>`。如果 profile 仍链接旧 clone，`mcv` 工具读写的就是旧 clone 的黑板；在新 clone 里请用 CLI `python -m mcv --root <新clone>`，或从新 clone 重新 install 插件 / 显式配置 `projectDir` 与 `codeRoot`。

## 配置

见 [cordis.patch.yml](cordis.patch.yml)（`codeRoot` / `projectDir` / `python` / `timeoutMs`）。完整参数与示例见 [docs/DSH_INTEGRATION.md](../docs/DSH_INTEGRATION.md)；设计见 [docs/DESIGN.md](../docs/DESIGN.md) 与 [docs/RETRIEVAL.md](../docs/RETRIEVAL.md)。

## 冒烟

```bash
node dsh-plugin/test/tool_smoke.mjs
```
