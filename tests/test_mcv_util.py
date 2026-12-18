"""通用小工具（mcv/util.py）的测试：原子写、JSONL 读写、时间戳与文本压缩。"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

try:  # 顶层模块发现（默认 -s tests）：导入即固定暂存根，必须在仓库外
    import scratch  # noqa: F401
except ImportError:  # pragma: no cover - 以包方式发现时（-t .）
    from . import scratch  # noqa: F401

from mcv import util


class TestUtil(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mcv-util-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_atomic_write_json_creates_parent_and_roundtrips(self):
        target = self.tmp / "nested" / "data.json"
        util.atomic_write_json(target, {"ok": True, "中文": "值"})
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ok": True, "中文": "值"})
        self.assertFalse(target.with_name(target.name + ".tmp").exists())

    def test_atomic_write_text_overwrites_and_ends_with_lf(self):
        target = self.tmp / "state.md"
        util.atomic_write_text(target, "first\n")
        util.atomic_write_text(target, "second\n")
        self.assertEqual(target.read_bytes(), b"second\n")

    def test_read_jsonl_skips_bad_lines_and_stamps_line_number(self):
        log = self.tmp / "log.jsonl"
        log.write_text('{"a": 1}\n\nnot-json\n[1, 2]\n{"b": 2}\n', encoding="utf-8")
        rows = util.read_jsonl(log)
        self.assertEqual(rows, [{"a": 1, "line": 1}, {"b": 2, "line": 5}])
        self.assertEqual(util.read_jsonl(self.tmp / "missing.jsonl"), [])
        self.assertEqual(util.read_jsonl(log, with_line=False), [{"a": 1}, {"b": 2}])

    def test_append_jsonl_repairs_missing_trailing_newline(self):
        log = self.tmp / "log.jsonl"
        log.write_text('{"old": 1}', encoding="utf-8")
        util.append_jsonl(log, [{"new": 2}, {"new": 3}])
        lines = log.read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(line) for line in lines], [{"old": 1}, {"new": 2}, {"new": 3}])

    def test_timestamps_text_helpers(self):
        self.assertIsNotNone(datetime.fromisoformat(util.now_iso()).tzinfo)
        self.assertTrue(util.utc_now().endswith("+00:00"))
        self.assertEqual(util.one_line("  a\nb  \n"), "a b")
        self.assertEqual(util.collapse_ws("  a \n\t b  "), "a b")
        self.assertEqual(
            util.sha256_text("abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        )


if __name__ == "__main__":
    unittest.main()
