"""system_info 技能：只读采集本机信息（纯标准库，装了 psutil 则更完整）。"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _memory_gb() -> float | None:
    try:  # 优先 psutil（可选依赖）
        import psutil  # type: ignore

        return round(psutil.virtual_memory().total / (1024**3), 1)
    except Exception:
        pass

    if sys.platform == "win32":
        class _MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = _MemoryStatusEx()
        status.dwLength = ctypes.sizeof(_MemoryStatusEx)
        try:
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return round(status.ullTotalPhys / (1024**3), 1)
        except Exception:
            return None
    return None


def _cpu_model() -> str:
    model = platform.processor() or ""
    if not model and sys.platform == "win32":
        try:
            model = os.environ.get("PROCESSOR_IDENTIFIER", "")
        except Exception:
            model = ""
    return model or platform.machine()


def run(params: dict | None = None) -> dict:
    target = str((params or {}).get("target") or "all").lower()
    if target not in ("all", "os", "cpu", "mem", "disk"):
        target = "all"

    data: dict = {}
    if target in ("all", "os"):
        data.update(
            {
                "os": f"{platform.system()} {platform.release()}",
                "os_version": platform.version(),
                "machine": platform.machine(),
                "hostname": platform.node(),
                "python": platform.python_version(),
            }
        )
    if target in ("all", "cpu"):
        data["cpu_count"] = os.cpu_count()
        data["cpu_model"] = _cpu_model()
    if target in ("all", "mem"):
        data["memory_gb"] = _memory_gb()
    if target in ("all", "disk"):
        try:
            usage = shutil.disk_usage(str(ROOT))
            data["disk_total_gb"] = round(usage.total / (1024**3), 1)
            data["disk_free_gb"] = round(usage.free / (1024**3), 1)
        except OSError as exc:
            data["disk_error"] = str(exc)

    return {"ok": True, "skill": "system_info", "target": target, "data": data, "read_only": True}
