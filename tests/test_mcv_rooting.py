"""MCV 根目录解析（代码根 / 数据根分离）与黑板并发锁的测试。

全部用临时目录，不写真实仓库运行态。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from mcv import rooting
from mcv.board import Blackboard
from mcv.locking import LockBusy, board_lock

ROOT = Path(__file__).resolve().parents[1]

HOLD_LOCK_CODE = (
    "import sys, time\n"
    "from pathlib import Path\n"
    "sys.path.insert(0, sys.argv[2])\n"
    "from mcv.locking import board_lock\n"
    "with board_lock(Path(sys.argv[1]), timeout=10):\n"
    "    sys.stdout.write('locked\\n')\n"
    "    sys.stdout.flush()\n"
    "    time.sleep(5)\n"
)


class TestRooting(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mcv-root-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_marker_roundtrip_uses_relative_code_root(self):
        payload = rooting.write_marker(self.tmp, project="demo", code_root_path=self.tmp)
        self.assertEqual(payload["project"], "demo")
        self.assertEqual(payload["code_root"], ".")
        marker = rooting.read_marker(self.tmp)
        self.assertIsNotNone(marker)
        self.assertEqual(marker["project"], "demo")

    def test_broken_marker_is_ignored_not_fatal(self):
        rooting.marker_path(self.tmp).write_text("not json", encoding="utf-8")
        self.assertIsNone(rooting.read_marker(self.tmp))

    def test_resolve_data_root_precedence(self):
        # 1) 显式 root 最高
        self.assertEqual(rooting.resolve_data_root(self.tmp), self.tmp.resolve())
        # 2) 环境变量次之
        with mock.patch.dict(os.environ, {rooting.ROOT_ENV_VAR: str(self.tmp)}):
            self.assertEqual(rooting.resolve_data_root(None), self.tmp.resolve())
        # 3) .mcv-root 标记：从子目录向上找
        deep = self.tmp / "sub" / "deep"
        deep.mkdir(parents=True)
        rooting.write_marker(self.tmp, project="demo")
        self.assertEqual(rooting.resolve_data_root(None, start=deep), self.tmp.resolve())
        # 4) 没有标记祖先时回退到当前目录
        plain_root = Path(tempfile.mkdtemp(prefix="mcv-plain-"))
        self.addCleanup(shutil.rmtree, plain_root, ignore_errors=True)
        plain = plain_root / "plain"
        plain.mkdir()
        self.assertEqual(rooting.resolve_data_root(None, start=plain), plain.resolve())

    def test_init_creates_marker_and_launchers_idempotently(self):
        bb = Blackboard(self.tmp)
        created = bb.init(project="demo")["created"]
        self.assertIn(rooting.ROOT_MARKER_NAME, created)
        self.assertIn(rooting.LAUNCHER_CMD_NAME, created)
        self.assertIn(rooting.LAUNCHER_POSIX_REL, created)
        self.assertTrue(rooting.marker_path(self.tmp).is_file())
        # 幂等：第二次 init 不再创建任何东西
        self.assertEqual(bb.init(project="demo")["created"], [])

    def test_launcher_pins_code_root_and_data_root(self):
        created = rooting.write_launchers(self.tmp, code_root_path=ROOT)
        self.assertIn(rooting.LAUNCHER_CMD_NAME, created)
        text = (self.tmp / rooting.LAUNCHER_CMD_NAME).read_text(encoding="utf-8")
        self.assertIn(str(ROOT), text)
        self.assertIn("--root", text)
        self.assertIn(str(self.tmp), text)


class TestLocking(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mcv-lock-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        Blackboard(self.tmp).init(project="demo")

    def test_lock_file_lives_next_to_blackboard(self):
        with board_lock(self.tmp, timeout=2):
            pass
        self.assertTrue((self.tmp / "blackboard" / ".mcv.lock").is_file())

    def test_lock_is_exclusive_across_processes(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", HOLD_LOCK_CODE, str(self.tmp), str(ROOT)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(proc.kill)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.stderr.close)
        line = proc.stdout.readline()
        self.assertEqual(line.strip(), "locked")
        with self.assertRaises(LockBusy):
            with board_lock(self.tmp, timeout=0.5):
                pass
        proc.kill()
        proc.wait(timeout=10)
        # 持有者退出后应能重新获取
        with board_lock(self.tmp, timeout=3):
            pass

    def test_concurrent_state_updates_do_not_lose_writes(self):
        bb = Blackboard(self.tmp)
        keys = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta"]

        def worker(key: str) -> None:
            for _ in range(5):
                bb._update_state(**{key: "set"})

        threads = [threading.Thread(target=worker, args=(key,)) for key in keys]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        text = (self.tmp / "blackboard" / "STATE.md").read_text(encoding="utf-8")
        for key in keys:
            self.assertIn(key, text)


if __name__ == "__main__":
    unittest.main()
