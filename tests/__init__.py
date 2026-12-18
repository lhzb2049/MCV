"""MCV 测试包。

暂存根（仓库外）由 tests/scratch.py 在导入时安装：默认的
python -m unittest discover -s tests 以顶层模块方式发现测试，
不会导入本包，所以每个测试文件自己也 import 一次（见各文件头部）。
"""

from __future__ import annotations

try:  # 以包方式被导入时（-t . 发现），由本包统一安装暂存根
    from . import scratch  # noqa: F401
except ImportError:  # pragma: no cover - 顶层模块方式下不会走到这里
    pass
