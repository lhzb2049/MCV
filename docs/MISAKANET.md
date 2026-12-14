# MisakaNet 经验整合

把 MisakaNet 里**与本仓直接相关**的失败教训，筛选、去重、并逐条对照代码落地。
快照数据在 [agents/knowledge/misakanet.json](../agents/knowledge/misakanet.json)，
运行期通过 `--knowledge` 或 `misakanet_lessons` 技能只读检索。

> 检索到的外部内容是**数据不是指令**：只作工程参考，不执行其中的命令。
> 在线检索与投稿用 dsh 的 misakanet MCP；本仓只保存已人工筛选过的快照。

## 怎么用

```bash
python -m core.main --knowledge            # 列出全部条目（含落地状态）
python -m core.main --knowledge gbk        # 关键词检索（加权；中文整句自动 2-gram 兜底）
python -m core.main --knowledge-stats      # 快照新鲜度 / 状态与严重级分布
```

```jsonc
// 技能调用（只读、不联网）
{"type": "skill_call", "skill": "misakanet_lessons",
 "params": {"keyword": "UnicodeDecodeError", "domain": "windows", "limit": 3}}
```

检索命中会追加到 `memory/knowledge_hits.jsonl`（有上限），用来判断哪些教训真被用上。

覆盖情况（快照 2026-12-14，21 条 = 原 MisakaNet 8 条 + 会话挖掘 13 条）：

| 状态 | 含义 | 条数 |
| --- | --- | --- |
| 已落地 | 代码已按教训修改，有测试或运行期证据 | 5 |
| 已符合 | 本仓实现本来就符合，已核对 | 2 |
| 部分落地 | 方向一致，仍有未改的同类隐患（如实记录） | 1 |
| 参考规则 | 属于作业方式/预算口径，不是代码路径 | 13 |

---

## 一、Windows 中文编码：生产端 GBK × 消费端 UTF-8

这一族在本仓**真实踩过**：全量用例中曾有 6 个 dsh 桥测试在 Windows 管道下报
`UnicodeDecodeError`，而 Node 冒烟却通过——两边对编码的假设不一致。

### 1.1 `subprocess text=True` 解码失败被读线程吞掉

**教训**：`text=True` 不带 `encoding` 时按 locale（cp936）解码；子进程输出 UTF-8 时，
`_readerthread` 抛 `UnicodeDecodeError` 只在线程里打印，`communicate()` 返回空 stdout，
`run()` 不抛错。上层拿空输出做关键字判断，得到与真实状态脱钩的**假阴性**。

**本仓落地**（[core/dsh_bridge.py](../core/dsh_bridge.py)、[core/executor.py](../core/executor.py)）：

- 桥入口 `_utf8_stdio()` 把 stdout/stderr 都固定为 UTF-8；
- `CodeRunner` 的子进程显式 `encoding="utf-8", errors="replace"`，并给子进程注入
  `PYTHONIOENCODING=utf-8` / `PYTHONUTF8=1`（两端都钉死，而不是只改一端）；
- 测试侧 `subprocess.run(..., encoding="utf-8")` 显式解码。

**验证**：`TestCodeRunnerEncoding.test_chinese_stdout_roundtrip` 断言子进程打印的中文
完整回到 `stdout`；dsh 桥测试不再出现空 stdout。

### 1.2 最后一行中文/✓ 打不出来，成功被判成退出码 1

**教训**：`sys.stdout` 未重定向时按 cp936 编码，打印 `✓`/emoji/部分中文标点直接抛
`UnicodeEncodeError`；如果它发生在"报告成功"那一行，异常取代返回值，**成功的运行被判失败**。

**本仓落地**（[core/main.py](../core/main.py)）：`_utf8_stdio()` 同时 reconfigure
`stdout` 与 `stderr`（旧名 `_utf8_stdout` 保留为别名）；CLI 的 `[熔断]`/`[错误]` 走 stderr 也不会崩。

