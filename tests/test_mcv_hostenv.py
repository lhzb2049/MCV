"""宿主环境探测（dsh 插件可选件）的测试。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

try:  # 顶层模块发现（默认 -s tests）：导入即固定暂存根，必须在仓库外
    import scratch  # noqa: F401
except ImportError:  # pragma: no cover - 以包方式发现时（-t .）
    from . import scratch  # noqa: F401

from mcv import hostenv
from mcv import onboarding

ROOT = Path(__file__).resolve().parents[1]


class TestHostDetection(unittest.TestCase):
    def test_unknown_host_without_markers(self):
        info = hostenv.detect_host(env={}, which=lambda name: None, home=Path("/nonexistent"))
        self.assertEqual(info["host"], "unknown")
        self.assertEqual(info["markers"], [])
        self.assertIn("不需要插件", info["next_action"])

    def test_dsh_env_marker_detects_host(self):
        info = hostenv.detect_host(
            env={"DSH_PROFILE": "default"}, which=lambda name: None, home=Path("/nonexistent")
        )
        self.assertEqual(info["host"], "dsh")
        self.assertTrue(any("DSH_PROFILE" in item for item in info["markers"]))

    def test_dsh_binary_on_path_detects_host(self):
        info = hostenv.detect_host(
            env={}, which=lambda name: "/usr/local/bin/dsh", home=Path("/nonexistent")
        )
        self.assertEqual(info["host"], "dsh")

    def test_declared_host_overrides_inference(self):
        info = hostenv.detect_host(
            env={}, which=lambda name: None, home=Path("/nonexistent"), declared="dsh"
        )
        self.assertEqual(info["host"], "dsh")
        self.assertTrue(info["declared"])
        self.assertEqual(info["inferred"], "unknown")

    def test_plugin_is_optional_but_reports_install_hint(self):
        info = hostenv.detect_host(
            env={}, which=lambda name: None, home=Path("/nonexistent"), code_root=ROOT
        )
        plugin = info["plugin"]
        self.assertTrue(plugin["optional"])
        self.assertTrue(plugin["available"])
        self.assertIn("install_bundle", plugin["install_hint"])
        self.assertIn("dsh-plugin", plugin["install_hint"])

    def test_installed_plugin_detected_in_config_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".dsh" / hostenv.PLUGIN_ID).mkdir(parents=True)
            info = hostenv.detect_host(
                env={}, which=lambda name: None, home=home, code_root=ROOT
            )
            self.assertTrue(info["plugin"]["installed"])
            self.assertEqual(info["host"], "dsh")
            self.assertIn("已安装", info["next_action"])

    def test_doctor_reports_host_without_failing(self):
        result = onboarding.run_doctor()
        names = {item["name"] for item in result["checks"]}
        self.assertIn("host", names)
        host_check = next(item for item in result["checks"] if item["name"] == "host")
        self.assertTrue(host_check["ok"])

    def test_install_routes_cover_agent_and_gui(self):
        info = hostenv.detect_host(
            env={}, which=lambda name: None, home=Path("/nonexistent"), code_root=ROOT
        )
        routes = info["plugin"]["install_routes"]
        vias = {item["via"] for item in routes}
        self.assertIn("agent", vias)
        self.assertIn("gui", vias)
        agent_route = next(item for item in routes if item["via"] == "agent")
        self.assertIn("install_bundle", agent_route["how"])
        gui_route = next(item for item in routes if item["via"] == "gui")
        self.assertIn("Add plugin", gui_route["how"])

    def test_bundle_name_is_reported(self):
        info = hostenv.detect_host(
            env={}, which=lambda name: None, home=Path("/nonexistent"), code_root=ROOT
        )
        self.assertEqual(info["plugin"]["package_name"], "@local/mcv")

    def test_legacy_plugin_id_still_counts_as_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".dsh" / "moss-lite").mkdir(parents=True)
            info = hostenv.detect_host(
                env={}, which=lambda name: None, home=home, code_root=ROOT
            )
            self.assertTrue(info["plugin"]["installed"])

    def test_legacy_id_in_profile_patch_counts_as_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            profile = home / ".dsh" / "profiles" / "default"
            profile.mkdir(parents=True)
            (profile / "cordis.patch.yml").write_text(
                "- id: moss-lite\n  name: '@local/moss-lite'\n", encoding="utf-8"
            )
            info = hostenv.detect_host(
                env={}, which=lambda name: None, home=home, code_root=ROOT
            )
            self.assertTrue(info["plugin"]["installed"])

    def test_plugin_identity_is_consistent_and_moss_free(self):
        self.assertEqual(hostenv.PLUGIN_ID, "mcv")
        self.assertEqual(hostenv.LEGACY_PLUGIN_IDS, ("moss-lite",))
        package = (ROOT / "dsh-plugin" / "package.json").read_text(encoding="utf-8")
        self.assertIn('"name": "@local/mcv"', package)
        patch = (ROOT / "dsh-plugin" / "cordis.patch.yml").read_text(encoding="utf-8")
        self.assertIn("id: mcv", patch)
        self.assertIn("@local/mcv", patch)
        index = (ROOT / "dsh-plugin" / "index.js").read_text(encoding="utf-8")
        self.assertIn("export const name = 'mcv'", index)


if __name__ == "__main__":
    unittest.main()
