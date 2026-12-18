# MCV 验证指南

前置：Python 3.11+、Node.js、Git（`check-scope` 的 git 测试会用到）；默认离线、零第三方依赖。硬门禁是跨平台的 `python scripts/verify.py`（Windows 无需 Git Bash）；`bash scripts/verify.sh` 是兼容入口，CLI 可直接用 `python -m mcv`。

## 1. 一键硬门禁

```bash
python scripts/verify.py        # 全部 4 步（唯一实现）
python scripts/verify.py fast   # 仅 Python 单元测试
bash scripts/verify.sh          # 兼容入口，转发到 verify.py
```

最终实测（2026-12-18 修掉 CI 假故障后）：

```text
== 1/4 Python 单元测试 ==
................................................................
Ran 146 tests in 11.9s
OK
-- PASS: 1/4 Python 单元测试

== 2/4 dsh 插件冒烟（Node） ==
...
all plugin smoke checks passed
-- PASS: 2/4 dsh 插件冒烟（Node）

== 3/4 文档漂移检查 ==
文档检查通过（12 个文件，测试数量 146）
-- PASS: 3/4 文档漂移检查

== 4/4 MCV 运行态隔离自检 ==
MCV 隔离自检通过（全量测试，运行态文件哈希未变）
-- PASS: 4/4 MCV 运行态隔离自检

✅ 全部通过
MCV-VERIFY result=ok tests=146 stages=unittest:ok,plugin_smoke:ok,docs:ok,isolation:ok
```

每个阶段单独捕获 stdout/stderr 再分组打印，因此不会再出现「unittest 摘要串到下一阶段标题下面」的错序（Windows PowerShell 汇流 stdout/stderr 时尤其明显）。

门禁最后会打印一行**机器可读的结论**（CI 靠它汇报结果）：

```text
MCV-VERIFY result=ok tests=146 stages=unittest:ok,plugin_smoke:ok,docs:ok,isolation:ok
```

失败时 `result=failed`，并附 `failed_ids=<用例 id,...>`。CI（`.github/workflows/verify.yml`）把这一行写进**步骤名**，
这样在没有仓库日志权限时，也能从公开 API 直接读到结论。

测试暂存根固定在**仓库之外**（`tests/scratch.py`）：某些环境里系统临时目录不可写时，`tempfile` 会回退到当前目录；
暂存区一旦落进仓库，`.mcv-root` 标记与 git 工作树就会污染与代码逻辑无关的用例（根解析优先级、git 不可用报错两条）。
因此测试不直接用系统临时目录，由 `tests/scratch.py` 统一挑一个「仓库外且没有 git 祖先」的目录，
并规范化为绝对长路径（Windows CI 的 `%TEMP%` 是 `C://Users//RUNNER~1//...` 8.3 短路径，
产品代码 `Path.resolve()` 会把启动器里的路径展开成长路径，不规范化会让字符串断言假失配）；
新增测试文件时请在文件头 `import scratch`。

插件冒烟共 **28 PASS**（`node dsh-plugin/test/tool_smoke.mjs`）。

`verify.sh` 只跑仓库内可离线验证的门禁，不写仓库运行态：
1. `python -m unittest discover -s tests`：`tests/test_mcv.py` + `tests/test_mcv_retrieval.py` + `tests/test_mcv_onboarding.py` + `tests/test_mcv_rooting.py` + `tests/test_mcv_hostenv.py` + `tests/test_mcv_claims.py` + `tests/test_mcv_memory.py` + `tests/test_mcv_util.py`，146 tests；
2. dsh 插件冒烟（**可选阶段**：仓库内没有 `dsh-plugin/` 时 SKIP 而非 FAIL）：只注册 `mcv` 一个工具，覆盖所有 action 的端到端调用；
3. `python scripts/check_docs.py`：链接 / 代码路径 / 必需文件 / 测试数量一致（测试数量用 `TestLoader.discover` 只收集不执行，不再重跑全量测试）；
4. 运行态隔离自检：复用 1/4 阶段全量测试前后的快照，核对 `evidence/`、`blackboard/`、`handoff/T-*.json`、`lessons.jsonl`、检索运行态哈希不变与无新增（`python scripts/check_isolation.py` 单独运行时仍会自跑一遍全量测试）。

## 1.1 新用户教程 / 6 步展开清单（完整版在 `AGENTS.md` 第 0 节）

