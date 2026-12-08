"""模型接入层。

- MockLLM：完全离线的确定性模型，用来演示/测试整条编排链路（零 API Key）。
- OpenAILLM：真实模型调用，委托给 `adapters.llm_adapter.DeepSeekAdapter`
  （OpenAI 兼容协议，DeepSeek / 自建网关通用），并保留 usage 记账。

两者都只暴露一个 `complete(messages, model=..., meta=...)`，编排层不关心具体厂商。
"""

from __future__ import annotations

import json
import re
from typing import Any

from adapters.llm_adapter import DeepSeekAdapter, LLMError
from core.types import Message

__all__ = [
    "LLMError",
    "LLMClient",
    "MockLLM",
    "OpenAILLM",
    "DeepSeekAdapter",
    "parse_json_maybe",
]


def parse_json_maybe(text: str) -> dict[str, Any] | None:
    """从模型输出里尽力抠出第一个 JSON 对象（容忍 ```json 围栏和前后废话）。"""

    if not text:
        return None
    stripped = text.strip()

    try:
        obj = json.loads(stripped)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    for block in re.findall(r"```(?:json)?\s*(.*?)```", stripped, re.S):
        try:
            obj = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj

    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", stripped):
        try:
            obj, _ = decoder.raw_decode(stripped[match.start() :])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


class LLMClient:
    provider = "base"

    def complete(
        self,
        messages: list[Message],
        *,
        model: str,
        temperature: float = 0.2,
        max_tokens: int = 1200,
        meta: dict[str, Any] | None = None,
    ) -> str:  # pragma: no cover - 抽象方法
        raise NotImplementedError


