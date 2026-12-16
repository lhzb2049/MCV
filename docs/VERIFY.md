# MCV 验证指南

前置：Python 3.11+、Node.js、Git（`check-scope` 的 git 测试会用到）；默认离线、零第三方依赖。Windows 建议用 Git Bash 跑 `verify.sh`，CLI 可直接用 `python -m mcv`。

## 1. 一键硬门禁

```bash
bash scripts/verify.sh          # 全部 4 步
bash scripts/verify.sh fast     # 仅 Python 单元测试
```

最终实测（2026-12-16 清理旧引擎后）：

```text
== 1/4 Python 单元测试 ==
Ran 68 tests in 5.1s
OK
== 2/4 dsh 插件冒烟（Node） ==
...
all plugin smoke checks passed
== 3/4 文档漂移检查 ==
文档检查通过（9 个文件，测试数量 68）
== 4/4 MCV 运行态隔离自检 ==
MCV 隔离自检通过（全量测试，运行态文件哈希未变）

✅ 全部通过
```

插件冒烟共 **28 PASS**（`node dsh-plugin/test/tool_smoke.mjs`）。

`verify.sh` 只跑仓库内可离线验证的门禁，不写仓库运行态：
1. `python -m unittest discover -s tests`：`tests/test_mcv.py` + `tests/test_mcv_retrieval.py` + `tests/test_mcv_onboarding.py`，68 tests；
2. dsh 插件冒烟：只注册 `mcv` + `moss` 别名，覆盖所有 action 的端到端调用；
3. `python scripts/check_docs.py`：链接 / 代码路径 / 必需文件 / 测试数量一致；
4. `python scripts/check_isolation.py`：全量测试前后 `evidence/`、`blackboard/`、`handoff/T-*.json`、`lessons.jsonl`、检索运行态哈希不变与无新增。

## 1.1 新用户教程 / 6 步展开清单（完整版在 `AGENTS.md` 第 0 节）

```powershell
python -m mcv --json checklist              # 6 个 step 的完成判据 + 语音 / 通知映射
python -m mcv --json doctor                 # repo/python/node/git/bash 只读检查
python -m mcv celebrate repo                # 交互 TTY 才会真的播放/通知
python -m mcv celebrate verify --detail "68 tests / 28 PASS"
python -m mcv celebrate subagent --failed   # failure-warning.mp3
```

彩蛋触发（默认只在交互 TTY、非 `--json` / `--quiet` / CI；`MCV_EASTER_EGG=0` 全关；agent / 非 TTY 用 `MCV_EGG_FORCE=1` 显式触发语音 + 通知，仍尊重 `--quiet` / `--json`；横幅仍只在 TTY 打印）：

| step | 语音 | 文字通知 | 自动触发 |
| --- | --- | --- | --- |
| `repo` | `assets/voice/connect-success.mp3` | 基地车已到位… | 手动 `celebrate repo` |
| `env` | `assets/voice/pair-success.mp3` | 本机环境就绪… | 手动 `celebrate env`（`doctor` 全绿后） |
| `verify` | `assets/voice/lesson-found.mp3` | 系统自检通过… | `verify.sh` 成功 / 失败末尾自动 `--silent` |
| `unfold` | `assets/mcv_deploy.wav` | Geofront 展开完成… | 首次 `mcv init` 自动（横幅 + 音频 + 通知） |
| `task` | `assets/voice/pair-success.mp3` | 第一条门禁通过… | 手动 `celebrate task --detail T-001` |
| `subagent` | `assets/voice/connect-success.mp3` | Misaka Network 子代理派遣正常… | 手动 `celebrate subagent` |

