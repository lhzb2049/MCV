"""MCV 核心行为测试：合同 / 门禁 / 黑板 / AT Field / CLI / 彩蛋。

全部用临时目录，不写真实 memory/ 或仓库运行态。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:  # 顶层模块发现（默认 -s tests）：导入即固定暂存根，必须在仓库外
    import scratch  # noqa: F401
except ImportError:  # pragma: no cover - 以包方式发现时（-t .）
    from . import scratch  # noqa: F401
from unittest import mock

from mcv import branding
from mcv.board import Blackboard, BoardError, FactRejected, HandoffError, TaskNotFound
from mcv.cli import main as cli_main
from mcv.contracts import (
    ContractError,
    RetrievalPolicy,
    TaskContract,
    contract_path,
    load_contract,
    next_task_id,
    parse_contract,
    render_contract,
)
from mcv.gate import run_gate
from mcv.lessons import LessonError, LessonStore
from mcv.warden import check_scope, is_system_path, matches_scope

ROOT = Path(__file__).resolve().parents[1]


def py_cmd(code: str) -> str:
    """Build a shell gate command that runs Python code."""

    return f'"{sys.executable}" -c "{code}"'


def invite(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli_main(argv)
    return code, out.getvalue(), err.getvalue()


def invoke(root: Path, *args: str) -> tuple[int, str, str]:
    return invite(["--root", str(root), *args])


def invoke_json(root: Path, *args: str) -> tuple[int, dict, str]:
    code, out, err = invoke(root, "--json", *args)
    try:
        payload = json.loads(out)
    except json.JSONDecodeError:
        payload = {"_raw": out}
    return code, payload, err


class TestTaskContract(unittest.TestCase):
    def base(self, **overrides):
        data = {
            "task_id": "T-001",
            "goal": "修好 parser 空输入报错",
            "deliverable": "src/parser.py",
            "write_scope": ["src/parser/**", "tests/test_parser.py"],
            "read_scope": ["docs/**"],
            "gate_cmd": "python -m unittest -q",
            "constraints": "只改空输入分支；不要动主流程",
            "risk_notes": "无",
        }
        data.update(overrides)
        return TaskContract(**data)

    def test_roundtrip_preserves_fields_and_retrieval_policy(self):
        contract = self.base(
            gate_timeout_sec=45,
            retry_limit=2,
            trigger_explicit="使用联网搜索查阅官方文档",
            context_refs=["parser", "空输入"],
            retrieval=RetrievalPolicy(
                allow_external=True,
                allowed_sources=["docs", "web"],
                require_citations=False,
                max_retrieval_rounds=2,
            ),
        )
        text = render_contract(contract)
        parsed = parse_contract(text)
        self.assertEqual(parsed.to_dict(), contract.to_dict())
        self.assertIn("- retrieval:", text)
        self.assertIn("allow_external: true", text)
        self.assertIn("require_citations: false", text)

    def test_repository_template_is_parseable(self):
        text = (ROOT / "contracts" / "TEMPLATE.md").read_text(encoding="utf-8")
        contract = parse_contract(text)
        self.assertEqual(contract.task_id, "T-XXX")
        self.assertEqual(contract.gate_timeout_sec, 300)
        self.assertFalse(contract.retrieval.allow_external)
        self.assertEqual(contract.retrieval.max_retrieval_rounds, 3)

    def test_missing_required_fields_rejected(self):
        text = "# Task Contract\n\n- task_id: T-001\n- goal: x\n- write_scope: src/**\n"
        with self.assertRaises(ContractError):
            parse_contract(text)
        with self.assertRaises(ContractError):
            parse_contract(text.replace("- goal: x\n", ""))
        with self.assertRaises(ContractError):
            parse_contract(text.replace("- write_scope: src/**\n", ""))

    def test_external_requires_explicit_trigger(self):
        with self.assertRaises(ContractError):
            self.base(retrieval=RetrievalPolicy(allow_external=True)).validate()
        ok = self.base(
            trigger_explicit="使用联网搜索",
            retrieval=RetrievalPolicy(allow_external=True),
        )
        ok.validate()

    def test_invalid_ids_timeouts_retries_rounds(self):
        for bad in ("", "../T-1", "T 1", "X-001", "T-001/x"):
            with self.assertRaises(ContractError):
                self.base(task_id=bad).validate()
        with self.assertRaises(ContractError):
            self.base(gate_timeout_sec=0).validate()
        with self.assertRaises(ContractError):
            self.base(retry_limit=-1).validate()
        with self.assertRaises(ContractError):
            self.base(retrieval=RetrievalPolicy(max_retrieval_rounds=0)).validate()

    def test_inline_retrieval_and_booleans(self):
        text = "\n".join(
            [
                "# Task Contract",
                "- task_id: T-002",
                "- goal: 查官方文档",
                "- write_scope: docs/**",
                "- gate_cmd: python -m unittest",
                "- trigger_explicit: 使用联网搜索",
                "- retrieval: allow_external=true; allowed_sources=docs,web; require_citations=false; max_retrieval_rounds=2",
                "## 完成回执要求",
            ]
        )
        contract = parse_contract(text)
        self.assertTrue(contract.retrieval.allow_external)
        self.assertEqual(contract.retrieval.allowed_sources, ["docs", "web"])
        self.assertFalse(contract.retrieval.require_citations)
        self.assertEqual(contract.retrieval.max_retrieval_rounds, 2)

    def test_next_task_id_scans_numeric_contracts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "contracts").mkdir()
            for name in ("T-001.md", "T-010.md", "TEMPLATE.md", "T-ABC.md"):
                (root / "contracts" / name).write_text("x", encoding="utf-8")
            self.assertEqual(next_task_id(root), "T-011")
            self.assertEqual(next_task_id(root / "empty"), "T-001")

    def test_contract_path_rejects_traversal(self):
        with self.assertRaises(ContractError):
            contract_path(ROOT, "../escape")


class TestGateRunner(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)

    def test_green_runs_writes_full_evidence_and_returns_result(self):
        result = run_gate(py_cmd("print('hello-mcv')"), task_id="T-101", root=self.root)
        self.assertTrue(result["passed"])
        self.assertEqual(result["exit_code"], 0)
        self.assertFalse(result["timed_out"])
        self.assertIn("hello-mcv", result["stdout_tail"])
        ev_path = self.root / result["evidence"]
        self.assertTrue(ev_path.is_file())
        evidence = json.loads(ev_path.read_text(encoding="utf-8"))
        self.assertEqual(evidence["task_id"], "T-101")
        self.assertTrue(evidence["passed"])
        self.assertIn("hello-mcv", evidence["stdout"])
        self.assertEqual(evidence["exit_code"], 0)
        self.assertIn("cmd", evidence)

    def test_red_exit_code_and_stderr_are_evidence_not_judgement(self):
        result = run_gate(
            py_cmd("import sys; sys.stderr.write('boom-detail'); sys.exit(3)"),
            task_id="T-102",
            root=self.root,
        )
        self.assertFalse(result["passed"])
        self.assertEqual(result["exit_code"], 3)
        self.assertIn("boom-detail", result["stderr_tail"])
        evidence = json.loads((self.root / result["evidence"]).read_text(encoding="utf-8"))
        self.assertFalse(evidence["passed"])
        self.assertIn("boom-detail", evidence["stderr"])

    def test_timeout_exit_124_and_failed(self):
        result = run_gate(py_cmd("import time; time.sleep(3)"), task_id="T-103", timeout=1, root=self.root)
        self.assertFalse(result["passed"])
        self.assertTrue(result["timed_out"])
        self.assertEqual(result["exit_code"], 124)
        self.assertIn("timeout", result["stderr_tail"])

    def test_evidence_names_do_not_collide(self):
        first = run_gate(py_cmd("print(1)"), task_id="T-104", root=self.root)
        second = run_gate(py_cmd("print(2)"), task_id="T-104", root=self.root)
        self.assertNotEqual(first["evidence"], second["evidence"])
        self.assertTrue((self.root / first["evidence"]).is_file())
        self.assertTrue((self.root / second["evidence"]).is_file())

    def test_invalid_task_id_and_empty_cmd_rejected(self):
        with self.assertRaises(ValueError):
            run_gate("echo x", task_id="../evil", root=self.root)
        with self.assertRaises(ValueError):
            run_gate("   ", task_id="T-001", root=self.root)

    def test_standalone_gate_script_json_contract(self):
        script = ROOT / "gates" / "run_gate.py"
        ok = subprocess.run(
            [sys.executable, str(script), "--root", str(self.root), "--task-id", "T-321", "--cmd", py_cmd("print('script-ok')")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        payload = json.loads(ok.stdout)
        self.assertTrue(payload["passed"])
        self.assertTrue((self.root / payload["evidence"]).is_file())

        bad = subprocess.run(
            [sys.executable, str(script), "--root", str(self.root), "--task-id", "T-322", "--cmd", py_cmd("import sys; sys.exit(4)")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(bad.returncode, 1)
        self.assertFalse(json.loads(bad.stdout)["passed"])


class TestBlackboard(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        self.bb = Blackboard(self.root)
        self.bb.init(project="demo", goal="demo goal")

    def make_contract(self, *, task_id="T-001", retry_limit=2, write_scope=None, **overrides):
        data = {
            "task_id": task_id,
            "goal": "修好 parser 空输入报错",
            "deliverable": "src/parser.py",
            "write_scope": write_scope or ["src/**"],
            "gate_cmd": py_cmd("print('ok')"),
            "retry_limit": retry_limit,
        }
        data.update(overrides)
        contract = TaskContract(**data)
        return contract

    def create(self, **kwargs):
        contract = self.make_contract(**kwargs)
        self.bb.create_task(contract)
        return contract

    def gate(self, task_id="T-001", code="print('ok')", **kwargs):
        return run_gate(py_cmd(code), task_id=task_id, root=self.root, **kwargs)

    def test_init_is_idempotent_and_preserves_state(self):
        state = self.bb.read_state()
        state["goal"] = "保留的目标"
        state["blocked"] = True
        self.bb.write_state(state)
        second = self.bb.init(project="ignored", goal="ignored")
        self.assertEqual(second["created"], [])
        after = self.bb.read_state()
        self.assertEqual(after["goal"], "保留的目标")
        self.assertTrue(after["blocked"])
        roundtrip = self.bb.read_state()
        self.assertTrue(roundtrip["blocked"])

    def test_create_task_writes_contract_blackboard_and_state(self):
        contract = self.create()
        self.assertTrue((self.root / "contracts" / "T-001.md").is_file())
        self.assertEqual(load_contract(self.root / "contracts" / "T-001.md").to_dict(), contract.to_dict())
        task = self.bb.read_task("T-001")
        self.assertEqual(task["status"], "in_progress")
        self.assertEqual(task["retry_limit"], 2)
        self.assertIsNone(task["last_gate"])
        state = self.bb.read_state()
        self.assertEqual(state["active_task"], "T-001")
        self.assertEqual(state["gate_status"], "not_run")
        self.assertEqual(state["goal"], contract.goal)
        with self.assertRaises(BoardError):
            self.bb.create_task(contract)

    def test_green_gate_marks_done_and_updates_state(self):
        self.create()
        evidence = self.gate()
        outcome = self.bb.apply_gate("T-001", evidence["evidence"])
        self.assertTrue(outcome["passed"])
        self.assertFalse(outcome["blocked"])
        self.assertEqual(outcome["task"]["status"], "done")
        self.assertEqual(outcome["task"]["last_gate"]["exit"], 0)
        state = self.bb.read_state()
        self.assertEqual(state["gate_status"], "green")
        self.assertFalse(state["blocked"])
        self.assertIn(evidence["evidence"], state["last_evidence"])

    def test_promote_fact_only_with_green_matching_evidence(self):
        self.create()
        green = self.gate()
        self.bb.apply_gate("T-001", green["evidence"])
        entry = self.bb.promote_fact("T-001", "修复后 pytest tests/parser 通过", green["evidence"], 0)
        self.assertEqual(entry["gate_exit"], 0)
        self.assertEqual(entry["task_id"], "T-001")
        facts = self.bb.read_facts()
        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0]["fact"], "修复后 pytest tests/parser 通过")
        self.assertEqual(facts[0]["evidence"], green["evidence"])

        red = self.gate(code="import sys; sys.exit(2)")
        with self.assertRaises(FactRejected):
            self.bb.promote_fact("T-001", "不应该进 FACTS", red["evidence"], 0)
        with self.assertRaises(FactRejected):
            self.bb.promote_fact("T-001", "exit 不匹配", green["evidence"], 1)
        with self.assertRaises(FactRejected):
            self.bb.promote_fact("T-001", "空证据", "evidence/does-not-exist.json", 0)
        with self.assertRaises(FactRejected):
            self.bb.promote_fact("T-001", "   ", green["evidence"], 0)
        self.assertEqual(len(self.bb.read_facts()), 1)

    def test_fact_rejects_forged_outside_and_mismatched_evidence(self):
        self.create()
        (self.root / "evidence").mkdir(exist_ok=True)
        forged = self.root / "evidence" / "T-001-forged.json"
        forged.write_text(json.dumps({"task_id": "T-001", "passed": True, "exit_code": 1}), encoding="utf-8")
        with self.assertRaises(FactRejected):
            self.bb.promote_fact("T-001", "forged", forged, 0)
        outside = self.root / "not-evidence.json"
        outside.write_text(json.dumps({"task_id": "T-001", "passed": True, "exit_code": 0}), encoding="utf-8")
        with self.assertRaises(FactRejected):
            self.bb.promote_fact("T-001", "outside", outside, 0)
        mismatch = self.gate(task_id="T-999")
        with self.assertRaises(FactRejected):
            self.bb.promote_fact("T-001", "wrong task", mismatch["evidence"], 0)
        self.assertEqual(self.bb.read_facts(), [])

    def test_retry_limit_exceeded_creates_handoff_and_blocks(self):
        self.create(retry_limit=1)
        first = self.gate(code="import sys; sys.exit(2)")
        outcome1 = self.bb.apply_gate("T-001", first["evidence"])
        self.assertEqual(outcome1["task"]["status"], "in_progress")
        self.assertEqual(outcome1["task"]["retry_count"], 1)
        self.assertEqual(outcome1["task"]["handoff"], "")
        self.assertFalse(self.bb.read_state()["blocked"])
        second = self.gate(code="import sys; sys.stderr.write('second-fail'); sys.exit(2)")
        outcome2 = self.bb.apply_gate("T-001", second["evidence"])
        self.assertTrue(outcome2["blocked"])
        self.assertEqual(outcome2["task"]["retry_count"], 2)
        self.assertEqual(outcome2["handoff"], "handoff/T-001.json")
        self.assertTrue((self.root / outcome2["handoff"]).is_file())
        handoff = json.loads((self.root / outcome2["handoff"]).read_text(encoding="utf-8"))
        self.assertEqual(handoff["reason"], "retry_exceeded")
        self.assertTrue(handoff["ask"])
        self.assertTrue(handoff["options"])
        self.assertIn(second["evidence"], handoff["evidence"])
        state = self.bb.read_state()
        self.assertTrue(state["blocked"])
        self.assertIn("awaiting human", state["current_stage"])

    def test_manual_handoff_validation_and_state(self):
        self.create()
        with self.assertRaises(HandoffError):
            self.bb.create_handoff("T-001", "ambiguous", "")
        with self.assertRaises(HandoffError):
            self.bb.create_handoff("T-001", "bogus", "需要一个决定")
        with self.assertRaises(TaskNotFound):
            self.bb.create_handoff("T-404", "ambiguous", "缺少任务")
        result = self.bb.create_handoff("T-001", "ambiguous", "需要选择 A 或 B", options=["A", "B"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["handoff"], "handoff/T-001.json")
        data = json.loads((self.root / "handoff" / "T-001.json").read_text(encoding="utf-8"))
        self.assertEqual(data["reason"], "ambiguous")
        self.assertEqual(data["options"], ["A", "B"])
        self.assertEqual(self.bb.read_task("T-001")["status"], "blocked")
        self.assertTrue(self.bb.read_state()["blocked"])
        self.assertEqual(self.bb.read_handoff("T-001")["data"]["ask"], "需要选择 A 或 B")

    def test_list_tasks_and_unknown_task(self):
        self.create(task_id="T-001")
        self.create(task_id="T-002")
        self.assertEqual([t["task_id"] for t in self.bb.list_tasks()], ["T-001", "T-002"])
        with self.assertRaises(TaskNotFound):
            self.bb.read_task("T-404")
        with self.assertRaises(BoardError):
            self.bb.read_task("../x")

    def test_handoff_defaults_to_last_gate_evidence(self):
        self.create()
        red = self.gate(code="import sys; sys.exit(2)")
        self.bb.apply_gate("T-001", red["evidence"])
        result = self.bb.create_handoff("T-001", "ambiguous", "请确认下一步")
        self.assertEqual(result["data"]["evidence"], [red["evidence"]])


class TestWarden(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.base = Path(self.td.name)
        self.root = self.base / "proj"
        self.root.mkdir()
        self.bb = Blackboard(self.root)
        self.bb.init()
        self.contract = TaskContract(
            task_id="T-001",
            goal="只改 src",
            write_scope=["src/**", "tests/*.py"],
            gate_cmd="python -m unittest",
        )
        self.bb.create_task(self.contract)

    def test_glob_matching(self):
        self.assertTrue(matches_scope("src/a.py", ["src/**"]))
        self.assertTrue(matches_scope("src/parser/deep/x.py", ["src/**"]))
        self.assertTrue(matches_scope("tests/test_a.py", ["tests/*.py"]))
        self.assertFalse(matches_scope("config/settings.json", ["src/**", "tests/*.py"]))
        self.assertTrue(matches_scope("anything", ["**"]))
        self.assertFalse(matches_scope("src2/a.py", ["src/**"]))

    def test_check_scope_allows_scope_and_system_paths(self):
        paths = [
            "src/a.py",
            "evidence/T-001-x.json",
            "blackboard/tasks/T-001.json",
            "handoff/T-001.json",
            "mcv/retrieval/evidence_store/a.json",
            "contracts/T-001.md",
        ]
        result = check_scope(self.root, self.contract, paths)
        self.assertTrue(result["ok"])
        self.assertEqual(result["error"], "")
        self.assertEqual(result["violations"], [])
        self.assertEqual(result["checked"], 1)
        self.assertIn("evidence/T-001-x.json", result["skipped_system"])
        self.assertTrue(is_system_path("blackboard/STATE.md", "T-001"))
        self.assertFalse(is_system_path("contracts/T-002.md", "T-001"))

    def test_denied_path_writes_scope_evidence_and_changes_nothing(self):
        result = check_scope(self.root, self.contract, ["src/a.py", "config/settings.json"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "path_denied")
        self.assertEqual(result["violations"], ["config/settings.json"])
        self.assertTrue(result["evidence"])
        ev = json.loads((self.root / result["evidence"]).read_text(encoding="utf-8"))
        self.assertEqual(ev["kind"], "scope_denial")
        self.assertFalse(ev["passed"])
        self.assertEqual(ev["exit_code"], 126)
        self.assertIn("config/settings.json", ev["violations"])
        self.assertFalse((self.root / "config" / "settings.json").exists())

    def test_absolute_path_outside_root_is_violation(self):
        outside = self.base / "outside.txt"
        outside.write_text("x", encoding="utf-8")
        result = check_scope(self.root, self.contract, [str(outside)], write_evidence=False)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "path_denied")
        self.assertTrue(result["violations"])
        self.assertEqual(result["evidence"], "")
        permissive = TaskContract(
            task_id="T-002", goal="all paths must still stay inside root", write_scope=["**"], gate_cmd="x"
        )
        relative_escape = check_scope(self.root, permissive, ["../outside.txt"], write_evidence=False)
        self.assertFalse(relative_escape["ok"])
        self.assertEqual(relative_escape["error"], "path_denied")
        self.assertEqual(relative_escape["violations"], ["../outside.txt"])

    def test_cli_scope_denied_exit_2_json_suppresses_banner_log(self):
        with mock.patch.dict(os.environ, {"MCV_EASTER_EGG": "1"}, clear=False):
            code, payload, err = invoke_json(self.root, "check-scope", "--task", "T-001", "--path", "config/x.json")
            self.assertEqual(code, 2)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error"], "path_denied")
            self.assertTrue(payload["evidence"])
            self.assertNotIn("[AT FIELD]", err)
            code2, _, err2 = invoke(self.root, "check-scope", "--task", "T-001", "--path", "config/x.json")
            self.assertEqual(code2, 2)
            self.assertIn("[AT FIELD] path_escape rejected — write_scope violated", err2)

    def test_cli_scope_ok_exit_0(self):
        code, payload, _ = invoke_json(self.root, "check-scope", "--task", "T-001", "--path", "src/a.py")
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])

    @unittest.skipUnless(shutil.which("git"), "git 不在 PATH")
    def test_git_changed_paths_feed_scope_check(self):
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "mcv-test",
            "GIT_AUTHOR_EMAIL": "mcv-test@example.invalid",
            "GIT_COMMITTER_NAME": "mcv-test",
            "GIT_COMMITTER_EMAIL": "mcv-test@example.invalid",
        }
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True, capture_output=True)
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-q", "-m", "seed"], cwd=self.root, check=True, capture_output=True, env=env)
        (self.root / "src").mkdir(exist_ok=True)
        (self.root / "src" / "a.py").write_text("x=1\n", encoding="utf-8")
        (self.root / "config").mkdir(exist_ok=True)
        (self.root / "config" / "x.json").write_text("{}\n", encoding="utf-8")
        result = check_scope(self.root, self.contract)
        self.assertFalse(result["ok"])
        self.assertEqual(result["violations"], ["config/x.json"])
        self.assertTrue(result["evidence"])
        # 再跑一次确认 evidence 文件被视作系统路径，不算越界
        payload = check_scope(self.root, self.contract)
        self.assertTrue(payload["evidence"])
        self.assertNotIn(payload["evidence"], payload["violations"])


class TestCliAndBranding(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        code, payload, _ = invoke_json(self.root, "init", "--project", "demo")
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])

    def test_full_cli_loop(self):
        code, created, _ = invoke_json(
            self.root,
            "new-task",
            "--goal",
            "修好 parser 空输入报错",
            "--deliverable",
            "src/parser.py",
            "--write-scope",
            "src/**",
            "--gate-cmd",
            py_cmd("print('ok')"),
            "--retry-limit",
            "1",
        )
        self.assertEqual(code, 0, created)
        self.assertEqual(created["data"]["task_id"], "T-001")
        code, gate, _ = invoke_json(self.root, "gate", "--task", "T-001")
        self.assertEqual(code, 0, gate)
        self.assertTrue(gate["passed"])
        self.assertEqual(gate["board"]["task"]["status"], "done")
        evidence = gate["evidence"]
        code, fact, _ = invoke_json(
            self.root,
            "promote-fact",
            "--task",
            "T-001",
            "--text",
            "修复后 pytest tests/parser 通过",
            "--evidence",
            evidence,
            "--gate-exit",
            "0",
        )
        self.assertEqual(code, 0, fact)
        self.assertEqual(fact["entry"]["evidence"], evidence)
        code, added, _ = invoke_json(
            self.root,
            "lesson",
            "add",
            "--gate",
            "pytest tests/parser -q",
            "--result",
            "fail",
            "--cause",
            "parser 空输入未处理",
            "--fix",
            "guard clause",
        )
        self.assertEqual(code, 0, added)
        code, listed, _ = invoke_json(self.root, "lesson", "list")
        self.assertEqual(code, 0)
        self.assertEqual(listed["count"], 1)
        code, status, _ = invoke_json(self.root, "status", "--task", "T-001")
        self.assertEqual(code, 0)
        self.assertEqual(status["state"]["gate_status"], "green")
        code, retrieval, _ = invoke_json(self.root, "retrieve", "空输入", "--scope", "internal")
        self.assertEqual(code, 0)
        self.assertTrue(retrieval["hits"])
        self.assertTrue(any(hit["kind"] == "lesson" for hit in retrieval["hits"]))
        full_ref = next(hit["full_ref"] for hit in retrieval["hits"] if hit["kind"] == "contract")
        code, full, _ = invoke_json(self.root, "retrieve", "--full", full_ref)
        self.assertEqual(code, 0)
        self.assertIn("parser", full["content"])

    def test_cli_gate_red_with_retry_zero_blocks_and_handoff(self):
        invoke_json(
            self.root,
            "new-task",
            "--goal",
            "故意失败",
            "--write-scope",
            "src/**",
            "--gate-cmd",
            py_cmd("import sys; sys.stderr.write('bad-news'); sys.exit(7)"),
            "--retry-limit",
            "0",
        )
        code, gate, _ = invoke_json(self.root, "gate", "--task", "T-001")
        self.assertEqual(code, 1)
        self.assertFalse(gate["passed"])
        self.assertTrue(gate["board"]["blocked"])
        self.assertEqual(gate["board"]["handoff"], "handoff/T-001.json")
        self.assertTrue((self.root / "handoff" / "T-001.json").is_file())
        code, listing, _ = invoke_json(self.root, "handoff")
        self.assertEqual(code, 0)
        self.assertEqual(len(listing["handoffs"]), 1)
        self.assertEqual(listing["handoffs"][0]["data"]["reason"], "retry_exceeded")
        code, status, _ = invoke_json(self.root, "status")
        self.assertTrue(status["state"]["blocked"])

    def test_cli_manual_handoff_and_errors(self):
        invoke_json(
            self.root, "new-task", "--goal", "需要决定", "--write-scope", "src/**", "--gate-cmd", py_cmd("print('ok')")
        )
        code, payload, _ = invoke_json(
            self.root,
            "handoff",
            "--task",
            "T-001",
            "--reason",
            "ambiguous",
            "--ask",
            "选 A 还是 B？",
            "--option",
            "A",
            "--option",
            "B",
        )
        self.assertEqual(code, 0)
        self.assertEqual(payload["data"]["options"], ["A", "B"])
        code, payload, _ = invoke_json(self.root, "gate")
        self.assertEqual(code, 2)
        self.assertFalse(payload["ok"])
        code, payload, _ = invoke_json(self.root, "retrieve")
        self.assertEqual(code, 2)
        self.assertFalse(payload["ok"])
        code, payload, _ = invoke_json(self.root, "status", "--task", "T-404")
        self.assertEqual(code, 2)
        self.assertFalse(payload["ok"])
        code, payload, _ = invoke_json(self.root, "new-task", "--task-id", "bad id", "--goal", "x", "--write-scope", "src/**", "--gate-cmd", "x")
        self.assertEqual(code, 2)
        self.assertEqual(payload["error"], "contract_error")

    def test_cli_external_requires_trigger_and_contract_cannot_be_overridden(self):
        docs = self.root / "docs"
        docs.mkdir()
        (docs / "guide.md").write_text("证据链：外部资料必须带来源。\n", encoding="utf-8")
        code, payload, _ = invoke_json(
            self.root,
            "new-task",
            "--goal",
            "外调查阅",
            "--write-scope",
            "docs/**",
            "--gate-cmd",
            py_cmd("print('ok')"),
            "--allow-external",
        )
        self.assertEqual(code, 2)
        self.assertEqual(payload["error"], "contract_error")
        self.assertFalse((self.root / "contracts" / "T-001.md").exists())

        code, payload, _ = invoke_json(
            self.root,
            "new-task",
            "--goal",
            "外调查阅",
            "--write-scope",
            "docs/**",
            "--gate-cmd",
            py_cmd("print('ok')"),
        )
        self.assertEqual(code, 0)
        code, result, _ = invoke_json(
            self.root,
            "retrieve",
            "证据链",
            "--scope",
            "external",
            "--source",
            "docs/guide.md",
            "--task",
            "T-001",
            "--allow-external",
        )
        self.assertEqual(code, 0)
        self.assertEqual(result["hits"], [])
        self.assertIn("allow_external=false", result["reason"])
        code, payload, _ = invoke_json(
            self.root,
            "new-task",
            "--goal",
            "外调查阅 2",
            "--write-scope",
            "docs/**",
            "--gate-cmd",
            py_cmd("print('ok')"),
            "--allow-external",
            "--trigger-explicit",
            "使用本地文档检索",
        )
        self.assertEqual(code, 0)
        self.assertEqual(payload["data"]["task_id"], "T-002")
        code, result, _ = invoke_json(
            self.root,
            "retrieve",
            "证据链",
            "--scope",
            "external",
            "--source",
            "docs/guide.md",
            "--task",
            "T-002",
            "--top-k",
            "2",
        )
        self.assertEqual(code, 0)
        self.assertTrue(result["hits"])
        hit = result["hits"][0]
        self.assertEqual(hit["kind"], "doc")
        self.assertTrue(hit["provenance"]["untrusted"])
        self.assertTrue((self.root / hit["ref"].split("#")[0]).is_file())
        code, full, _ = invoke_json(self.root, "retrieve", "--full", hit["ref"])
        self.assertEqual(code, 0)
        self.assertIn("证据链", full["content"])

    def test_version_output_and_json_flag_quiet_mode(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                cli_main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("MCV 1.0.0 — answer=42, towel=onboard", out.getvalue())
        out2 = io.StringIO()
        with contextlib.redirect_stdout(out2):
            code = cli_main(["version"])
        self.assertEqual(code, 0)
        self.assertIn("answer=42", out2.getvalue())

    def test_init_celebrates_only_after_fresh_deploy_in_human_tty(self):
        class FakeTTY(io.StringIO):
            def isatty(self):
                return True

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
        fresh = Path(self.td.name) / "fresh" / "nested"
        fresh_json = Path(self.td.name) / "fresh-json"
        with mock.patch.dict(os.environ, env, clear=True), mock.patch(
            "mcv.cli.branding.enqueue_celebration",
            return_value={"audio_scheduled": True, "notification_scheduled": True},
        ) as celebrate:
            first = FakeTTY()
            with contextlib.redirect_stdout(first), contextlib.redirect_stderr(io.StringIO()):
                code = cli_main(["--root", str(fresh), "init", "--project", "fresh"])
            self.assertEqual(code, 0)
            self.assertIn("[MCV] Misaka-CentralDogma-Vehicle", first.getvalue())
            self.assertIn("[GEOFRONT] deploy complete", first.getvalue())
            self.assertEqual(celebrate.call_count, 1)
            self.assertTrue(celebrate.call_args.kwargs["tty"])
            self.assertFalse(celebrate.call_args.kwargs["json_mode"])
            self.assertEqual(Path(celebrate.call_args.args[0]), ROOT)
            self.assertEqual(celebrate.call_args.args[1], "deploy")
            self.assertIn("Geofront 展开完成", celebrate.call_args.args[3])
            for rel in (
                "contracts/TEMPLATE.md",
                "handoff/TEMPLATE.json",
                "toolbox/INDEX.md",
                "moss/INDEX.md",
                "blackboard/STATE.md",
            ):
                self.assertTrue((fresh / rel).is_file(), rel)
            self.assertNotIn("gates/run_gate.py", (fresh / "moss" / "INDEX.md").read_text(encoding="utf-8"))

            again = FakeTTY()
            with contextlib.redirect_stdout(again), contextlib.redirect_stderr(io.StringIO()):
                code = cli_main(["--root", str(fresh), "init"])
            self.assertEqual(code, 0)
            self.assertNotIn("[GEOFRONT] deploy complete", again.getvalue())
            self.assertEqual(celebrate.call_count, 1)

            status = FakeTTY()
            with contextlib.redirect_stdout(status), contextlib.redirect_stderr(io.StringIO()):
                code = cli_main(["--root", str(fresh), "status"])
            self.assertEqual(code, 0)
            self.assertNotIn("[GEOFRONT] deploy complete", status.getvalue())
            self.assertEqual(celebrate.call_count, 1)

            json_init = FakeTTY()
            with contextlib.redirect_stdout(json_init), contextlib.redirect_stderr(io.StringIO()):
                code = cli_main(["--root", str(fresh_json), "--json", "init"])
            self.assertEqual(code, 0)
            self.assertNotIn("[MCV]", json_init.getvalue())
            # CLI 仍把判定交给 branding；mock 记录到 json_mode=True，真实函数会因 human_mode 返回 False。
            self.assertEqual(celebrate.call_count, 2)
            self.assertTrue(celebrate.call_args.kwargs["json_mode"])


class TestBranding(unittest.TestCase):
    def _env(self, **extra):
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
        env.update(extra)
        return mock.patch.dict(os.environ, env, clear=True)

    def test_banner_only_for_interactive_humans(self):
        with self._env(MCV_EASTER_EGG="1"):
            stream = io.StringIO()
            self.assertTrue(branding.print_banner(stream, tty=True))
            text = stream.getvalue()
            self.assertIn("[MCV] Misaka-CentralDogma-Vehicle", text)
            self.assertIn("Terminal Dogma locked", text)
            self.assertFalse(branding.print_banner(io.StringIO(), tty=False))
            self.assertFalse(branding.print_banner(io.StringIO(), tty=True, quiet=True))
            self.assertFalse(branding.print_banner(io.StringIO(), tty=True, json_mode=True))
            env_ci = self._env(MCV_EASTER_EGG="1", CI="1")
            with env_ci:
                self.assertFalse(branding.print_banner(io.StringIO(), tty=True))

    def test_egg_force_enables_audio_and_notifications_without_tty(self):
        with self._env(MCV_EASTER_EGG="1", MCV_EGG_FORCE="1"):
            self.assertTrue(branding.force_enabled())
            self.assertTrue(branding.human_mode(False, False, False))
            self.assertTrue(branding.audio_enabled(False, False, False))
            # 显式 --quiet / --json 仍然关闭彩蛋；force 只放宽 tty/CI。
            self.assertFalse(branding.human_mode(False, True, False))
            self.assertFalse(branding.human_mode(False, False, True))
            self.assertFalse(branding.audio_enabled(False, False, True))
            # 横幅会污染 stdout，所以即使 force 也只在 TTY 打印。
            self.assertFalse(branding.print_banner(io.StringIO(), tty=False))
            self.assertTrue(branding.print_banner(io.StringIO(), tty=True))
            if sys.platform == "win32":
                with mock.patch(
                    "mcv.branding._run_powershell_file", return_value=True
                ) as launch:
                    self.assertTrue(branding.play_cue(ROOT, "connect-success", tty=False))
                    self.assertTrue(branding.send_notification("T", "M", tty=False))
                    self.assertEqual(launch.call_count, 2)
        with self._env(MCV_EASTER_EGG="0", MCV_EGG_FORCE="1"):
            self.assertFalse(branding.human_mode(False, False, False))
            self.assertFalse(branding.audio_enabled(False, False, False))

    def test_egg_disabled_and_log_messages(self):
        with self._env(MCV_EASTER_EGG="1"):
            stream = io.StringIO()
            branding.log_path_denied(stream)
            self.assertEqual(stream.getvalue().strip(), "[AT FIELD] path_escape rejected — write_scope violated")
        with self._env(MCV_EASTER_EGG="0"):
            self.assertFalse(branding.human_mode(True, False, False))
            stream = io.StringIO()
            branding.log_path_denied(stream)
            self.assertEqual(stream.getvalue(), "")

    def test_play_sync_plays_deploy_wav(self):
        if sys.platform != "win32":
            self.skipTest("winsound 仅在 Windows 可用")
        import winsound

        with mock.patch("winsound.PlaySound") as play_sound:
            branding.play_sync(ROOT)
            play_sound.assert_called_once_with(
                str(ROOT.resolve() / "assets" / "mcv_deploy.wav"), winsound.SND_FILENAME
            )


class TestLessons(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        self.store = LessonStore(self.root)

    def test_add_and_list_roundtrip(self):
        entry = self.store.add(gate="pytest -q", result="fail", cause="empty input", fix="guard clause", scope="src/**", tags=["parser"])
        self.assertEqual(entry["type"], "lesson")
        all_entries = self.store.entries()
        self.assertEqual(len(all_entries), 1)
        self.assertEqual(all_entries[0]["fix"], "guard clause")
        self.assertEqual(all_entries[0]["tags"], ["parser"])

    def test_validation(self):
        with self.assertRaises(LessonError):
            self.store.add(gate="", result="fail", cause="x")
        with self.assertRaises(LessonError):
            self.store.add(gate="pytest", result="unknown", cause="x")
        with self.assertRaises(LessonError):
            self.store.add(gate="pytest", result="fail")
        self.assertFalse(self.store.path.exists())

    def test_append_repairs_missing_trailing_newline(self):
        self.store.path.write_text('{"gate":"old","result":"pass","fix":"old sop"}', encoding="utf-8")
        self.store.add(gate="new", result="sop", fix="new sop")
        lines = self.store.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])["gate"], "old")
        self.assertEqual(json.loads(lines[1])["gate"], "new")


class TestRootResolutionAndScopeErrors(unittest.TestCase):
    """新根解析与 AT Field 报错路径（根标记 / 非 git 根）。"""

    def test_cli_root_follows_marker_above_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            Blackboard(root).init(project="demo")
            sub = root / "sub"
            sub.mkdir()
            cwd = os.getcwd()
            os.chdir(sub)
            try:
                code, out, err = invite(["--json", "init", "--project", "demo"])
            finally:
                os.chdir(cwd)
            payload = json.loads(out)
            self.assertEqual(code, 0, err)
            self.assertEqual(Path(payload["root"]), root.resolve())

    def test_cli_scope_reports_git_unavailable_without_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bb = Blackboard(root)
            bb.init(project="demo")
            contract = TaskContract(
                task_id="T-001",
                goal="修好 parser 空输入报错",
                write_scope=["src/parser/**"],
                gate_cmd=py_cmd("print(1)"),
            )
            bb.create_task(contract)
            with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(root)}):
                code, payload, err = invoke_json(root, "check-scope", "--task", "T-001")
            self.assertEqual(code, 2)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error"], "scope_check_unavailable")
            self.assertIn("--path", payload["reason"])
            self.assertNotIn("Traceback", err)

    def test_marker_and_launchers_are_system_paths(self):
        self.assertTrue(is_system_path(".mcv-root", "T-001"))
        self.assertTrue(is_system_path("mcv.cmd", "T-001"))
        self.assertTrue(is_system_path("bin/mcv", "T-001"))


if __name__ == "__main__":
    unittest.main()
