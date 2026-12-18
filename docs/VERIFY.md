# MCV 验证指南

环境要求见 `docs/ONBOARDING.md` 第 2 节；默认离线、零第三方依赖。硬门禁是跨平台的 `python scripts/verify.py`（Windows 无需 Git Bash）；`bash scripts/verify.sh` 是兼容入口，CLI 可直接用 `python -m mcv`。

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

## 1.1 彩蛋 / onboarding 相关检查

6 步清单、触发时机与语音 / 通知映射只在 `docs/ONBOARDING.md`（步骤文字的事实源是 `assets/checklist.json`）；这里只列验收时要跑的命令：

```powershell
python -m mcv --json checklist
python -m mcv --json doctor
python -m mcv onboarding
python -m mcv host
```

彩蛋默认只在交互 TTY、非 `--json` / `--quiet` / CI 时触发；`MCV_EASTER_EGG=0` 全关；agent / 非 TTY 用 `MCV_EGG_FORCE=1` 显式触发语音 + 通知（仍尊重 `--quiet` / `--json`；横幅只在 TTY 打印）。不设 `MCV_EGG_FORCE` 时，非 TTY 的 `celebrate` 返回 `ok:true` 但 `audio_scheduled:false` / `notification_scheduled:false`（设计如此，不是失败）。队列语义见 `docs/DESIGN.md` §8。

## 2. 手动最小闭环（推荐临时目录）

正向路径（new-task → gate → promote-fact）见 `docs/ONBOARDING.md` 第 5 节；验收时在临时目录走一遍，并补这两条负样本：

```powershell
$tmp = Join-Path $env:TEMP "mcv-verify-$(Get-Random)"
python -m mcv --json --root $tmp init --project verify
python -m mcv --json --root $tmp new-task --goal "验证 parser 空输入" --write-scope "src/**" `
  --gate-cmd "python -c `"print('ok')`"" --retry-limit 1
python -m mcv --json --root $tmp gate --task T-001
python -m mcv --json --root $tmp check-scope --task T-001 --path "src/a.py"
python -m mcv --json --root $tmp check-scope --task T-001 --path "config/x.json"   # exit 2，path_denied
```

期望：

- `gate` 绿 exit 0；失败 exit 1；参数 / 校验 / 越界 exit 2（契约与门禁细节见 `docs/DESIGN.md` §3）；
- 只有 `passed=true && exit_code=0` 且 `task_id` 相同的 `evidence/*.json` 才能 `promote-fact`；
- 连续失败超过 `retry_limit` 自动生成 `handoff/T-XXX.json`，任务 / STATE `blocked=true`；
- `check-scope` 越界写 `evidence/T-XXX-*-scope.json`，`--json` 时不打印彩蛋日志；
- 检索返回 `hits` + `provenance` + `full_ref`（`allow_full_ref=false` 或外部策略拒绝时为 `/null` 或空）；
- 版本彩蛋 `mcv --version` 任何终端都能看到。

## 3. 测试覆盖了什么

| 测试类 | 验证点 |
| --- | --- |
| `TestTaskContract` | 字段往返、模板可解析、缺必填拒绝、外部检索需 `trigger_explicit`、非法 id / 超时 / 重试 / 轮数、单行 retrieval、task id 自增、路径穿越 |
| `TestGateRunner` | 绿 / 红 / 超时 124 / 证据字段与唯一性 / 非法参数；`gates/run_gate.py` JSON 契约与退出码 |
| `TestBlackboard` | init 幂等保留状态并生成契约 / handoff 模板；任务 / 黑板写入；绿门禁更新 STATE；FACTS 只认绿证据，拒绝伪造 / 越界 / 任务不符 / 空事实；重试超限自动 Handoff；手动 Handoff 校验；任务列表 |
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

- **运行中的 dsh / Web GUI**：2026-12-16 通过 `plugin_manager(action="install_bundle", target="D:\test\MCV\dsh-plugin")` 安装后，工具表出现 `mcv` 且 `action="status"` 返回 `ok:true`、读取 `D:\test\MCV`（旧 `moss` 别名此后已移除）。插件分别解析 `codeRoot`（含 `mcv/__main__.py` 的目录）与 `projectDir`（最近的 `.mcv-root` 标记目录）；换 clone 后需重新 install 或显式配置二者。
- **本机（2026-12-17）宿主探测**：`python -m mcv host` 判定宿主 = DSH（`DSH_HOME` / `DSH_DATA` + PATH 上的 `dsh`），插件 `available=true` / `installed=false`，给出 `install_bundle` 动作。本机 dsh CLI 是坏安装（`D:\npm-global\dsh.ps1` 指向的 `bin.js` 不存在 → `MODULE_NOT_FOUND`），只能走 GUI 或会话内 agent 路线；`mcv host` 只给动作、不代装。
- **插件改名后未在 DSH 宿主内复验**：bundle 已从 `@local/moss-lite` 改为 `@local/mcv`，旧 id 仍被 `mcv host` 认成已装；改名后的首次安装仍需在宿主里手动做一次。
- **两套新机制只在本机 / 临时工作区验证**：教训证据阶梯（E0→E4）与记忆事件流（衰减 / 休眠 / 简报 / 派生视图）已实测通过，但未在真实长期项目里跑够样本，阈值仍是默认值。
- **宿主记忆能力（MisakaNet / DSH 记忆插件）本机不可用**：实测状态与交接约定见 `docs/CONVENTIONS.md` §3；MCV 的记忆落点只有 `lessons.jsonl` / `toolbox/INDEX.md`，不硬接线。
- **跨机器共享文件系统（NFS/SMB）上的黑板锁语义未实测**；单写者锁已升级为机制（`<root>/blackboard/.mcv.lock`，拿不到锁 fail-closed 报 `blackboard_busy`）。
- 未落地可选件清单与长期成熟线指标见 `docs/DESIGN.md` §9（未宣称完成）。
