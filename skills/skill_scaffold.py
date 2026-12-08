"""skill_scaffold 技能：生成新技能的脚手架（借鉴本机 skill-creator 的组织方式）。

只做两件事：**预览**（默认，不落盘）与**写入**（`action="write"`，经 HITL 拦截）。
写入内容包括 `skills/<name>.py` 骨架与 `skills/skill_registry.json` 条目，
可选返回测试桩片段供人工粘贴。

参数：
    name         技能名（小写字母开头，[a-z0-9_]{3,32}）
    description  一句话用途（必填，会进 registry summary 与模块 docstring）
    tags         标签，列表或逗号分隔字符串
    risk         low | medium | high（默认 low）
    action       preview（默认）| write
    force        为 true 时允许覆盖已存在文件（默认 false）
    root         目标仓库根目录（默认本仓库，测试用）

HITL：`action="write"` 对应 `skill_scaffold.write`，在 agents/HITL_RULES.md 中登记为 medium。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,31}$")
RISKS = {"low", "medium", "high"}


def _template_module(name: str, description: str) -> str:
    return f'''"""{name} 技能：{description}。

由 skill_scaffold 生成：请补充参数校验、真实实现、边界说明与测试后再投入使用。
只读技能请保留 read_only=True；有副作用的技能必须登记 HITL 规则。
"""

from __future__ import annotations

from typing import Any


def run(params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {{}}
    return {{
        "ok": True,
        "skill": "{name}",
        "echo": params,
        "message": "骨架：尚未实现具体逻辑",
        "read_only": True,
    }}
'''


def _template_registry(name: str, description: str, tags: list[str], risk: str) -> dict[str, Any]:
    return {
        "name": name,
        "title": description[:40],
        "summary": description,
        "tags": tags or ["scaffold"],
        "risk": risk,
        "module": f"skills.{name}",
        "entry": "run",
        "params": {"example": "按需补充参数说明"},
        "returns": {"ok": "bool"},
        "usage": "由 skill_scaffold 生成；补充实现与测试后再对外使用。",
        "example": {"type": "skill_call", "skill": name, "params": {}},
    }


def _template_test(name: str) -> str:
    camel = "".join(part.capitalize() for part in name.split("_"))
    return f'''class Test{camel}Skill(unittest.TestCase):
    def test_run_placeholder(self) -> None:
        from skills import {name}

        result = {name}.run({{}})
        self.assertTrue(result["ok"], result)
'''


def _normalize_tags(raw: Any) -> list[str]:
    if isinstance(raw, str):
        return [item.strip() for item in raw.split(",") if item.strip()]
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    return []


def run(params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    root = Path(str(params.get("root") or ROOT)).resolve()
    try:
        root.relative_to(ROOT)
    except ValueError:
        return {
            "ok": False,
            "error": "bad_root",
            "detail": "只允许在本仓库内生成技能（root 必须是仓库子目录）",
        }
    name = str(params.get("name") or "").strip()
    description = str(params.get("description") or "").strip()
    action = str(params.get("action") or "preview").strip().lower()
    risk = str(params.get("risk") or "low").strip().lower()
    force = bool(params.get("force", False))

    if not NAME_RE.match(name):
        return {"ok": False, "error": "bad_name", "detail": "技能名需匹配 [a-z][a-z0-9_]{2,31}"}
    if not description:
        return {"ok": False, "error": "bad_description", "detail": "description 不能为空"}
    if risk not in RISKS:
        return {"ok": False, "error": "bad_risk", "detail": f"risk 只能是 {sorted(RISKS)}"}
    if action not in {"preview", "write"}:
        return {"ok": False, "error": "bad_action", "detail": "action 只能是 preview / write"}

    skills_dir = root / "skills"
    registry_path = skills_dir / "skill_registry.json"
    module_path = skills_dir / f"{name}.py"
    if not registry_path.exists():
        return {"ok": False, "error": "no_registry", "detail": f"找不到 {registry_path}"}

    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": "bad_registry", "detail": str(exc)}

    existing = {item.get("name") for item in registry.get("skills") or []}
    if name in existing and not force:
        return {
            "ok": False,
            "error": "already_exists",
            "detail": f"技能 {name!r} 已在注册表中；确认要覆盖时传 force=true",
        }
    if module_path.exists() and not force:
        return {
            "ok": False,
            "error": "file_exists",
            "detail": f"{module_path} 已存在；确认要覆盖时传 force=true",
        }

    tags = _normalize_tags(params.get("tags"))
    # 防止 description 里的三引号/反斜杠破坏生成模块的 docstring
    safe_description = description.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    module_source = _template_module(name, safe_description)
    try:
        compile(module_source, str(module_path), "exec")
    except SyntaxError as exc:
        return {"ok": False, "error": "bad_template", "detail": f"生成的模块无法编译：{exc}"}
    registry_entry = _template_registry(name, description, tags, risk)
    test_stub = _template_test(name)

    artifact = {
        "module": {"path": str(module_path), "content": module_source},
        "registry_entry": registry_entry,
        "test_stub": test_stub,
        "registry_path": str(registry_path),
    }

    if action == "preview":
        return {
            "ok": True,
            "action": "preview",
            "name": name,
            "artifact": artifact,
            "written": [],
            "note": "预览不落盘；确认后传 action=write（会先过 HITL skill_scaffold.write）。",
        }

    try:
        skills_dir.mkdir(parents=True, exist_ok=True)
        tmp = module_path.with_suffix(".py.tmp")
        tmp.write_text(module_source, encoding="utf-8")
        tmp.replace(module_path)

        skills = [item for item in registry.get("skills") or [] if item.get("name") != name]
        skills.append(registry_entry)
        registry["skills"] = skills
        registry_tmp = registry_path.with_suffix(".json.tmp")
        registry_tmp.write_text(
            json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        registry_tmp.replace(registry_path)
    except OSError as exc:
        return {"ok": False, "error": "write_failed", "detail": str(exc)}

    return {
        "ok": True,
        "action": "write",
        "name": name,
        "written": [str(module_path), str(registry_path)],
        "artifact": artifact,
        "note": "已写入骨架并登记；记得补实现、测试，并在需要时加 HITL 规则。",
    }