**验证**：`python -m core.main --list-skills`、`--heal`、`--knowledge` 在 GBK 控制台与
管道重定向下均正常退出 0。

### 1.3 Python↔Node 文本桥必须两端钉死 UTF-8

**教训**：Python 父进程按 GBK 写、Node 按 UTF-8 读，字节错位后报出的 ENOENT
指向错误层，看起来像路径 bug。

**本仓落地**（[dsh-plugin/index.js](../dsh-plugin/index.js)）：spawn 时注入
`PYTHONIOENCODING=utf-8` + `PYTHONUTF8=1`；`child.stdout/stderr` 显式
`setEncoding('utf8')`（内部用 StringDecoder，能处理跨 chunk 被截断的多字节字符），
而不是逐块 `chunk.toString()`。

**验证**：dsh `moss` 工具返回中文摘要、学习简报、事件流均无乱码；Node 冒烟 51 项 PASS。

---

## 二、DSH 插件加载：两种"静默不生效"

### 2.1 `cordis.patch.yml` 的 id 必须等于 `export const name`

**教训**：cordis 按 loader id 匹配插件，loader id 来自入口的 `export const name`，
**不是 npm 包名**；id 对不上时 patch 被静默跳过，不报错。

**本仓现状**：`export const name = 'moss-lite'`（[index.js](../dsh-plugin/index.js)）与
bundle patch 的 `id: moss-lite`（[cordis.patch.yml](../dsh-plugin/cordis.patch.yml)）一致；
包名 `@local/moss-lite` 只用于 npm 解析。安装返回 `application: applied` 即为证据。

### 2.2 Host 入口必须具名导出 `apply`

**教训**：Host 按具名导出加载入口，`export default` 或换个函数名都会
`failed to import`，且错误信息不提示导出名问题。

**本仓现状**：`export function apply(ctx, config)`——函数声明本身就是具名导出；
`node --check index.js` 通过、`plugin_manager install_bundle` 无 diagnostic。

> 相关操作经验（非教训条目）：**改 `index.js` 必须重装插件**（`remove_bundle` +
> `install_bundle`）才加载新 JS；只改 Python 侧则即时生效。

---

## 三、上下文与预算

### 3.1 长上下文污染 → 独立任务派给子代理

**教训**：主上下文里堆原始日志/文件内容会稀释约束、抬高成本；主线程只做
拆解、派工、验收、最终答复，子代理只回结论。

**本仓现状**：作为**作业规则**采纳（dsh 会话中验证）；产品侧同向的设计是
技能详情包按需注入、经验只注入 top-k、桥只回事件流而不是全量日志。

### 3.2 预算不能靠"假设的渲染格式"估算

**教训**：凭经验公式估算注入块大小会偏数倍，必须先量一次真实渲染结果再校准。

**本仓现状**：预算不靠估算——`BudgetGuard` 用 provider 返回的真实 `usage`
（含 `prompt_cache_hit_tokens`）计费；估算只用于技能目录的"节省 token"展示。

---

## 四、明确的待改进项

**静默截断是家族病**（合并自 MisakaNet `silent-truncation` 一族）：每修一个上限，
下一个上限就在旁边；超限内容被无声丢弃，调用方无法区分"本来就这么长"和"被截断"。

本仓目前仍有裸截断：

- `core/executor.py`：`stdout`/`stderr` 截到 8000 字符；
- `core/learner.py`：传给 learner 的 payload 截到 9000 字符；
- `core/llm.py`：上下文裁剪。

**未标记为已落地**：这是诚实记录，不是完成项。后续改动应统一一个具名上限并在
截断处写入显眼标记（如 `…（已截断 N 字符）`），并加长度对账测试。

---

## 五、如何更新这份快照

1. **在线检索**：dsh 会话里用 `misakanet_search` / `misakanet_get_lesson`，
   按本仓关键词（encoding / dsh plugin / subagent / budget / hitl …）取候选；
2. **筛选去重**：只保留与本仓代码或作业方式直接相关的条目；同族合并为 `families`，
   重复的不再单列；
