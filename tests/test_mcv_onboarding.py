"""MCV 展开清单 / 环境诊断 / 每步语音与文字通知彩蛋的测试。"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from mcv import branding, onboarding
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
        self.assertEqual(names, ["repo", "python", "node", "git", "bash"])
        by_name = {check["name"]: check for check in result["checks"]}
        self.assertTrue(by_name["repo"]["ok"])
        self.assertTrue(by_name["python"]["ok"])
        self.assertTrue(by_name["node"]["ok"], by_name["node"])
        self.assertTrue(by_name["git"]["ok"])
        self.assertTrue(by_name["bash"]["ok"], by_name["bash"])
        self.assertTrue(result["ok"])
        self.assertIn("celebrate env", result["next"])

    def test_emit_step_schedules_cue_notification_and_failure_branch(self):
        with mock.patch.object(branding, "play_cue", return_value=True) as cue, mock.patch.object(
            branding, "send_notification", return_value=True
        ) as notify:
            result = onboarding.emit_step("env", tty=True, asset_root=ROOT, detail="Python 3.11")
            cue.assert_called_once_with(
                ROOT, "pair-success", tty=True, quiet=False, json_mode=False
            )
            notify.assert_called_once()
            self.assertIn("Python 3.11", notify.call_args.args[1])
            self.assertTrue(result["audio_scheduled"])
            self.assertTrue(result["notification_scheduled"])
        with mock.patch.object(branding, "play_cue", return_value=True) as cue, mock.patch.object(
            branding, "send_notification", return_value=True
        ):
            onboarding.emit_step("verify", tty=True, failed=True, asset_root=ROOT)
            self.assertEqual(cue.call_args.args[1], "failure-warning")
        with mock.patch.object(branding, "play_deploy_audio", return_value=True) as deploy, mock.patch.object(
            branding, "send_notification", return_value=True
        ):
            onboarding.emit_step("unfold", tty=True, asset_root=ROOT)
            self.assertEqual(deploy.call_count, 1)
            self.assertEqual(deploy.call_args.args[0], ROOT)

    @unittest.skipUnless(sys.platform == "win32", "WPF MediaPlayer 彩蛋仅在 Windows 自动调度")
    def test_play_cue_spawns_detached_powershell_media_player(self):
        with _clean_env(), mock.patch("mcv.branding.subprocess.Popen") as popen:
            self.assertTrue(branding.play_cue(ROOT, "connect-success", tty=True))
            self.assertEqual(popen.call_count, 1)
            argv = popen.call_args.args[0]
            kwargs = popen.call_args.kwargs
            self.assertEqual(argv[0], "powershell.exe")
            self.assertIn("-EncodedCommand", argv)
            self.assertNotIn("-WindowStyle", argv)
            script = base64.b64decode(argv[-1]).decode("utf-16-le")
            self.assertIn("MediaPlayer", script)
            self.assertIn("connect-success.mp3", base64.b64decode(
                script.split("FromBase64String('", 1)[1].split("')", 1)[0]
            ).decode("utf-8"))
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
            script = base64.b64decode(argv[-1]).decode("utf-16-le")
            self.assertIn("CreateToastNotifier", script)
            inner = script.split("FromBase64String('", 1)[1].split("')", 1)[0]
            payload = json.loads(base64.b64decode(inner).decode("utf-8"))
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


if __name__ == "__main__":
    unittest.main()