class MockLLM(LLMClient):
    """离线确定性模型：根据消息内容模拟主脑 / Worker / 审查员 / Meta-Agent。

    它不是一个“假回答问题”的模型，而是一个可预测的演练对手：演示
    主脑拆解 → Worker 申请技能 / 报缺技能 → Meta-Agent 生成 → HITL 审批
    → 重新注册 → 重试 的完整闭环。技能是否可用通过系统 Prompt 里的
    `[技能目录]` 实时判断。
    """

    provider = "mock"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ 入口
    def complete(
        self,
        messages: list[Message],
        *,
        model: str,
        temperature: float = 0.2,
        max_tokens: int = 1200,
        meta: dict[str, Any] | None = None,
    ) -> str:
        agent = (meta or {}).get("agent", "")
        self.calls.append(
            {
                "agent": agent,
                "model": model,
                "messages": [m.to_dict() for m in messages],
            }
        )
        if agent == "master":
            return self._master(messages)
        if agent == "worker":
            return self._worker(messages)
        if agent == "critic":
            return self._critic(messages)
        if agent == "meta":
            return self._meta(messages)
        if agent == "learner":
            return self._learner(messages)
        return self._json({"type": "report", "status": "ok", "summary": "mock: 默认答复", "data": {}})

    def usage_summary(self) -> dict[str, Any]:
        """mock 不产生真实 token，但保持与 DeepSeekAdapter 相同的字段形状。"""

        return {
            "provider": "mock",
            "calls": len(self.calls),
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "prompt_cache_hit_tokens": 0,
            "prompt_cache_miss_tokens": 0,
            "cache_hit_rate": 0.0,
            "by_model": {},
            "note": "mock 离线演练，不产生真实 token 计量",
        }

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def _json(obj: dict[str, Any]) -> str:
        return json.dumps(obj, ensure_ascii=False, indent=2)

    @staticmethod
    def _last_user(messages: list[Message]) -> str:
        for msg in reversed(messages):
            if msg.role == "user":
                return msg.content or ""
        return ""

    @staticmethod
    def _any_tool(messages: list[Message]) -> str | None:
        for msg in reversed(messages):
            if msg.role == "tool":
                return msg.content or ""
        return None

    @staticmethod
    def _skill_package(messages: list[Message]) -> str | None:
        text = "\n".join(msg.content or "" for msg in messages if (msg.content or "").startswith("[SKILL_PACKAGE"))
        return text or None

    @staticmethod
    def _available_skills(messages: list[Message]) -> list[str]:
        """从系统 Prompt 的 `[技能目录]` 里读出当前可用技能名。"""

        names: list[str] = []
        for msg in messages:
            if msg.role != "system":
                continue
            for match in re.finditer(r"^-\s+([A-Za-z0-9_.\-]+):", msg.content or "", re.M):
                name = match.group(1)
                if name not in names:
                    names.append(name)
        return names

    # ---------------------------------------------------------------- 主脑
    def _master(self, messages: list[Message]) -> str:
        task = self._last_user(messages) or "未命名任务"
        steps: list[dict[str, Any]] = []

        review_target = self._review_target(task)
        review_goal = bool(review_target) and any(
            k in task for k in ("审查", "评审", "复核", "找缺陷", "重构", "review")
        )
        lowered = task.lower()
        gui_goal = any(
            k in lowered
            for k in (
                "找本地文件",
                "找到本地文件",
                "文件管理器",
                "打开文件夹",
                "图形界面",
                "鼠标点击",
                "点击桌面",
                "截图",
                "截屏",
                "桌面应用",
                "窗口操作",
                "拖拽文件",
                "gui",
            )
        )
        sandbox_goal = any(k in task for k in ("沙箱文件", "文件索引", "统计沙箱", "sandbox_index"))
        knowledge_goal = any(k in task for k in ("misakanet", "MisakaNet", "misaka", "教训", "lessons"))
        disk_goal = any(k in task for k in ("磁盘", "占用", "存储空间", "disk"))
        dep_goal = any(k in task for k in ("依赖", "dependency", "供应链", "requirements"))
        doc_goal = any(k in task for k in ("文档同步", "doc_sync", "changelog", "链接失效", "文档漂移"))
        eco_goal = any(k in task for k in ("外部生态", "生态清单", "盘点生态", "ecosystem", "连接器"))
        sys_goal = any(
            k in task for k in ("系统信息", "操作系统", "CPU", "cpu", "内存", "磁盘", "本机", "system info")
        )
        delete_goal = any(k in task for k in ("删除", "delete", "rm ", "移除文件"))
        file_goal = any(k in task for k in ("文件", "file", "读取", "写入"))
        email_goal = any(k in task for k in ("邮件", "email", "发送"))

        if gui_goal:
            steps = [
                {
                    "id": "S1",
                    "title": "GUI 操作（等待 WorkBuddy 接管）",
                    "instruction": "该任务需要桌面 GUI 能力，MOSS 无法在本进程完成；Master 标记 [Require_GUI] 并挂起。",
                    "complexity": 0.6,
                    "depends_on": [],
                }
            ]
            return self._json(
                {
                    "type": "plan",
                    "goal": task,
                    "steps": steps,
                    "notes": "[Require_GUI] 任务需要桌面 GUI 能力，挂起并交 WorkBuddy 接管",
                    "require_gui": True,
                    "ecosystem": "workbuddy",
                }
            )

        if review_goal:
            steps.append(
                {
                    "id": "S1",
                    "title": f"阅读 {review_target}",
                    "instruction": f"调用 code_review 技能以 read 模式读取 {review_target}，回传行数、函数数等规模信息。",
                    "complexity": 0.2,
                    "depends_on": [],
                }
            )
            steps.append(
                {
                    "id": "S2",
                    "title": "扫描缺陷",
                    "instruction": f"调用 code_review 技能以 scan 模式扫描 {review_target}，汇总 findings 的规则与严重级别。",
                    "complexity": 0.4,
                    "depends_on": ["S1"],
                }
            )
            steps.append(
                {
                    "id": "S3",
                    "title": "提出重构方案",
                    "instruction": "基于前两步的真实发现，给出 3 条按优先级排序的重构建议，作为最终答复。",
                    "complexity": 0.3,
                    "depends_on": ["S2"],
                }
            )
        elif disk_goal:
            steps.append(
                {
                    "id": "S1",
                    "title": "审计磁盘占用",
                    "instruction": "调用 disk_audit 技能审计当前仓库目录占用，汇报 Top 目录、可清理建议与风险档位。",
                    "complexity": 0.2,
                    "depends_on": [],
                }
            )
        elif dep_goal:
            steps.append(
                {
                    "id": "S1",
                    "title": "审计依赖风险",
                    "instruction": "调用 dependency_audit 技能检查 requirements.txt 与 package.json 的锁版本、安装脚本与锁文件。",
                    "complexity": 0.2,
                    "depends_on": [],
                }
            )
        elif doc_goal:
            steps.append(
                {
                    "id": "S1",
                    "title": "检查文档同步",
                    "instruction": "调用 doc_sync 技能检查 README/docs 相对链接与版本号一致性。",
                    "complexity": 0.2,
                    "depends_on": [],
                }
            )
        elif eco_goal:
            steps.append(
                {
                    "id": "S1",
                    "title": "盘点本机外部生态",
                    "instruction": "调用 ecosystem_manifest 技能盘点本机 workbuddy/codex/dsh 的已安装插件与技能数。",
                    "complexity": 0.2,
                    "depends_on": [],
                }
            )
        elif knowledge_goal:
            steps.append(
                {
                    "id": "S1",
                    "title": "检索 MisakaNet 经验",
                    "instruction": "调用 misakanet_lessons 技能检索与本任务相关的已整合经验，"
                    "汇报命中条目的标题、落地状态与修复建议。",
                    "complexity": 0.2,
                    "depends_on": [],
                }
            )
        elif sandbox_goal:
            steps.append(
                {
                    "id": "S1",
                    "title": "统计沙箱文件",
                    "instruction": "统计 memory/sandbox 内的文件数量与总字节数，并列出文件名。"
                    "若技能目录中没有可用工具，先输出 [Skill_Missing: sandbox_index] 请求 Meta-Agent 补能力。",
                    "complexity": 0.3,
                    "depends_on": [],
                }
            )
        elif sys_goal:
            steps.append(
                {
                    "id": "S1",
                    "title": "采集本机系统信息",
                    "instruction": "调用 system_info 技能采集 CPU / 内存 / 磁盘 / 操作系统信息，"
                    "把原始结果放进报告的 data 字段。",
                    "complexity": 0.2,
                    "depends_on": [],
                }
            )
        elif delete_goal:
            steps.append(
                {
                    "id": "S1",
                    "title": "删除沙箱内演示文件",
                    "instruction": "调用 file_ops 的 delete 动作删除 memory/sandbox/demo.txt；"
                    "这是高危操作，必须经过 HITL 审批，被拒绝时如实汇报 need_human。",
                    "complexity": 0.5,
                    "depends_on": [],
                }
            )
        elif file_goal:
            steps.append(
                {
                    "id": "S1",
                    "title": "读写沙箱内文件",
                    "instruction": "调用 file_ops 技能完成文件操作（默认落在 memory/sandbox/ 内），并汇报结果。",
                    "complexity": 0.25,
                    "depends_on": [],
                }
            )
        elif email_goal:
            steps.append(
                {
                    "id": "S1",
                    "title": "发送演示邮件（mock）",
                    "instruction": "调用 send_email 技能发送一封演示邮件；高危操作，需 HITL 审批。",
                    "complexity": 0.4,
                    "depends_on": [],
                }
            )
        else:
            steps.append({"id": "S1", "title": "执行任务", "instruction": task, "complexity": 0.4, "depends_on": []})

        if any(k in task for k in ("摘要", "总结", "报告", "结论", "summary")) and len(steps) == 1:
            steps.append(
                {
                    "id": "S2",
                    "title": "生成一句话摘要",
                    "instruction": "根据前序步骤的汇报内容，用不超过 60 字的中文写一句结论，作为最终答复。",
                    "complexity": 0.15,
                    "depends_on": [steps[-1]["id"]],
                }
            )

        return self._json(
            {
                "type": "plan",
                "goal": task,
                "steps": steps,
                "notes": "mock 计划：按关键词匹配内置演示技能（真实模型请忽略此说明）",
            }
        )

    # ---------------------------------------------------------------- Worker
    def _worker(self, messages: list[Message]) -> str:
        task = self._last_user(messages) or "\n".join(m.content for m in messages if m.role == "user")

        tool_content = self._any_tool(messages)
        if tool_content is not None:
            return self._report_from_tool(parse_json_maybe(tool_content) or {})

        if "【辩论轮次" in task:
            return self._json(
                {
                    "type": "report",
                    "status": "ok",
                    "summary": "Worker 立场：代码确有宽异常/空 catch 等健壮性问题（risk=medium），"
                    "但未发现可被外部触发的高危漏洞；建议修复但不阻塞发布。",
                    "data": {"stance": "worker", "risk": "medium"},
                    "error": "",
                }
            )

        if any(k in task for k in ("不超过 60 字", "一句结论", "一句话摘要")):
            match = re.search(r"已采集本机信息：([^。\"\n]+)", task)
            detail = match.group(1) if match else "前序数据已就绪"
            sentence = f"本机运行正常，{detail}。"
            if len(sentence) > 70:
                sentence = sentence[:70] + "…"
            return self._json({"type": "report", "status": "ok", "summary": sentence, "data": {}, "error": ""})

        package = self._skill_package(messages)

        if package:
            skill_name = ""
            for line in package.splitlines():
                if line.startswith("[SKILL_PACKAGE] skill:"):
                    skill_name = line.split(":", 1)[1].strip()
                    break
            if skill_name in ("disk_audit", "dependency_audit", "doc_sync", "ecosystem_manifest"):
                params: dict[str, Any] = {"root": "."}
                if skill_name == "disk_audit":
                    params.update({"top": 5, "min_mb": 1})
                return self._json(
                    {
                        "type": "skill_call",
                        "skill": skill_name,
                        "params": params,
                        "reason": "只读审计技能",
                    }
                )

        if any(k in task for k in ("misakanet", "MisakaNet", "教训", "经验快照", "lessons")):
            if package and "[SKILL_PACKAGE] skill: misakanet_lessons" in package:
                lower_task = task.lower()
                keyword = ""
                for token in ("unicode", "gbk", "encoding", "编码", "dsh", "插件", "subprocess", "budget", "预算"):
                    if token in lower_task:
                        keyword = token
                        break
                return self._json(
                    {
                        "type": "skill_call",
                        "skill": "misakanet_lessons",
                        "params": {"keyword": keyword, "limit": 3},
                        "reason": "检索已整合的 MisakaNet 经验",
                    }
                )
            if "misakanet_lessons" in self._available_skills(messages):
                return "[Load_Skill: misakanet_lessons]"
            return self._json(
                {
                    "type": "report",
                    "status": "failed",
                    "summary": "技能目录里没有 misakanet_lessons，无法检索经验快照。",
                    "data": {},
                    "error": "skill_missing",
                }
            )

        if "重构" in task and ("重构方案" in task or "重构建议" in task):
            return self._refactor_report(task)

        review_target = self._review_target(task)
        if review_target and any(k in task for k in ("审查", "评审", "复核", "缺陷", "重构", "review")):
            if package and "[SKILL_PACKAGE] skill: code_review" in package:
                if "扫描" in task or "缺陷" in task or "findings" in task:
                    mode = "scan"
                elif "读取" in task:
                    mode = "read"
                else:
                    mode = "all"
                return self._json(
                    {
                        "type": "skill_call",
                        "skill": "code_review",
                        "params": {"path": review_target, "mode": mode},
                        "reason": "代码审查任务",
                    }
                )
            if "code_review" in self._available_skills(messages):
                return "[Load_Skill: code_review]"
            return self._json(
                {
                    "type": "report",
                    "status": "failed",
                    "summary": "缺少 code_review 技能，无法审查。",
                    "data": {},
                    "error": "skill_missing",
                }
            )

        if any(k in task for k in ("沙箱文件", "文件索引", "统计沙箱", "sandbox_index")):
            if package and "[SKILL_PACKAGE] skill: sandbox_index" in package:
                return self._json(
                    {
                        "type": "skill_call",
                        "skill": "sandbox_index",
                        "params": {"path": "."},
                        "reason": "需要统计沙箱内文件",
                    }
                )
            if "sandbox_index" in self._available_skills(messages):
                return "[Load_Skill: sandbox_index]"
            return "[Skill_Missing: sandbox_index]"

        if package:
            name = ""
            for line in package.splitlines():
                if line.startswith("[SKILL_PACKAGE] skill:"):
                    name = line.split(":", 1)[1].strip()
                    break
            lower = task.lower()
            if name == "system_info":
                return self._json(
                    {
                        "type": "skill_call",
                        "skill": "system_info",
                        "params": {"target": "all"},
                        "reason": "需要本机 CPU / 内存 / 磁盘数据",
                    }
                )
            if name == "sandbox_index":
                return self._json(
                    {
                        "type": "skill_call",
                        "skill": "sandbox_index",
                        "params": {"path": "."},
                        "reason": "需要统计沙箱内文件",
                    }
                )
            if name == "file_ops":
                if "删除" in task or "delete" in lower:
                    params = {"action": "delete", "path": "demo.txt"}
                elif "写入" in task or "write" in lower:
                    params = {"action": "write", "path": "demo.txt", "content": "hello moss-lite\n"}
                else:
                    params = {"action": "list", "path": "."}
                return self._json({"type": "skill_call", "skill": "file_ops", "params": params, "reason": "任务要求文件操作"})
            if name == "send_email":
                return self._json(
                    {
                        "type": "skill_call",
                        "skill": "send_email",
                        "params": {
                            "to": "demo@example.com",
                            "subject": "MOSS-Lite 联调",
                            "body": "这是一封由 mock 流程触发的演示邮件。",
                        },
                        "reason": "任务要求发送邮件",
                    }
                )
            return self._json(
                {
                    "type": "report",
                    "status": "ok",
                    "summary": f"已加载技能 {name}，但 mock 未内置其调用脚本。",
                    "data": {"skill": name},
                    "error": "",
                }
            )

        lower = task.lower()
        audit_pairs = (
            ("disk_audit", ("磁盘占用", "占用分析", "存储空间", "disk usage", "清理建议", "disk_audit")),
            ("dependency_audit", ("依赖", "dependency", "requirements.txt", "供应链")),
            ("doc_sync", ("文档同步", "doc_sync", "changelog", "链接失效", "文档漂移")),
        )
        for skill_name, keywords in audit_pairs:
            if any(keyword in task or keyword in lower for keyword in keywords):
                if skill_name in self._available_skills(messages):
                    return f"[Load_Skill: {skill_name}]"
                return self._json(
                    {
                        "type": "report",
                        "status": "failed",
                        "summary": f"缺少 {skill_name} 技能，无法审计。",
                        "data": {},
                        "error": "skill_missing",
                    }
                )
        if any(k in task for k in ("外部生态", "生态清单", "盘点生态", "ecosystem")):
            return "[Load_Skill: ecosystem_manifest]"
        if any(k in task for k in ("系统信息", "操作系统", "CPU", "cpu", "内存", "磁盘", "本机", "system info")):
            return "[Load_Skill: system_info]"
        if any(k in task for k in ("文件", "file", "删除", "delete", "读取", "写入")):
            return "[Load_Skill: file_ops]"
        if any(k in task for k in ("邮件", "email", "发送")):
            return "[Load_Skill: send_email]"

        return self._json(
            {
                "type": "report",
                "status": "ok",
                "summary": "mock Worker：该任务未匹配内置演示技能，已完成静态分析。",
                "data": {"task": task[:300]},
                "error": "",
            }
        )

    @staticmethod
    def _review_target(task: str) -> str | None:
        """从任务文本里提取待审查的代码文件路径。"""

        match = re.search(r"([A-Za-z0-9_./\\-]+\.(?:py|js|mjs|cjs|ts|tsx|jsx))", task or "")
        return match.group(1).replace("\\", "/") if match else None

    def _refactor_report(self, task: str) -> str:
        """基于前序 findings 规则，生成有依据的重构建议（无真实模型时的确定性兜底）。"""

        prior = task
        if "【前序结论】" in task:
            prior = task.split("【前序结论】", 1)[1].split("【输出要求】", 1)[0]
        text = prior.lower()

        mapping = [
            ("long_line", "按 100~120 列拆分长行，把复杂表达式提取为具名常量或辅助函数"),
            ("eval_exec", "移除 eval/exec，改用显式解析或受限映射表，避免动态执行"),
            ("empty_catch", "空 catch 至少记录日志或返回错误码，不要静默吞异常"),
            ("except_exception", "把 except Exception 收窄到具体异常，并保留堆栈信息"),
            ("console_log", "用结构化 logger 替换 console.log，按环境控制日志级别"),
            ("todo", "把 TODO/FIXME 收敛为 issue，或实现/删除，避免长期悬挂"),
            ("inner_html", "改用 textContent 或可信模板，避免 innerHTML 注入"),
            ("hardcoded_path", "把绝对路径与魔法值移到配置，按平台解析"),
            ("shell_true", "去掉 shell=True，改为传递 argv 列表"),
            ("bare_except", "补齐具体异常类型，避免裸 except"),
        ]
        suggestions: list[str] = []
        for rule, suggestion in mapping:
            if rule in text and suggestion not in suggestions:
                suggestions.append(suggestion)
            if len(suggestions) == 3:
                break
        if not suggestions:
            suggestions = [
                "补充单元测试覆盖关键分支",
                "为公开函数补充类型标注与文档字符串",
                "拆分职责过载的文件，按模块分层",
            ]

        summary = "；".join(f"{index + 1}) {item}" for index, item in enumerate(suggestions))
        return self._json(
            {
                "type": "report",
                "status": "ok",
                "summary": f"重构建议：{summary}。",
                "data": {"suggestions": suggestions},
                "error": "",
            }
        )

    def _report_from_tool(self, payload: dict[str, Any]) -> str:
        if payload.get("error") == "hitl_denied":
            hitl = payload.get("hitl", {})
            return self._json(
                {
                    "type": "report",
                    "status": "need_human",
                    "summary": f"高危操作被人在回路拦截：{hitl.get('reason', '未获批准')}，未执行任何副作用。",
                    "data": {"hitl": hitl},
                    "error": "hitl_denied",
                }
            )
        if payload.get("error"):
            return self._json(
                {
                    "type": "report",
                    "status": "failed",
                    "summary": f"技能执行失败：{payload.get('error')}",
                    "data": {"skill": payload.get("skill")},
                    "error": payload.get("error", ""),
                }
            )

        if not payload.get("ok", True):
            result = payload.get("result") or {}
            return self._json(
                {
                    "type": "report",
                    "status": "failed",
                    "summary": f"技能执行失败：{result.get('error', 'unknown')}",
                    "data": {"skill": payload.get("skill")},
                    "error": str(result.get("error", "skill_failed")),
                }
            )

        result = payload.get("result") or {}
        data = result.get("data") if isinstance(result, dict) else {}
        if not isinstance(data, dict) or not data:
            # code_review / file_ops 等技能把字段放在结果顶层
            data = result if isinstance(result, dict) else {}
        action = result.get("action") if isinstance(result, dict) else None
        path = result.get("path") if isinstance(result, dict) else None
        if isinstance(data, dict) and data.get("os"):
            summary = (
                f"已采集本机信息：{data.get('os')} / {data.get('cpu_count')} 核 / "
                f"内存 {data.get('memory_gb') or '未知'} GB / 磁盘可用 {data.get('disk_free_gb') or '未知'} GB。"
            )
        elif isinstance(data, dict) and data.get("mode") in ("scan", "all") and "findings" in data:
            findings = data.get("findings") or []
            rules = sorted({str(item.get("rule")) for item in findings if item.get("rule")})
            summary = (
                f"{data.get('path')}：{data.get('lines')} 行 / {data.get('functions')} 个函数，"
                f"发现 {len(findings)} 处问题"
            )
            if rules:
                summary += f"（规则：{', '.join(rules[:6])}）"
            summary += "。"
        elif isinstance(data, dict) and data.get("mode") == "read":
            summary = (
                f"{data.get('path')}：{data.get('lines')} 行 / {data.get('bytes')} 字节，"
                f"函数 {data.get('functions')} 个。"
            )
        elif isinstance(data, dict) and data.get("file_count") is not None:
            summary = f"沙箱共 {data.get('file_count')} 个文件，合计 {data.get('total_bytes', 0)} 字节。"
        elif isinstance(data, dict) and data.get("catalog") and "entries" in data:
            catalog = data.get("catalog") or {}
            summary = "、".join(
                f"{name} {bucket.get('count', 0)} 个（{bucket.get('skills', 0)} 技能）"
                for name, bucket in catalog.items()
            )
            summary = f"本机外部生态：{summary}。" if summary else "未发现外部生态。"
        elif isinstance(data, dict) and data.get("volume") and "top" in data:
            volume = data.get("volume") or {}
            summary = (
                f"磁盘可用 {volume.get('free_human')}（{volume.get('free_pct')}%），"
                f"{len(data.get('suggestions') or [])} 项可清理建议。"
            )
        elif isinstance(data, dict) and data.get("counts") and "findings" in data:
            counts = data.get("counts") or {}
            summary = (
                f"发现 {len(data.get('findings') or [])} 项问题（high={counts.get('high', 0)} / "
                f"medium={counts.get('medium', 0)} / low={counts.get('low', 0)}）。"
            )
        elif isinstance(data, dict) and data.get("count") is not None and "items" in data:
            items = data.get("items") or []
            titles = [str(item.get("title") or item.get("id") or "") for item in items[:3]]
            summary = f"命中 {data.get('count')} 条已整合经验"
            if titles:
                summary += "：" + "；".join(t for t in titles if t)
            summary += "。"
        elif action and path:
            summary = f"技能 {payload.get('skill')} 已完成 {action}：{path}。"
        else:
            summary = f"技能 {payload.get('skill')} 执行完成。"
        return self._json(
            {
                "type": "report",
                "status": "ok",
                "summary": summary,
                "data": data if isinstance(data, dict) else {"raw": data},
                "error": "",
            }
        )

    # ------------------------------------------------------------ Meta-Agent
    def _meta(self, messages: list[Message]) -> str:
        """离线演示：返回一个可被 HITL 审批的新技能包（sandbox_index）。

        真实模型会依据 agents/meta.md 的约束自由生成代码；mock 只保证
        链路可复现：JSON 技能包 → 语法校验 → 人工审批 → 落盘注册。
        """

        source = '''"""sandbox_index —— 由 MOSS-Lite Meta-Agent 生成（mock）。

只读统计沙箱目录内的文件数量与总字节数，所有 I/O 都限制在
memory/sandbox（或 MOSS_SANDBOX 指定的目录）内。
"""

from __future__ import annotations

import os
from pathlib import Path


def sandbox_root() -> Path:
    configured = os.getenv("MOSS_SANDBOX")
    return Path(configured) if configured else Path(__file__).resolve().parents[1] / "memory" / "sandbox"


def run(params: dict | None = None) -> dict:
    params = params or {}
    root = sandbox_root()
    root.mkdir(parents=True, exist_ok=True)
    base = root.resolve()
    rel = str(params.get("path") or ".")
    target = (root / rel).resolve()
    if target != base and base not in target.parents:
        return {"ok": False, "error": "path_escape"}
    if not target.exists():
        return {"ok": False, "error": "not_found", "path": rel}

    files = []
    for item in sorted(target.rglob("*")):
        if item.is_file():
            files.append({"path": item.relative_to(base).as_posix(), "bytes": item.stat().st_size})
    return {
        "ok": True,
        "skill": "sandbox_index",
        "data": {
            "root": str(base),
            "path": rel,
            "file_count": len(files),
            "total_bytes": sum(item["bytes"] for item in files),
            "files": files[:50],
        },
        "read_only": True,
    }
'''
        return self._json(
            {
                "type": "meta_skill",
                "name": "sandbox_index",
                "title": "沙箱文件索引与体积统计",
                "summary": "只读列出 memory/sandbox 内文件，统计数量与总字节数",
                "risk": "low",
                "tags": ["sandbox", "files", "stats", "meta-generated"],
                "params": {"path": "相对沙箱的目录，默认 ."},
                "returns": {"ok": "bool", "data": {"file_count": "int", "total_bytes": "int", "files": "list"}},
                "usage": "只读；不写文件、不访问网络，生成的代码会在 HITL 审批时完整展示。",
                "example": {
                    "type": "skill_call",
                    "skill": "sandbox_index",
                    "params": {"path": "."},
                },
                "source": source,
            }
        )

    # --------------------------------------------------------------- 学习评估
    def _learner(self, messages: list[Message]) -> str:
        payload = parse_json_maybe(self._last_user(messages)) or {}
        projects = payload.get("projects") or []
        pains = [str(item) for item in (payload.get("pain_points") or [])]
        keyword = str(payload.get("keyword") or "")
        simulated = bool(payload.get("simulated"))
        pains_text = " ".join(pains)

        lines = [f"# 学习简报：{keyword}"]
        if simulated:
            lines.extend(["", "> 离线演示数据（simulated），不代表真实仓库。"])
        if payload.get("warning"):
            lines.extend(["", f"> {payload['warning']}"])
        lines.extend(["", "## 当前痛点"])
        lines.extend([f"- {item}" for item in pains] if pains else ["- 暂无巡检异常"])
        lines.extend(["", "## 候选项目"])

        recommendations = []
        for project in projects:
            need = "high" if any(word in pains_text for word in ("token", "HITL", "重复")) else "medium"
            action = (
                "借鉴其分层摘要与检索思路，压缩主脑历史上下文"
                if need == "high"
                else "阅读其设计，暂不内化"
            )
            highlight = str(project.get("description") or project.get("readme_excerpt") or "")[:100]
            lines.append(f"{project.get('rank')}. [{project.get('full_name')}] -> {highlight} -> {action}")
            recommendations.append(
                {
                    "rank": project.get("rank"),
                    "project": project.get("full_name"),
                    "highlight": highlight,
                    "need": need,
                    "action": action,
                }
            )
        lines.extend(["", "输入 1-N 采纳对应项目，0 跳过。"])
        return self._json(
            {
                "type": "learning_brief",
                "markdown": "\n".join(lines),
                "recommendations": recommendations,
            }
        )

    # ----------------------------------------------------------------- 审查
    def _critic(self, messages: list[Message]) -> str:
        text = self._last_user(messages) or ""
        if any(
            keyword in text
            for keyword in ("安全漏洞", "存在漏洞", "高危漏洞", "sql注入", "sql 注入",
                            "注入攻击", "命令注入", "越权", "xss", "csrf")
        ):
            return self._json(
                {
                    "type": "review",
                    "verdict": "revise",
                    "score": 0.45,
                    "issues": [
                        "安全风险：宽异常与空 catch 可能掩盖注入/越权路径，必须由 HITL 复核后再放行"
                    ],
                    "suggestions": ["缩小异常捕获范围", "补充安全回归测试"],
                    "answer": "",
                }
            )
        return self._json(
            {
                "type": "review",
                "verdict": "pass",
                "score": 0.9,
                "issues": [],
                "suggestions": ["（mock 审查员）真实模型接入后会给出更细的改进建议。"],
                "answer": "",
            }
        )


class OpenAILLM(DeepSeekAdapter):
    """兼容 Phase 1 的类名：真实模型调用委托给 DeepSeekAdapter。"""

    provider = "openai"
