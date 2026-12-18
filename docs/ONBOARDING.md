# MCV 新手教程：从拉取仓库到展开完成

> 本文档是 **展开清单全文**。步骤文字的唯一事实源是 [`assets/checklist.json`](../assets/checklist.json)；
> 完成判据由 `python -m mcv onboarding` 自动判定，达成即点亮该步彩蛋，**每个工作区只响一次**。
> 硬约束与默认工作方式见 [AGENTS.md](../AGENTS.md)。

## 彩蛋模型：首检即任务，之后不重复

- 6 步各有一支语音（`assets/voice/*.mp3` 与 `assets/mcv_deploy.wav`）与一条系统通知。
- 触发时机：**第一次自检**（`python scripts/verify.py`）末尾自动跑 `mcv onboarding`，逐条判定哪些步骤已达成，**首次达成的各响一次**。
- 之后不再重复：彩蛋按工作区记账（标记写在系统临时目录，不污染仓库），已响过的步骤自动跳过并返回 `skipped:true`。
- 手动补响：`python -m mcv onboarding celebrate <step> --force`；失败分支加 `--failed`（播 `failure-warning.mp3`）。
- 语音与通知默认只在交互 TTY、非 `--json` / `--quiet` / CI 时触发；`MCV_EASTER_EGG=0` 全关；
  agent / 非 TTY 显式设 `MCV_EGG_FORCE=1` 才会真的出声（横幅仍只在 TTY 打印）。

## 1. 拉取仓库与入口确认（step=repo）

```bash
git clone https://github.com/lhzb2049/MCV.git
cd MCV
python -m mcv --version
python -m mcv onboarding checklist
```

成功判据：仓库关键目录 `mcv/`、`gates/`、`tests/`、`scripts/`、`assets/` 存在且可读；`mcv --version` 输出 `answer=42, towel=onboard`。
完成此步的语音是 `assets/voice/connect-success.mp3`，通知文案是「基地车已到位：mcv/、gates/、tests/、assets/ 齐全，准备检查本机环境。」。

## 2. 检查本机环境（step=env）

| 工具 | 要求 | 用途 |
| --- | --- | --- |
| Python | 3.11+，`python --version` 可运行 | 整个 `mcv` CLI / 测试 / 彩蛋 |
| Node.js | 20+，`node --version` 可运行 | dsh 插件与冒烟测试 |
| Git | `git --version` 可运行 | clone、check-scope 的 git 输入 |
| Bash | Linux/macOS 自带；Windows 用 Git for Windows 的 Git Bash | 仅 `bash scripts/verify.sh` 需要；`python scripts/verify.py` 纯标准库，Windows 无需 Git Bash |

```powershell
python -m mcv onboarding doctor        # 只读检查 repo / python / node / git / bash
```

`doctor` 的 `checks` 必须全为 `ok:true`；`detail` 会给出实际版本或缺失项。成功通知是「本机环境就绪：Python / Node / Git / Bash 检查通过。」

## 3. 系统自检（step=verify）

```bash
python scripts/verify.py               # 跨平台唯一实现（Windows 直接可用）
bash scripts/verify.sh                  # 兼容入口（POSIX / Git Bash，转发到 verify.py）
# 仅单测：python scripts/verify.py fast
```

当前应看到：单元测试全绿、插件冒烟全 PASS、文档漂移检查通过、MCV 隔离自检通过、`✅ 全部通过`。
每个阶段单独捕获 stdout/stderr 再分组打印，跨平台都不会出现「上一阶段的摘要串到下一阶段标题下面」的错序。

自检结果会写入 `evidence/verify-last.json`——它既是第 3 步的完成判据，也让末尾的 `mcv onboarding` 能一次性点亮各步。
失败时脚本末尾自动播 `failure-warning.mp3`。

## 4. 正式展开一个新目录（step=unfold）

```powershell
$demo = Join-Path $env:TEMP ("mcv-demo-" + (Get-Random))
python -m mcv --root $demo init --project demo
```

只有**首次** `init` 真正创建骨架（`created` 非空）时，交互终端才会打印三行 MCV 横幅、播放 `assets/mcv_deploy.wav`
并弹出「Geofront 展开完成：新目录骨架已创建，可以开始接任务。」重复 `init` 不重播。

新目录会得到 `contracts/TEMPLATE.md`、`handoff/TEMPLATE.json`、`toolbox/INDEX.md`、`moss/INDEX.md`、`blackboard/` 等骨架，
外加根标记 `.mcv-root` 与工作区启动器 `mcv.cmd` / `bin/mcv`（把代码根与数据根钉死，之后在任意目录都能直接跑 mcv）。