任一步失败：`python -m mcv celebrate <step> --failed` → `assets/voice/failure-warning.mp3`。`celebrate --silent` 只抑制 JSON 输出，不关闭彩蛋；`verify.sh` 用它避免污染日志。通知走 Windows Toast（Linux 用 `notify-send`），语音用后台子进程（MP3 由 WPF MediaPlayer，WAV 由 winsound）。Windows 上 PowerShell 子进程必须用 `CREATE_NO_WINDOW` 启动；若用 `DETACHED_PROCESS`，Windows PowerShell 会因没有控制台立即退出，`audio_scheduled` / `notification_scheduled` 仍返回 `true` 但实际既无声音也无通知。

彩蛋交付是每用户 FIFO 队列：每次 `celebrate` / 首次 `init` / `verify.sh` 把「语音 + 通知」写成一个队列条目，由单个后台工人按入队顺序逐个执行（先完整播放语音，再弹通知），并发触发不会重叠/乱序。队列目录默认在系统临时目录 `mcv-eggs-<user>`，可用 `MCV_EGG_QUEUE_DIR` 覆盖。`verify.sh` 与首次 `init` 已自动触发对应彩蛋；不要在自动触发后再手动 `celebrate verify` / `celebrate unfold`，否则会重复排队。

agent / 工具终端（非 TTY）验证：

```bash
MCV_EGG_FORCE=1 python -m mcv celebrate repo
MCV_EGG_FORCE=1 python -m mcv celebrate verify --detail "68 tests / 28 PASS"
```

不设 `MCV_EGG_FORCE` 时，非 TTY 的 `celebrate` 应返回 `ok:true` 但 `audio_scheduled:false`、`notification_scheduled:false`（设计如此，不是失败）。`MCV_EGG_FORCE` 不绕过 `--quiet` / `--json` / `MCV_EASTER_EGG=0`。

## 2. 手动最小闭环（推荐临时目录）

```powershell
$tmp = Join-Path $env:TEMP "mcv-verify-$(Get-Random)"
python -m mcv --json --root $tmp init --project verify
python -m mcv --json --root $tmp new-task --goal "验证 parser 空输入" --write-scope "src/**" `
  --gate-cmd "python -c `"print('ok')`"" --retry-limit 1
python -m mcv --json --root $tmp gate --task T-001          # exit 0，黑板 done，STATE green
python -m mcv --json --root $tmp status --task T-001
python -m mcv --json --root $tmp promote-fact --task T-001 --text "门禁通过" `
  --evidence evidence/T-001-YYYYMMDD-HHMMSS.json --gate-exit 0   # 换成上一步 evidence
python -m mcv --json --root $tmp lesson add --gate "pytest tests/parser -q" `
  --result fail --cause "parser 空输入未处理" --fix "guard clause"
python -m mcv --json --root $tmp retrieve "空输入" --scope internal
python -m mcv --json --root $tmp check-scope --task T-001 --path "src/a.py"
python -m mcv --json --root $tmp check-scope --task T-001 --path "config/x.json"   # exit 2，path_denied
```

期望：

- `gate` 绿 exit 0；失败 exit 1；参数 / 校验 / 越界 exit 2；
- 只有 `passed=true && exit_code=0` 且 `task_id` 相同的 `evidence/*.json` 才能 `promote-fact`；
- 连续失败超过 `retry_limit` 自动生成 `handoff/T-XXX.json`，任务 / STATE `blocked=true`；
- `check-scope` 越界写 `evidence/T-XXX-*-scope.json`，`--json` 时不打印彩蛋日志；
- 在真实交互终端里，**首次 `mcv init` 成功创建骨架后**才打印 MCV 横幅并后台播放音频；第二次 `init`、普通命令、`--json` / `--quiet` / CI 不打印横幅，`MCV_EASTER_EGG=0` 全关；
- 检索返回 `hits` + `provenance` + `full_ref`（`allow_full_ref=false` 或外部策略拒绝时为 `/null` 或空）；
- 版本彩蛋 `mcv --version` 任何终端都能看到。

## 3. 测试覆盖了什么

