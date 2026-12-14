"""协作拓扑（Owner / Lead / Sub-lead / Eye）的契约测试。"""

from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

try:
    from tests.test_smoke import _make_mini_repo, _mini_settings, _mkdtemp
except ImportError:  # unittest discover -s tests 把 tests/ 当顶层目录
    from test_smoke import _make_mini_repo, _mini_settings, _mkdtemp


class TestTopology(unittest.TestCase):
    def test_parent_session_recorded_in_plan_and_ledger(self) -> None:
        from core.delegation import Delegation
        from core.orchestrator import Orchestrator

        tmp = _mkdtemp(self)
        mini = _make_mini_repo(tmp)
        settings = _mini_settings(mini, tmp)
        orchestrator = Orchestrator(
            repo_root=mini,
            settings_path=settings,
            provider="mock",
            auto_hitl="deny",
            verbose=False,
            budget_tokens=5000,
        )
        delegation = Delegation(orchestrator)
        payload = delegation.build_plan("获取本地系统信息", parent_session="dlg-parent-001")
        self.assertEqual(payload["parent_session"], "dlg-parent-001")
        items = delegation.list_delegations()
        item = next(i for i in items if i["session_id"] == payload["session_id"])
        self.assertEqual(item["parent_session"], "dlg-parent-001")

        default_payload = delegation.build_plan("获取本地系统信息")
        self.assertIsNone(default_payload["parent_session"])

    def test_eye_snapshot_flags_failed_and_expired(self) -> None:
        import eye_status

        tmp = _mkdtemp(self)
        ledger = tmp / "delegation"
        ledger.mkdir()
        now = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)

        def write(name: str, data: dict) -> None:
            (ledger / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        write("dlg-a.json", {
            "session_id": "dlg-a", "status": "failed", "task": "T1",
            "created_at": (now - timedelta(hours=1)).isoformat(timespec="seconds"),
            "steps": [{"id": "S1"}], "reports": [{"step_id": "S1", "status": "failed"}],
        })
        write("dlg-b.json", {
            "session_id": "dlg-b", "status": "working", "task": "T2",
            "parent_session": "dlg-a",
            "created_at": (now - timedelta(hours=2)).isoformat(timespec="seconds"),
            "lease_until": (now - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S"),
            "steps": [{"id": "S1"}, {"id": "S2"}], "reports": [],
        })
        write("dlg-old.json", {
            "session_id": "dlg-old", "status": "failed", "task": "old",
            "created_at": (now - timedelta(hours=48)).isoformat(timespec="seconds"),
        })
        snap = eye_status.build_snapshot(ledger, now=now, window_hours=24)
        self.assertEqual(snap["schema"], "moss-eye-v1")
        self.assertEqual(snap["overall"], "alert")
        refs = sorted(item["ref"] for item in snap["anomalies"])
        self.assertEqual(refs, ["dlg-a", "dlg-b"])
        kinds = {item["ref"]: item["kind"] for item in snap["anomalies"]}
        self.assertEqual(kinds["dlg-a"], "status_failed")
        self.assertEqual(kinds["dlg-b"], "lease_expired")
        ids = {item["session_id"] for item in snap["delegations"]}
        self.assertEqual(ids, {"dlg-a", "dlg-b"})  # 48h 前的被窗口排除
        parent = next(item for item in snap["delegations"] if item["session_id"] == "dlg-b")
        self.assertEqual(parent["parent_session"], "dlg-a")

        out = tmp / "eye" / "status.json"
        rc = eye_status.main([
            "--ledger-dir", str(ledger), "--out", str(out),
            "--now", now.isoformat(), "--note", "lead 测试",
        ])
        self.assertEqual(rc, 0)
        written = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(written["notes"], "lead 测试")
        self.assertEqual(written["overall"], "alert")

    def test_eye_snapshot_ok_when_empty(self) -> None:
        import eye_status

        tmp = _mkdtemp(self)
        snap = eye_status.build_snapshot(tmp / "missing", now=datetime.now(timezone.utc))
        self.assertEqual(snap["overall"], "ok")
        self.assertEqual(snap["delegations"], [])
        self.assertEqual(snap["anomalies"], [])


if __name__ == "__main__":
    unittest.main()
