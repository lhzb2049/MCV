# 2026-12-14 会话挖掘：从 110 个 DSH 会话里采 13 条教训（最终下沉教训层）

> **修正（Owner 指示，2026-12-14 晚）：下沉到教训，不作为下发记忆。**
> 这 13 条已从 `memory/experience.sqlite3` 移除（id 59–71 删除，库回到 9 条），改写入
> `agents/knowledge/misakanet.json` 教训快照（version 2，21 条 = 原 8 + 13；applied 5 / compliant 2 / partial 1 / reference 13）。
> 见 `docs/MISAKANET.md` §六。下文“写入 SQLite id 59–71”是首轮动作，已被此次修正取代（保留作过程记录）。

## 目标与背景

Owner：从**其他会话**里找值得进经验库的东西。数据源 `D:\.dsh\sessions\`（17 个工作区、110 个
`session.v4.jsonl.zstd`，压缩 175 MB）；本会话之外的 109 个会话（73 个 main + 37 个 subagent + 体检/TRY）。

## 怎么做的（可复现）

1. 解压：会话文件是**多帧拼接的 zstd**（`.zstd` 里 48 个帧）；Node `zlib.zstdDecompressSync` 只解第一帧，
   需按 magic `28 B5 2F FD` 切帧分别解再拼（临时脚本 `.collab/session-survey.mjs` / `.collab/dump-text.mjs`，gitignored）。
2. 索引 110 个会话（id / 时间 / 工作区 / 标题 / 用户首条 / 末条 / 最终答复 / 工具调用数）→ `.collab/session-index.json`；
   用户+助手正文共 541 万字符 → `.collab/sessions-text/`。
3. 关键词扫（教训/根因/踩坑/误判/结论…）+ 扫各 main 会话最终答复 → 选 13 条**可复用、有根因+修法**的。
4. 用 `MemoryStore.save_experience(task_summary, successful_sop, metadata={source:"session-mining",from_session,workspace,session_date}, layer="L4")` 写入
   `memory/experience.sqlite3`：**id 59–71，共 13 条**（库从 9 → 22 条）。

## 新增条目（id / 主题 / 来源会话）

| id | 主题 | 来源 workspace / 日期 |
| --- | --- | --- |
| 59 | PowerShell 变量大小写不敏感：`$P` 被 `$p=Start-Process` 覆盖 → 8/9 套 NO-RESULT | gametry 11-01 |
| 60 | PS 5.1 读无 BOM UTF-8 .ps1 / 读外部 stdout 的编码坑 → 25 项全 NO-RESULT | gametry 11-02 |
| 61 | Godot `@export_enum("中文:值")` 在 String 属性存整条枚举项 | gametry 10-20 |
| 62 | Godot `follow_viewport` 叠 zoom → 界面放大 9 倍（黑屏+蓝球假象） | game\discrete-project-01 10-20 |
| 63 | Godot 生成 TileSet/场景：两套物理层 + add_source 后回填；pack 只认 owner；preload 鸡生蛋 | gametry 10-13 |
| 64 | MC 1.20.1：三参 AttributeModifier 每次随机 UUID（Mth.createInsecureUUID）；static 取注册表项 NPE | work 12-10 |
| 65 | MC 构建：`gradle clean` 删 jar；javac 错误计数非单调，只认 0 错误+能出 jar | work 12-10 |
| 66 | 仪器作用域比口径窄：只扫 net_music_can_play_bili/** 漏 scene_editor → 假 0 错误 | work 12-10 |
| 67 | 词典笔 MD09：MediaTek 复合设备（MTP + ADB），没有串口；8 GiB Android | 测试 11-05 |
| 68 | 多 Agent 文件通道：PS 的 `>>`/Out-File 带 BOM/UTF-16；乱码是显示层；监听有时限 | 通信协定 11-01 |
| 69 | Folia 开发版缺 models 权重（getBundledModelsDirectory 在 !isPackaged 走 __dirname/..） | folia-major-main 10-31 |
| 70 | unittest 隔离自检别用 8 类白名单：全量 discover + memory 前后哈希；3 个泄漏类 | MOSS-Lite 12-14（体检会话）|
| 71 | GitHub Actions windows runner 是 cp1252：中文打印 UnicodeEncodeError（本机 cp936 绿） | MOSS-Lite 12-14 |

每条 `experience_meta.payload` 带 `source=session-mining`、`from_session`、`workspace`、`session_date`，可回溯。
已把新库同步到 `records/2026-12-14-memory/experience.sqlite3`（并更新 README）；handoff 已更新。

## 证据（真实输出）

- `python scripts/moss_brain.py recall "PowerShell 编码"` → 命中 id 68、60；`recall "Godot 画面黑屏"` → 63、62；
- `python scripts/moss_brain.py stats` → `experiences: 22, by_layer {L4:22}, latest 2026-12-14T13:57:31+00:00`；
- `python scripts/eye_memory.py` → `experiences=22 usage=29 delegations=5 anomalies=0`；
- 写库返回 ids 59..71（13 条）；`PRAGMA integrity_check` 见 records 快照说明。

## 未做 / 未验证 / 风险

- 是**启发式挖掘**：挑的都是有明确根因+修法的；没做全量逐条复核，可能漏掉更好的（如 NCPB 视频诊断、MC 移植细节）；
- 每条 SOP 是从会话最终答复/正文摘的，**未逐条重新实跑验证**（历史会话里已验证过的结论，但本轮无复验）；
- 只写入 SQLite 经验库（`moss_brain remember` 等价的直写），**未写成 MisakaNet 教训**（不同体系）；
- 元数据 `session_date` 用会话 createdAt（UTC），与本地日期可能差一天；
- 未清 `knowledge_hits.jsonl`（仍 401 行，测试命中）。

## 下一步与入口

- 入口：`python scripts/moss_brain.py recall "<关键词>"`；`records/2026-12-14-memory/experience.sqlite3`；
- 可继续挖：D-work 的 MC 移植长会话、NCPB 视频、Folia 审查、CUA 测试会话等。

## 二次修正：从记忆库搬到教训库（2026-12-14 晚）

Owner：「下沉到教训，不作为下发记忆」。

- `memory/experience.sqlite3`：删除 id 59–71 → experiences 9 / experience_meta 9 / usage_events 29 / run_metrics 25（integrity ok）；
- `agents/knowledge/misakanet.json`：追加 13 条（id 见下表）→ entries 21，version 2，synced_at 2026-12-14T22:25+08:00；`--knowledge-stats`：applied 5 / compliant 2 / partial 1 / reference 13；
  - applied（本仓已落地）：`unittest-isolation-class-allowlist-leak`、`ci-windows-cp1252-console-encoding`；
  - reference（其他项目）：其余 11 条；
  - `source.lesson="session:<日期-项目>"`、`evidence="S1"`（非 MisakaNet 投稿，未对外发布）；
  - families 新增 `session-mining`（13 个 members）。
- `docs/MISAKANET.md` 覆盖表更新（21 条：applied 5 / compliant 2 / partial 1 / reference 13）+ 新增 §六 会话挖掘教训表；
- 检索验证：`--knowledge-stats` entries=21；`kb.search("PowerShell 大小写")` → `ps-var-case-insensitive-start-process`；`kb.search("cp1252")` → `ci-windows-cp1252-console-encoding`；
- `records/2026-12-14-memory/experience.sqlite3` 同步回 9 条（README/handoff 更新）；
- 测试：`TestMisakaNetKnowledge` 11 个 OK（require: entries>=8、id 唯一、status 合法、trigger/fix/verify 非空、applied 的 where 路径存在）。

未做：未提交 MisakaNet 公共仓库（对外发布需人确认）；knowledge_hits.jsonl 仍未清；13 条仍是启发式摘要、未逐条复验。
