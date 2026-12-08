"""技能目录（Skill Registry）：两级加载的核心。

- 一级（廉价）：`catalog_text()` 只给「名字 + 一句话说明」，常驻系统 Prompt。
- 二级（按需）：`detail_text(name)` 返回完整调用协议，只有 Agent 输出
  `[Load_Skill: name]` 后才注入下一次请求。

这样初始上下文里永远不会出现全部工具签名。
"""

from __future__ import annotations

import re

import json
from pathlib import Path
from typing import Any


class SkillNotFound(KeyError):
    """请求的技能不在目录中。"""


class SkillRegistry:
    def __init__(self, path: str | Path = "skills/skill_registry.json") -> None:
        self.path = Path(path)
        self._skills: dict[str, dict[str, Any]] = {}
        self.reload()

    def reload(self) -> "SkillRegistry":
        """重新读取目录文件（Meta-Agent 注册新技能后需要热更新）。"""

        raw = json.loads(self.path.read_text(encoding="utf-8"))
        skills: dict[str, dict[str, Any]] = {}
        for item in raw.get("skills", []):
            name = item.get("name")
            if not name:
                raise ValueError(f"skill_registry.json 中存在缺少 name 的条目：{item!r}")
            skills[name] = item
        if not skills:
            raise ValueError(f"技能目录为空：{self.path}")
        self._skills = skills
        return self

    # ------------------------------------------------------------------ 查询
    def names(self) -> list[str]:
        return list(self._skills)

    def has(self, name: str) -> bool:
        return name in self._skills

    def get(self, name: str) -> dict[str, Any]:
        if name not in self._skills:
            raise SkillNotFound(name)
        return self._skills[name]

    load_skill_detail = get

    def search_skill(self, keyword: str, top_k: int = 3) -> list[dict[str, Any]]:
        """按关键词检索技能（名字/标题/summary/tags 加权打分）。"""

        query = (keyword or "").strip().lower()
        if not query:
            return []
        tokens = [t for t in query.replace("，", " ").replace(",", " ").split() if t]
        # 中文没有空格：补 2-gram，否则“获取本地系统信息”这类整句检索恒为 0 命中
        for run in re.findall(r"[\u4e00-\u9fff]+", query):
            if len(run) == 1:
                tokens.append(run)
            else:
                tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
        tokens = list(dict.fromkeys(tokens))

        scored: list[tuple[float, dict[str, Any]]] = []
        for skill in self._skills.values():
            name = str(skill.get("name", "")).lower()
            title = str(skill.get("title", "")).lower()
            summary = str(skill.get("summary", "")).lower()
            tags = " ".join(str(t) for t in skill.get("tags", [])).lower()

            score = 0.0
            if query in name:
                score += 5.0
            if query in title:
                score += 3.0
            if query in summary:
                score += 2.0
            for token in tokens:
                if token in name:
                    score += 2.5
                if token in title:
                    score += 1.5
                if token in tags:
                    score += 1.0
                if token in summary:
                    score += 0.8
            if score > 0:
                scored.append((score, skill))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [
            {
                "name": skill["name"],
                "title": skill.get("title", ""),
                "summary": skill.get("summary", ""),
                "risk": skill.get("risk", "low"),
                "score": round(score, 2),
            }
            for score, skill in scored[: max(1, top_k)]
        ]

    # ------------------------------------------------------------------ 渲染
    def catalog_text(self) -> str:
        # token 优化：title 与 summary 在注册表里高度重叠（title 是 summary 的前缀式改写），
        # 目录阶段两者都发属于重复；这里只发 summary，title 留给详情包（按需加载时才给）。
        lines = [
            "[技能目录] 下面只有技能名与一句话说明。需要完整调用协议时，"
            "在回复中单独输出 `[Load_Skill: <技能名>]`，系统会把详情包追加给你。"
        ]
        for skill in self._skills.values():
            summary = str(skill.get("summary") or skill.get("title") or "").strip()
            lines.append(f"- {skill['name']}: {summary}")
        return "\n".join(lines)

    def detail_text(self, name: str) -> str:
        skill = self.get(name)
        lines = [
            f"[SKILL_PACKAGE] skill: {skill['name']}",
            f"title: {skill.get('title', '')}",
            f"risk: {skill.get('risk', 'low')}",
            f"module: {skill.get('module', '')} (entry: {skill.get('entry', 'run')})",
            f"summary: {skill.get('summary', '')}",
        ]
        if skill.get("params"):
            lines.append("params: " + json.dumps(skill["params"], ensure_ascii=False))
        if skill.get("returns"):
            lines.append("returns: " + json.dumps(skill["returns"], ensure_ascii=False))
        if skill.get("usage"):
            lines.append("usage: " + str(skill["usage"]))
        if skill.get("example"):
            lines.append("example: " + json.dumps(skill["example"], ensure_ascii=False))
        lines.append(
            '调用协议: 只输出 JSON，例如 {"type":"skill_call","skill":"%s","params":{...}}；'
            "禁止输出裸 Python 代码或直接操作宿主文件系统。" % skill["name"]
        )
        return "\n".join(lines)

    # ------------------------------------------------------------------ 统计
    def estimate_tokens_saved(self) -> int:
        """两级加载相对「全量注入」节省的粗略 token 数（按 2.5 字符/token 估）。"""

        full = sum(len(self.detail_text(n)) for n in self._skills)
        return max(0, int((full - len(self.catalog_text())) / 2.5))