```powershell
python -m mcv --json checklist              # 6 个 step 的完成判据 + 语音 / 通知映射
python -m mcv --json doctor                 # repo/python/node/git/bash 只读检查
python -m mcv onboarding                    # 首检即任务：首次达成的步骤各响一次
python -m mcv host                           # 宿主探测（DSH / 其他）+ 插件安装建议
python -m mcv --json lesson suggest          # 从门禁证据挖候选经验（只读）
python -m mcv --json toolbox candidates     # 尺规毕业候选 + 阈值（只读）
python -m mcv --json lesson search "database is locked"   # 教训检索（未命中给 intake）
python -m mcv --json lesson promote --lesson <les-xxx> --to E1  # 证据阶梯晋级
python -m mcv --json memory brief --about "我要改生产配置"    # 动手前简报
python -m mcv onboarding celebrate verify --detail "146 tests / 28 PASS"
python -m mcv onboarding celebrate verify   # 幂等：已播过就跳过（--force 重响）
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

彩蛋交付是每用户 FIFO 队列：每次 `celebrate` / 首次 `init` / `verify.sh` 把「语音 + 通知」写成一个队列条目，由单个后台工人按入队顺序逐个执行（先完整播放语音，再弹通知），并发触发不会重叠/乱序。队列目录默认在系统临时目录 `mcv-eggs-<user>`，可用 `MCV_EGG_QUEUE_DIR` 覆盖。`verify.sh` 与首次 `init` 已自动触发对应彩蛋；不要在自动触发后再手动 `celebrate verify` / `celebrate unfold`，否则会重复排队 —— agent 用 `celebrate <step> --if-not-auto`：它按工作区记账（标记写在系统临时目录，不污染仓库），已播过就跳过并返回 `skipped:true`。

agent / 工具终端（非 TTY）验证：

```bash
MCV_EGG_FORCE=1 python -m mcv celebrate repo
MCV_EGG_FORCE=1 python -m mcv onboarding celebrate verify --detail "146 tests / 28 PASS"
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
| `TestCelebrationIdempotency`（onboarding） | `--if-not-auto` 已播过就跳过（`skipped:true`）且不再入队；标记按工作区隔离；CLI 幂等 |
| `TestRooting` | `.mcv-root` 标记往返与相对 code_root；损坏标记不致命；数据根优先级（`--root` > `MCV_ROOT` > 标记 > 当前目录）；`init` 生成标记与启动器且幂等；启动器钉住代码根与数据根 |
| `TestLocking` | 锁文件落在 `blackboard/`；跨进程排他（拿不到就 `LockBusy`）；并发状态更新不丢写 |
| `TestUtil`（util） | 原子写 JSON / 文本（自动建父目录、不留 `.tmp`）；JSONL 宽松读取（跳过空行 / 坏行 / 非对象、附 1-based `line`、可取消失）；缺尾换行时追加补行；时间戳 / 单行化 / 空白折叠 / SHA-256 |
| `TestScratchIsolation`（rooting） | 测试暂存根在仓库外、不在任何 git 工作树内、且为规范长路径（非 8.3 短路径 / 符号链接别名）；仓库自身能被识别为 git 工作树（负样本）；启动器把非规范数据根写成解析后的绝对路径 |
| `TestCitationChecks`（claims） | 真实引用通过；伪造引用被标为 missing；散文（e.g.）不被误判成路径；read_scope 缺失路径被列出；constraints / risk_notes / context_refs 产生 risk_hints |
| `TestRetrievalPolicy` | `max_retrieval_rounds` 限制分层推进（超出的层被跳过）；默认三层全用；`context_refs` 并入查询；命中带 `citation` |
| `TestFactCitationGate` | 事实里引用不存在的路径 → `FactRejected`；真实引用通过并记进 `citations`；无引用的事实仍可入库 |
| `TestLessonCandidates` | 从门禁证据挖候选（失败原因 / 绿证据基线），按任务过滤 |
| `TestToolboxGraduation` | 候选阈值（次数 / 通过率 / 修复动作）；`graduate` 写入与同名替换 |
| `TestEvidenceLadder` | 等级归一；不许跳级 / 降级；E4 需 ≥2 个不同 client；intake 草案是 E0 |
| `TestLessonSummary` | 教训带 id 与等级；检索命中与未命中（给 intake）；晋级只追加记录；两个 client 的复用才能升 E4；未知教训拒绝 |
| `TestMemoryMechanism` | 事件追加；事故不衰减、普通事件衰减后休眠；显式休眠只追加标记且保留原行；事故不可遗忘；brief 分类（禁令 / 事故 / 教训 / 风险）；召回按相关度 × 强度排序；合并重复事件不删原始；体检统计 |
| `TestHostDetection` | 宿主探测：无标记 → unknown；DSH 环境变量 / PATH 二进制 → dsh；`--host dsh` 声明覆盖推断；插件可选且给出 `install_bundle` 提示；已装判定（插件目录 / profile 补丁）；旧 id `moss-lite` 仍算已装；安装路由含 agent 与 GUI；bundle 名与三处插件身份文件一致 |
| `TestRootResolutionAndScopeErrors` | CLI 根解析跟随 `.mcv-root`（子目录也能定位工作区）；非 git 根的 `check-scope` 干净报错（`scope_check_unavailable`）而不是裸 traceback；`.mcv-root` / `mcv.cmd` / `bin/mcv` 属系统路径 |