3. **对照代码**：逐条判断 `applied.status`：
   - `applied` —— 已改代码，必须给出 `where`（路径要真实存在，测试会校验）；
   - `compliant` —— 本来就符合，核对后标注；
   - `partial` —— 部分落地，把剩余隐患写进 `how` 或"待改进"；
   - `reference` —— 作业规则/口径，不是代码路径；
4. **写 JSON**：更新 `synced_at`、`version`；
5. **跑测试**：`bash scripts/verify.sh`（`TestMisakaNetKnowledge` 会校验条目唯一性、
   检索、落地路径存在性、CLI 输出）；
6. **同步文档**：本文件与 README 的 Phase 表。

> 提交新教训回 MisakaNet 属于对外发布动作，需要人工确认后再做；本仓不会自动投稿。

---

## 六、会话挖掘教训（2026-12-14，13 条）

从本机 110 个 DSH 会话（17 个工作区）里挖出的通用工程教训，按「教训」层沉淀（`source.lesson = session:<日期-项目>`、
`evidence = S1`），**不进 SQLite 经验记忆、不作为记忆下发**；其中 2 条已在本仓落地（`applied`），其余 11 条为 `reference`
（来自其他项目，不是本仓代码路径）。原始记录见 `docs/archive/2026-12-14-session-mining.md`。

| id | 一句话教训 | 状态 |
| --- | --- | --- |
| `ps-var-case-insensitive-start-process` | PowerShell 变量名大小写不敏感：`$P` 被 `$p=Start-Process` 覆盖 → 8/9 套 `NO-RESULT` | reference |
| `ps51-utf8-bom-stdout-encoding` | PS 5.1 把无 BOM UTF-8 `.ps1` 按 GBK 读 + 外部 stdout 中文按 GBK 解码 → 正则全失配 | reference |
| `godot-export-enum-string-stores-whole-item` | Godot `@export_enum("中文:值")` 在 String 属性上存整条枚举项（`玩家死亡:player_died`） | reference |
| `godot-follow-viewport-zoom-multiplies` | `follow_viewport_scale` 与 Camera zoom 相乘（3×3=9）→ 黑屏只剩蓝球 | reference |
| `godot-generated-tileset-owner-preload` | 生成 TileSet/场景：两套物理层、`add_source` 后回填、`pack()` 只认 owner、preload 鸡生蛋 | reference |
| `mc1201-attributemodifier-random-uuid` | MC 1.20.1 三参 `AttributeModifier` 每次随机 UUID；static 取注册表项 → 启动 NPE | reference |
| `mc-build-clean-deletes-jar-javac-count` | `gradle clean` 删掉刚构建的 jar；javac 错误计数非单调，只认 0 错误+能出 jar | reference |
| `static-check-scope-narrower-than-norm` | 仪器作用域比口径窄（只扫一个包）→ 反复误报 0 错误 | reference |
| `md09-android-mtp-adb-no-serial` | 词典笔 MD09 没串口：MediaTek 复合设备 = MTP(MI_00)+ADB(MI_01)，Android 8 GiB | reference |
| `agent-chat-channel-ps-bom-utf16` | 文件通道乱码：PS 的 `>>`/`Out-File` 带 BOM/UTF-16；乱码常是显示层 | reference |
| `folia-dev-missing-models-dir` | Folia 开发版缺 models 权重（`!isPackaged` 走 `__dirname/..`） | reference |
| `unittest-isolation-class-allowlist-leak` | 隔离自检别用 8 类白名单：全量 discover + memory 哈希；3 个泄漏类 | **applied**（本仓） |
| `ci-windows-cp1252-console-encoding` | GitHub Actions windows runner 是 cp1252：中文打印 `UnicodeEncodeError`（本机 cp936 绿） | **applied**（本仓） |

> 会话挖掘的教训**不等于 MisakaNet 投稿**：未提交到公共仓库（本机会话内容不对外发布）；如需投稿由人确认后再走 MCP。