| 测试类 | 验证点 |
| --- | --- |
| `TestTaskContract` | 字段往返、模板可解析、缺必填拒绝、外部检索需 `trigger_explicit`、非法 id / 超时 / 重试 / 轮数、单行 retrieval、task id 自增、路径穿越 |
| `TestGateRunner` | 绿 / 红 / 超时 124 / 证据字段与唯一性 / 非法参数；`gates/run_gate.py` JSON 契约与退出码 |
| `TestBlackboard` | init 幂等保留状态并生成契约 / CR / handoff 模板；任务 / 黑板写入；绿门禁更新 STATE；FACTS 只认绿证据，拒绝伪造 / 越界 / 任务不符 / 空事实；重试超限自动 Handoff；手动 Handoff 校验；任务列表 |
| `TestWarden` | `write_scope` glob；系统路径豁免；绝对 / `../` 越界；scope 证据；CLI exit 2 与日志开关；git status 输入与重复运行 |
| `TestCliAndBranding` | `mcv` CLI 全闭环；红门禁 + retry 0 自动 Handoff；参数错误；TaskContract 外部检索权威；版本 / 别名；横幅 / 音频只在首次成功展开且交互条件满足时生效、重复 init / 普通命令静默；`MCV_EGG_FORCE=1` 在非 TTY 下允许音频 + 通知但横幅仍不污染 stdout、`--quiet`/`--json`/`MCV_EASTER_EGG=0` 仍关闭；日志开关 |
| `TestLessons` | lessons 追加 / 读取、校验、缺尾部换行修复 |
| `TestMcvRetrieval` | 中文 internal 排序与 provenance；空 / 非法输入回退；top_k 与预算截断；`allow_full_ref`；行锚点回读 / 路径安全；skills 两级与角色标签、代码块模板不产生幽灵技能；旧 registry 不再索引；TaskContract 外部策略权威；本地 / HTTP(fetcher) 外部证据落盘、HTML 清理、untrusted；抓取失败回退；`scope=all`；长文 chunk 回读 |
| `TestChecklist`（onboarding） | 6 步清单与已提交语音存在；成功 / 失败文案与未知 step；doctor 的 repo/python/node/git/bash 检查；emit_step 入队 cue + 通知；play_cue 的 detached PowerShell MediaPlayer 参数；send_notification 的 Toast 参数与 human_mode 门控；CLI checklist / doctor / celebrate / --silent |
| `TestEggQueue`（onboarding） | 每次 celebrate 只入队一个条目并 spawn 单个工人；json / quiet / `MCV_EASTER_EGG=0` 不入队；FIFO 顺序、逐条交付、队列清空；工人锁被占用时退出、过期锁可接管 |

插件冒烟覆盖：只注册 `mcv` + `moss`；schema / render；`status/new_task/retrieve/full_ref/gate/promote_fact/check_scope/handoff` 端到端；外部检索被合同拒绝；AT Field 越界；旧 `moss` 参数返回 `legacy_api_removed`。

## 4. 已知未验证 / 未落地

- **运行中的 dsh / Web GUI 已验证**：2026-12-16 在本会话通过 `plugin_manager(action="install_bundle", target="D:\test\MCV\dsh-plugin")` 安装后，工具表出现 `mcv` / `moss`，两者 `action="status"` 均返回 `ok:true` 且读取 `D:\test\MCV`。插件默认 root 是已安装插件目录的上级目录；换 clone 后需重新 install 或配置 `projectDir`。
- 旧 MOSS-Lite 引擎、旧测试、旧文档与历史记录已删除；不要再跑旧 `core.main`、`moss --memory` 等命令。
- 设计中的可选加法未落地：ResourceGuard（准入 / 背压 / 硬熔断 / 临时目录 delta 门禁）、常驻 Eye、Secretary、CR 状态机自动化、MCP 动态连接、向量 / rerank、内置外部搜索引擎、cache、技能毕业统计自动化、人类回填自动消费。
- 长期成熟线指标（连续任务通过率、8h 人工介入次数、重复报错首次成功率提升）未做长期实测。
- 单写者目前靠流程约定 + 原子替换，没有跨进程文件锁。