```powershell
cd $demo
.\mcv.cmd --json status            # 在工作区里直接调用，不必切回 clone 目录
```

## 5. 第一条任务闭环（step=task）

```powershell
python -m mcv --json --root $demo new-task --task-id T-001 --goal "修好 parser 空输入" `
  --write-scope "src/**" --gate-cmd 'python -c "print(1)"' --retry-limit 1
python -m mcv --json --root $demo gate --task T-001
python -m mcv --json --root $demo status --task T-001
python -m mcv --json --root $demo promote-fact --task T-001 --text "门禁通过" `
  --evidence evidence/T-001-YYYYMMDD-HHMMSS.json --gate-exit 0
```

成功判据：`gate` 返回 `passed:true` / `exit_code:0`，`status` 为 `gate_status:green` 且任务 `done`；
随后可凭 `evidence` 用 `promote-fact` 追加事实（只接受绿证据）。这一步的语音是 `assets/voice/pair-success.mp3`，
通知「第一条门禁通过：合同、证据、黑板闭环成功。」

## 6. 确认宿主插件与子代理（step=subagent）

1. 先探测宿主：`python -m mcv host`（只读）。是 DSH 才会需要装插件；不是 DSH 就跳过本步。
   是 DSH 时按它给出的动作装仓库 `dsh-plugin/`：
   agent 路线 `plugin_manager(action="install_bundle", target="<仓库目录>\dsh-plugin")`，
   GUI 路线 **Plugins → Add plugin**；
   **重载插件或新开会话**后工具表应出现 `mcv` 工具（旧 `moss` 别名与 `moss_delegations` 已彻底移除）。
2. 在当前宿主会话调用一次 `mcv(action="status")` 或 `python -m mcv status` 做冒烟；
   然后由宿主派一个只读小任务。若收到回执，彩蛋会在下一次 `mcv onboarding` 时自动点亮（也可手动 `python -m mcv onboarding celebrate subagent`）。
3. 没有 `subagent` 能力的宿主可跳过本步，但要如实写明未做 / 未验证。

## 记忆与教训（可选，但建议）

```powershell
python -m mcv --json --root <root> memory brief --about "我要做什么"   # 动手前：禁令 / 同类事故 / 相关教训
python -m mcv --json --root <root> lesson search "报错关键词"          # 查过去的教训；没命中会给一条 intake
```

踩过的坑用 `memory remember --kind accident` 记下来（事故永不遗忘）；确认值得复用的再 `lesson add` 进基因库。
机制与命令详见 [docs/MEMORY.md](docs/MEMORY.md)。

## 约定与协商

事实层（机器管）：路径存在性、引用真实性、门禁、轮次上限；语义层（你和 agent 谈）：
做到什么程度算完成、什么算高危、哪条经验值得毕业、什么时候该叫人类。
完整 how-to 与宿主记忆能力（MisakaNet / DSH 记忆插件）的对接约定见 [docs/CONVENTIONS.md](docs/CONVENTIONS.md)。

## 排障

- **agent / 非 TTY 不出声**：`celebrate` 返回 `ok:true` 但 `audio_scheduled:false` 是默认保护，不是失败。
  要让 agent 替人类真正播放，设 `MCV_EGG_FORCE=1`（仍尊重 `--quiet` / `--json` / `MCV_EASTER_EGG=0`）。
- **多 clone 的 root**：插件分别解析 `codeRoot`（含 `mcv/__main__.py` 的目录）与 `projectDir`（最近的 `.mcv-root` 标记）；
  CLI 侧按 `--root` > `MCV_ROOT` > 向上最近的 `.mcv-root` > 当前目录。换 clone 后请重新 install 插件或显式配置。
- **彩蛋顺序 / 不重叠**：音频与通知进入每用户 FIFO 队列（默认系统临时目录 `mcv-eggs-<user>`，可用 `MCV_EGG_QUEUE_DIR` 覆盖），
  由单个后台工人按入队顺序逐个交付；已响过的步骤不会再排队。
- **TLS / 拉取失败**：`git clone` 的 TLS 错误是网络/证书问题，不是仓库故障。优先 `git clone --depth 1 https://github.com/lhzb2049/MCV.git`。
  若用 ZIP 下载（没有 `.git`），`mcv check-scope` 的默认 `git status` 输入不可用，需要真正 clone 或自行 `git init`。
