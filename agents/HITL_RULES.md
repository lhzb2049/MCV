# HITL_RULES —— 人在回路拦截规则

本文件既给人看，也给机器读：下方 ```json 代码块是 `core/hitl.py` 的**唯一规则来源**，
修改规则只需要改这里，不需要改代码（文档即配置）。

## 一、判定流程

1. Executor 在真正执行技能前，把操作拼成 `技能名.动作`（例如 `file_ops.delete`）。
2. `HITLInterceptor.match()` 用 `fnmatch` 逐一比对下面 `rules[].operations`；
   之后还会在**非路径类**参数值里做子串匹配（覆盖“通用技能 + action 参数”的绕过路径），
   路径类键（`path/file/source/cwd/dir` 等）不参与——否则“审查 send_email.py”会把文件名当成“发邮件”。
3. 未命中 → 直接放行（`source=policy`）。
4. 命中 → 终端 `input()` 等待 `y/N`：
   - 输入 `y` / `yes` / `是` / `确认` / `Approve` → 批准；
   - 其他输入、EOF、Ctrl-C → 拒绝（默认 N，fail-safe）。
   - **拒绝后必须选一个理由分类**（Phase 8 强制认知摩擦）：安全红线 / 成本过高 /
     方向不对 / 信息不足 / 时机不对 / 其他（选「其他」必须写一句说明）；
     也可以直接输入自由文本作为理由。直接回车记为「未说明」，**不阻塞流程**。
   - 理由写入 `memory/hitl_audit.jsonl` 的 `deny_category` / `annotation` 字段，
     供 Meta-Agent 巡检做分布统计（只给建议，不自动改本文件）。
5. 非交互环境（stdin 不是 TTY，例如 CI、管道、静默任务）→ **fail-closed 拒绝**。
   需要自动化时显式指定：`--yes`、`MOSS_HITL_AUTO=approve`，或 `--deny` 强制拒绝。
6. 每次决策追加写入 `memory/hitl_audit.jsonl`（时间、操作、参数、规则、结论、来源、
   拒绝理由分类 `deny_category`、补充说明 `annotation`、关联经验 `experience_id`）。
   非人工拒绝（auto-deny / non-tty / asker-error）没有人类可问，用机器可推导的理由，
   **不追问、不阻塞**——否则 CI 会挂死，或被迫伪造审批。

## 二、规则维护约定

- 新增高危能力时，**先加规则，再加技能**；没有规则的写操作视为流程缺陷。
- `operations` 支持通配符：`file_ops.*`、`send_email*`。
- 规则应尽量窄：能用 `file_ops.delete` 就不要写成 `file_ops`，避免误伤只读操作。
- `severity` 仅用于展示与审计分级，不改变拦截行为。

## 三、典型高危操作

| 操作 | 风险 | 说明 |
| --- | --- | --- |
| `file_ops.delete` | critical | 删除不可逆，必须先确认目标路径 |
| `file_ops.write` | high | 覆盖已有文件会丢数据 |
| `send_email` | high | 对外发送不可撤回，可能泄露信息 |
| `meta.write_skill` | critical | Meta-Agent 写入新技能代码并注册，等同允许执行新代码 |
| `workbuddy.open_app` | high | WorkBuddy 通过 pyautogui 真实控制桌面（鼠标/键盘） |
| `learn.write_rule` | high | 学习闭环写入 `agents/learned/` 规则文件 |
| `meta.heal` | high | 代码自愈会修改 `requirements.txt` 等工程配置 |
| `skill_scaffold.write` | medium | 生成技能会写入 `skills/` 与注册表（源码变更） |
| `code_exec` | critical | 任意代码执行，等同交出机器控制权 |
| `http_fetch.post` | medium | 对外提交数据需确认目标域名与载荷 |

## 四、机器可读规则（勿改代码块语言标记）

```json
{
  "version": 1,
  "default_policy": "allow_unless_matched",
  "rules": [
    {
      "id": "fs_delete",
      "operations": ["file_ops.delete", "os.remove", "os.unlink", "shutil.rmtree"],
      "severity": "critical",
      "reason": "删除文件/目录不可逆，需人类确认目标路径"
    },
    {
      "id": "fs_write",
      "operations": ["file_ops.write", "file_ops.append"],
      "severity": "high",
      "reason": "写入或覆盖宿主文件可能造成数据丢失"
    },
    {
      "id": "outbound_email",
      "operations": ["send_email", "send_email.send"],
      "severity": "high",
      "reason": "对外发送邮件不可撤回，可能泄露敏感信息"
    },
    {
      "id": "code_exec",
      "operations": ["code_exec", "shell", "shell.exec"],
      "severity": "critical",
      "reason": "任意命令/代码执行等于交出机器控制权"
    },
    {
      "id": "meta_skill_write",
      "operations": ["meta.write_skill", "skills.*.create"],
      "severity": "critical",
      "reason": "Meta-Agent 将新生成的 Python 代码写入 skills/ 并注册，等效于允许执行任意代码"
    },
    {
      "id": "gui_physical",
      "operations": ["workbuddy.open_app", "workbuddy.click", "workbuddy.type"],
      "severity": "high",
      "reason": "WorkBuddy 物理桌面操作会真实控制鼠标键盘，必须先由人类确认"
    },
    {
      "id": "learn_write_rule",
      "operations": ["learn.write_rule"],
      "severity": "high",
      "reason": "学习闭环会把外部项目知识写入 agents/learned/ 规则文件"
    },
    {
      "id": "meta_heal",
      "operations": ["meta.heal"],
      "severity": "high",
      "reason": "代码自愈会修改 requirements.txt 等工程配置"
    },
    {
      "id": "skill_scaffold_write",
      "operations": ["skill_scaffold.write"],
      "severity": "medium",
      "reason": "生成技能会写入 skills/ 模块与注册表，属于源码变更"
    },
    {
      "id": "network_post",
      "operations": ["http_fetch.post", "http_request.post"],
      "severity": "medium",
      "reason": "对外提交数据需确认目标域名与载荷内容"
    },
    {
      "id": "goldbach_submit",
      "operations": ["goldbach_desk.submit"],
      "severity": "high",
      "reason": "submit 会以参与者本人的 GitHub 身份把证明私密上传并触发 CI 核验，通过后自动发布到 main，属对外不可撤回动作"
    }
  ]
}
```
