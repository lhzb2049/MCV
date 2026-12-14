"""协作拓扑（Owner / Lead / Sub-lead / Eye）的契约测试。"""

from __future__ import annotations

import json
import os
import subprocess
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


class TestEyeMemoryDigest(unittest.TestCase):
    def _db(self, path: Path) -> None:
        import sqlite3

        conn = sqlite3.connect(str(path))
        conn.executescript(
            """
            create table experiences(id integer primary key, task_summary text, successful_sop text, timestamp text, layer text);
            create table usage_events(id integer primary key, timestamp text, kind text, task_summary text, provider text,
              skills text, llm_calls integer, prompt_tokens integer, completion_tokens integer, elapsed_ms integer,
              status text, bypass integer, experience_id integer);
            create table run_metrics(id integer primary key, task_summary text, total_tokens integer, steps integer,
              hitl_denials integer, status text, timestamp text);
            """
        )
        conn.execute("insert into experiences values(1,'t1','sop1','2026-12-13T00:00:00+00:00','L4')")
        conn.execute("insert into experiences values(2,'t2','sop2','2026-12-14T00:00:00+00:00','L2')")
        conn.execute("insert into usage_events values(1,'2026-12-14T00:00:00+00:00','run','t','mock','[]',1,100,50,10,'ok',0,1)")
        conn.execute("insert into usage_events values(2,'2026-12-01T00:00:00+00:00','delegation','t','mock','[]',0,0,30,0,'failed',0,null)")
        conn.execute("insert into run_metrics values(1,'t',0,0,0,'ok','2026-12-14T00:00:00+00:00')")
        conn.commit()
        conn.close()

    def test_memory_digest_reads_db_and_knowledge(self) -> None:
        import eye_memory

        tmp = _mkdtemp(self)
        db = tmp / "experience.sqlite3"
        self._db(db)
        hits = tmp / "knowledge_hits.jsonl"
        hits.write_text(
            json.dumps({"at": "2026-12-14T00:00:00+00:00", "ids": ["a", "b"]}) + "\n"
            + json.dumps({"at": "2026-12-14T00:01:00+00:00", "ids": ["b"]}) + "\n",
            encoding="utf-8",
        )
        handoff = tmp / "handoff.md"
        handoff.write_text("---\nupdated_at: 2026-12-14T00:00:00+00:00\nstatus: active\n---\n\n## 进度\n- x\n", encoding="utf-8")
        now = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
        digest = eye_memory.build_memory_digest(
            memory_db=db, ledger_dir=tmp / "none", handoff_path=handoff,
            knowledge_hits=hits, now=now, recent_days=7,
        )
        self.assertEqual(digest["schema"], "moss-eye-memory-v1")
        self.assertEqual(digest["experiences"]["total"], 2)
        self.assertEqual(digest["experiences"]["by_layer"], {"L2": 1, "L4": 1})
        self.assertEqual(digest["experiences"]["recent"][0]["id"], 2)
        self.assertEqual(digest["usage"]["prompt_tokens"], 100)
        self.assertEqual(digest["usage"]["recent"]["events"], 1)
        self.assertEqual(digest["delegations"]["total"], 0)
        self.assertEqual(digest["knowledge"], {"hits_lines": 2, "unique_ids": 2, "last_at": "2026-12-14T00:01:00+00:00"})
        self.assertEqual(digest["handoff"]["front_matter_blocks"], 1)
        self.assertEqual(digest["anomalies"], [])

    def test_memory_digest_flags_duplicate_handoff(self) -> None:
        import eye_memory

        tmp = _mkdtemp(self)
        handoff = tmp / "handoff.md"
        handoff.write_text(
            "---\nupdated_at: 2026-12-14T00:00:00+00:00\nstatus: active\n---\n"
            "---\nupdated_at: 2026-12-14T01:00:00+00:00\nstatus: done\n---\n\n## 进度\n",
            encoding="utf-8",
        )
        digest = eye_memory.build_memory_digest(
            memory_db=tmp / "missing.sqlite3", ledger_dir=tmp / "none",
            handoff_path=handoff, knowledge_hits=tmp / "none.jsonl",
            now=datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc),
        )
        kinds = [a["kind"] for a in digest["anomalies"]]
        self.assertIn("handoff_duplicate_frontmatter", kinds)
        self.assertIn("memory_db_missing", kinds)

    def test_handoff_write_strips_incoming_frontmatter(self) -> None:
        from core.handoff import HandoffStore

        tmp = _mkdtemp(self)
        store = HandoffStore(tmp)
        result = store.write(
            "---\nupdated_at: 2026-12-14T00:00:00+00:00\nstatus: old\n---\n\n## 进度\n- 新内容\n",
            session="lead", status="active",
        )
        self.assertTrue(result["ok"], result)
        raw = (tmp / "memory" / "handoff.md").read_text(encoding="utf-8")
        fences = [line for line in raw.splitlines() if line.strip() == "---"]
        self.assertEqual(len(fences), 2, raw)  # 只有一段 front-matter
        self.assertIn("## 进度", raw)
        self.assertNotIn("status: old", raw)


class TestRepoSkillsCheck(unittest.TestCase):
    def test_repo_skills_check_passes(self) -> None:
        import check_skills

        total, problems = check_skills.check_repo_skills(ROOT)
        self.assertEqual(problems, [], problems)
        self.assertEqual(total, 15)

    def test_repo_skills_check_flags_missing_and_unregistered(self) -> None:
        import check_skills

        tmp = _mkdtemp(self)
        (tmp / "skills").mkdir()
        entry = {
            "name": "ghost", "title": "t", "summary": "s", "tags": ["x"],
            "risk": "low", "module": "skills.ghost", "entry": "run", "params": {},
            "example": {"type": "skill_call"},
        }
        (tmp / "skills" / "skill_registry.json").write_text(
            json.dumps({"skills": [entry]}), encoding="utf-8"
        )
        (tmp / "skills" / "stray.py").write_text("def run(p):\n    return {}\n", encoding="utf-8")
        total, problems = check_skills.check_repo_skills(tmp)
        self.assertEqual(total, 1)
        joined = " | ".join(problems)
        self.assertIn("ghost", joined)
        self.assertIn("stray", joined)


class TestGrillDirOverride(unittest.TestCase):
    def test_grill_session_dir_follows_override(self) -> None:
        from core.grill import GrillSession

        tmp = _mkdtemp(self)
        root = tmp / "root"
        grill_dir = tmp / "mem" / "grill"
        session = GrillSession("隔离目录测试", root=root, dir=grill_dir)
        session.save()
        self.assertTrue((grill_dir / "latest.json").is_file())
        self.assertFalse((root / "memory" / "grill").exists())
        loaded = GrillSession.load("latest", root=root, dir=grill_dir)
        self.assertEqual(loaded.session_id, session.session_id)


class TestConsoleEncoding(unittest.TestCase):
    """CI 的 Windows runner 控制台是 cp1252：中文输出不能把审批/技能自检弄崩。"""

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "cp1252"
        env.pop("PYTHONUTF8", None)
        return env

    def test_hitl_output_survives_cp1252(self) -> None:
        code = (
            "from core.hitl import HITLInterceptor\n"
            "g = HITLInterceptor('agents/HITL_RULES.md', auto='deny')\n"
            "d = g.require('send_email', {'to': 'a@b.c'})\n"
            "assert not d.approved\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", env=self._env(), timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_check_skills_output_survives_cp1252(self) -> None:
        proc = subprocess.run(
            [sys.executable, "scripts/check_skills.py"], cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", env=self._env(), timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
