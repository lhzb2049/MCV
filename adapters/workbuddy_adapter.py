"""WorkBuddy 生态接管（Phase 5）：把 `[Require_GUI]` 任务真正执行掉。

设计：
- 默认 **mock 后端**：用 `os.listdir` 扫描桌面/下载/文档目录，模拟“打开文件管理器找文件”，
  不依赖任何第三方库；
- 可选 **pyautogui 后端**：设置 `allow_physical=True` 且安装 pyautogui 后才启用，
  任何物理点击/按键前都必须通过 HITL 审批（`workbuddy.open_app` / `workbuddy.click`）；
- 返回 `GuiActionResult`，由 Orchestrator 回灌成一次成功步骤，继续闭环。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FILENAME_RE = re.compile(
    r"([A-Za-z0-9_][A-Za-z0-9_\-. ]*\.(?:pdf|docx?|xlsx?|pptx?|txt|md|png|jpe?g|gif|zip))",
    re.IGNORECASE,
)
DEFAULT_DIRS = ("Desktop", "Downloads", "Documents")


@dataclass
class GuiActionResult:
    ok: bool
    action: str
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    simulated: bool = True
    ecosystem: str = "workbuddy"

    def summary(self) -> str:
        if not self.ok:
            return f"WorkBuddy 未能完成 {self.action}：{self.detail or '未知原因'}"
        if self.action == "locate_file":
            count = len(self.data.get("matches") or [])
            return (
                f"WorkBuddy 已在 {self.data.get('searched_label', '搜索目录')} "
                f"中找到 {self.data.get('name')}（{count} 处）"
            )
        return f"WorkBuddy 完成 {self.action}（{self.detail or 'ok'}）"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "action": self.action,
            "detail": self.detail,
            "data": self.data,
            "simulated": self.simulated,
            "ecosystem": self.ecosystem,
        }


class WorkBuddyGUI:
    """接管挂起的 GUI 任务；物理操作一律先过 HITL。"""

    ecosystem = "workbuddy"

    def __init__(
        self,
        *,
        hitl: Any | None = None,
        home: str | Path | None = None,
        search_dirs: list[str] | tuple[str, ...] | None = None,
        allow_physical: bool = False,
        delay: float = 0.02,
    ) -> None:
        self.hitl = hitl
        self.home = Path(home) if home else Path.home()
        self.search_dirs = tuple(search_dirs or DEFAULT_DIRS)
        if allow_physical and hitl is None:
            raise ValueError("allow_physical=True 时必须提供 hitl 审批器（物理操作必须可拦截）")
        self.allow_physical = bool(allow_physical)
        self.delay = max(0.0, float(delay))
        self.backend = "mock"
        self._pyautogui: Any | None = None
        if self.allow_physical:
            try:  # 可选依赖；缺失时保持 mock，不影响主流程
                import pyautogui  # type: ignore

                self._pyautogui = pyautogui
                self.backend = "pyautogui"
            except Exception:
                self.backend = "mock"

    # ------------------------------------------------------------------ 入口
    def available(self) -> bool:
        return True

    def handle(self, pending: dict[str, Any]) -> GuiActionResult:
        task = str(pending.get("task") or "")
        if any(keyword in task for keyword in ("打开文件管理器", "打开文件夹", "打开资源管理器")):
            return self._open_file_manager()

        name = self._extract_filename(task)
        if not name:
            return GuiActionResult(False, "unsupported", detail="无法从任务中解析目标文件")
        return self._locate_file(name)

    # ------------------------------------------------------------------ 动作
    @staticmethod
    def _extract_filename(task: str) -> str | None:
        match = FILENAME_RE.search(task or "")
        return match.group(1).strip() if match else None

    def _resolve_dir(self, entry: str) -> Path:
        path = Path(entry)
        return path if path.is_absolute() else (self.home / path)

    def _locate_file(self, name: str) -> GuiActionResult:
        if self.delay:
            time.sleep(self.delay)  # 模拟 GUI 动作延迟

        searched: list[str] = []
        matches: list[str] = []
        for entry in self.search_dirs:
            base = self._resolve_dir(entry)
            searched.append(str(base))
            if not base.is_dir():
                continue
            try:
                for child in sorted(base.iterdir()):
                    if child.is_file() and child.name.lower() == name.lower():
                        matches.append(str(child))
                        if len(matches) >= 5:
                            break
            except OSError:
                continue
            if matches:
                break

        simulated = not (self.allow_physical and self._pyautogui is not None)
        label = ", ".join(str(self._resolve_dir(entry)) for entry in self.search_dirs)
        if not matches:
            return GuiActionResult(
                False,
                "locate_file",
                detail=f"在 {label} 未找到 {name}",
                data={"name": name, "searched": searched, "searched_label": label},
                simulated=simulated,
            )
        return GuiActionResult(
            True,
            "locate_file",
            data={
                "name": name,
                "matches": matches,
                "searched": searched,
                "searched_label": label,
            },
            simulated=simulated,
        )

    def _open_file_manager(self) -> GuiActionResult:
        if not self.allow_physical or self._pyautogui is None:
            if self.delay:
                time.sleep(self.delay)
            return GuiActionResult(
                True,
                "open_file_manager",
                detail="mock 模式：已模拟打开文件管理器（未进行真实点击）",
                simulated=True,
            )

        if self.hitl is not None:
            decision = self.hitl.require("workbuddy.open_app", {"app": "explorer"})
            if not decision.approved:
                return GuiActionResult(
                    False,
                    "open_file_manager",
                    detail=f"HITL 拒绝物理操作：{decision.reason}",
                    simulated=False,
                )
        self._pyautogui.hotkey("win", "e")
        return GuiActionResult(True, "open_file_manager", detail="已通过 pyautogui 打开资源管理器", simulated=False)
