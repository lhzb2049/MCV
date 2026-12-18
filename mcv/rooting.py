"""根目录解析：把「代码根（mcv 包所在）」与「数据根（工作区）」显式分开。

旧行为只有一种根：``--root`` 或当前目录。于是有两个坑：

1. 在工作区目录里执行 ``python -m mcv`` 会因为 ``mcv`` 包不在 cwd 而报 No module named mcv；
2. dsh 插件把「已安装插件目录的上一级」当工作区根，clone 位置一嵌套就读错黑板。

本模块给出确定规则（优先级从高到低）：

1. ``--root <path>``：显式数据根；
2. 环境变量 ``MCV_ROOT``；
3. 从当前目录向上查找最近的 ``.mcv-root`` 标记文件，所在目录即数据根；
4. 回退当前目录（保持向后兼容）。

``.mcv-root`` 是 JSON 标记，记录 project / code_root / 版本 / 创建时间。
``init`` 会创建它，并在工作区内生成 ``mcv.cmd`` / ``bin/mcv`` 启动器，
让「在工作区目录里直接跑 mcv」不再依赖 cwd 恰好是代码根。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

ROOT_MARKER_NAME = ".mcv-root"
ROOT_ENV_VAR = "MCV_ROOT"
CODE_ROOT_ENV_VAR = "MCV_CODE_ROOT"
LAUNCHER_CMD_NAME = "mcv.cmd"
LAUNCHER_POSIX_REL = "bin/mcv"
MARKER_VERSION = "1.0.0"


def code_root() -> Path:
    """mcv 包所在仓库根（代码根）：import 本包即可定位，不依赖 cwd。"""

    return Path(__file__).resolve().parents[1]


def marker_path(root: str | Path) -> Path:
    return Path(root) / ROOT_MARKER_NAME


def read_marker(root: str | Path) -> dict | None:
    """读取 ``.mcv-root``；不存在或损坏时返回 None（不抛异常）。"""

    path = marker_path(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def relative_code_root(root: str | Path, code_root_path: str | Path) -> str:
    """尽量用相对路径记录代码根，目录整体搬家后仍然有效；跨盘则退回绝对路径。"""

    root_path = Path(root).resolve()
    code_path = Path(code_root_path).resolve()
    try:
        rel = os.path.relpath(code_path, root_path)
    except ValueError:
        return str(code_path)
    return rel.replace("\\", "/")


def write_marker(root: str | Path, *, project: str = "", code_root_path: str | Path | None = None) -> dict:
    """写 ``.mcv-root`` 标记（原子替换）；返回写入的负载。"""

    root_path = Path(root).resolve()
    root_path.mkdir(parents=True, exist_ok=True)
    code_path = Path(code_root_path).resolve() if code_root_path else code_root()
    payload = {
        "mcv_version": MARKER_VERSION,
        "project": project or root_path.name,
        "code_root": relative_code_root(root_path, code_path),
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    path = marker_path(root_path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return payload


def find_marker_root(start: str | Path) -> Path | None:
    """从 start 向上查找最近的 ``.mcv-root``；找不到返回 None。"""

    current = Path(start).resolve()
    if current.is_file():
        current = current.parent
    for candidate in [current, *current.parents]:
        if marker_path(candidate).is_file():
            return candidate
    return None


def resolve_data_root(explicit: str | Path | None = None, start: str | Path | None = None) -> Path:
    """解析数据根（工作区）。显式 > 环境变量 > 标记文件 > 当前目录。"""

    if explicit:
        return Path(explicit).resolve()
    env_value = os.environ.get(ROOT_ENV_VAR, "").strip()
    if env_value:
        return Path(env_value).resolve()
    base = Path(start) if start is not None else Path.cwd()
    marked = find_marker_root(base)
    if marked is not None:
        return marked
    return Path(base).resolve()


def _launcher_body(root_path: Path, code_path: Path) -> tuple[str, str]:
    cmd_lines = [
        "@echo off",
        'cd /d "{0}"'.format(code_path),
        'python -m mcv --root "{0}" %*'.format(root_path),
        "",
    ]
    posix_lines = [
        "#!/usr/bin/env bash",
        "# MCV 启动器：代码根与数据根分离，任意目录可调用。",
        "set -euo pipefail",
        'cd "{0}"'.format(code_path),
        'exec python -m mcv --root "{0}" "$@"'.format(root_path),
        "",
    ]
    return "\n".join(cmd_lines), "\n".join(posix_lines)


def write_launchers(root: str | Path, code_root_path: str | Path | None = None) -> list[str]:
    """在工作区生成 mcv.cmd / bin/mcv 启动器；已存在则不覆盖。返回新建相对路径。"""

    root_path = Path(root).resolve()
    code_path = Path(code_root_path).resolve() if code_root_path else code_root()
    cmd_text, posix_text = _launcher_body(root_path, code_path)
    created: list[str] = []
    cmd_path = root_path / LAUNCHER_CMD_NAME
    if not cmd_path.exists():
        cmd_path.write_text(cmd_text, encoding="utf-8")
        created.append(LAUNCHER_CMD_NAME)
    posix_path = root_path / LAUNCHER_POSIX_REL
    if not posix_path.exists():
        posix_path.parent.mkdir(parents=True, exist_ok=True)
        posix_path.write_text(posix_text, encoding="utf-8")
        try:
            posix_path.chmod(0o755)
        except OSError:
            pass
        created.append(LAUNCHER_POSIX_REL)
    return created


def _marker_store_dir() -> Path:
    """彩蛋幂等标记目录（按用户隔离的系统临时目录，不污染工作区与仓库）。"""

    base = os.environ.get("MCV_EGG_QUEUE_DIR", "").strip()
    if base:
        root = Path(base)
    else:
        user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
        root = Path(tempfile.gettempdir()) / ("mcv-celebrated-" + user)
    return root / "markers"


def celebration_marker_path(root: str | Path) -> Path:
    """某个工作区的彩蛋幂等标记文件（按 root 绝对路径散列命名）。"""

    digest = hashlib.sha1(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:16]
    return _marker_store_dir() / (digest + ".json")


__all__ = [
    "CODE_ROOT_ENV_VAR",
    "LAUNCHER_CMD_NAME",
    "LAUNCHER_POSIX_REL",
    "ROOT_ENV_VAR",
    "ROOT_MARKER_NAME",
    "celebration_marker_path",
    "code_root",
    "find_marker_root",
    "marker_path",
    "read_marker",
    "relative_code_root",
    "resolve_data_root",
    "write_launchers",
    "write_marker",
]
