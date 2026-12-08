"""主动学习闭环（Phase 5+）。

流程：
    github_explorer 寻源 → 结合系统痛点生成学习简报（agents/learner.md）
    → 人类选择项目 → 写学习笔记（HITL）→ Meta-Agent 生成并注册新技能（HITL）
    → SkillRegistry.reload() 热加载，无需重启 dsh 插件。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.meta_agent import GeneratedSkill, inspect_system


class LearningError(RuntimeError):
    """学习流程失败（网络不可用且无离线数据、没有候选项目等）。"""


def _slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return (value or "project")[:30]


class LearningSession:
    def __init__(self, orchestrator: Any) -> None:
        self.orch = orchestrator
        self.store_dir = Path(orchestrator.root) / "memory" / "learning"
        self.latest_path = self.store_dir / "latest.json"

    # ------------------------------------------------------------------ 寻源
    def _fetch(self, keyword: str, offline: bool, limit: int) -> dict[str, Any]:
        params = {"keyword": keyword, "limit": limit, "offline": offline}
        result = self.orch.executor.execute({"skill": "github_explorer", "params": params})
        skill_result = result.get("result") or {}
        if result.get("ok") and skill_result.get("ok"):
            return skill_result

        # 线上失败时按配置回退到明确标注的离线演示数据
        allow_fallback = bool(
            ((self.orch.settings.get("learning") or {}).get("offline_fallback", True))
        )
        if offline or not allow_fallback:
            raise LearningError(
                f"GitHub 寻源失败：{skill_result.get('error') or result.get('error') or 'unknown'}"
            )
        fallback = self.orch.executor.execute(
            {"skill": "github_explorer", "params": {**params, "offline": True}}
        )
        fallback_result = fallback.get("result") or {}
        if not (fallback.get("ok") and fallback_result.get("ok")):
            raise LearningError("GitHub 寻源失败，且离线演示数据不可用")
        fallback_result["warning"] = "网络不可用，本次使用明确标注的离线演示数据"
        return fallback_result

    def _pain_points(self) -> list[str]:
        try:
            report = inspect_system(
                self.orch.memory,
                self.orch.hitl.audit_path,
                window=5,
                code_root=self.orch.root,
            )
        except Exception:
            return []
        points: list[str] = []
        for finding in report.get("findings") or []:
            title = str(finding.get("title") or "").strip()
            if title:
                points.append(title[:160])
        return points[:5]

    # ------------------------------------------------------------------ 简报
    def brief(self, keyword: str, *, offline: bool = False, limit: int = 5) -> dict[str, Any]:
        keyword = (keyword or "").strip()
        if not keyword:
            raise LearningError("学习关键词不能为空")

        fetched = self._fetch(keyword, offline, limit)
        projects = list(fetched.get("items") or [])[:limit]
        if not projects:
            raise LearningError("没有搜索到候选项目")

        pains = self._pain_points()
        payload = {
            "keyword": keyword,
            "projects": projects,
            "pain_points": pains,
            "source": fetched.get("source"),
            "simulated": bool(fetched.get("simulated")),
            "warning": fetched.get("warning"),
        }
        llm_payload = self._llm_payload(payload)
        reply = self.orch.bus.call_agent(
            agent="learner",
            agent_prompt=self.orch.agent_prompts["learner"],
            task=json.dumps(llm_payload, ensure_ascii=False),
            complexity=0.5,
            provider=self.orch.provider,
        )
        parsed = reply.parsed or {}

        markdown = str(parsed.get("markdown") or "").strip()
        recommendations = parsed.get("recommendations")
        if not isinstance(recommendations, list) or not recommendations:
            recommendations = self._fallback_recommendations(projects, pains)
            # 推荐缺失说明模型输出不可用：markdown 一并回退，避免"空候选"的伪简报
            markdown = self._fallback_markdown(keyword, projects, pains, fetched)
        if not markdown:
            markdown = self._fallback_markdown(keyword, projects, pains, fetched)

        session = {
            "session_id": datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"),
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "keyword": keyword,
            "source": fetched.get("source"),
            "simulated": bool(fetched.get("simulated")),
            "warning": fetched.get("warning"),
            "pain_points": pains,
            "projects": projects,
            "recommendations": recommendations,
            "markdown": markdown,
        }
        self._save(session)
        return session

    @staticmethod
    def _llm_payload(payload: dict[str, Any], *, readme_chars: int = 600, max_bytes: int = 12000) -> dict[str, Any]:
        """把 session 精简成可安全序列化的 LLM 输入（不做字符串截断，避免 JSON 断句）。"""
        projects = []
        for item in payload.get("projects") or []:
            projects.append(
                {
                    "rank": item.get("rank"),
                    "full_name": item.get("full_name"),
                    "stars": item.get("stars"),
                    "description": str(item.get("description") or "")[:300],
                    "language": item.get("language"),
                    "topics": list(item.get("topics") or [])[:8],
                    "simulated": bool(item.get("simulated")),
                    "readme_excerpt": str(item.get("readme_excerpt") or "")[:readme_chars],
                }
            )
        compact = {
            "keyword": payload.get("keyword"),
            "projects": projects,
            "pain_points": list(payload.get("pain_points") or [])[:5],
            "source": payload.get("source"),
            "simulated": bool(payload.get("simulated")),
            "warning": payload.get("warning"),
        }
        text = json.dumps(compact, ensure_ascii=False)
        if len(text.encode("utf-8")) > max_bytes:
            for item in compact["projects"]:
                item["readme_excerpt"] = ""
            text = json.dumps(compact, ensure_ascii=False)
        return compact

    def _save(self, session: dict[str, Any]) -> None:
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self.latest_path.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def _fallback_recommendations(projects: list[dict], pains: list[str]) -> list[dict[str, Any]]:
        pains_text = " ".join(pains)
        result = []
        for project in projects:
            text = f"{project.get('description', '')} {project.get('readme_excerpt', '')}"
            need = "high" if any(word in pains_text for word in ("token", "HITL", "重复")) else "medium"
            result.append(
                {
                    "rank": project.get("rank"),
                    "project": project.get("full_name"),
                    "highlight": str(project.get("description") or project.get("readme_excerpt") or "")[:120],
                    "need": need,
                    "action": "借鉴其分层摘要与检索思路，压缩主脑历史上下文" if need == "high" else "阅读其设计，暂不内化",
                }
            )
        return result

    @staticmethod
    def _fallback_markdown(
        keyword: str, projects: list[dict], pains: list[str], fetched: dict[str, Any]
    ) -> str:
        lines = [f"# 学习简报：{keyword}"]
        if fetched.get("simulated"):
            lines.append("")
            lines.append("> 离线演示数据（simulated），不代表真实仓库。")
        lines.append("")
        lines.append("## 当前痛点")
        lines.extend(f"- {item}" for item in pains) if pains else lines.append("- 暂无巡检异常")
        lines.append("")
        lines.append("## 候选项目")
        for project in projects:
            highlight = str(project.get("description") or project.get("readme_excerpt") or "")[:120]
            actions = LearningSession._fallback_recommendations(projects, pains)
            action = next(
                (item["action"] for item in actions if item["rank"] == project.get("rank")), "暂不借鉴"
            )
            lines.append(f"{project.get('rank')}. [{project.get('full_name')}] -> {highlight} -> {action}")
        lines.append("")
        lines.append("输入 1-N 采纳对应项目，0 跳过。")
        return "\n".join(lines)

    # ------------------------------------------------------------------ 吸收
    def _load(self) -> dict[str, Any]:
        if not self.latest_path.exists():
            raise LearningError("没有可用的学习简报，请先运行学习任务")
        try:
            data = json.loads(self.latest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise LearningError(f"学习简报损坏：{exc}") from exc
        if not isinstance(data, dict):
            raise LearningError("学习简报格式不正确")
        return data

    def absorb(self, rank: int) -> dict[str, Any]:
        session = self._load()
        projects = session.get("projects") or []
        project = next((item for item in projects if int(item.get("rank", 0)) == int(rank)), None)
        if project is None:
            raise LearningError(f"没有第 {rank} 个候选项目")

        slug = _slug(str(project.get("full_name") or ""))
        recommendation = next(
            (
                item
                for item in (session.get("recommendations") or [])
                if int(item.get("rank", 0)) == int(rank)
            ),
            {},
        )
        skill = self._build_skill(project, session, slug, recommendation)

        rule_path = Path(self.orch.root) / "agents" / "learned" / f"{slug}.md"
        rule_body = self._rule_markdown(session, project, recommendation, skill.name)
        decision = self.orch.hitl.require(
            "learn.write_rule", {"path": str(rule_path), "project": project.get("full_name")}
        )
        if not decision.approved:
            return {
                "ok": False,
                "error": "hitl_denied",
                "stage": "rule",
                "reason": decision.reason,
            }

        rule_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = rule_path.with_suffix(".md.tmp")
        tmp.write_text(rule_body, encoding="utf-8")
        tmp.replace(rule_path)

        # 幂等：同一项目重复吸收时技能已在注册表里，直接复用，不重复写盘/报错
        if self.orch.registry.has(skill.name):
            self.orch.registry.reload()
            return {
                "ok": True,
                "project": project.get("full_name"),
                "rule": str(rule_path),
                "skill": skill.name,
                "registered": True,
                "already": True,
                "path": str(Path(self.orch.root) / "skills" / f"{skill.name}.py"),
                "reason": "技能已存在，幂等跳过（规则已刷新）",
                "hot_reload": "SkillRegistry.reload() 已执行，无需重启 dsh 插件",
            }

        result = self.orch.meta.install_skill(skill)
        if result.registered:
            self.orch.registry.reload()

        return {
            "ok": bool(result.registered),
            "project": project.get("full_name"),
            "rule": str(rule_path),
            "skill": result.skill,
            "registered": bool(result.registered),
            "already": False,
            "path": result.path,
            "reason": result.reason,
            "hot_reload": "SkillRegistry.reload() 已执行，无需重启 dsh 插件",
        }

    @staticmethod
    def _rule_markdown(
        session: dict[str, Any],
        project: dict[str, Any],
        recommendation: dict[str, Any],
        skill_name: str,
    ) -> str:
        return (
            f"# 学习笔记：{project.get('full_name')}\n\n"
            f"- 学习关键词：{session.get('keyword')}\n"
            f"- 来源：{project.get('url')}"
            f"{'（离线演示数据）' if project.get('simulated') else ''}\n"
            f"- Stars：{project.get('stars')}\n"
            f"- 核心亮点：{recommendation.get('highlight') or project.get('description') or ''}\n"
            f"- 借鉴方案：{recommendation.get('action') or '借鉴其设计思路'}\n"
            f"- 内化技能：`{skill_name}`（已注册，可热加载）\n"
        )

    @staticmethod
    def _build_skill(
        project: dict[str, Any],
        session: dict[str, Any],
        slug: str,
        recommendation: dict[str, Any],
    ) -> GeneratedSkill:
        name = f"learn_{slug}"[:40].rstrip("_")
        full_name = str(project.get("full_name") or "unknown")
        source = f'''"""{{name}} —— 由 MOSS-Lite 学习闭环生成。

