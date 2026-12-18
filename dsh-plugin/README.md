# MCV for dsh

把本地仓库暴露为 dsh 原生工具：**只注册 `mcv` 一个工具**（旧 MOSS-Lite 引擎、`moss` 兼容别名与 `moss_*` 工具已彻底移除）。本 bundle 是**可选件**：宿主不是 DSH 时不用装，MCV 的 CLI + 黑板 + 门禁闭环已经完整；bundle 名 `@local/mcv`（旧名 `@local/moss-lite`）。

## 安装 / 重载

| 路线 | 动作 |
| :--- | :--- |
| Agent（推荐） | `plugin_manager(action="install_bundle", target="<仓库目录>\dsh-plugin")`（`python -m mcv host` 会原样给出这一行） |
| GUI | **Plugins → Add plugin** → 选择本目录 |

改动插件后需**重载插件或新开 dsh 会话**（Host 插件没有自动 HMR）。

能力清单、`mcv` 工具全部参数、`codeRoot` / `projectDir` 双根解析、加载验证与排错见 [docs/DSH_INTEGRATION.md](../docs/DSH_INTEGRATION.md)；配置见 [cordis.patch.yml](cordis.patch.yml)。

## 冒烟

```bash
node dsh-plugin/test/tool_smoke.mjs
```
