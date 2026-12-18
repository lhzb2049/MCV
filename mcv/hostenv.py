"""宿主环境探测：判断当前是不是 DSH 宿主，并给出插件安装建议。

插件是**可选件**：宿主不是 DSH（Cursor / Claude Code / Codex / MiniMax Code 等）时，
MCV 的 CLI + 黑板 + 门禁闭环完全够用，不需要插件。宿主是 DSH 时再装。

CLI 只能看到进程环境，看不到宿主的工具表，所以分工是：

* **agent** 能看到工具表，能判断宿主是不是 DSH → 用 ``--host dsh`` 显式声明；
* **CLI** 按可观测标记推断（DSH_* 环境变量 / dsh 可执行文件 / dsh 配置目录），
  并如实列出观察到的证据，不猜。

探测只读：不做任何安装、不写任何文件、不改任何配置。
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Callable, Mapping

PLUGIN_ID = "mcv"
# 旧 bundle id（moss-lite）：插件改名后仍要能认出「已装」，避免重复安装。
LEGACY_PLUGIN_IDS = ("moss-lite",)
PLUGIN_DIR_NAME = "dsh-plugin"


def _config_dirs(home: Path, environ: Mapping[str, str]) -> list[Path]:
    """dsh 的配置目录：``DSH_HOME`` 是权威位置，其余是常见兜底。"""

    candidates: list[Path] = []
    dsh_home = environ.get("DSH_HOME", "").strip()
    if dsh_home:
        candidates.append(Path(dsh_home))
    candidates.extend([home / ".dsh", home / ".config" / "dsh"])
    for var in ("APPDATA", "LOCALAPPDATA"):
        raw = environ.get(var, "").strip()
        if raw:
            candidates.append(Path(raw) / "dsh")
    return candidates


def _plugin_source(code_root: Path) -> Path:
    return code_root / PLUGIN_DIR_NAME


def _package_name(source: Path) -> str:
    """bundle 包名（dsh 用它当插件 id）；读不到就返回空串，不猜。"""
    try:
        data = json.loads((source / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("name") or "")


def _installed_in(config_dir: Path) -> bool:
    """配置目录里是否已有本插件的痕迹。

    两种痕迹：插件目录本身，或各 profile 的 ``cordis.patch.yml`` 里注册了插件 id。
    """

    if not config_dir.is_dir():
        return False
    for name in (PLUGIN_ID, *LEGACY_PLUGIN_IDS):
        if (config_dir / name).is_dir():
            return True
    profiles = config_dir / "profiles"
    if profiles.is_dir():
        for patch in profiles.glob("*/cordis.patch.yml"):
            try:
                text = patch.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if PLUGIN_ID in text or any(legacy in text for legacy in LEGACY_PLUGIN_IDS):
                return True
    return False


def detect_host(
    *,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] | None = None,
    home: str | Path | None = None,
    code_root: str | Path | None = None,
    declared: str = "",
) -> dict[str, Any]:
    """探测宿主环境；返回可观测证据 + 插件安装建议。

    ``declared`` 由 agent 显式声明（如 ``--host dsh``）：agent 看得到宿主工具表，
    CLI 看不到，所以声明优先于推断。
    """

    environ = os.environ if env is None else env
    lookup = shutil.which if which is None else which
    home_path = Path(home) if home is not None else Path.home()
    code_path = Path(code_root).resolve() if code_root is not None else Path(__file__).resolve().parents[1]

    markers: list[str] = []
    dsh_env = sorted(key for key in environ if key.upper().startswith("DSH_"))
    if dsh_env:
        markers.append("环境变量：" + ", ".join(dsh_env))
    dsh_bin = lookup("dsh")
    if dsh_bin:
        markers.append(f"PATH 中存在 dsh：{dsh_bin}")
    config_dirs = _config_dirs(home_path, environ)
    found_configs = [path for path in config_dirs if path.is_dir()]
    for path in found_configs:
        markers.append(f"dsh 配置目录：{path}")

    inferred = "dsh" if markers else "unknown"
    host = (declared or "").strip().lower() or inferred
    if host not in {"dsh", "unknown"}:
        host = "unknown"

    source = _plugin_source(code_path)
    available = (source / "package.json").is_file()
    installed = any(_installed_in(path) for path in found_configs)

    install_hint = ""
    install_routes: list[dict[str, str]] = []
    package_name = _package_name(source) if available else ""
    if available:
        install_hint = (
            'plugin_manager(action="install_bundle", target="{0}")'.format(source)
        )
        install_routes = [
            {
                "via": "agent",
                "how": install_hint,
                "note": "在 DSH 会话里由 agent 直接调用宿主工具（最省事的一条路）",
            },
            {
                "via": "gui",
                "how": "DSH GUI → Plugins → Add plugin → 选择 {0}".format(source),
                "note": "装完需重载插件或新开会话才生效",
            },
        ]

    if host == "dsh" and available and not installed:
        next_action = install_hint
    elif host == "dsh" and installed:
        next_action = "插件已安装：重载插件或新开宿主会话后即可调用 mcv 工具"
    elif host == "dsh":
        next_action = "宿主是 DSH，但仓库内没有 dsh-plugin/ 源码：先从仓库获取或自行实现"
    else:
        next_action = "非 DSH 宿主：不需要插件，CLI 闭环即可（可选：agent 确认宿主后再装）"

    return {
        "ok": True,
        "host": host,
        "declared": bool(declared.strip()),
        "inferred": inferred,
        "markers": markers,
        "plugin": {
            "optional": True,
            "source": str(source),
            "package_name": package_name,
            "available": available,
            "installed": installed,
            "install_hint": install_hint,
            "install_routes": install_routes,
        },
        "next_action": next_action,
    }


__all__ = ["LEGACY_PLUGIN_IDS", "PLUGIN_DIR_NAME", "PLUGIN_ID", "detect_host"]
