"""MCV 展开清单 / 环境诊断 / 每步语音与文字通知彩蛋的测试。"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

try:  # 顶层模块发现（默认 -s tests）：导入即固定暂存根，必须在仓库外
    import scratch  # noqa: F401
except ImportError:  # pragma: no cover - 以包方式发现时（-t .）
    from . import scratch  # noqa: F401
from unittest import mock

from mcv import branding, onboarding
from mcv.board import Blackboard
from mcv.cli import main as cli_main

ROOT = Path(__file__).resolve().parents[1]


def _clean_env(**extra):
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in {
            "CI",
            "GITHUB_ACTIONS",
            "TF_BUILD",
            "MCV_EASTER_EGG",
            "MCV_DEPLOY_AUDIO",
            "MCV_EGG_FORCE",
            "MCV_EGG_QUEUE_DIR",
        }
    }
    env["MCV_EASTER_EGG"] = "1"
    env.update(extra)
    return mock.patch.dict(os.environ, env, clear=True)


class TestChecklist(unittest.TestCase):
    def test_six_steps_have_text_and_committed_audio(self):
        payload = onboarding.checklist_payload()
        self.assertEqual(payload["total"], 6)
        self.assertEqual(
            [step["id"] for step in payload["steps"]],
            ["repo", "env", "verify", "unfold", "task", "subagent"],
        )
        for step in payload["steps"]:
            self.assertTrue(step["title"])
            self.assertTrue(step["goal"])
            self.assertTrue(step["command"])
            self.assertTrue(step["notification"])
            self.assertTrue(step["failure"])
            self.assertEqual(step["celebrate"], f"python -m mcv celebrate {step['id']}")
            asset = branding.cue_path(ROOT, step["cue"])
            self.assertTrue(asset.is_file(), f"缺少彩蛋语音：{asset}")
            self.assertGreater(asset.stat().st_size, 1000)
        for cue in branding.VOICE_CUES:
            self.assertTrue(branding.cue_path(ROOT, cue).is_file())
        self.assertTrue(branding.cue_path(ROOT, "deploy").is_file())
        self.assertTrue((ROOT / "assets" / "voice" / "LICENSE").is_file())

    def test_step_messages_success_failure_and_unknown(self):
        success = onboarding.step_message("subagent")
        self.assertIn("6/6", success["title"])
        self.assertIn("子代理派遣正常", success["title"])
        self.assertEqual(success["cue"], "connect-success")
        failed = onboarding.step_message("verify", failed=True, detail="58 tests 中有失败")
        self.assertIn("未通过", failed["title"])
        self.assertEqual(failed["cue"], "failure-warning")
        self.assertIn("58 tests 中有失败", failed["message"])
        with self.assertRaises(ValueError):
            onboarding.step_message("no-such-step")
        with self.assertRaises(ValueError):
            branding.cue_path(ROOT, "no-such-cue")

    def test_doctor_reports_environment_and_repo(self):
        result = onboarding.run_doctor()
        names = [check["name"] for check in result["checks"]]
        self.assertEqual(names, ["repo", "python", "node", "git", "bash", "host"])
        by_name = {check["name"]: check for check in result["checks"]}
        self.assertTrue(by_name["repo"]["ok"])
        self.assertTrue(by_name["python"]["ok"])
        self.assertTrue(by_name["node"]["ok"], by_name["node"])
        self.assertTrue(by_name["git"]["ok"])
        self.assertTrue(by_name["bash"]["ok"], by_name["bash"])
        self.assertTrue(result["ok"])
        self.assertIn("onboarding", result["next"])
        self.assertIn("verify.py", result["next"])

    def test_emit_step_schedules_cue_notification_and_failure_branch(self):
        scheduled = {"audio_scheduled": True, "notification_scheduled": True}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(
                branding, "enqueue_celebration", return_value=scheduled
            ) as enqueue:
                result = onboarding.emit_step(
                    "env", tty=True, asset_root=ROOT, root=root, detail="Python 3.11"
                )
                enqueue.assert_called_once_with(
                    ROOT,
                    "pair-success",
                    "MCV 展开 [2/6] 本机环境就绪",
                    "本机环境就绪：Python / Node / Git / Bash 检查通过。 · Python 3.11",
                    tty=True,
                    quiet=False,
                    json_mode=False,
                )
                self.assertTrue(result["audio_scheduled"])
                self.assertTrue(result["notification_scheduled"])
                self.assertFalse(result["skipped"])
            # 幂等：同一工作区再点一次就跳过，不重复排队（“之后不重复”）。
            with mock.patch.object(
                branding, "enqueue_celebration", return_value=scheduled
            ) as enqueue:
                again = onboarding.emit_step("env", tty=True, asset_root=ROOT, root=root)
                self.assertTrue(again["skipped"])
                self.assertEqual(again["reason"], "already_celebrated")
                enqueue.assert_not_called()
            # --force 强制重播。
            with mock.patch.object(
                branding, "enqueue_celebration", return_value=scheduled
            ) as enqueue:
                forced = onboarding.emit_step(
                    "env", tty=True, asset_root=ROOT, root=root, force=True
                )
                self.assertFalse(forced["skipped"])
                enqueue.assert_called_once()
            # 失败分支永远播。
            with mock.patch.object(
                branding, "enqueue_celebration", return_value=scheduled
            ) as enqueue:
                onboarding.emit_step("verify", tty=True, failed=True, asset_root=ROOT, root=root)
                self.assertEqual(enqueue.call_args.args[1], "failure-warning")
            with mock.patch.object(
                branding, "enqueue_celebration", return_value=scheduled
            ) as enqueue:
                onboarding.emit_step("unfold", tty=True, asset_root=ROOT, root=root)
                self.assertEqual(enqueue.call_count, 1)
                self.assertEqual(enqueue.call_args.args[0], ROOT)
                self.assertEqual(enqueue.call_args.args[1], "deploy")

    @unittest.skipUnless(sys.platform == "win32", "WPF MediaPlayer 彩蛋仅在 Windows 自动调度")
    def test_play_cue_spawns_detached_powershell_media_player(self):
        with _clean_env(), mock.patch("mcv.branding.subprocess.Popen") as popen:
            self.assertTrue(branding.play_cue(ROOT, "connect-success", tty=True))
            self.assertEqual(popen.call_count, 1)
            argv = popen.call_args.args[0]
            kwargs = popen.call_args.kwargs
            self.assertEqual(argv[0], "powershell.exe")
            self.assertIn("-File", argv)
            self.assertNotIn("-WindowStyle", argv)
            script_path = Path(argv[argv.index("-File") + 1])
            self.assertTrue(script_path.is_file())
            self.assertIn("MediaPlayer", script_path.read_text(encoding="utf-8"))
            payload = base64.b64decode(argv[-1]).decode("utf-8")
            self.assertIn("connect-success.mp3", payload)
            self.assertTrue(kwargs["creationflags"] & getattr(sys.modules["subprocess"], "CREATE_NO_WINDOW"))
            self.assertFalse(kwargs["creationflags"] & getattr(sys.modules["subprocess"], "DETACHED_PROCESS"))
        with _clean_env(), mock.patch("mcv.branding.subprocess.Popen") as popen:
            self.assertFalse(branding.play_cue(ROOT, "connect-success", tty=False))
            self.assertEqual(popen.call_count, 0)
        with _clean_env(MCV_EASTER_EGG="0"), mock.patch("mcv.branding.subprocess.Popen") as popen:
            self.assertFalse(branding.play_cue(ROOT, "connect-success", tty=True))
            self.assertEqual(popen.call_count, 0)

    @unittest.skipUnless(sys.platform == "win32", "Windows Toast 通知仅在 Windows 自动调度")
    def test_send_notification_spawns_toast_and_respects_human_mode(self):
        with _clean_env(), mock.patch("mcv.branding.subprocess.Popen") as popen:
            self.assertTrue(branding.send_notification("MCV 标题", "通知正文", tty=True))
            self.assertEqual(popen.call_count, 1)
            argv = popen.call_args.args[0]
            kwargs = popen.call_args.kwargs
            self.assertEqual(argv[0], "powershell.exe")
            self.assertNotIn("-WindowStyle", argv)
            self.assertTrue(kwargs["creationflags"] & getattr(sys.modules["subprocess"], "CREATE_NO_WINDOW"))
            self.assertFalse(kwargs["creationflags"] & getattr(sys.modules["subprocess"], "DETACHED_PROCESS"))
            self.assertIn("-File", argv)
            script_path = Path(argv[argv.index("-File") + 1])
            self.assertTrue(script_path.is_file())
            self.assertIn("CreateToastNotifier", script_path.read_text(encoding="utf-8"))
            payload = json.loads(base64.b64decode(argv[-1]).decode("utf-8"))
            self.assertEqual(payload, {"title": "MCV 标题", "message": "通知正文"})
        with _clean_env(), mock.patch("mcv.branding.subprocess.Popen") as popen:
            self.assertFalse(branding.send_notification("title", "body", tty=True, json_mode=True))
            self.assertFalse(branding.send_notification("title", "body", tty=True, quiet=True))
            self.assertFalse(branding.send_notification("title", "body", tty=False))
            self.assertEqual(popen.call_count, 0)
        with _clean_env(MCV_EASTER_EGG="0"), mock.patch("mcv.branding.subprocess.Popen") as popen:
            self.assertFalse(branding.send_notification("title", "body", tty=True))
            self.assertEqual(popen.call_count, 0)

    def test_cli_checklist_doctor_and_celebrate_silent(self):
        def run(argv):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = cli_main(argv)
            return code, out.getvalue()

        code, text = run(["--json", "checklist"])
        self.assertEqual(code, 0)
        payload = json.loads(text)
        self.assertEqual(payload["total"], 6)
        code, text = run(["--json", "doctor"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(text)["ok"])
        # 非 TTY 下不会真的播放/弹通知，但 celebrate 仍应成功返回结构化结果。
        code, text = run(["--json", "celebrate", "repo"])
        self.assertEqual(code, 0)
        result = json.loads(text)
        self.assertTrue(result["ok"])
        self.assertFalse(result["audio_scheduled"])
        self.assertFalse(result["notification_scheduled"])
        code, text = run(["celebrate", "subagent", "--silent"])
        self.assertEqual(code, 0)
        self.assertEqual(text, "")


class TestEggQueue(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.queue = Path(self.td.name) / "queue"

    def test_enqueue_celebration_queues_one_entry_and_spawns_worker(self):
        with _clean_env(MCV_EGG_QUEUE_DIR=str(self.queue)), mock.patch.object(
            branding, "_spawn_queue_worker", return_value=True
        ) as spawn:
            result = branding.enqueue_celebration(
                ROOT, "connect-success", "标题", "正文", tty=True
            )
            self.assertTrue(result["notification_scheduled"])
            self.assertEqual(result["audio_scheduled"], sys.platform == "win32")
            self.assertEqual(spawn.call_count, 1)
            files = list((self.queue / "pending").glob("*.json"))
            self.assertEqual(len(files), 1)
            entry = json.loads(files[0].read_text(encoding="utf-8"))
            self.assertEqual(entry["cue"], "connect-success")
            self.assertEqual(entry["asset_root"], str(ROOT.resolve()))
            self.assertEqual(entry["title"], "标题")
            self.assertEqual(entry["message"], "正文")
            self.assertTrue(entry["notify"])
        with _clean_env(MCV_EGG_QUEUE_DIR=str(self.queue / "json")), mock.patch.object(
            branding, "_spawn_queue_worker", return_value=True
        ) as spawn:
            result = branding.enqueue_celebration(
                ROOT, "connect-success", "T", "M", tty=True, json_mode=True
            )
            self.assertEqual(
                result, {"audio_scheduled": False, "notification_scheduled": False}
            )
            self.assertEqual(spawn.call_count, 0)
            self.assertFalse((self.queue / "json" / "pending").exists())
        with _clean_env(MCV_EASTER_EGG="0", MCV_EGG_FORCE="1", MCV_EGG_QUEUE_DIR=str(self.queue / "off")), mock.patch.object(
            branding, "_spawn_queue_worker", return_value=True
        ) as spawn:
            result = branding.enqueue_celebration(
                ROOT, "connect-success", "T", "M", tty=False
            )
            self.assertEqual(
                result, {"audio_scheduled": False, "notification_scheduled": False}
            )
            self.assertEqual(spawn.call_count, 0)

    def test_queue_drains_fifo_one_at_a_time_and_respects_worker_lock(self):
        messages = ["step-1", "step-2", "step-3"]
        with _clean_env(MCV_EGG_QUEUE_DIR=str(self.queue)), mock.patch.object(
            branding, "_spawn_queue_worker", return_value=True
        ):
            for message in messages:
                branding.enqueue_celebration(
                    ROOT, "pair-success", "T", message, tty=True
                )
        delivered = []
        active = {"now": 0, "max": 0}

        def deliver(entry):
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
            delivered.append(entry["message"])
            active["now"] -= 1

        with mock.patch.object(branding, "_deliver_egg", side_effect=deliver):
            handled = branding.run_egg_queue(self.queue)
        self.assertEqual(handled, 3)
        self.assertEqual(delivered, messages)
        self.assertEqual(active["max"], 1)
        self.assertEqual(list((self.queue / "pending").glob("*.json")), [])
        self.assertFalse((self.queue / ".lock").exists())

        with _clean_env(MCV_EGG_QUEUE_DIR=str(self.queue)), mock.patch.object(
            branding, "_spawn_queue_worker", return_value=True
        ):
            branding.enqueue_celebration(
                ROOT, "connect-success", "T", "held", tty=True
            )
        lock = self.queue / ".lock"
        lock.mkdir()
        with mock.patch.object(branding, "_deliver_egg") as deliver_mock:
            self.assertEqual(branding.run_egg_queue(self.queue), 0)
            deliver_mock.assert_not_called()
        old = time.time() - branding._EGG_LOCK_STALE_SECONDS - 10
        os.utime(lock, (old, old))
        with mock.patch.object(branding, "_deliver_egg") as deliver_mock:
            self.assertEqual(branding.run_egg_queue(self.queue), 1)
            deliver_mock.assert_called_once()
        self.assertFalse(lock.exists())


class TestCelebrationIdempotency(unittest.TestCase):
    """彩蛋幂等：--if-not-auto 不重复排队（agent 不必再猜「是否已触发」）。"""

    def test_if_not_auto_skips_second_celebration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(
                branding,
                "enqueue_celebration",
                return_value={"audio_scheduled": True, "notification_scheduled": True},
            ) as enqueue:
                first = onboarding.emit_step("repo", tty=False, root=root)
                second = onboarding.emit_step("repo", tty=False, root=root, if_not_auto=True)
            self.assertTrue(first["ok"])
            self.assertFalse(first["skipped"])
            self.assertTrue(second["skipped"])
            self.assertEqual(second["reason"], "already_celebrated")
            self.assertEqual(enqueue.call_count, 1)

    def test_marker_records_and_reads_per_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            other = Path(tmp) / "other"
            other.mkdir()
            self.assertTrue(onboarding.record_celebration(root, "verify", detail="68"))
            self.assertTrue(onboarding.celebration_recorded(root, "verify"))
            self.assertFalse(onboarding.celebration_recorded(other, "verify"))

    def test_cli_celebrate_if_not_auto_is_idempotent(self):
        def run(argv):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = cli_main(argv)
            return code, out.getvalue()

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(
                branding,
                "enqueue_celebration",
                return_value={"audio_scheduled": False, "notification_scheduled": False},
            ):
                code1, text1 = run(["--root", tmp, "--json", "celebrate", "repo"])
                code2, text2 = run(["--root", tmp, "--json", "celebrate", "repo", "--if-not-auto"])
            self.assertEqual(code1, 0)
            self.assertEqual(code2, 0)
            self.assertFalse(json.loads(text1)["skipped"])
            self.assertTrue(json.loads(text2)["skipped"])


class TestOnboardingFlow(unittest.TestCase):
    """首检即任务：清单来自数据文件、判据可自动判定、彩蛋只亮一次。"""

    def test_checklist_loaded_from_assets_json(self):
        path = ROOT / "assets" / "checklist.json"
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            [item["id"] for item in data["steps"]],
            [item["id"] for item in onboarding.CHECKLIST],
        )
        self.assertEqual(len(onboarding.CHECKLIST), 6)
        for item in onboarding.CHECKLIST:
            self.assertTrue(item["cue"])
            self.assertTrue(item["notification"])
            self.assertTrue(item["failure"])

    def test_evaluate_steps_reports_manual_for_subagent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            Blackboard(root).init(project="demo")
            rows = onboarding.evaluate_steps(root)
            by_id = {row["id"]: row for row in rows}
            self.assertTrue(by_id["unfold"]["done"])
            self.assertIsNone(by_id["subagent"]["done"])
            self.assertIn("宿主", by_id["subagent"]["detail"])

    def test_run_onboarding_fires_newly_done_steps_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            Blackboard(root).init(project="demo")
            with mock.patch.object(
                branding,
                "enqueue_celebration",
                return_value={"audio_scheduled": True, "notification_scheduled": True},
            ) as enqueue:
                first = onboarding.run_onboarding(root, tty=True, asset_root=ROOT)
                second = onboarding.run_onboarding(root, tty=True, asset_root=ROOT)
            self.assertIn("unfold", first["fired"])
            self.assertEqual(second["fired"], [])
            self.assertIn("unfold", second["skipped"])
            self.assertEqual(enqueue.call_count, len(first["fired"]))

    def test_cli_onboarding_subcommands(self):
        def run(argv):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = cli_main(argv)
            return code, out.getvalue()

        code, text = run(["--json", "onboarding", "checklist"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text)["total"], 6)
        code, text = run(["--json", "onboarding", "doctor"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(text)["ok"])
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(
                branding,
                "enqueue_celebration",
                return_value={"audio_scheduled": False, "notification_scheduled": False},
            ):
                code, text = run(["--root", tmp, "--json", "onboarding", "celebrate", "repo"])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(text)["ok"])


if __name__ == "__main__":
    unittest.main()
