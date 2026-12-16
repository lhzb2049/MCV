#!/usr/bin/env python3
"""MCV 唯一门禁执行器（薄包装，实现位于 mcv.gate，纯标准库）。

用法：python gates/run_gate.py --cmd "python -m unittest -q" --task-id T-001
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcv.gate import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
