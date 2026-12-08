# 本机 Skill 适配记录

本机 DSH 技能包位于 `D:\.dsh\.dsh-pack\skills\smoother-deepseek-harness\`
（21 个 `SKILL.md`）。MOSS-Lite 的技能是**可执行的 Python `run(params)`**，
所以这里不是"复制文件"，而是**按原 skill 的纪律重写**成只读工具，并保留来源与差异。

## 已适配（5 个 + 1 处增强）

| 原 skill | 新技能 | 形态差异 | 保留的纪律 | 裁掉的部分 |
| --- | --- | --- | --- | --- |
| `disk-usage-audit` | [skills/disk_audit.py](../skills/disk_audit.py) | PowerShell + robocopy → 纯 Python `os.scandir` | 只读；建议必须带可回收量/风险/为什么；禁止清单只报不建议；跳 junction；有快照才谈增长 | robocopy 口径、DISM/vssadmin、pagefile 专项（Windows 系统盘专用） |
| `dsh-dependency-audit` | [skills/dependency_audit.py](../skills/dependency_audit.py) | 纯静态扫描 `requirements.txt` / `package.json` | 安装脚本=执行第三方代码；锁版本；锁文件；URL/git 来源风险 | `npm audit`/`npm outdated`（需要联网与 npm） |
| `dsh-doc-sync` + `dsh-changelog` | [skills/doc_sync.py](../skills/doc_sync.py) | 纯静态检查 | 过期文档比没有更糟；版本号三方一致；链接必须真实存在 | 语义级"示例是否还能跑"（需要执行，不进只读检查） |
| `codex-security`（规则清单） | [skills/code_review.py](../skills/code_review.py) 增强 | 不新增技能，扩充确定性规则 | 硬编码密钥/私钥、SQL 拼接、pickle、yaml.load、verify=False、弱哈希、mktemp、debug | 需要 Codex Security 服务端的多轮扫描与报告生成 |
| WorkBuddy 连接器市场（组织方式） | [skills/ecosystem_manifest.py](../skills/ecosystem_manifest.py) | 只读盘点本机生态 | 按生态聚合、MCP 入口标记、技能数统计 | 安装/调用连接器（需要凭据与网络） |
| `skill-creator`（方法） | [skills/skill_scaffold.py](../skills/skill_scaffold.py) | 预览/写入脚手架 | 名称校验、模块+注册表+测试桩一次生成 | 直接发布/安装技能（写入需 HITL） |

本批 5 个技能均已登记在 [skills/skill_registry.json](../skills/skill_registry.json)，
可通过 `[Load_Skill: <name>]` 按需加载，也可直接调用：

```bash
python -m core.main "分析仓库的磁盘占用并给清理建议"   # disk_audit
python -m core.main "审计仓库的依赖风险"               # dependency_audit
python -m core.main "检查文档同步与版本号一致性"       # doc_sync
python -m core.main "盘点本机外部生态"                 # ecosystem_manifest
```

脚手架默认只预览，不落盘：

```python
from skills import skill_scaffold
skill_scaffold.run({"name": "demo_skill", "description": "演示技能"})              # preview
skill_scaffold.run({"name": "demo_skill", "description": "演示技能", "action": "write"})
# action=write 命中 HITL 规则 skill_scaffold.write（medium），审批后才写 skills/ 与注册表
```

## 没说成"适配"的（以及为什么）

| 原 skill | 不做的原因 |
| --- | --- |
| `dsh-code-review` | 已有 `code_review`（更早实现，覆盖行宽/TODO/eval/宽异常） |
| `dsh-office-artifacts` / `office-*` | 需要 `python-docx` / `openpyxl` 等第三方库，违背"核心零依赖"；如需可在 `--provider openai` 的扩展环境另装 |
| `dsh-webapp-testing` | 需要浏览器控制（Playwright 类），且要起服务；属于外部生态，不是本地只读技能 |
| `dsh-task-breakdown` / `dsh-test-first` / `dsh-refactor-safe` / `dsh-pr-review` | 是**Agent 工作流约束**，不是可执行工具；其原则已体现在 `--grill`（验收标准先行）与测试纪律里 |
| `dsh-plugin-*` / `dsh-preset-authoring` / `dsh-skill-adapter` | DSH 专用工程技能，与本仓库的 Python 技能模型无关 |
| `knotlink` | 依赖外部服务与凭据 |
| `dsh-debug-session` / `diagnose-windows-sandbox-acl` | 是 DSH 宿主排错流程，不是本仓库的通用能力 |

## 适配一个 skill 的三步

1. **读原文**：`SKILL.md` 的"铁律 / 阈值 / 禁止清单 / 输出模板"是核心，不要只看标题；
2. **可执行化**：只保留能用标准库确定性完成的部分；需要联网/浏览器/第三方库的，明确写"未适配"；
3. **可验证**：纯函数式 `run(params) -> dict`，在临时目录上写测试（本项目 `TestImportedSkills`）；
   输出里带上 `read_only: true` 与来源说明，避免被误用成"授权删除"。

## 边界

- 除 `skill_scaffold.write` 外，其余技能都是**只读**：不删除、不移动、不改配置；唯一写入是 `disk_audit` 的快照
  （`memory/disk_audit/`，已 gitignore）与对 `memory/` 的运行期记录。
- `skill_scaffold` 的 write 动作会写源码，已登记 HITL（`skill_scaffold.write`，medium）；预览不落盘。
- 依赖审计**不查漏洞库**：没有联网 CVE 数据，只覆盖可确定的安装风险（锁版本、来源、安装脚本、锁文件）。
- 磁盘审计在超大目录上受 `time_budget_s` 限制，超时会标 `truncated: true`，数字是下界。