插件冒烟覆盖：只注册 `mcv`（旧 `moss` 别名已移除；bundle 名 `@local/mcv`）；schema / render；`status/new_task/retrieve/full_ref/gate/promote_fact/check_scope/handoff` 端到端；数据根与代码根分离（读 projectDir 的黑板、未配置时回落到 `.mcv-root` 标记根）；外部检索被合同拒绝；AT Field 越界。

## 4. 已知未验证 / 未落地

- **运行中的 dsh / Web GUI 已验证**：2026-12-16 在本会话通过 `plugin_manager(action="install_bundle", target="D:\test\MCV\dsh-plugin")` 安装后，工具表出现 `mcv` / `moss`，两者 `action="status"` 均返回 `ok:true` 且读取 `D:\test\MCV`。**此后 `moss` 别名已彻底移除**（插件只注册 `mcv`），插件分别解析 `codeRoot`（含 `mcv/__main__.py` 的目录）与 `projectDir`（最近的 `.mcv-root` 标记目录）；换 clone 后需重新 install 或显式配置二者。
- **本机（2026-12-17）实测**：`python -m mcv host` 判定宿主 = DSH（依据 `DSH_HOME` / `DSH_DATA` 环境变量与 PATH 上的 `dsh` 可执行文件），插件 `available=true` / `installed=false`，给出的动作是 `plugin_manager(action="install_bundle", target="<仓库目录>\dsh-plugin")`。
- **本机 dsh CLI 是坏安装（未修）**：`D:\npm-global\dsh.ps1` 指向的 `node_modules/@deepseek-ai/dsh/lib/bin.js` 不存在 → `MODULE_NOT_FOUND`。因此本机只能走 GUI 或会话内 agent 路线装插件；`mcv host` 只给动作、不代装。
- **插件改名后未在 DSH 宿主内复验**：bundle 已从 `@local/moss-lite` 改为 `@local/mcv`（`cordis.patch.yml` 的 `id` / `name` 同步改），旧 id 仍能被 `mcv host` 认成「已装」；改名后的首次安装仍需在宿主里手动做一次。
- 旧 MOSS-Lite 引擎、旧测试、旧文档与历史记录已删除；`moss` 兼容别名（`moss.cmd` / `bin/moss` / `python -m moss` / 插件 moss 工具）也已移除；不要再跑旧 `core.main`、`moss --memory` 等命令。
- 设计中的可选加法未落地：ResourceGuard（准入 / 背压 / 硬熔断 / 临时目录 delta 门禁）、常驻 Eye、Secretary、CR 状态机自动化、MCP 动态连接、向量 / rerank、内置外部搜索引擎、cache、技能毕业统计自动化、人类回填自动消费。
- 长期成熟线指标（连续任务通过率、8h 人工介入次数、重复报错首次成功率提升）未做长期实测。
- **两套新机制只在本机 / 临时工作区验证**：教训证据阶梯（E0→E4 晋级、E4 需两个 client 复用）与记忆事件流（衰减 / 休眠 / 简报 / 派生视图）已实测通过；**未**在真实长期项目里跑够样本，因此「E4 需要多少复用」等阈值仍是默认值，未做长期调参。
- **宿主记忆能力（MisakaNet / DSH 记忆插件）本机不可用（未验证）**：DSH skill `moss-collab` 指向旧仓库 `D:/MOSS-Lite` 与已删除的 `moss` 工具；其引用的 `moss_brain.py`（knowledge / recall / remember，落在旧仓库的 scripts 目录）在该副本里**不存在**（实测）。因此本轮的记忆落点只有 MCV 自己的 `lessons.jsonl` / `toolbox/INDEX.md`；宿主侧记忆按 `docs/CONVENTIONS.md` §3 的约定交接，不硬接线。
- 单写者已升级为机制：写路径持 `<root>/blackboard/.mcv.lock` 排他锁（POSIX `flock` / Windows `msvcrt.locking`），拿不到锁 fail-closed 报 `blackboard_busy`；跨机器共享文件系统（NFS/SMB）语义未做实测。
