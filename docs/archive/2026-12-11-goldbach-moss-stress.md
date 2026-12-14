# 2026-12-11 哥德巴赫研究台压测（MOSS 编排在真实外部环境）

## 目标与背景

题库里的题一道都证不出来（见
[2026-12-11-goldbach-task-selection.md](2026-12-11-goldbach-task-selection.md)），
但研究台是个**真实外部环境**：真实 API、真实竞争、真实失败反馈、真实外发边界。
本轮不测数学能力，测的是 MOSS 的选题 / 委派 / 预检 / HITL 在真实环境下会不会出错。

## 一、先补规则，再接技能

按 `agents/HITL_RULES.md` §2「新增高危能力时，先加规则，再加技能」：

1. **规则**：新增 `goldbach_submit`（severity=high），operations = `goldbach_desk.submit`；
   理由写清「以参与者本人 GitHub 身份私密上传并触发 CI，通过后自动发布到 main，不可撤回」。
2. **技能**：新增 goldbach 技能，五个动作里**四个只读**（tasks / prepare / check / status），
   唯一写动作 submit 交给 Executor 的 HITL 拦截——技能内部不设第二条审批通道。
3. **注册**：登记进 `skills/skill_registry.json`（risk=high）。

技能的三条纪律：

- **不编造参数**：submit 必须显式给 `model` / `harness` / `harness_version`，缺了直接拒绝，绝不猜；
- **不吞事实**：CLI 的 stdout / stderr / exit_code 原样回传，不做美化；
- **离线可测**：网络交互全在 CLI 子进程里，测试用假 CLI 注入。

## 二、测试（新增 10 例，全程离线）

| 用例 | 钉住什么 |
| --- | --- |
| `test_tasks_returns_slim_list` | 只读动作可用，且只留决策字段（不把原始 JSON 整份灌进上下文） |
| `test_check_uses_v3_control_plane` | **回归**：check 在 `v3` 下且 path 是位置参数 |
| `test_tasks_fields_are_self_describing` | **回归**：题单字段必须自解释（带 field_legend 与 limit 回显） |
| `test_missing_action_is_rejected` | 缺 action 即拒，不起子进程 |
| `test_unknown_action_rejected` | 未知动作即拒 |
| `test_missing_cli_reported` | CLI 路径不存在要明说，不能静默 |
| `test_submit_without_metadata_refused` | 元数据缺失即拒（不许替人编模型名） |
| `test_submit_dry_run_does_not_execute` | dry_run 只回显命令 |
| `test_submit_blocked_by_rule` | **HITL 拒绝后一次子进程都不起**（用 marker 文件判定，不靠返回值） |
| `test_readonly_action_not_blocked` | 只读动作不被高危规则误伤 |

`bash scripts/verify.sh` 全绿：**293 个用例**（当时为原 259 + 新增 17 = 276；2026-12-12 追加 `asset_recon` 技能的 9 个用例后基线升至 285），文档计数已同步。

## 三、压测真实结果

```
| 轮 | 可用 | 返回 | 耗时 | 载荷字节 | 选中 | 积分 | 解锁 | 竞争 |
| 1 | 416 | 20 | 0.65s | 9714 | L-goldbach-blue-hecke-small-modulus-sign-prefixes | 3652 | 1 | 0 |
| 2 | 416 | 20 | 0.53s | 9714 | L-goldbach-blue-rough-fifth-skew-product-switch   | 3652 | 1 | 0 |
| 3 | 416 | 20 | 0.51s | 9714 | L-goldbach-red-miss-central-rough-semiprimes      | 3393 | 1 | 0 |
| 4 | 416 | 20 | 0.51s | 9714 | L-goldbach-b12-secondary-vaughan-bilateral         | 2304 | 1 | 0 |

预检 L-goldbach-blue-hecke-small-modulus-sign-prefixes：ok=False exit=1
  stderr: HTTP 404 (http_error):

submit 闸门：ok=False error=hitl_denied rule=goldbach_submit source=auto-deny
```

## 四、压测抓到的三个真问题

### 1. 选题没有排除集 → 舰队会全撞同一道题（已修）

第一版三轮全部选中 `L-goldbach-blue-hecke-small-modulus-sign-prefixes`。
原因不是 bug，是**规则本身缺少状态**：多个 worker 用同一条确定性排序，必然同时扑向同一道题。
修法是排序带 `seen` 排除集；修完四轮四道不同的题。
这类问题在合成任务里测不出来，只有真实并发候选池才会暴露。

### 2. `v3 check` 上游 404，本地预检链路是断的（未修，属上游）

`v3 check` 会先取 `/verified-imports.json` 做导入白名单校验，而这个端点：

| URL | 结果 |
| --- | --- |
| `https://www.goldbach.tech/verified-imports.json` | 404 |
| `https://jenkins-hook.goldbach.tech/verified-imports.json` | 502（代理隧道失败） |

而 `v3 prepare` / `v3 tasks` / `v3 show` 都正常（200）。
结论：**平台侧「写证明前先本地预检」这条路现在是断的**，不是本地封装的问题。
影响面比看起来大——`submit` 也走同一个 `local_preflight`，所以提交前的守卫同样拿不到白名单。

### 3. 上下文体积：1.4 MB → 9.7 KB

`tasks --limit 20 --full-statement` 原始输出 1.4 MB；技能裁剪到 9.7 KB（约 **150 倍**），
保留 id / 积分 / readiness / 并发人数 / 解锁数 / 题面前 400 字——够选题，不够写证明，
需要写证明时再 `prepare` 单题。这是「按需加载」在真实数据上的量化收益。

## 五、未做 / 未验证 / 风险

- **没有真实提交**：submit 只在 `auto=deny` 下验证了拦截路径；`auto=approve` 的真实提交**未测**，
  也不该测（会烧 16 核 CI 且用本人 GitHub 身份）；
- **没有跑 MOSS 主脑**：本机无真实模型 Key（`config/models.json` 默认 provider=mock），
  所以测的是**技能层 + Executor + HITL**，不是 LLM 规划层；规划质量本轮完全没有数据；
- **记忆/委派台账未接入**：`moss_delegations`、经验库这条链没有走到，压测只覆盖执行侧；
- 压测脚本的选题规则是我写的启发式，不是 MOSS 主脑的真实决策，两者不能混为一谈；
- `verified-imports.json` 404 是**本轮观测**，平台随时可能修好，结论有时效性。

## 六、下一步与入口

1. 接 MOSS 主脑：给 `config/models.json` 配一个真实 provider，让规划层也进压测（当前是空白）；
2. 把 `moss_delegations` / `memory` 接进压测脚本，验证「同类题第二次不再重复劳动」；
3. 上游 404 可以开个 issue 反馈；在修好之前，预检只能靠 `lean` 本地编译兜底；
4. 入口：`python scripts/goldbach_stress.py --rounds 4 --limit 20`
   （需 `GOLDBACH_CLI` / `GOLDBACH_WORKDIR`）。
