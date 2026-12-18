"""声明型字段的机械效果 + lessons / toolbox 候选机制（新增能力）的测试。
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

try:  # 顶层模块发现（默认 -s tests）：导入即固定暂存根，必须在仓库外
    import scratch  # noqa: F401
except ImportError:  # pragma: no cover - 以包方式发现时（-t .）
    from . import scratch  # noqa: F401

from mcv import claims, toolbox
from mcv.board import Blackboard, FactRejected
from mcv.contracts import TaskContract
from mcv.gate import run_gate
from mcv.lessons import LessonStore, suggest_candidates
from mcv.retrieval.retrieve import retrieve

ROOT = Path(__file__).resolve().parents[1]


def py_cmd(code: str) -> str:
    """Build a shell gate command that runs Python code."""

    return f'"{sys.executable}" -c "{code}"'


class TestCitationChecks(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        (self.root / "docs").mkdir()
        (self.root / "docs" / "guide.md").write_text("guide\n", encoding="utf-8")

    def test_existing_path_passes(self):
        result = claims.check_citations(self.root, "见 docs/guide.md 的说明")
        self.assertTrue(result["ok"])
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["cited"][0]["path"], "docs/guide.md")

    def test_missing_path_is_reported(self):
        result = claims.check_citations(self.root, "引用了 docs/NOPE.md")
        self.assertFalse(result["ok"])
        self.assertEqual(result["missing"], ["docs/NOPE.md"])

    def test_prose_is_not_treated_as_path(self):
        result = claims.check_citations(self.root, "例如 e.g. 这种写法不是路径")
        self.assertTrue(result["ok"])
        self.assertEqual(result["missing"], [])

    def test_read_scope_missing_is_listed(self):
        result = claims.check_read_scope(self.root, ["docs/guide.md", "nope/**"])
        self.assertEqual(result["missing"], ["nope/**"])
        self.assertFalse(result["ok"])

    def test_risk_hints_reflect_contract_fields(self):
        contract = TaskContract(
            task_id="T-001",
            goal="g",
            write_scope=["src/**"],
            gate_cmd="x",
            constraints="不得删测试",
            risk_notes="涉及删除操作",
            context_refs=["空转"],
        )
        hints = claims.risk_hints(contract)
        self.assertEqual(len(hints), 3)
        self.assertIn("handoff", " ".join(hints))


class TestRetrievalPolicy(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        (self.root / "lessons.jsonl").write_text(
            json.dumps(
                {
                    "type": "lesson",
                    "gate": "g",
                    "result": "fail",
                    "cause": "cause-word",
                    "fix": "f",
                    "scope": "s",
                    "ts": "2026-01-01T00:00:00+00:00",
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

    def test_max_rounds_limits_layers(self):
        result = retrieve(self.root, "cause-word", scope="all", max_rounds=1)
        self.assertEqual(result["rounds"]["limit"], 1)
        self.assertEqual(result["rounds"]["used"], 1)
        self.assertIn("skills", result["rounds"]["skipped"])
        self.assertIn("external", result["rounds"]["skipped"])

    def test_default_rounds_allow_all_layers(self):
        result = retrieve(self.root, "cause-word", scope="all")
        self.assertEqual(result["rounds"]["limit"], 3)
        self.assertEqual(result["rounds"]["used"], 3)
        self.assertEqual(result["rounds"]["skipped"], [])

    def test_context_refs_expand_the_query(self):
        result = retrieve(
            self.root,
            "cause-word",
            scope="internal",
            contract={"context_refs": ["空转"], "allowed_sources": []},
        )
        self.assertEqual(result.get("query_expanded_with"), ["空转"])

    def test_hits_carry_citations(self):
        result = retrieve(self.root, "cause-word", scope="internal", require_citations=True)
        self.assertTrue(result["citations"]["required"])
        self.assertGreater(result["citations"]["total"], 0)
        self.assertEqual(result["citations"]["uncited"], 0)
        for hit in result["hits"]:
            self.assertTrue(hit.get("citation"))
            self.assertEqual(hit["citation"]["kind"], "file")


class TestFactCitationGate(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        self.bb = Blackboard(self.root)
        self.bb.init(project="demo", goal="demo goal")
        contract = TaskContract(
            task_id="T-001",
            goal="修好 parser 空输入报错",
            write_scope=["src/**"],
            gate_cmd=py_cmd("print('ok')"),
            retry_limit=1,
        )
        self.bb.create_task(contract)
        self.evidence = run_gate(py_cmd("print('ok')"), task_id="T-001", root=self.root)

    def test_fake_citation_is_rejected(self):
        with self.assertRaises(FactRejected):
            self.bb.promote_fact("T-001", "引用了 docs/NOPE.md 的事实", self.evidence["evidence"], 0)

    def test_real_citation_is_accepted_and_recorded(self):
        entry = self.bb.promote_fact(
            "T-001", "证据见 contracts/T-001.md，门禁绿", self.evidence["evidence"], 0
        )
        self.assertEqual(entry["citations"]["missing"], [])
        self.assertIn("contracts/T-001.md", entry["citations"]["cited"])

    def test_fact_without_citation_still_passes(self):
        entry = self.bb.promote_fact("T-001", "门禁绿，没有引用任何文件", self.evidence["evidence"], 0)
        self.assertEqual(entry["citations"]["cited"], [])


class TestLessonCandidates(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)

    def test_suggest_reads_gate_evidence(self):
        run_gate(py_cmd("raise SystemExit(3)"), task_id="T-001", root=self.root)
        items = suggest_candidates(self.root, limit=5)
        self.assertTrue(items)
        self.assertEqual(items[0]["kind"], "fail")
        self.assertEqual(items[0]["result"], "fail")
        self.assertTrue(items[0]["cause"])
        self.assertTrue(items[0]["evidence"].startswith("evidence/"))

    def test_suggest_filters_by_task(self):
        run_gate(py_cmd("raise SystemExit(3)"), task_id="T-001", root=self.root)
        self.assertEqual(suggest_candidates(self.root, task_id="T-999"), [])


class TestToolboxGraduation(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)

    def test_candidates_need_repetition_and_fix(self):
        store = LessonStore(self.root)
        store.add(gate="g", result="fail", cause="c", scope="once")
        report = toolbox.candidates(self.root)
        item = next(row for row in report["candidates"] if row["name"] == "once")
        self.assertFalse(item["eligible"])
        self.assertTrue(item["blocked_by"])

    def test_graduate_writes_and_replaces_section(self):
        store = LessonStore(self.root)
        for _ in range(3):
            store.add(gate="python scripts/verify.py", result="pass", fix="跑一次 verify.py", scope="verify")
        report = toolbox.candidates(self.root)
        item = next(row for row in report["candidates"] if row["name"] == "verify")
        self.assertTrue(item["eligible"])
        self.assertFalse(item["graduated"])

        result = toolbox.graduate(
            self.root, "verify", "改完先跑 verify.py", entry="python scripts/verify.py"
        )
        self.assertTrue(result["ok"])
        self.assertFalse(result["replaced"])
        text = (self.root / "toolbox" / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("## verify", text)

        again = toolbox.graduate(self.root, "verify", "改完先跑 verify.py（更新）")
        self.assertTrue(again["replaced"])
        text2 = (self.root / "toolbox" / "INDEX.md").read_text(encoding="utf-8")
        self.assertEqual(text2.count("## verify"), 1)
        self.assertIn("（更新）", text2)


if __name__ == "__main__":
    unittest.main()
