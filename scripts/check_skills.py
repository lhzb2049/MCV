"""技能包自检：frontmatter、命名、体积、占位符、文档页（可选）。

为什么单独一个脚本：技能是「注入到模型上下文里的代码」，改错的代价不是崩溃而是
悄悄变坏——description 写歪 → 自动触发不生效；体积膨胀 → 每轮都付 token；名字和
目录不一致 → 引用它的 playbook 找不到它。这些都能机器判，不该靠人记得看。

设计约束：
- 只读，不改任何文件；技能目录不存在时**跳过并返回 0**（CI 没有 DSH 也应当绿）；
- 零第三方依赖；默认目录跟随 `$DSH_HOME/skills`，可用 `MOSS_SKILLS_DIR` 覆盖。
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import sys
from pathlib import Path

FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n", re.S)
NAME_RE = re.compile(r"^name:\s*(.+?)\s*$", re.M)
DESC_RE = re.compile(r"^description:\s*(.+?)\s*$", re.M)
KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

DEFAULT_MAX_BYTES = 16 * 1024
MIN_DESCRIPTION = 20
PLACEHOLDERS = ("TODO", "FIXME", "TBD", "<placeholder>", "填写这里", "待填")


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def default_skills_dir() -> Path:
    override = os.environ.get("MOSS_SKILLS_DIR")
    if override:
        return Path(override)
    dsh_home = os.environ.get("DSH_HOME")
    if dsh_home:
        return Path(dsh_home) / "skills"
    return Path.home() / ".dsh" / "skills"


def check_skill(skill_dir: Path, max_bytes: int) -> list[str]:
    problems: list[str] = []
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return ["缺少 SKILL.md"]

    raw = skill_md.read_text(encoding="utf-8", errors="replace")
    size = len(raw.encode("utf-8"))
    if size > max_bytes:
        problems.append(f"SKILL.md 过大：{size} > {max_bytes} 字节（每轮都付 token）")

    match = FRONTMATTER_RE.match(raw)
    if not match:
        problems.append("缺少 YAML frontmatter（--- ... ---）")
        return problems

    front = match.group(1)
    name = NAME_RE.search(front)
    desc = DESC_RE.search(front)
    if not name:
        problems.append("frontmatter 缺 name")
    else:
        value = name.group(1).strip().strip('"').strip("'")
        if value != skill_dir.name:
            problems.append(f"name({value!r}) 与目录名({skill_dir.name!r}) 不一致")
        if not KEBAB_RE.match(value):
            problems.append(f"name({value!r}) 不是 kebab-case")
    if not desc:
        problems.append("frontmatter 缺 description")
    else:
        body = desc.group(1).strip().strip('"').strip("'")
        if len(body) < MIN_DESCRIPTION:
            problems.append(f"description 过短（{len(body)} < {MIN_DESCRIPTION} 字符），自动触发会不稳")
        if not re.search(r"[\u4e00-\u9fff]|[A-Za-z]", body):
            problems.append("description 不含可读文本")

    for token in PLACEHOLDERS:
        if token in raw:
            problems.append(f"含未完成占位符：{token}")
    return problems


REPO_SKILL_FIELDS = ("name", "title", "summary", "tags", "risk", "module", "entry", "params", "example")
REPO_SKILL_NONEMPTY = ("name", "title", "summary", "tags", "risk", "module", "entry", "example")
REPO_SKILL_RISKS = ("low", "medium", "high", "critical")


def check_repo_skills(repo_root: Path) -> tuple[int, list[str]]:
    """MOSS 仓库技能自检：skill_registry.json ↔ skills/*.py ↔ import ↔ 可调用入口 ↔ 字段。"""

    registry = repo_root / "skills" / "skill_registry.json"
    if not registry.is_file():
        return 0, []
    try:
        data = json.loads(registry.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return 0, [f"skill_registry.json 解析失败：{exc}"]
    items = data.get("skills") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return 0, ["skill_registry.json 缺少 skills 列表"]

    problems: list[str] = []
    names: set[str] = set()
    root_str = str(repo_root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    for item in items:
        if not isinstance(item, dict):
            problems.append("skills 条目不是对象")
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            problems.append("条目缺 name")
            continue
        names.add(name)
        missing = [field for field in REPO_SKILL_FIELDS if field not in item]
        empty = [field for field in REPO_SKILL_NONEMPTY if item.get(field) in (None, "", [], {})]
        if missing or empty:
            problems.append(f"{name}: 缺字段/空字段 {sorted(set(missing + empty))}")
        if item.get("module") != f"skills.{name}":
            problems.append(f"{name}: module={item.get('module')!r}，应为 'skills.{name}'")
        if item.get("risk") not in REPO_SKILL_RISKS:
            problems.append(f"{name}: risk={item.get('risk')!r} 不在 {REPO_SKILL_RISKS}")
        if not (repo_root / "skills" / f"{name}.py").is_file():
            problems.append(f"{name}: 缺文件 skills/{name}.py")
            continue
        try:
            module = importlib.import_module(f"skills.{name}")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{name}: import 失败 {type(exc).__name__}: {exc}")
            continue
        entry = str(item.get("entry") or "run")
        if not callable(getattr(module, entry, None)):
            problems.append(f"{name}: 入口 {entry} 不可调用")

    files = {p.stem for p in (repo_root / "skills").glob("*.py") if p.name != "__init__.py"}
    for name in sorted(names - files):
        problems.append(f"{name}: 注册表有条目但缺文件")
    for name in sorted(files - names):
        problems.append(f"{name}: 文件存在但未注册（skill_registry.json）")
    return len(names), problems


def main() -> int:
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="技能包自检（只读）")
    parser.add_argument("--dir", default=str(default_skills_dir()), help="技能目录（默认 $DSH_HOME/skills）")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument("--strict", action="store_true", help="技能目录不存在时也算失败")
    parser.add_argument("--repo", default=".", help="MOSS 仓库根（含 skills/skill_registry.json 时顺带自检）")
    args = parser.parse_args()

    failures = 0
    skills_dir = Path(args.dir)
    if not skills_dir.is_dir():
        message = f"技能目录不存在，跳过技能自检：{skills_dir}"
        if args.strict:
            print(f"FAIL: {message}", file=sys.stderr)
            failures += 1
        else:
            print(f"跳过：{message}")
    else:
        dirs = sorted(p for p in skills_dir.iterdir() if p.is_dir())
        skill_failures = 0
        for skill_dir in dirs:
            problems = check_skill(skill_dir, args.max_bytes)
            if problems:
                skill_failures += 1
                print(f"FAIL {skill_dir.name}")
                for problem in problems:
                    print(f"  - {problem}")
        if skill_failures:
            failures += skill_failures
            print(f"\n技能自检：{skill_failures}/{len(dirs)} 个不合格")
        else:
            print(f"技能自检通过（{len(dirs)} 个技能：frontmatter / 命名 / 体积 / 占位符）")

    total, repo_problems = check_repo_skills(Path(args.repo))
    if repo_problems:
        failures += 1
        for problem in repo_problems:
            print(f"REPO-SKILL FAIL: {problem}")
    elif total:
        print(f"仓库技能自检通过（{total} 个：注册表/文件/import/入口/字段）")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