从 memory/learning/latest.json 读取 {full_name!r} 的简报摘要（只读）。
"""

from __future__ import annotations

import json
from pathlib import Path

PROJECT = {full_name!r}


def run(params: dict | None = None) -> dict:
    root = Path(__file__).resolve().parents[1]
    path = root / "memory" / "learning" / "latest.json"
    if not path.exists():
        return {{"ok": False, "error": "no_briefing"}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {{"ok": False, "error": "bad_briefing", "detail": str(exc)}}
    for item in data.get("projects") or []:
        if item.get("full_name") == PROJECT:
            return {{
                "ok": True,
                "skill": "{name}",
                "data": {{
                    "project": PROJECT,
                    "stars": item.get("stars"),
                    "highlight": str(item.get("readme_excerpt") or item.get("description") or "")[:400],
                    "simulated": bool(item.get("simulated")),
                }},
                "read_only": True,
            }}
    return {{"ok": False, "error": "project_not_in_briefing"}}
'''.replace("{name}", name)
        return GeneratedSkill(
            name=name,
            title=f"学习摘要：{full_name}"[:60],
            summary=f"读取学习简报中 {full_name} 的摘要（只读，无需网络）",
            source=source,
            risk="low",
            tags=["learning", "meta", "readonly"],
            params={},
            returns={"ok": "bool", "data": {"project": "string", "highlight": "string"}},
            usage="吸收某个 GitHub 项目后生成；只读本地简报，不访问网络。",
            example={"type": "skill_call", "skill": name, "params": {}},
        )
