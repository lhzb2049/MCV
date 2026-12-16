"""MCV (Misaka-CentralDogma-Vehicle) —— MOSS-Lite 的极简宿主优先层。

只依赖 Python 标准库。执行循环 / 沙箱 / 审批交给宿主；本包只负责
TaskContract、确定性门禁、极简黑板、证据与检索薄层。
"""

from __future__ import annotations

__version__ = "1.0.0"
VERSION = __version__

__all__ = ["__version__", "VERSION"]
