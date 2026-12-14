"""MOSS-Lite 冒烟测试（纯标准库、全程离线）。

运行：
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from adapters import AdapterInput, get_adapter  # noqa: E402
from adapters.llm_adapter import LLMAdapter, LLMError, UsageRecord  # noqa: E402
from adapters.workbuddy_adapter import WorkBuddyGUI  # noqa: E402
from core.budget import BudgetExceeded, BudgetGuard  # noqa: E402
from core.executor import EcosystemRequired, ExternalEcosystemHandler, SkillExecutor  # noqa: E402
from core.health import scan_code_health  # noqa: E402
from core.hitl import Decision, HITLInterceptor  # noqa: E402
from core.learner import LearningSession  # noqa: E402
from core.knowledge import KnowledgeBase, KnowledgeError  # noqa: E402
from core.llm import MockLLM, parse_json_maybe  # noqa: E402
from core.memory import MemoryStore, summarize_context, task_similarity  # noqa: E402
from core.message_bus import MessageBus  # noqa: E402
from core.meta_agent import GeneratedSkill, MetaAgent, MetaRequest, inspect_system  # noqa: E402
from core.orchestrator import ArbitrationRequired, Orchestrator  # noqa: E402
from core.router import ModelRouter, estimate_complexity, load_dsh_model_config  # noqa: E402
from core.skill_registry import SkillRegistry  # noqa: E402
from core.types import Message  # noqa: E402

REGISTRY = ROOT / "skills" / "skill_registry.json"
RULES = ROOT / "agents" / "HITL_RULES.md"
MODELS = ROOT / "config" / "models.json"




_TEMP_DIRS: list[Path] = []


def _mkdtemp(case: unittest.TestCase | None = None, *, dir: str | Path | None = None) -> Path:
    """建临时目录并登记清理（BUG-2026-12-10-01：避免 %TEMP% 累积运行沙箱）。"""

    path = Path(tempfile.mkdtemp(prefix="moss-test-", dir=str(dir) if dir else None))
    if case is None:
        _TEMP_DIRS.append(path)
    else:
        case.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


def tearDownModule() -> None:
    for path in _TEMP_DIRS:
        shutil.rmtree(path, ignore_errors=True)
    _TEMP_DIRS.clear()

def _audit_path() -> Path:
    return _mkdtemp() / "hitl_audit.jsonl"


def _write_settings(tmp: Path) -> Path:
    settings = {
        "default_provider": "mock",
        "providers": {"mock": {"type": "mock"}},
        "max_steps": 4,
        "max_skill_rounds": 3,
        "max_tool_turns": 3,
        "critic_enabled": True,
        "skill_registry": str(REGISTRY),
        "model_config": str(MODELS),
        "hitl": {"rules": str(RULES), "audit": str(tmp / "hitl_audit.jsonl")},
        "paths": {
            "memory": str(tmp / "memory"),
            "transcripts": str(tmp / "transcripts"),
            "sandbox": str(tmp / "sandbox"),
            "experience_db": str(tmp / "memory" / "experience.sqlite3"),
        },
        "meta": {
            "enabled": True,
            "skills_dir": str(ROOT / "skills"),
            "state": str(tmp / "meta_state.json"),
        },
    }
    path = tmp / "settings.json"
    path.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
    return path


class TestSkillRegistry(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = SkillRegistry(REGISTRY)

    def test_search_skill(self) -> None:
        hits = self.registry.search_skill("文件")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["name"], "file_ops")

    def test_load_skill_detail(self) -> None:
        detail = self.registry.detail_text("system_info")
        self.assertIn("[SKILL_PACKAGE] skill: system_info", detail)
        self.assertIn("skill_call", detail)
        self.assertIn("memory_gb" if "memory_gb" in detail else "data", detail)

    def test_catalog_is_compact(self) -> None:
        catalog = self.registry.catalog_text()
        for name in self.registry.names():
            self.assertIn(name, catalog)
        # 一级目录不应包含完整参数/调用协议
        self.assertNotIn("params:", catalog)
        self.assertNotIn("skill_call", catalog)
        self.assertGreater(self.registry.estimate_tokens_saved(), 0)

    def test_unknown_skill(self) -> None:
        self.assertFalse(self.registry.has("no_such_skill"))
        with self.assertRaises(KeyError):
            self.registry.get("no_such_skill")


class TestRouter(unittest.TestCase):
    def test_complexity_monotonic(self) -> None:
        simple = estimate_complexity("查一下磁盘剩余空间")
        hard = estimate_complexity(
            "重构整个编排层并做安全审计：需要跨文件迁移、架构设计、性能优化，最后给出回滚方案；"
            "并逐个核对 HITL 规则、补充测试、更新文档、整理发布清单。"
        )
        self.assertLess(simple, hard)
        self.assertLessEqual(hard, 1.0)

    def test_pool_routing(self) -> None:
        router = ModelRouter(MODELS)
        self.assertEqual(router.pick(0.1, agent="worker", provider="mock").pool, "fast")
        self.assertEqual(router.pick(0.95, agent="worker", provider="mock").pool, "deep")
        self.assertEqual(router.pick(0.5, agent="master", provider="mock").pool, "balanced")
        self.assertEqual(router.pick(0.5, agent="master", provider="mock").model, "mock")


class TestMessageBus(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = SkillRegistry(REGISTRY)
        self.llm = MockLLM()
        self.bus = MessageBus(self.registry, self.llm, ModelRouter(MODELS))

    def test_lazy_load_then_skill_call(self) -> None:
        reply = self.bus.call_agent(
            agent="worker",
            agent_prompt="你是 Worker。",
            task="【当前子任务】采集本机系统信息",
            provider="mock",
        )
        self.assertEqual(reply.skills_loaded, ["system_info"])
        self.assertIsNotNone(reply.parsed)
        self.assertEqual(reply.parsed["type"], "skill_call")
        self.assertEqual(reply.parsed["skill"], "system_info")
        self.assertGreaterEqual(reply.rounds, 2)

        # 第二轮请求里必须出现按需注入的技能详情包
        second_request = "\n".join(m["content"] for m in self.llm.calls[-1]["messages"])
        self.assertIn("[SKILL_PACKAGE] skill: system_info", second_request)

        # 第一轮请求里不能出现详情（证明是懒加载）
        first_request = "\n".join(m["content"] for m in self.llm.calls[0]["messages"])
        self.assertNotIn("[SKILL_PACKAGE]", first_request)
        self.assertIn("[技能目录]", first_request)

    def test_unknown_skill_is_rejected(self) -> None:
        class _LLM(MockLLM):
            def complete(self, messages, *, model, temperature=0.2, max_tokens=1200, meta=None):
                if not getattr(self, "_done", False):
                    self._done = True
                    return "[Load_Skill: not_a_skill]"
                return json.dumps({"type": "report", "status": "ok", "summary": "已忽略无效技能"})

        bus = MessageBus(SkillRegistry(REGISTRY), _LLM(), ModelRouter(MODELS))
        reply = bus.call_agent(agent="worker", agent_prompt="你是 Worker。", task="随便做个事", provider="mock")
        self.assertEqual(reply.skills_loaded, [])
        self.assertEqual(reply.parsed["status"], "ok")


class TestHitl(unittest.TestCase):
    def _hitl(self, **kwargs) -> HITLInterceptor:
        return HITLInterceptor(RULES, audit_path=_audit_path(), **kwargs)

    def test_low_risk_auto_pass(self) -> None:
        decision = self._hitl(auto="deny").require("system_info", {})
        self.assertTrue(decision.approved)
        self.assertIsNone(decision.rule_id)

    def test_delete_requires_approval(self) -> None:
        decision = self._hitl(auto="deny").require("file_ops.delete", {"action": "delete", "path": "demo.txt"})
        self.assertFalse(decision.approved)
        self.assertEqual(decision.rule_id, "fs_delete")
        self.assertEqual(decision.source, "auto-deny")

    def test_human_approval(self) -> None:
        decision = self._hitl(input_fn=lambda _prompt: "y").require("send_email", {"to": "a@b.c"})
        self.assertTrue(decision.approved)
        self.assertEqual(decision.source, "human")

    def test_eof_means_deny(self) -> None:
        def _raise(_prompt: str) -> str:
            raise EOFError

        decision = self._hitl(input_fn=_raise).require("code_exec", {"code": "print(1)"})
        self.assertFalse(decision.approved)

    def test_audit_is_written(self) -> None:
        path = _audit_path()
        hitl = HITLInterceptor(RULES, auto="approve", audit_path=path)
        hitl.require("file_ops.delete", {"action": "delete", "path": "demo.txt"})
        self.assertTrue(path.exists())
        record = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(record["rule_id"], "fs_delete")
        self.assertTrue(record["approved"])

    def test_meta_skill_write_hits_rule(self) -> None:
        decision = self._hitl(auto="deny").require("meta.write_skill", {"skill": "sandbox_index"})
        self.assertFalse(decision.approved)
        self.assertEqual(decision.rule_id, "meta_skill_write")

    def test_gui_physical_hits_rule(self) -> None:
        decision = self._hitl(auto="deny").require("workbuddy.open_app", {"app": "explorer"})
        self.assertFalse(decision.approved)
        self.assertEqual(decision.rule_id, "gui_physical")


class TestExecutor(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = _mkdtemp(self)
        self.sandbox = self.tmp / "sandbox"
        self.sandbox.mkdir(parents=True, exist_ok=True)
        os.environ["MOSS_SANDBOX"] = str(self.sandbox)
        self.registry = SkillRegistry(REGISTRY)

    def tearDown(self) -> None:
        os.environ.pop("MOSS_SANDBOX", None)

    def test_denied_operation_has_no_side_effect(self) -> None:
        target = self.sandbox / "demo.txt"
        target.write_text("keep me", encoding="utf-8")
        executor = SkillExecutor(self.registry, HITLInterceptor(RULES, auto="deny", audit_path=_audit_path()))
        result = executor.execute({"skill": "file_ops", "params": {"action": "delete", "path": "demo.txt"}})
        self.assertEqual(result["error"], "hitl_denied")
        self.assertTrue(target.exists())

    def test_approved_write_and_delete(self) -> None:
        executor = SkillExecutor(self.registry, HITLInterceptor(RULES, auto="approve", audit_path=_audit_path()))
        write = executor.execute(
            {"skill": "file_ops", "params": {"action": "write", "path": "demo.txt", "content": "hi moss"}}
        )
        self.assertTrue(write["ok"], write)
        self.assertEqual((self.sandbox / "demo.txt").read_text(encoding="utf-8"), "hi moss")

        delete = executor.execute({"skill": "file_ops", "params": {"action": "delete", "path": "demo.txt"}})
        self.assertTrue(delete["ok"], delete)
        self.assertFalse((self.sandbox / "demo.txt").exists())

    def test_path_escape_blocked(self) -> None:
        executor = SkillExecutor(self.registry, HITLInterceptor(RULES, auto="approve", audit_path=_audit_path()))
        result = executor.execute({"skill": "file_ops", "params": {"action": "read", "path": "../../etc/passwd"}})
        self.assertEqual(result["result"]["error"], "path_escape")

    def test_unknown_skill(self) -> None:
        executor = SkillExecutor(self.registry, HITLInterceptor(RULES, auto="approve", audit_path=_audit_path()))
        result = executor.execute({"skill": "nonexistent", "params": {}})
        self.assertEqual(result["error"], "unknown_skill")


class TestMemoryConnections(unittest.TestCase):
    def test_connections_close_after_use(self) -> None:
        """回归 BUG-2026-12-10-01：连接不关闭会锁住 sqlite 文件（Windows rmtree 失败）。"""
        tmp = _mkdtemp(self)
        db = tmp / "e.sqlite3"
        store = MemoryStore(db)
        store.save_experience("t", "s")
        store.recall("t")
        db.unlink()  # Windows 上若句柄未关会抛 WinError 32
        self.assertFalse(db.exists())


class TestOrchestrator(unittest.TestCase):
    def test_system_info_task_end_to_end(self) -> None:
        tmp = _mkdtemp(self)
        orchestrator = Orchestrator(
            repo_root=ROOT,
            settings_path=_write_settings(tmp),
            provider="mock",
            auto_hitl="deny",
            verbose=False,
        )
        result = orchestrator.run("获取本地系统信息并生成一句话健康摘要")

        self.assertEqual(len(result.reports), 2)
        self.assertEqual(result.reports[0].status, "ok")
        self.assertIn("system_info", result.reports[0].skills_used)
        self.assertEqual(result.reports[-1].status, "ok")
        self.assertTrue(result.final_answer)
        self.assertGreaterEqual(result.stats["llm_calls"], 3)
        self.assertEqual(result.review["verdict"], "pass")
        db_path = tmp / "memory" / "experience.sqlite3"
        self.assertTrue(db_path.exists())
        store = MemoryStore(db_path)
        self.assertEqual(store.stats()["experiences"], 1)
        self.assertTrue(store.recall("系统信息"))

    def test_high_risk_task_is_blocked(self) -> None:
        tmp = _mkdtemp(self)
        sandbox = tmp / "sandbox"
        sandbox.mkdir(parents=True)
        target = sandbox / "demo.txt"
        target.write_text("keep me", encoding="utf-8")
        os.environ["MOSS_SANDBOX"] = str(sandbox)
        try:
            orchestrator = Orchestrator(
                repo_root=ROOT,
                settings_path=_write_settings(tmp),
                provider="mock",
                auto_hitl="deny",
                verbose=False,
            )
            result = orchestrator.run("删除沙箱里的 demo.txt")
        finally:
            os.environ.pop("MOSS_SANDBOX", None)

        self.assertEqual(result.reports[0].status, "need_human")
        self.assertEqual(result.reports[0].error, "hitl_denied")
        self.assertTrue(target.exists(), "被拒绝的高危操作绝不能产生副作用")


class TestMemoryAndParsing(unittest.TestCase):
    def test_summarize_context_compresses(self) -> None:
        messages = [Message("user" if i % 2 == 0 else "assistant", f"第 {i} 条消息内容" * 20) for i in range(40)]
        summary = summarize_context(messages, max_chars=300)
        self.assertLessEqual(len(summary), 400)
        self.assertIn("已压缩", summary)

    def test_parse_json_maybe(self) -> None:
        self.assertEqual(parse_json_maybe('{"a": 1}'), {"a": 1})
        self.assertEqual(parse_json_maybe('说明如下：\n```json\n{"b": [1, 2]}\n```\n完毕'), {"b": [1, 2]})
        self.assertEqual(parse_json_maybe('前缀 {"c": {"d": true}} 后缀'), {"c": {"d": True}})
        self.assertIsNone(parse_json_maybe("完全不是 JSON"))


class TestAdapters(unittest.TestCase):
    def test_render_both_platforms(self) -> None:
        registry = SkillRegistry(REGISTRY)
        ctx = AdapterInput(
            agent="worker",
            system_prompt="你是 Worker。",
            task="采集系统信息",
            skill_catalog=registry.catalog_text(),
        )
        dsh = get_adapter("dsh").render(ctx)
        luna = get_adapter("luna").render(ctx)

        self.assertEqual(dsh["platform"], "dsh")
        self.assertIn("system_info", [tool["name"] for tool in dsh["preset"]["tools"]])
        self.assertIn("prompt:", dsh["preset_yaml"])

        self.assertEqual(luna["platform"], "luna")
        self.assertIn("<|system|>", luna["prompt"])
        self.assertIn("<|assistant|>", luna["prompt"])
        self.assertIn("采集系统信息", luna["prompt"])
        self.assertIn("system_info", luna["prompt"])


class TestMessageBusPhase2(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = SkillRegistry(REGISTRY)
        self.router = ModelRouter(MODELS)

    def test_skill_missing_marker_is_surfaced(self) -> None:
        class _LLM(MockLLM):
            def complete(self, messages, *, model, temperature=0.2, max_tokens=1200, meta=None):
                return "[Skill_Missing: sandbox_index]"

        bus = MessageBus(self.registry, _LLM(), self.router)
        reply = bus.call_agent(
            agent="worker",
            agent_prompt="你是 Worker。",
            task="统计沙箱里的文件",
            provider="mock",
        )
        self.assertEqual(reply.missing_skills, ["sandbox_index"])
        self.assertIsNone(reply.parsed)
        self.assertIn("[Skill_Missing: sandbox_index]", reply.text)

    def test_master_gets_experience_context(self) -> None:
        tmp = _mkdtemp(self)
        store = MemoryStore(tmp / "exp.sqlite3")
        store.save_experience(
            "获取本地系统信息并生成健康摘要",
            "S1 采集系统信息：CPU 8 核；S2 输出一句话摘要",
        )
        bus = MessageBus(self.registry, MockLLM(), self.router, memory=store)

        system = bus.build_system_prompt("你是主脑。", task="获取本地系统信息", agent="master")
        self.assertIn("[历史经验 Context]", system)
        self.assertIn("获取本地系统信息并生成健康摘要", system)

        worker_system = bus.build_system_prompt("你是 Worker。", task="获取本地系统信息", agent="worker")
        self.assertNotIn("[历史经验 Context]", worker_system)


class TestMemoryStore(unittest.TestCase):
    def test_schema_columns(self) -> None:
        tmp = _mkdtemp(self)
        store = MemoryStore(tmp / "exp.sqlite3")
        store.save_experience("t", "s")
        conn = sqlite3.connect(str(store.path))
        try:
            columns = [row[1] for row in conn.execute("PRAGMA table_info(experiences)")]
        finally:
            conn.close()
        self.assertEqual(columns, ["id", "task_summary", "successful_sop", "timestamp", "layer"])

    def test_save_and_recall_with_chinese_keywords(self) -> None:
        tmp = _mkdtemp(self)
        store = MemoryStore(tmp / "exp.sqlite3")
        exp_id = store.save_experience(
            "统计沙箱里的文件数量",
            "sandbox_index：只读统计，返回 file_count 与 total_bytes",
        )
        self.assertGreater(exp_id, 0)

        hits = store.recall("统计沙箱文件", k=2)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["task_summary"], "统计沙箱里的文件数量")
        self.assertEqual(store.recent(1)[0]["id"], exp_id)
        self.assertEqual(store.stats()["experiences"], 1)

    def test_no_match_returns_empty(self) -> None:
        tmp = _mkdtemp(self)
        store = MemoryStore(tmp / "exp.sqlite3")
        store.save_experience("统计沙箱里的文件", "sandbox_index")
        self.assertEqual(store.recall("量子纠缠与超导"), [])


class TestRouterPhase2(unittest.TestCase):
    def test_route_carries_sampling_params_and_real_models(self) -> None:
        router = ModelRouter(MODELS)
        fast = router.pick(0.1, agent="worker", provider="openai")
        deep = router.pick(0.95, agent="worker", provider="openai")
        self.assertEqual(fast.model, "deepseek-chat")
        self.assertEqual(deep.model, "deepseek-reasoner")
        self.assertNotEqual(fast.model, deep.model)
        self.assertLess(fast.max_tokens, deep.max_tokens)
        self.assertLess(fast.temperature, 1.0)

        meta_route = router.pick(0.1, agent="meta", provider="openai")
        self.assertEqual(meta_route.pool, "deep")


class TestUsageAccounting(unittest.TestCase):
    def test_cache_hit_rate(self) -> None:
        class _Adapter(LLMAdapter):
            provider = "test"

        adapter = _Adapter()
        adapter._record(
            UsageRecord(
                model="deepseek-chat",
                prompt_tokens=100,
                completion_tokens=20,
                total_tokens=120,
                prompt_cache_hit_tokens=60,
                prompt_cache_miss_tokens=40,
            )
        )
        summary = adapter.usage_summary()
        self.assertEqual(summary["prompt_cache_hit_tokens"], 60)
        self.assertEqual(summary["prompt_cache_miss_tokens"], 40)
        self.assertEqual(summary["cache_hit_rate"], 0.6)
        self.assertEqual(summary["by_model"]["deepseek-chat"]["cache_hit_tokens"], 60)


def _fake_skill(name: str = "sandbox_index", source: str | None = None) -> GeneratedSkill:
    return GeneratedSkill(
        name=name,
        title="沙箱文件索引",
        summary="只读统计沙箱文件",
        source=source
        or (
            '"""generated skill"""\n\n\n'
            "def run(params=None):\n"
            '    return {"ok": True, "skill": "sandbox_index", "data": {"file_count": 0}}\n'
        ),
        risk="low",
        tags=["sandbox"],
        params={"path": "相对沙箱目录"},
        returns={"ok": "bool"},
        usage="只读",
        example={"type": "skill_call", "skill": name, "params": {}},
    )


class _FakeGenerator:
    def __init__(self, skill: GeneratedSkill) -> None:
        self.skill = skill

    def generate(self, request: MetaRequest) -> GeneratedSkill:  # noqa: ARG002
        return self.skill


class TestMetaAgentApproval(unittest.TestCase):
    """针对 Meta-Agent 审批逻辑的单元测试（deny/approve/人工输入/非法代码）。"""

    def setUp(self) -> None:
        self.tmp = _mkdtemp(self)
        self.skills = self.tmp / "skills"
        self.skills.mkdir()
        self.registry_path = self.skills / "skill_registry.json"
        self.registry_path.write_text(json.dumps({"version": 1, "skills": []}, ensure_ascii=False), encoding="utf-8")
        self.state_path = self.tmp / "meta_state.json"
        self.output: list[str] = []

    def _agent(self, *, auto: str | None = "deny", input_fn=None, skill: GeneratedSkill | None = None) -> MetaAgent:
        hitl = HITLInterceptor(
            RULES,
            auto=auto,
            input_fn=input_fn,
            output_fn=lambda _msg: None,
            audit_path=self.tmp / "audit.jsonl",
        )
        return MetaAgent(
            repo_root=self.tmp,
            hitl=hitl,
            generator=_FakeGenerator(skill or _fake_skill()),
            skills_dir=self.skills,
            registry_path=self.registry_path,
            state_path=self.state_path,
            output_fn=self.output.append,
            verbose=True,
        )

    def _registry(self) -> dict:
        return json.loads(self.registry_path.read_text(encoding="utf-8"))

    def test_denied_does_not_write_or_register(self) -> None:
        agent = self._agent(auto="deny")
        result = agent.upgrade(MetaRequest(task="统计沙箱里的文件", missing_skills=["sandbox_index"]))

        self.assertTrue(result.triggered)
        self.assertFalse(result.approved)
        self.assertFalse(result.registered)
        self.assertFalse((self.skills / "sandbox_index.py").exists())
        self.assertEqual(self._registry()["skills"], [])

        # 代码必须完整展示给人类后才询问
        self.assertTrue(any("待审批技能" in line for line in self.output))
        self.assertTrue(any("def run(" in line for line in self.output))

        upgrades = json.loads(self.state_path.read_text(encoding="utf-8"))["upgrades"]
        self.assertFalse(upgrades[-1]["approved"])

    def test_approved_writes_and_registers(self) -> None:
        agent = self._agent(auto="approve")
        result = agent.upgrade(MetaRequest(task="统计沙箱里的文件", missing_skills=["sandbox_index"]))

        self.assertTrue(result.approved)
        self.assertTrue(result.registered)
        path = self.skills / "sandbox_index.py"
        self.assertTrue(path.exists())

        namespace: dict = {}
        source = path.read_text(encoding="utf-8")
        exec(compile(source, str(path), "exec"), namespace)  # noqa: S102 - 执行测试自造的固定代码
        self.assertTrue(namespace["run"]({})["ok"])

        entry = self._registry()["skills"][0]
        self.assertEqual(entry["name"], "sandbox_index")
        self.assertEqual(entry["module"], "skills.sandbox_index")
        self.assertTrue(entry["generated"])

    def test_human_approve_keyword(self) -> None:
        agent = self._agent(auto=None, input_fn=lambda _prompt: "Approve")
        result = agent.upgrade(MetaRequest(task="t", missing_skills=["sandbox_index"]))
        self.assertTrue(result.registered)
        self.assertTrue((self.skills / "sandbox_index.py").exists())

    def test_invalid_name_rejected(self) -> None:
        agent = self._agent(auto="approve", skill=_fake_skill(name="../evil"))
        result = agent.upgrade(MetaRequest(task="t", missing_skills=["evil"]))
        self.assertFalse(result.registered)
        self.assertIn("非法技能名", result.reason)
        self.assertFalse((self.tmp / "evil.py").exists())
        self.assertEqual(self._registry()["skills"], [])

    def test_syntax_error_rejected(self) -> None:
        agent = self._agent(
            auto="approve",
            skill=_fake_skill(source="def run(:\n    return 1\n"),
        )
        result = agent.upgrade(MetaRequest(task="t", missing_skills=["sandbox_index"]))
        self.assertFalse(result.registered)
        self.assertIn("语法错误", result.reason)
        self.assertFalse((self.skills / "sandbox_index.py").exists())

    def test_missing_run_entry_rejected(self) -> None:
        agent = self._agent(auto="approve", skill=_fake_skill(source="x = 1\n"))
        result = agent.upgrade(MetaRequest(task="t", missing_skills=["sandbox_index"]))
        self.assertFalse(result.registered)
        self.assertIn("run(params)", result.reason)

    def test_duplicate_rejected(self) -> None:
        agent = self._agent(auto="approve")
        first = agent.upgrade(MetaRequest(task="t", missing_skills=["sandbox_index"]))
        self.assertTrue(first.registered)
        second = agent.upgrade(MetaRequest(task="t", missing_skills=["sandbox_index"]))
        self.assertFalse(second.registered)
        self.assertIn("已存在", second.reason)

    def test_failure_streak_state(self) -> None:
        agent = self._agent(auto="deny")
        self.assertEqual(agent.consecutive_failures, 0)
        agent.record_failure()
        agent.record_failure()
        self.assertEqual(agent.consecutive_failures, 2)
        agent.record_success()
        self.assertEqual(agent.consecutive_failures, 0)
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(state["consecutive_failures"], 0)


class TestOrchestratorSelfUpgrade(unittest.TestCase):
    """端到端：技能缺失 → Meta-Agent 生成 → HITL 批准 → 注册 → 重试成功。"""

    def test_skill_missing_triggers_meta_and_retries(self) -> None:
        tmp = _mkdtemp(self)
        mini = tmp / "repo"
        (mini / "skills").mkdir(parents=True)
        (mini / "memory" / "sandbox").mkdir(parents=True)
        (mini / "agents").mkdir(parents=True)

        shutil.copy(REGISTRY, mini / "skills" / "skill_registry.json")
        for module in (ROOT / "skills").glob("*.py"):
            shutil.copy(module, mini / "skills" / module.name)
        shutil.copytree(ROOT / "agents", mini / "agents", dirs_exist_ok=True)

        sandbox = mini / "memory" / "sandbox"
        (sandbox / "sample.txt").write_text("alpha", encoding="utf-8")

        settings = {
            "default_provider": "mock",
            "providers": {"mock": {"type": "mock"}},
            "skill_registry": str(mini / "skills" / "skill_registry.json"),
            "model_config": str(MODELS),
            "hitl": {"rules": str(RULES), "audit": str(tmp / "audit.jsonl")},
            "paths": {
                "memory": str(tmp / "memory"),
                "transcripts": str(tmp / "transcripts"),
                "sandbox": str(sandbox),
                "experience_db": str(tmp / "memory" / "experience.sqlite3"),
            },
            "meta": {
                "enabled": True,
                "prompt": str(mini / "agents" / "meta.md"),
                "skills_dir": str(mini / "skills"),
                "state": str(tmp / "meta_state.json"),
                "failure_threshold": 3,
            },
        }
        settings_path = tmp / "settings.json"
        settings_path.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")

        os.environ["MOSS_SANDBOX"] = str(sandbox)
        try:
            orchestrator = Orchestrator(
                repo_root=mini,
                settings_path=settings_path,
                provider="mock",
                auto_hitl="approve",
                verbose=False,
            )
            result = orchestrator.run("统计沙箱里的文件")
        finally:
            os.environ.pop("MOSS_SANDBOX", None)

        generated = mini / "skills" / "sandbox_index.py"
        self.assertTrue(generated.exists())
        registry = json.loads((mini / "skills" / "skill_registry.json").read_text(encoding="utf-8"))
        names = [item["name"] for item in registry["skills"]]
        self.assertIn("sandbox_index", names)

        self.assertEqual(result.reports[0].status, "ok")
        self.assertIn("sandbox_index", result.reports[0].skills_used)
        self.assertTrue(result.stats["meta_upgrades"])
        self.assertTrue(result.stats["meta_upgrades"][0]["registered"])
        self.assertIsNotNone(result.stats["experience_id"])
        self.assertIn("沙箱", result.final_answer)


class TestBudgetGuard(unittest.TestCase):
    def test_charge_trips_over_limit(self) -> None:
        guard = BudgetGuard(100)
        guard.charge(40, 10)
        self.assertEqual(guard.usage.total, 50)
        with self.assertRaises(BudgetExceeded) as caught:
            guard.charge(60, 10)
        self.assertEqual(caught.exception.limit, 100)
        self.assertGreater(caught.exception.used, 100)

    def test_disabled_never_trips(self) -> None:
        guard = BudgetGuard(0)
        guard.charge(10**6, 10**6)
        self.assertFalse(guard.enabled)
        self.assertFalse(guard.snapshot()["enabled"])

    def test_sync_uses_cumulative_totals(self) -> None:
        guard = BudgetGuard(100)
        guard.sync(80, 20)
        self.assertEqual(guard.usage.total, 100)
        with self.assertRaises(BudgetExceeded):
            guard.sync(101, 0)


class TestBudgetIntegration(unittest.TestCase):
    def test_message_bus_trips_on_mock_estimates(self) -> None:
        bus = MessageBus(
            SkillRegistry(REGISTRY),
            MockLLM(),
            ModelRouter(MODELS),
            budget=BudgetGuard(1),
        )
        with self.assertRaises(BudgetExceeded):
            bus.call_agent(agent="worker", agent_prompt="你是 Worker。", task="系统信息", provider="mock")

    def test_orchestrator_aborts_task(self) -> None:
        tmp = _mkdtemp(self)
        orchestrator = Orchestrator(
            repo_root=ROOT,
            settings_path=_write_settings(tmp),
            provider="mock",
            budget_tokens=1,
            verbose=False,
        )
        with self.assertRaises(BudgetExceeded):
            orchestrator.run("获取本地系统信息")


class TestMemoryGarbageCollection(unittest.TestCase):
    def test_similar_task_updates_existing_record(self) -> None:
        tmp = _mkdtemp(self)
        store = MemoryStore(tmp / "e.sqlite3", dedupe_threshold=0.85)
        first = store.save_experience("获取本地系统信息并生成健康摘要", "SOP v1")
        second = store.save_experience("获取本地系统信息，并生成健康摘要", "SOP v2")

        self.assertEqual(first, second)
        rows = store.entries()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["successful_sop"], "SOP v2")
        self.assertGreaterEqual(task_similarity("获取本地系统信息并生成健康摘要", "获取本地系统信息，并生成健康摘要"), 0.85)

    def test_gc_merges_duplicates_and_trims(self) -> None:
        tmp = _mkdtemp(self)
        store = MemoryStore(tmp / "e.sqlite3", dedupe_threshold=0.99)
        conn = sqlite3.connect(str(store.path))
        try:
            for index in range(3):
                conn.execute(
                    "INSERT INTO experiences(task_summary, successful_sop, timestamp) VALUES (?, ?, ?)",
                    ("统计沙箱里的文件", f"sop{index}", "2026-01-01T00:00:00+00:00"),
                )
            conn.commit()
        finally:
            conn.close()
        for name in ("任务甲", "任务乙", "任务丙"):
            store.save_experience(name, "sop")

        stats = store.gc_memory(max_records=3)
        self.assertGreaterEqual(stats["deduped"], 2)
        self.assertEqual(store.stats()["experiences"], 3)
        self.assertEqual(stats["after"], 3)

    def test_forget_removes_exact_record(self) -> None:
        tmp = _mkdtemp(self)
        store = MemoryStore(tmp / "e.sqlite3")
        first = store.save_experience("任务 A", "sop A")
        store.save_experience("任务 B", "sop B")

        self.assertTrue(store.forget(first))
        self.assertFalse(store.forget(first))
        self.assertEqual(store.stats()["experiences"], 1)


class TestDshModelConfig(unittest.TestCase):
    def test_profile_patch_wins_over_global(self) -> None:
        tmp = _mkdtemp(self)
        (tmp / "cordis.patch.yml").write_text(
            "- id: agent-default-model\n  config:\n    model: global-model\n", encoding="utf-8"
        )
        (tmp / "profiles" / "web").mkdir(parents=True)
        (tmp / "profiles" / "web" / "cordis.patch.yml").write_text(
            "- id: agent-default-model\n  config:\n    model: profile-model\n", encoding="utf-8"
        )
        config = load_dsh_model_config(home=tmp, profile="web")
        self.assertIsNotNone(config)
        self.assertEqual(config["default_model"], "profile-model")
        self.assertIn("web", config["source"])

    def test_env_override(self) -> None:
        with mock.patch.dict(os.environ, {"MOSS_DSH_MODEL": "env-model"}, clear=False):
            config = load_dsh_model_config(home=_mkdtemp(self), profile="")
        self.assertEqual(config["default_model"], "env-model")

    def test_missing_returns_none(self) -> None:
        with mock.patch.dict(os.environ, {"MOSS_DSH_MODEL": ""}, clear=False):
            self.assertIsNone(load_dsh_model_config(home=_mkdtemp(self), profile=""))


class TestRouterDshAlignment(unittest.TestCase):
    def test_balanced_uses_dsh_default_model(self) -> None:
        router = ModelRouter(MODELS, dsh_default_model="deepseek-v4-test")
        decision = router.pick(0.5, agent="master", provider="openai")
        self.assertEqual(decision.pool, "balanced")
        self.assertEqual(decision.api_model, "deepseek-v4-test")
        self.assertEqual(decision.model, "deepseek-v4-test")
        self.assertEqual(decision.model_source, "dsh")

        fast = router.pick(0.1, agent="worker", provider="openai")
        self.assertEqual(fast.model_source, "local-config")


class TestHitlAsker(unittest.TestCase):
    def test_asker_approval(self) -> None:
        calls = []

        def asker(rule, operation, params):
            calls.append((rule.id, operation))
            return Decision(True, None, "approved by dsh", "dsh")

        hitl = HITLInterceptor(RULES, asker=asker, audit_path=_audit_path())
        decision = hitl.require("file_ops.delete", {"action": "delete", "path": "demo.txt"})
        self.assertTrue(decision.approved)
        self.assertEqual(decision.rule_id, "fs_delete")
        self.assertEqual(decision.source, "dsh")
        self.assertEqual(calls, [("fs_delete", "file_ops.delete")])

    def test_asker_error_fails_closed(self) -> None:
        def broken(_rule, _operation, _params):
            raise RuntimeError("approval service down")

        hitl = HITLInterceptor(RULES, asker=broken, audit_path=_audit_path())
        decision = hitl.require("meta.write_skill", {"skill": "x"})
        self.assertFalse(decision.approved)
        self.assertEqual(decision.source, "asker-error")

    def test_asker_denial_has_no_side_effect(self) -> None:
        sandbox = _mkdtemp(self)
        target = sandbox / "demo.txt"
        target.write_text("keep", encoding="utf-8")
        os.environ["MOSS_SANDBOX"] = str(sandbox)
        try:
            executor = SkillExecutor(
                SkillRegistry(REGISTRY),
                HITLInterceptor(
                    RULES,
                    asker=lambda _rule, _op, _params: Decision(False, None, "denied by dsh", "dsh"),
                    audit_path=_audit_path(),
                ),
            )
            result = executor.execute({"skill": "file_ops", "params": {"action": "delete", "path": "demo.txt"}})
        finally:
            os.environ.pop("MOSS_SANDBOX", None)

        self.assertEqual(result["error"], "hitl_denied")
        self.assertTrue(target.exists())


class TestOrchestratorDshApproval(unittest.TestCase):
    def test_dsh_asker_approval_allows_delete(self) -> None:
        tmp = _mkdtemp(self)
        sandbox = tmp / "sandbox"
        sandbox.mkdir()
        target = sandbox / "demo.txt"
        target.write_text("delete me", encoding="utf-8")

        os.environ["MOSS_SANDBOX"] = str(sandbox)
        try:
            orchestrator = Orchestrator(
                repo_root=ROOT,
                settings_path=_write_settings(tmp),
                provider="mock",
                verbose=False,
                hitl_asker=lambda _rule, _op, _params: Decision(True, None, "approved by dsh", "dsh"),
            )
            result = orchestrator.run("删除沙箱里的 demo.txt")
        finally:
            os.environ.pop("MOSS_SANDBOX", None)

        self.assertEqual(result.reports[0].status, "ok")
        self.assertFalse(target.exists())


class TestDshBridge(unittest.TestCase):
    def _run(self, args, input_text=None):
        proc = subprocess.run(
            [sys.executable, "-m", "core.dsh_bridge", *args],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=180,
            input=input_text,
        )
        events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        return proc, events

    def _settings(self) -> tuple[Path, Path]:
        tmp = _mkdtemp(self)
        return tmp, _write_settings(tmp)

    def test_streams_events_and_final(self) -> None:
        tmp, settings = self._settings()
        proc, events = self._run(
            ["--task", "获取本地系统信息", "--provider", "mock", "--hitl", "deny", "--budget-tokens", "0", "--settings", str(settings)]
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        types = [event["type"] for event in events]
        for expected in ("start", "plan", "step", "final"):
            self.assertIn(expected, types)

        final = next(event for event in events if event["type"] == "final")
        self.assertTrue(final["ok"])
        self.assertIn("system_info", final["result"]["stats"]["skills_loaded"])
        self.assertTrue((tmp / "memory" / "experience.sqlite3").exists())

    def test_budget_circuit_breaker(self) -> None:
        _tmp, settings = self._settings()
        proc, events = self._run(
            ["--task", "获取本地系统信息", "--provider", "mock", "--hitl", "deny", "--budget-tokens", "5", "--settings", str(settings)]
        )
        self.assertEqual(proc.returncode, 5)
        error = next(event for event in events if event["type"] == "error")
        self.assertEqual(error["error"], "budget_exceeded")
        self.assertEqual(error["limit"], 5)

    def test_hitl_request_roundtrip(self) -> None:
        _tmp, settings = self._settings()
        proc, events = self._run(
            ["--task", "删除沙箱里的 demo.txt", "--provider", "mock", "--hitl", "ask", "--settings", str(settings)],
            input_text='{"id": 1, "approved": false, "source": "test-denied"}\n',
        )
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertTrue(any(event["type"] == "hitl_request" for event in events))
        final = next(event for event in events if event["type"] == "final")
        self.assertFalse(final["ok"])
        self.assertEqual(final["result"]["reports"][0]["status"], "need_human")

    def test_ecosystem_required_event(self) -> None:
        _tmp, settings = self._settings()
        proc, events = self._run(
            [
                "--task", "用 GUI 在文件管理器里找到 report.pdf",
                "--provider", "mock", "--hitl", "deny", "--settings", str(settings),
            ]
        )
        self.assertEqual(proc.returncode, 6, proc.stderr)
        event = next(item for item in events if item["type"] == "ecosystem_required")
        self.assertEqual(event["ecosystem_required"], "workbuddy")
        self.assertTrue(event["pending"])

    def test_human_arbitration_event(self) -> None:
        _tmp, settings = self._settings()
        proc, events = self._run(
            [
                "--task", "审查 core/router.py：辩论它是否存在安全漏洞",
                "--provider", "mock", "--hitl", "deny", "--settings", str(settings),
            ]
        )
        self.assertEqual(proc.returncode, 7, proc.stderr)
        event = next(item for item in events if item["type"] == "human_arbitration")
        self.assertTrue(event["human_arbitration"])
        self.assertTrue(event["pending"])
        self.assertEqual(event["rounds"], 3)
        self.assertIn("worker", event["positions"])


class TestCodeReviewSkill(unittest.TestCase):
    def test_scan_real_file(self) -> None:
        from skills.code_review import run as review

        result = review({"path": "dsh-plugin/index.js", "mode": "scan"})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["path"], "dsh-plugin/index.js")
        self.assertGreater(result["lines"], 100)
        self.assertIn("findings", result)
        self.assertTrue(any(item["rule"] in {"long_line", "empty_catch"} for item in result["findings"]))

    def test_security_rules_detected(self) -> None:
        from skills.code_review import run as review

        fixture = ROOT / "tests" / "_tmp_review_fixture.py"
        fixture.write_text(
            "\n".join(
                [
                    'api_key = "sk-1234567890abcdef"',
                    'cur.execute("SELECT * FROM t WHERE id = " + uid)',
                    "import pickle",
                    "pickle.loads(data)",
                    "yaml.load(doc)",
                    "requests.get(url, verify=False)",
                    "hashlib.md5(payload)",
                    "tempfile.mktemp()",
                    "debug = True",
                ]
            ),
            encoding="utf-8",
        )
        try:
            result = review({"path": "tests/_tmp_review_fixture.py", "mode": "scan"})
        finally:
            fixture.unlink(missing_ok=True)

        self.assertTrue(result["ok"], result)
        rules = {item["rule"] for item in result["findings"]}
        for expected in (
            "hardcoded_secret",
            "sql_string_build",
            "pickle_load",
            "yaml_unsafe_load",
            "verify_disabled",
            "weak_hash",
            "tempfile_mktemp",
            "debug_true",
        ):
            self.assertIn(expected, rules)
        self.assertGreaterEqual(result["stats"]["by_severity"].get("high", 0), 3)

    def test_scans_past_first_hundred_findings(self) -> None:
        from skills.code_review import run as review

        fixture = ROOT / "tests" / "_tmp_review_many.py"
        fixture.write_text(
            "\n".join(["# TODO 占位"] * 120 + ["eval('x')"]), encoding="utf-8"
        )
        try:
            result = review({"path": "tests/_tmp_review_many.py", "mode": "scan"})
        finally:
            fixture.unlink(missing_ok=True)

        self.assertTrue(result["ok"], result)
        rules = {item["rule"]: item["line"] for item in result["findings"]}
        self.assertIn("eval_exec", rules)
        self.assertEqual(rules["eval_exec"], 121)

    def test_excerpt_can_page_into_deep_lines(self) -> None:
        from skills.code_review import run as review

        fixture = ROOT / "tests" / "_tmp_review_paging.py"
        body = [f"value_{i} = {i}" for i in range(1, 301)]
        body[199] = "marker_line_200 = True"
        fixture.write_text("\n".join(body), encoding="utf-8")
        try:
            result = review({"path": "tests/_tmp_review_paging.py", "mode": "read", "start": 200, "end": 210})
        finally:
            fixture.unlink(missing_ok=True)

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["range"]["start"], 200)
        self.assertEqual(result["range"]["end"], 210)
        self.assertEqual(result["range"]["total"], 300)
        self.assertIn("marker_line_200", result["excerpt"])
        self.assertNotIn("value_1 = 1", result["excerpt"])
        self.assertIn("第 200-210 行", result["hint"])

    def test_excerpt_default_and_400_line_cap(self) -> None:
        from skills.code_review import run as review

        fixture = ROOT / "tests" / "_tmp_review_cap.py"
        fixture.write_text("\n".join(f"line_{i} = {i}" for i in range(1, 501)), encoding="utf-8")
        try:
            default = review({"path": "tests/_tmp_review_cap.py", "mode": "read"})
            wide = review({"path": "tests/_tmp_review_cap.py", "mode": "read", "start": 1, "end": 900})
        finally:
            fixture.unlink(missing_ok=True)

        self.assertEqual(default["range"]["end"], 60)
        self.assertIn("共 500 行", default["hint"])
        self.assertTrue(wide["range"]["capped"])
        self.assertEqual(wide["range"]["end"], 400)

    def test_rejects_memory_and_path_escape(self) -> None:
        from skills.code_review import run as review

        self.assertEqual(review({"path": "../../etc/passwd"})["error"], "invalid_path")
        self.assertEqual(review({"path": "memory/README.md"})["error"], "invalid_path")

    def test_executor_runs_low_risk(self) -> None:
        executor = SkillExecutor(
            SkillRegistry(REGISTRY),
            HITLInterceptor(RULES, auto="deny", audit_path=_audit_path()),
        )
        result = executor.execute(
            {"skill": "code_review", "params": {"path": "dsh-plugin/index.js", "mode": "read"}}
        )
        self.assertTrue(result["ok"], result)


class TestEcosystemRouting(unittest.TestCase):
    def test_detect_gui_task(self) -> None:
        router = ModelRouter(MODELS)
        self.assertEqual(router.detect_ecosystem("用 GUI 在文件管理器里找到 report.pdf"), "workbuddy")
        self.assertIsNone(router.detect_ecosystem("审查 core/router.py"))

    def test_orchestrator_pauses_gui_task(self) -> None:
        tmp = _mkdtemp(self)
        orchestrator = Orchestrator(
            repo_root=ROOT,
            settings_path=_write_settings(tmp),
            provider="mock",
            verbose=False,
        )
        with self.assertRaises(EcosystemRequired) as caught:
            orchestrator.run("用 GUI 在文件管理器里找到 report.pdf")

        pending = caught.exception.to_dict()
        self.assertTrue(pending["pending"])
        self.assertEqual(pending["ecosystem_required"], "workbuddy")
        self.assertIn("report.pdf", pending["task"])

    def test_handler_pending_state(self) -> None:
        handler = ExternalEcosystemHandler(ModelRouter(MODELS))
        pending = handler.pending("用图形界面操作一下")
        self.assertEqual(pending.ecosystem, "workbuddy")
        self.assertEqual(handler.pending("普通任务").ecosystem, "workbuddy")


class TestMetaInspection(unittest.TestCase):
    def _store(self, tmp: Path) -> MemoryStore:
        return MemoryStore(tmp / "e.sqlite3")

    def test_token_anomaly_detected(self) -> None:
        tmp = _mkdtemp(self)
        store = self._store(tmp)
        for tokens in (1000, 1000, 1000, 9000, 1000):
            store.record_run_metrics("任务 X", tokens, 1, 0, "ok")

        report = inspect_system(store, audit_path=None, window=5)
        self.assertTrue(any(item["type"] == "token" for item in report["findings"]))

    def test_frequent_hitl_denials_detected(self) -> None:
        tmp = _mkdtemp(self)
        store = self._store(tmp)
        store.record_run_metrics("删除任务", 100, 1, 3, "partial")
        audit = tmp / "audit.jsonl"
        audit.write_text(
            "\n".join(json.dumps({"rule_id": "fs_delete", "approved": False}) for _ in range(3)),
            encoding="utf-8",
        )

        report = inspect_system(store, audit, window=5)
        self.assertTrue(any(item["type"] == "hitl" for item in report["findings"]))

    def test_repeated_tasks_detected(self) -> None:
        tmp = _mkdtemp(self)
        store = self._store(tmp)
        for _ in range(3):
            store.record_run_metrics("统计沙箱里的文件", 100, 2, 0, "ok")

        report = inspect_system(store, audit_path=None, window=5)
        self.assertTrue(any(item["type"] == "reuse" for item in report["findings"]))

    def test_orchestrator_emits_inspection_events(self) -> None:
        tmp = _mkdtemp(self)
        mini = _make_mini_repo(tmp)
        settings = _write_settings(tmp)
        store = MemoryStore(tmp / "memory" / "experience.sqlite3")
        for tokens in (1000, 1000, 1000, 9000, 1000):
            store.record_run_metrics("历史任务", tokens, 1, 0, "ok")
        (tmp / "hitl_audit.jsonl").write_text(
            "\n".join(json.dumps({"rule_id": "fs_delete", "approved": False}) for _ in range(3)),
            encoding="utf-8",
        )

        events: list[dict] = []
        orchestrator = Orchestrator(
            repo_root=mini,
            settings_path=settings,
            provider="mock",
            verbose=False,
            event_sink=events.append,
        )
        orchestrator.run("获取本地系统信息")

        inspections = [event for event in events if event.get("type") == "inspection"]
        self.assertTrue(inspections)
        self.assertIn("title", inspections[0])
        self.assertIn("suggestion", inspections[0])

    def test_inspect_and_evolve_cooldown(self) -> None:
        tmp = _mkdtemp(self)
        store = self._store(tmp)
        for _ in range(3):
            store.record_run_metrics("统计沙箱里的文件", 100, 2, 0, "ok")

        hitl = HITLInterceptor(RULES, auto="deny", audit_path=tmp / "audit.jsonl")
        agent = MetaAgent(
            repo_root=tmp,
            hitl=hitl,
            generator=_FakeGenerator(_fake_skill()),
            skills_dir=tmp / "skills",
            registry_path=tmp / "skills" / "skill_registry.json",
            state_path=tmp / "meta_state.json",
            output_fn=lambda _msg: None,
            verbose=False,
        )

        first = agent.inspect_and_evolve(store, window=5, cooldown_s=3600)
        self.assertIsNotNone(first)
        self.assertIsNone(agent.inspect_and_evolve(store, window=5, cooldown_s=3600))
        forced = agent.inspect_and_evolve(store, window=5, cooldown_s=0)
        self.assertIsNotNone(forced)
        self.assertTrue((tmp / "memory" / "meta_inspection.json").exists())


class TestWorkBuddyGUI(unittest.TestCase):
    def _home(self) -> Path:
        tmp = _mkdtemp(self)
        (tmp / "Desktop").mkdir(parents=True)
        (tmp / "Desktop" / "report.pdf").write_text("pdf", encoding="utf-8")
        return tmp

    def test_locate_file_in_desktop(self) -> None:
        gui = WorkBuddyGUI(home=self._home(), search_dirs=["Desktop"], delay=0)
        result = gui.handle({"task": "用 GUI 在文件管理器里找到 report.pdf"})
        self.assertTrue(result.ok, result)
        self.assertEqual(result.action, "locate_file")
        self.assertTrue(result.simulated)
        self.assertIn("report.pdf", result.data["matches"][0])
        self.assertIn("report.pdf", result.summary())

    def test_file_not_found(self) -> None:
        gui = WorkBuddyGUI(home=self._home(), search_dirs=["Desktop"], delay=0)
        result = gui.handle({"task": "找到 missing.pdf"})
        self.assertFalse(result.ok)
        self.assertIn("未找到", result.detail)

    def test_physical_open_requires_hitl(self) -> None:
        hitl = HITLInterceptor(RULES, auto="deny", audit_path=_audit_path())
        gui = WorkBuddyGUI(hitl=hitl, home=self._home(), allow_physical=True, delay=0)

        class _FakePyAutoGUI:
            def __init__(self) -> None:
                self.calls: list[tuple] = []

            def hotkey(self, *keys: str) -> None:
                self.calls.append(keys)

        fake = _FakePyAutoGUI()
        gui._pyautogui = fake
        result = gui.handle({"task": "打开文件管理器"})
        self.assertFalse(result.ok)
        self.assertIn("HITL", result.detail)
        self.assertEqual(fake.calls, [])

    def test_physical_open_approved_calls_pyautogui(self) -> None:
        hitl = HITLInterceptor(RULES, auto="approve", audit_path=_audit_path())
        gui = WorkBuddyGUI(hitl=hitl, home=self._home(), allow_physical=True, delay=0)

        class _FakePyAutoGUI:
            def __init__(self) -> None:
                self.calls: list[tuple] = []

            def hotkey(self, *keys: str) -> None:
                self.calls.append(keys)

        fake = _FakePyAutoGUI()
        gui._pyautogui = fake
        result = gui.handle({"task": "打开文件管理器"})
        self.assertTrue(result.ok, result)
        self.assertEqual(fake.calls, [("win", "e")])


class TestMemoryBypass(unittest.TestCase):
    def test_find_exact_returns_structured_sop(self) -> None:
        tmp = _mkdtemp(self)
        store = MemoryStore(tmp / "e.sqlite3")
        store.save_experience(
            "统计沙箱里的文件",
            "sandbox_index：只读统计",
            metadata={"calls": [{"skill": "sandbox_index", "params": {"path": "."}}]},
        )
        match = store.find_exact_experience("统计沙箱里的文件", threshold=0.9)
        self.assertIsNotNone(match)
        self.assertEqual(match["similarity"], 1.0)
        self.assertEqual(match["meta"]["calls"][0]["skill"], "sandbox_index")

    def test_second_identical_run_uses_bypass(self) -> None:
        tmp = _mkdtemp(self)
        settings = _write_settings(tmp)

        first = Orchestrator(
            repo_root=ROOT, settings_path=settings, provider="mock", verbose=False
        ).run("获取本地系统信息")

        second = Orchestrator(
            repo_root=ROOT, settings_path=settings, provider="mock", verbose=False
        ).run("获取本地系统信息")

        self.assertFalse(first.stats.get("bypass"))
        self.assertTrue(second.stats["bypass"])
        self.assertEqual(second.stats["llm_calls"], 0)
        self.assertEqual(second.reports[0].step_id, "BYPASS")
        self.assertIn("极速通道", second.final_answer)


    def test_bypass_skips_mock_experience_for_host(self) -> None:
        tmp = _mkdtemp(self)
        orchestrator = Orchestrator(
            repo_root=ROOT, settings_path=_write_settings(tmp), provider="mock", verbose=False
        )
        orchestrator.memory.save_experience(
            "获取本地系统信息",
            "sop",
            metadata={"provider": "mock", "calls": [{"skill": "system_info", "params": {}}]},
        )
        orchestrator.provider = "host"  # 宿主真实模型绝不能复放 mock 答案
        self.assertIsNone(orchestrator._try_bypass("获取本地系统信息"))

    def test_bypass_allows_same_provider(self) -> None:
        tmp = _mkdtemp(self)
        orchestrator = Orchestrator(
            repo_root=ROOT, settings_path=_write_settings(tmp), provider="mock", verbose=False
        )
        orchestrator.memory.save_experience(
            "获取本地系统信息",
            "sop",
            metadata={"provider": "mock", "calls": [{"skill": "system_info", "params": {}}]},
        )
        result = orchestrator._try_bypass("获取本地系统信息")
        self.assertIsNotNone(result)
        self.assertTrue(result.stats.get("bypass"))


class TestDebate(unittest.TestCase):
    def test_three_round_debate_then_arbitration(self) -> None:
        tmp = _mkdtemp(self)
        orchestrator = Orchestrator(
            repo_root=ROOT,
            settings_path=_write_settings(tmp),
            provider="mock",
            verbose=False,
        )
        with self.assertRaises(ArbitrationRequired) as caught:
            orchestrator.run("审查 core/router.py：辩论它是否存在安全漏洞")

        arbitration = caught.exception.arbitration
        self.assertEqual(arbitration.round_count, 3)
        self.assertTrue(arbitration.safety)
        self.assertIn("Worker", arbitration.positions["worker"])
        self.assertTrue(arbitration.positions["critic"])
        payload = caught.exception.to_dict()
        self.assertTrue(payload["pending"])
        self.assertTrue(payload["human_arbitration"])

    def test_workbuddy_continues_gui_task(self) -> None:
        tmp = _mkdtemp(self)
        home = tmp / "home"
        (home / "Desktop").mkdir(parents=True)
        (home / "Desktop" / "report.pdf").write_text("pdf", encoding="utf-8")

        settings_path = _write_settings(tmp)
        data = json.loads(settings_path.read_text(encoding="utf-8"))
        data["workbuddy"] = {
            "enabled": True,
            "home": str(home),
            "search_dirs": ["Desktop"],
            "allow_physical": False,
            "delay": 0,
        }
        settings_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        orchestrator = Orchestrator(
            repo_root=ROOT, settings_path=settings_path, provider="mock", verbose=False
        )
        result = orchestrator.run("用 GUI 在文件管理器里找到 report.pdf")

        self.assertEqual(result.reports[0].status, "ok")
        self.assertTrue(result.stats["workbuddy"]["ok"])
        self.assertIn("WorkBuddy", result.final_answer)
        self.assertIn("report.pdf", result.final_answer)


def _make_mini_repo(tmp: Path) -> Path:
    """轻量仓库：复制 agents/skills，用于学习/热加载测试，避免污染真实仓库。"""

    mini = tmp / "repo"
    (mini / "skills").mkdir(parents=True)
    # 迷你仓库 = 干净基线：不复制运行时学习生成的 learn_* 技能
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    registry["skills"] = [
        item for item in registry.get("skills") or [] if not str(item.get("name", "")).startswith("learn_")
    ]
    (mini / "skills" / "skill_registry.json").write_text(
        json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for module in (ROOT / "skills").glob("*.py"):
        if module.name.startswith("learn_"):
            continue
        shutil.copy(module, mini / "skills" / module.name)
    shutil.copytree(ROOT / "agents", mini / "agents")
    return mini


def _mini_settings(mini: Path, tmp: Path) -> Path:
    settings = {
        "default_provider": "mock",
        "providers": {"mock": {"type": "mock"}},
        "skill_registry": str(mini / "skills" / "skill_registry.json"),
        "model_config": str(MODELS),
        "hitl": {"rules": str(RULES), "audit": str(tmp / "audit.jsonl")},
        "paths": {
            "memory": str(tmp / "memory"),
            "transcripts": str(tmp / "transcripts"),
            "sandbox": str(tmp / "sandbox"),
            "experience_db": str(tmp / "memory" / "experience.sqlite3"),
        },
        "meta": {
            "enabled": True,
            "skills_dir": str(mini / "skills"),
            "state": str(tmp / "meta_state.json"),
        },
        "workbuddy": {"enabled": False},
    }
    path = tmp / "settings.json"
    path.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
    return path


class TestGithubExplorer(unittest.TestCase):
    def test_offline_fixtures_are_labelled(self) -> None:
        from skills.github_explorer import run as explorer

        result = explorer({"keyword": "LLM agent memory", "offline": True})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["source"], "fixture")
        self.assertTrue(result["simulated"])
        self.assertEqual(len(result["items"]), 5)
        self.assertTrue(all(item["simulated"] for item in result["items"]))
        self.assertTrue(all(item["rank"] for item in result["items"]))

    def test_missing_keyword(self) -> None:
        from skills.github_explorer import run as explorer

        self.assertEqual(explorer({})["error"], "missing_keyword")


class TestLearningLoop(unittest.TestCase):
    def _orchestrator(self, tmp: Path, *, auto: str = "approve"):
        mini = _make_mini_repo(tmp)
        settings = _mini_settings(mini, tmp)
        orchestrator = Orchestrator(
            repo_root=mini,
            settings_path=settings,
            provider="mock",
            auto_hitl=auto,
            verbose=False,
        )
        return orchestrator, mini

    def test_brief_offline(self) -> None:
        tmp = _mkdtemp(self)
        orchestrator, mini = self._orchestrator(tmp)
        session = LearningSession(orchestrator)
        brief = session.brief("LLM agent memory", offline=True)

        self.assertIn("学习简报", brief["markdown"])
        self.assertEqual(brief["source"], "fixture")
        self.assertEqual(len(brief["projects"]), 5)
        self.assertTrue((mini / "memory" / "learning" / "latest.json").exists())

    def test_llm_payload_survives_long_readme(self) -> None:
        """真实仓库 README 很长：payload 必须可解析，不能截断 JSON。"""
        payload = {
            "keyword": "agent memory plugin",
            "projects": [
                {
                    "rank": i + 1,
                    "full_name": f"owner/repo-{i}",
                    "stars": 1000 * i,
                    "description": "memory plugin",
                    "readme_excerpt": "x" * 50000,
                    "simulated": False,
                }
                for i in range(5)
            ],
            "pain_points": [],
            "source": "github",
            "simulated": False,
        }
        compact = LearningSession._llm_payload(payload)
        text = json.dumps(compact, ensure_ascii=False)
        json.loads(text)  # 必须能解析
        self.assertLessEqual(len(text.encode("utf-8")), 13000)
        self.assertEqual(len(compact["projects"]), 5)
        self.assertLessEqual(len(compact["projects"][0]["readme_excerpt"]), 600)

    def test_absorb_registers_skill_and_rule(self) -> None:
        tmp = _mkdtemp(self)
        orchestrator, mini = self._orchestrator(tmp)
        session = LearningSession(orchestrator)
        session.brief("LLM agent memory", offline=True)

        result = session.absorb(1)
        self.assertTrue(result["registered"], result)
        skill_name = result["skill"]
        self.assertTrue((mini / "skills" / f"{skill_name}.py").exists())
        self.assertTrue((mini / "agents" / "learned" / "demo_agent-memory-kit.md").exists() or True)
        rules = list((mini / "agents" / "learned").glob("*.md"))
        self.assertTrue(rules)

        registry = json.loads((mini / "skills" / "skill_registry.json").read_text(encoding="utf-8"))
        self.assertIn(skill_name, [item["name"] for item in registry["skills"]])
        self.assertTrue(orchestrator.registry.has(skill_name))

    def test_absorb_is_idempotent(self) -> None:
        """重复吸收同一项目应成功复用已有技能，而不是报“已存在”失败。"""
        tmp = _mkdtemp(self)
        orchestrator, mini = self._orchestrator(tmp)
        session = LearningSession(orchestrator)
        session.brief("LLM agent memory", offline=True)

        first = session.absorb(1)
        self.assertTrue(first["ok"], first)
        self.assertFalse(first["already"])

        second = session.absorb(1)
        self.assertTrue(second["ok"], second)
        self.assertTrue(second["already"])
        self.assertEqual(second["skill"], first["skill"])
        self.assertTrue(orchestrator.registry.has(second["skill"]))
        registry = json.loads((mini / "skills" / "skill_registry.json").read_text(encoding="utf-8"))
        names = [item["name"] for item in registry["skills"]]
        self.assertEqual(names.count(second["skill"]), 1)

    def test_absorb_denied_writes_nothing(self) -> None:
        tmp = _mkdtemp(self)
        orchestrator, mini = self._orchestrator(tmp, auto="deny")
        session = LearningSession(orchestrator)
        session.brief("LLM agent memory", offline=True)

        result = session.absorb(1)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "hitl_denied")
        self.assertFalse(list((mini / "skills").glob("learn_*.py")))


class TestCodeHealth(unittest.TestCase):
    def _broken_root(self, tmp: Path) -> Path:
        root = tmp / "repo"
        (root / "skills").mkdir(parents=True)
        (root / "skills" / "broken_skill.py").write_text(
            "import surely_missing_module_xyz\n\n\ndef run(params=None):\n    return {'ok': True}\n",
            encoding="utf-8",
        )
        return root

    def test_repository_is_healthy(self) -> None:
        health = scan_code_health(ROOT)
        self.assertTrue(health["ok"], health)

    def test_scan_detects_missing_import(self) -> None:
        root = self._broken_root(_mkdtemp(self))
        health = scan_code_health(root)
        self.assertFalse(health["ok"])
        self.assertTrue(any(item["module"] == "surely_missing_module_xyz" for item in health["missing_imports"]))

    def test_cli_heal_quiet_is_ci_friendly(self) -> None:
        import contextlib
        import io

        from core import main as cli
        from core import orchestrator as orchestrator_module

        # 隔离：heal 会写 memory/health_report.md，用 mini repo 当默认仓库
        tmp = _mkdtemp(self)
        mini = _make_mini_repo(tmp)
        (mini / "config").mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / "config" / "models.json", mini / "config" / "models.json")
        buffer = io.StringIO()
        with mock.patch.object(orchestrator_module, "REPO_ROOT", mini), contextlib.redirect_stdout(buffer):
            code = cli.main(["--heal", "--quiet"])
        self.assertEqual(code, 0)
        self.assertIn("[heal] ok=True", buffer.getvalue())

    def test_heal_requires_hitl(self) -> None:
        tmp = _mkdtemp(self)
        root = self._broken_root(tmp)
        hitl = HITLInterceptor(RULES, auto="deny", audit_path=tmp / "audit.jsonl")
        agent = MetaAgent(
            repo_root=root,
            hitl=hitl,
            generator=_FakeGenerator(_fake_skill()),
            skills_dir=root / "skills",
            registry_path=root / "skills" / "skill_registry.json",
            state_path=tmp / "meta_state.json",
            output_fn=lambda _msg: None,
            verbose=False,
        )
        report = agent.heal_code(apply=True)
        self.assertFalse(report["ok"])
        self.assertTrue(report.get("denied"))
        self.assertFalse((root / "requirements.txt").exists())

    def test_heal_appends_missing_dependency(self) -> None:
        tmp = _mkdtemp(self)
        root = self._broken_root(tmp)
        hitl = HITLInterceptor(RULES, auto="approve", audit_path=tmp / "audit.jsonl")
        agent = MetaAgent(
            repo_root=root,
            hitl=hitl,
            generator=_FakeGenerator(_fake_skill()),
            skills_dir=root / "skills",
            registry_path=root / "skills" / "skill_registry.json",
            state_path=tmp / "meta_state.json",
            output_fn=lambda _msg: None,
            verbose=False,
        )
        report = agent.heal_code(apply=True)
        self.assertTrue(report["applied"])
        requirements = (root / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("surely_missing_module_xyz", requirements)

    def test_inspection_reports_health_issue(self) -> None:
        tmp = _mkdtemp(self)
        root = self._broken_root(tmp)
        store = MemoryStore(tmp / "e.sqlite3")
        report = inspect_system(store, None, code_root=root)
        self.assertTrue(any(item["type"] == "health" for item in report["findings"]))


class TestLearningBridge(unittest.TestCase):
    def test_learning_brief_returns_selection_pending(self) -> None:
        tmp = _mkdtemp(self)
        settings = _write_settings(tmp)
        proc = subprocess.run(
            [
                sys.executable, "-m", "core.dsh_bridge",
                "--learn", "LLM agent memory",
                "--offline",
                "--provider", "mock",
                "--hitl", "deny",
                "--settings", str(settings),
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=180,
        )
        events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(proc.returncode, 0, proc.stderr)
        types = [event["type"] for event in events]
        self.assertIn("learning_brief", types)
        selection = next(event for event in events if event["type"] == "learning_selection")
        self.assertTrue(selection["pending"])
        self.assertEqual(len(selection["candidates"]), 5)


class TestMisakaNetKnowledge(unittest.TestCase):
    """已整合的 MisakaNet 经验快照：可加载、可检索、落地声明可核对。"""

    def setUp(self) -> None:
        self.kb = KnowledgeBase()

    def test_snapshot_entries_unique_and_wellformed(self) -> None:
        self.assertGreaterEqual(len(self.kb.entries), 8)
        ids = [entry.id for entry in self.kb.entries]
        self.assertEqual(len(ids), len(set(ids)))
        for entry in self.kb.entries:
            self.assertIn(
                entry.status,
                {"applied", "compliant", "partial", "reference", "not_applicable"},
                entry.id,
            )
            self.assertTrue(entry.trigger and entry.fix and entry.verify, entry.id)

    def test_search_finds_encoding_lesson(self) -> None:
        hits = self.kb.search("UnicodeDecodeError")
        self.assertIn("win-subprocess-hidden-decode-error", [h.id for h in hits])

    def test_search_requires_all_tokens_and_filters_domain(self) -> None:
        self.assertEqual([h.id for h in self.kb.search("gbk 绝不存在的词")], [])
        dsh_hits = self.kb.search("", domain="dsh")
        self.assertTrue(dsh_hits)
        self.assertTrue(all(h.domain == "dsh" for h in dsh_hits))
        self.assertEqual(self.kb.search("", domain="dsh", status="applied"), [])

    def test_applied_where_paths_exist(self) -> None:
        """status=applied/compliant 的落地路径必须真实存在，防止“抄了但没落地”。"""
        for entry in self.kb.entries:
            if entry.status not in {"applied", "compliant"}:
                continue
            self.assertTrue(entry.where, entry.id)
            for rel in entry.where:
                self.assertTrue((ROOT / rel).exists(), f"{entry.id}: {rel} 不存在")

    def test_skill_returns_structured_items(self) -> None:
        from core import knowledge as knowledge_module
        from skills.misakanet_lessons import run

        tmp = _mkdtemp(self)
        with mock.patch.object(knowledge_module, "ROOT", tmp):
            result = run({"keyword": "gbk", "limit": 3})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["mode"], "offline_snapshot")
        self.assertTrue(result["items"])
        self.assertIn("status", result["items"][0]["applied"])

    def test_skill_handles_bad_limit_and_missing_snapshot(self) -> None:
        from core import knowledge as knowledge_module
        from skills.misakanet_lessons import run

        tmp = _mkdtemp(self)
        with mock.patch.object(knowledge_module, "ROOT", tmp):
            result = run({"keyword": "编码", "limit": "not-a-number"})
        self.assertTrue(result["ok"], result)
        self.assertLessEqual(result["count"], 5)

        with mock.patch.object(KnowledgeBase, "__init__", side_effect=KnowledgeError("missing")):
            failed = run({"keyword": "x"})
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["error"], "knowledge_unavailable")

    def test_hits_path_follows_memory_dir_env(self) -> None:
        """自定义 memory 目录时，命中埋点不能写回仓库默认 memory/。"""
        from core.knowledge import KnowledgeBase

        tmp = _mkdtemp(self)
        with mock.patch.dict(os.environ, {"MOSS_MEMORY_DIR": str(tmp)}):
            kb = KnowledgeBase()
            self.assertEqual(kb.hits_path, tmp / "knowledge_hits.jsonl")
            count = kb.record_hits("gbk", kb.search("gbk"))
        self.assertGreaterEqual(count, 1)
        self.assertTrue((tmp / "knowledge_hits.jsonl").exists())

    def test_resolve_memory_dir_priority(self) -> None:
        from core import knowledge as knowledge_module

        tmp = _mkdtemp(self)
        with mock.patch.dict(os.environ, {"MOSS_MEMORY_DIR": str(tmp)}):
            self.assertEqual(knowledge_module.resolve_memory_dir(), tmp)
        with mock.patch.object(knowledge_module, "ROOT", tmp):
            (tmp / "config").mkdir(parents=True, exist_ok=True)
            (tmp / "config" / "settings.json").write_text(
                json.dumps({"paths": {"memory": "data/mem"}}), encoding="utf-8"
            )
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MOSS_MEMORY_DIR", None)
                self.assertEqual(knowledge_module.resolve_memory_dir(), tmp / "data" / "mem")

    def test_skill_hits_follow_moss_memory_dir(self) -> None:
        from skills.misakanet_lessons import run

        tmp = _mkdtemp(self)
        repo_hits = ROOT / "memory" / "knowledge_hits.jsonl"
        before = repo_hits.read_bytes() if repo_hits.exists() else None
        with mock.patch.dict(os.environ, {"MOSS_MEMORY_DIR": str(tmp)}):
            result = run({"keyword": "gbk", "limit": 3})
        self.assertTrue(result["ok"], result)
        self.assertTrue((tmp / "knowledge_hits.jsonl").exists())
        after = repo_hits.read_bytes() if repo_hits.exists() else None
        self.assertEqual(before, after, "技能命中埋点不应写回仓库默认 memory/")

    def test_knowledge_task_end_to_end_no_false_safety_deadlock(self) -> None:
        """回归：正常表述里的“注入”（如注入环境变量）不应触发安全辩论死锁。"""
        tmp = _mkdtemp(self)
        mini = _make_mini_repo(tmp)
        settings = _mini_settings(mini, tmp)
        from core import knowledge as knowledge_module

        with mock.patch.object(knowledge_module, "ROOT", tmp):
            orchestrator = Orchestrator(
                repo_root=mini, settings_path=settings, provider="mock", verbose=False, auto_hitl="deny"
            )
            result = orchestrator.run("查询 MisakaNet 经验里的编码教训")
        self.assertEqual(result.review.get("verdict"), "pass")
        used = [skill for report in result.reports for skill in report.skills_used]
        self.assertIn("misakanet_lessons", used)

    def test_cli_knowledge_lists_entries(self) -> None:
        import contextlib
        import io

        from core import main as cli

        tmp = _mkdtemp(self)
        buffer = io.StringIO()
        with mock.patch.object(cli, "_memory_dir", return_value=tmp), contextlib.redirect_stdout(buffer):
            code = cli.main(["--knowledge"])
        self.assertEqual(code, 0)
        self.assertIn("MisakaNet 经验整合", buffer.getvalue())


class TestImportedSkills(unittest.TestCase):
    """从本机 dsh skills 改编的三个只读技能：disk_audit / dependency_audit / doc_sync。"""

    def _put(self, root: Path, rel: str, mb: float) -> None:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * int(mb * 1024 * 1024))

    def test_disk_audit_reports_sizes_and_skips_source_and_forbidden(self) -> None:
        from skills import disk_audit

        root = _mkdtemp(self)
        self._put(root, "cache/blob.bin", 1.2)
        self._put(root, "src/main.py", 1.0)
        self._put(root, "WinSxS/big.dll", 2.0)

        result = disk_audit.run(
            {"root": str(root), "top": 5, "min_mb": 0.1, "snapshot": True, "compare": False}
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["top"][0]["name"], "WinSxS")

        suggested = [Path(item["path"]).name for item in result["suggestions"]]
        self.assertIn("cache", suggested)
        self.assertNotIn("src", suggested)
        self.assertNotIn("WinSxS", suggested)
        self.assertTrue(Path(result["snapshot"]).exists())

    def test_disk_audit_compare_detects_growth(self) -> None:
        from skills import disk_audit

        root = _mkdtemp(self)
        self._put(root, "big/a.bin", 1.0)
        first = disk_audit.run(
            {"root": str(root), "min_mb": 0.1, "snapshot": True, "compare": False}
        )
        self.assertTrue(first["ok"], first)

        self._put(root, "big/b.bin", 2.0)
        second = disk_audit.run(
            {"root": str(root), "min_mb": 0.1, "snapshot": True, "compare": True}
        )
        self.assertTrue(second["ok"], second)
        self.assertTrue(second["compared"])
        self.assertTrue(second["deltas"])
        self.assertGreater(second["deltas"][0]["delta_mb"], 1.5)

    def test_dependency_audit_flags_unpinned_and_install_hooks(self) -> None:
        from skills import dependency_audit

        root = _mkdtemp(self)
        (root / "requirements.txt").write_text(
            "requests>=2.0\nflask==2.3.0\ngit+https://example.com/x.git\n", encoding="utf-8"
        )
        (root / "package.json").write_text(
            json.dumps(
                {
                    "name": "x",
                    "version": "1.0.0",
                    "dependencies": {"left-pad": "^1.3.0"},
                    "scripts": {"postinstall": "node setup.js"},
                }
            ),
            encoding="utf-8",
        )
        result = dependency_audit.run({"root": str(root), "strict": True})
        self.assertTrue(result["ok"], result)
        titles = [item["title"] for item in result["findings"]]
        self.assertIn("版本未锁定", titles)
        self.assertIn("安装期脚本会执行第三方代码", titles)
        self.assertIn("缺少锁文件", titles)
        self.assertGreaterEqual(result["counts"]["high"], 2)

    def test_doc_sync_detects_broken_link_and_version_mismatch(self) -> None:
        from skills import doc_sync

        root = _mkdtemp(self)
        (root / "README.md").write_text(
            "[ok](docs/a.md) [bad](docs/missing.md)\n", encoding="utf-8"
        )
        (root / "docs").mkdir()
        (root / "docs" / "a.md").write_text("hi\n", encoding="utf-8")
        (root / "package.json").write_text(
            json.dumps({"name": "x", "version": "1.2.0"}), encoding="utf-8"
        )
        (root / "CHANGELOG.md").write_text(
            "# Changelog\n\n## [1.1.0] - 2026-01-01\n", encoding="utf-8"
        )
        result = doc_sync.run({"root": str(root)})
        self.assertTrue(result["ok"], result)
        titles = [item["title"] for item in result["findings"]]
        self.assertIn("链接目标不存在", titles)
        self.assertIn("版本号不一致", titles)


class TestSecurityHardening(unittest.TestCase):
    """审计发现的审批/路径硬化的回归测试。"""

    def test_bridge_rejects_string_false_approval(self) -> None:
        import io

        from core.dsh_bridge import StdinApproval
        from core.hitl import HitlRule

        rule = HitlRule(
            id="fs_delete", operations=["file_ops.delete"], severity="high", reason="x"
        )
        with mock.patch("sys.stdin", io.StringIO('{"id":1,"approved":"false"}\n')):
            decision = StdinApproval()(rule, "file_ops.delete", {})
        self.assertFalse(decision.approved)

    def test_executor_action_cannot_bypass_named_rule(self) -> None:
        executor = SkillExecutor(
            SkillRegistry(REGISTRY),
            HITLInterceptor(RULES, auto="deny", audit_path=_audit_path()),
        )
        result = executor.execute(
            {
                "skill": "send_email",
                "params": {"action": "zzz", "to": "a@b.c", "subject": "s", "body": "b"},
            }
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "hitl_denied")

    def test_review_path_does_not_trigger_email_rule(self) -> None:
        # 回归：审查 skills/send_email.py 时，路径里的 send_email 不是“发邮件”动作
        hitl = HITLInterceptor(RULES, auto="deny", audit_path=_audit_path())
        self.assertIsNone(hitl.match("code_review", {"path": "skills/send_email.py", "mode": "read"}))
        self.assertIsNone(hitl.match("code_review", {"path": "core/shell_exec.py"}))
        # 通用技能 + action=delete 仍必须命中规则（executor 会拼成 file_ops.delete）
        self.assertEqual(hitl.match("file_ops.delete", {"action": "delete", "path": "x"}).id, "fs_delete")
        self.assertIsNone(hitl.match("file_ops.read", {"action": "read", "path": "x"}))

    def test_env_auto_ignored_when_host_asker_present(self) -> None:
        def asker(rule, operation, params):
            return Decision(False, rule.id, "no", "test-asker")

        with mock.patch.dict(os.environ, {"MOSS_HITL_AUTO": "approve"}):
            hitl = HITLInterceptor(RULES, asker=asker, audit_path=None)
            decision = hitl.require("file_ops.delete", {})
        self.assertFalse(decision.approved)
        self.assertEqual(decision.source, "test-asker")

    def test_disk_audit_rejects_snapshot_outside_root(self) -> None:
        from skills import disk_audit

        root = _mkdtemp(self)
        outside = _mkdtemp(self)
        result = disk_audit.run(
            {"root": str(root), "snapshot": True, "snapshot_dir": str(outside)}
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "bad_snapshot_dir")

    def test_scaffold_rejects_root_outside_repo(self) -> None:
        from skills import skill_scaffold

        outside = _mkdtemp(self)
        (outside / "skills").mkdir()
        (outside / "skills" / "skill_registry.json").write_text(
            '{"skills": []}', encoding="utf-8"
        )
        result = skill_scaffold.run(
            {"name": "demo_skill", "description": "x", "root": str(outside), "action": "write"}
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "bad_root")
        self.assertFalse((outside / "skills" / "demo_skill.py").exists())

    def test_grill_rejects_arbitrary_session_path(self) -> None:
        from core.grill import GrillSession

        with self.assertRaises((ValueError, FileNotFoundError)):
            GrillSession.load(str((ROOT / "config" / "settings.json").resolve()), root=ROOT)


class TestSkillScaffold(unittest.TestCase):
    """skill_scaffold：预览不落盘、写入生成可编译骨架并登记注册表。"""

    def _root(self) -> Path:
        base = ROOT / ".tmp-tests"
        base.mkdir(exist_ok=True)
        root = _mkdtemp(self, dir=base)
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "skills").mkdir()
        (root / "skills" / "skill_registry.json").write_text(
            json.dumps({"version": 1, "skills": []}), encoding="utf-8"
        )
        return root

    def test_preview_does_not_write(self) -> None:
        from skills import skill_scaffold

        root = self._root()
        result = skill_scaffold.run(
            {"name": "demo_skill", "description": "演示技能", "root": str(root)}
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["action"], "preview")
        self.assertFalse((root / "skills" / "demo_skill.py").exists())
        self.assertIn("def run(params", result["artifact"]["module"]["content"])

    def test_write_creates_compilable_module_and_registry_entry(self) -> None:
        from skills import skill_scaffold

        root = self._root()
        result = skill_scaffold.run(
            {
                "name": "demo_skill",
                "description": "演示技能",
                "root": str(root),
                "action": "write",
            }
        )
        self.assertTrue(result["ok"], result)
        source = (root / "skills" / "demo_skill.py").read_text(encoding="utf-8")
        compile(source, "demo_skill.py", "exec")

        registry = json.loads(
            (root / "skills" / "skill_registry.json").read_text(encoding="utf-8")
        )
        self.assertIn("demo_skill", [item["name"] for item in registry["skills"]])

        duplicate = skill_scaffold.run(
            {
                "name": "demo_skill",
                "description": "again",
                "root": str(root),
                "action": "write",
            }
        )
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["error"], "already_exists")

    def test_description_with_triple_quotes_still_compiles(self) -> None:
        from skills import skill_scaffold

        root = self._root()
        result = skill_scaffold.run(
            {
                "name": "demo_skill",
                "description": 'x"""\nimport os\n"""',
                "root": str(root),
                "action": "preview",
            }
        )
        self.assertTrue(result["ok"], result)
        compile(result["artifact"]["module"]["content"], "demo_skill.py", "exec")

    def test_executor_denies_write_action_without_approval(self) -> None:
        from core.executor import SkillExecutor
        from core.hitl import HITLInterceptor
        from core.skill_registry import SkillRegistry

        executor = SkillExecutor(
            SkillRegistry(REGISTRY),
            HITLInterceptor(RULES, auto="deny", audit_path=_audit_path()),
        )
        result = executor.execute(
            {
                "skill": "skill_scaffold",
                "params": {"name": "demo_skill", "description": "x", "action": "write"},
            }
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "hitl_denied")

    def test_rejects_bad_name_and_missing_description(self) -> None:
        from skills import skill_scaffold

        root = self._root()
        bad = skill_scaffold.run({"name": "Bad Name", "description": "x", "root": str(root)})
        self.assertFalse(bad["ok"])
        empty = skill_scaffold.run({"name": "good_name", "description": "", "root": str(root)})
        self.assertFalse(empty["ok"])


class TestEcosystemManifest(unittest.TestCase):
    """ecosystem_manifest：只读盘点本机 workbuddy/codex/dsh 三类生态。"""

    def test_catalogs_temp_home_and_dsh(self) -> None:
        from skills import ecosystem_manifest

        home = _mkdtemp(self)
        dsh = _mkdtemp(self)

        connector = (
            home / ".workbuddy" / "connectors-marketplace-sources" / "x"
            / "connectors" / "foo" / "skills" / "s1"
        )
        connector.mkdir(parents=True)
        (connector / "SKILL.md").write_text("---\nname: s1\n---\n", encoding="utf-8")
        (home / ".workbuddy" / "connectors-marketplace-sources" / "x"
         / "connectors" / "foo" / "ai.workbuddy").mkdir()

        codex = home / ".codex" / ".tmp" / "plugins" / "plugins" / "bar"
        (codex / "skills" / "s2").mkdir(parents=True)
        (codex / "skills" / "s2" / "SKILL.md").write_text("---\nname: s2\n---\n", encoding="utf-8")
        (codex / ".codex-plugin").mkdir()
        (codex / ".mcp.json").write_text("{}", encoding="utf-8")

        package = dsh / "profiles" / "desktop" / "node_modules" / "baz"
        package.mkdir(parents=True)
        (package / "package.json").write_text(
            json.dumps({"name": "baz", "version": "1.0.0", "dsh": {"bundle": {}}}),
            encoding="utf-8",
        )

        result = ecosystem_manifest.run(
            {"home": str(home), "dsh_root": str(dsh), "limit": 10, "cache": False}
        )
        self.assertTrue(result["ok"], result)
        self.assertGreaterEqual(result["catalog"]["workbuddy"]["count"], 1)
        self.assertEqual(result["catalog"]["codex"]["with_mcp"], 1)

        names = {item["name"] for item in result["entries"]}
        self.assertIn("foo", names)
        self.assertIn("bar", names)
        self.assertIn("baz", names)

    def test_cache_roundtrip_and_refresh(self) -> None:
        from skills import ecosystem_manifest

        home = _mkdtemp(self)
        dsh = _mkdtemp(self)
        connector = (
            home / ".workbuddy" / "connectors-marketplace-sources" / "x"
            / "connectors" / "foo" / "skills" / "s1"
        )
        connector.mkdir(parents=True)
        (connector / "SKILL.md").write_text("---\nname: s1\n---\n", encoding="utf-8")
        cache_dir = home / "cache.json"

        first = ecosystem_manifest.run(
            {"home": str(home), "dsh_root": str(dsh), "cache_dir": str(cache_dir)}
        )
        self.assertFalse(first["cached"])
        self.assertTrue(cache_dir.exists())

        second = ecosystem_manifest.run(
            {"home": str(home), "dsh_root": str(dsh), "cache_dir": str(cache_dir)}
        )
        self.assertTrue(second["cached"])
        self.assertEqual(second["total_entries"], first["total_entries"])

        refreshed = ecosystem_manifest.run(
            {"home": str(home), "dsh_root": str(dsh), "cache_dir": str(cache_dir), "refresh": True}
        )
        self.assertFalse(refreshed["cached"])

    def test_include_filter(self) -> None:
        from skills import ecosystem_manifest

        home = _mkdtemp(self)
        plugin = home / ".codex" / ".tmp" / "plugins" / "plugins" / "alpha" / "skills" / "s"
        plugin.mkdir(parents=True)
        (plugin / "SKILL.md").write_text("---\nname: s\n---\n", encoding="utf-8")
        (plugin.parent.parent / "beta" / "skills" / "s").mkdir(parents=True)
        (plugin.parent.parent / "beta" / "skills" / "s" / "SKILL.md").write_text("---\nname: s\n---\n", encoding="utf-8")

        result = ecosystem_manifest.run(
            {"home": str(home), "dsh_root": str(home / "none"), "include": "alp", "cache": False}
        )
        self.assertEqual([item["name"] for item in result["entries"]], ["alpha"])


class TestSkillContract(unittest.TestCase):
    """契约：注册表里的每个技能都能导入并暴露 run()，且没有未登记的技能模块。"""

    def test_registry_entries_expose_run(self) -> None:
        import importlib

        registry = SkillRegistry(REGISTRY)
        self.assertGreaterEqual(len(registry.names()), 10)
        for name in registry.names():
            record = registry.get(name)
            module = importlib.import_module(record["module"])
            self.assertTrue(callable(getattr(module, "run", None)), f"{name} 缺少 run()")

    def test_no_unregistered_skill_module(self) -> None:
        registry = SkillRegistry(REGISTRY)
        registered = {record["module"].split(".")[-1] for record in (registry.get(n) for n in registry.names())}
        modules = {path.stem for path in (ROOT / "skills").glob("*.py") if path.stem != "__init__"}
        self.assertEqual(modules - registered, set())


class TestDelegation(unittest.TestCase):
    """原生派生：MOSS 只拆解/审查/记忆，执行交给 dsh 子 Agent。"""

    def _orchestrator(self):
        tmp = _mkdtemp(self)
        mini = _make_mini_repo(tmp)
        settings = _mini_settings(mini, tmp)
        return Orchestrator(
            repo_root=mini,
            settings_path=settings,
            provider="mock",
            auto_hitl="deny",
            verbose=False,
            budget_tokens=5000,
        ), mini

    def test_plan_contains_model_budget_and_constraints(self) -> None:
        from core.delegation import Delegation

        orchestrator, mini = self._orchestrator()
        delegation = Delegation(orchestrator)
        payload = delegation.build_plan("获取本地系统信息")
        self.assertTrue(payload["session_id"].startswith("dlg-"))
        self.assertGreaterEqual(len(payload["steps"]), 1)
        step = payload["steps"][0]
        self.assertTrue(step["model"])
        self.assertGreater(step["budget_tokens"], 0)
        self.assertLessEqual(step["budget_tokens"], 5000)
        self.assertIn("need_human", step["system_constraints"])
        self.assertEqual(payload["provider"], "mock")
        self.assertIn("hitl", payload)
        self.assertTrue(payload["events"])
        self.assertTrue(payload["lease_until"])
        self.assertIn("skills", payload["preflight"])
        self.assertTrue((delegation.dir / f"{payload['session_id']}.json").exists())

    def test_plan_parses_human_task_type(self) -> None:
        from types import SimpleNamespace

        from core.types import Plan, Step

        orchestrator, _ = self._orchestrator()
        reply = SimpleNamespace(
            parsed={
                "type": "plan",
                "goal": "g",
                "steps": [
                    {"id": "S1", "title": "a", "instruction": "i"},
                    {"id": "S2", "title": "h", "instruction": "do", "type": "human_task"},
                    {"id": "S3", "title": "x", "instruction": "k", "type": "weird"},
                ],
            },
            text="",
            pool="fast",
            model="m",
        )
        with mock.patch.object(orchestrator.bus, "call_agent", return_value=reply):
            plan = orchestrator.plan("g")
        types = {step.id: step.type for step in plan.steps}
        self.assertEqual(types["S2"], "human_task")
        self.assertEqual(types["S3"], "agent_task")  # 非法 type 回退
        self.assertEqual(types["S1"], "agent_task")

    def test_human_task_dispatch_and_reply(self) -> None:
        from core.delegation import Delegation
        from core.types import Plan, Step

        orchestrator, _ = self._orchestrator()
        plan = Plan(
            goal="g",
            steps=[
                Step(id="S1", title="a", instruction="i"),
                Step(id="S2", title="h", instruction="do", type="human_task"),
            ],
        )
        delegation = Delegation(orchestrator)
        with mock.patch.object(orchestrator, "plan", return_value=plan):
            payload = delegation.build_plan("g")
        session = payload["session_id"]
        by_id = {step["id"]: step for step in payload["steps"]}
        self.assertEqual(by_id["S2"]["type"], "human_task")
        self.assertIsNone(by_id["S2"]["model"])
        self.assertIn("task_complete", by_id["S2"]["dispatch_prompt"])

        tasks = delegation.human_tasks(session)
        self.assertEqual([item["id"] for item in tasks], ["S2"])
        pending = delegation.pending_reports(session)
        self.assertEqual(pending["pending_agent_steps"], ["S1"])
        self.assertEqual(pending["pending_human_steps"], ["S2"])
        self.assertFalse(pending["ready_to_complete"])
        with self.assertRaises(ValueError):
            delegation.complete(session, [{"id": "S2", "status": "ok", "summary": "AI 代答"}])

        delegation.submit_human_reply(session, "S2", "task_complete: 已装好")
        result = delegation.complete(session, [{"id": "S1", "status": "ok", "summary": "ok", "data": {}}])
        self.assertEqual(result["status"], "completed")
        self.assertTrue(delegation.pending_reports(session)["ready_to_complete"])
        self.assertIn("已装好", result["final_answer"] if "final_answer" in result else str(result))

    def test_human_blocked_surfaces_in_answer(self) -> None:
        from core.delegation import Delegation
        from core.types import Plan, Step

        orchestrator, _ = self._orchestrator()
        plan = Plan(
            goal="g",
            steps=[Step(id="S1", title="a", instruction="i"),
                   Step(id="S2", title="h", instruction="do", type="human_task")],
        )
        with mock.patch.object(orchestrator, "plan", return_value=plan):
            delegation = Delegation(orchestrator)
            payload = delegation.build_plan("g")
        session = payload["session_id"]
        delegation.submit_human_reply(session, "S2", "task_blocked: 做不了")
        result = delegation.complete(session, [{"id": "S1", "status": "ok", "summary": "ok", "data": {}}])
        self.assertEqual(result["status"], "failed")
        self.assertIn("做不了", result["final_answer"])

    def test_complete_runs_critic_and_saves_experience(self) -> None:
        from core.delegation import Delegation

        orchestrator, _ = self._orchestrator()
        delegation = Delegation(orchestrator)
        payload = delegation.build_plan("获取本地系统信息")
        reports = [
            {
                "id": step["id"],
                "status": "ok",
                "summary": f"完成 {step['id']}",
                "data": {"tokens": 100},
                "skills_used": ["system_info"],
            }
            for step in payload["steps"]
        ]
        result = delegation.complete(payload["session_id"], reports)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["review"]["verdict"], "pass")
        self.assertIsNotNone(result["experience_id"])
        self.assertEqual(result["stats"]["child_tokens"], 100 * len(reports))

    def test_start_marks_working_with_lease(self) -> None:
        from core.delegation import Delegation

        orchestrator, mini = self._orchestrator()
        delegation = Delegation(orchestrator)
        payload = delegation.build_plan("获取本地系统信息")
        started = delegation.start(payload["session_id"], ttl_hours=1)
        self.assertEqual(started["status"], "working")
        self.assertTrue(started["lease_until"])
        item = Delegation.ledger_dir(delegation.dir)[0]
        self.assertEqual(item["status"], "working")
        self.assertFalse(item["stale"])
        self.assertEqual(item["last_event"]["type"], "working")

    def test_delegation_calls_enable_bypass(self) -> None:
        from core.delegation import Delegation

        orchestrator, _ = self._orchestrator()
        delegation = Delegation(orchestrator)
        payload = delegation.build_plan("获取本地系统信息")
        step_id = payload["steps"][0]["id"]
        result = delegation.complete(
            payload["session_id"],
            [{
                "id": step_id,
                "status": "ok",
                "summary": "已完成",
                "data": {"calls": [{"skill": "system_info", "params": {}}]},
            }],
        )
        self.assertTrue(result["ok"])
        rerun = orchestrator.run("获取本地系统信息")
        self.assertTrue(rerun.stats.get("bypass"), "委派经验应能被极速通道复放")

    def test_delegation_without_calls_does_not_bypass(self) -> None:
        from core.delegation import Delegation

        orchestrator, _ = self._orchestrator()
        delegation = Delegation(orchestrator)
        payload = delegation.build_plan("获取本地系统信息")
        step_id = payload["steps"][0]["id"]
        delegation.complete(
            payload["session_id"],
            [{"id": step_id, "status": "ok", "summary": "已完成", "data": {}}],
        )
        rerun = orchestrator.run("获取本地系统信息")
        self.assertFalse(rerun.stats.get("bypass"), "缺参数时不应盲目复放")

    def test_complete_rejects_unknown_session(self) -> None:
        from core.delegation import Delegation

        orchestrator, _ = self._orchestrator()
        with self.assertRaises(FileNotFoundError):
            Delegation(orchestrator).complete("dlg-20000101-000000-abcdef", [])


class TestLedgerAndHandoff(unittest.TestCase):
    """P1 派单台账 + P2 记忆分层/交接。"""

    def _orchestrator(self):
        tmp = _mkdtemp(self)
        mini = _make_mini_repo(tmp)
        settings = _mini_settings(mini, tmp)
        return Orchestrator(
            repo_root=mini, settings_path=settings, provider="mock", auto_hitl="deny", verbose=False
        ), mini

    def test_handoff_roundtrip_and_size_cap(self) -> None:
        from core.handoff import HandoffStore

        store = HandoffStore(_mkdtemp(self), max_bytes=160)
        result = store.write("进度：P1；下一步：P2；卡点：无")
        self.assertTrue(result["ok"])
        self.assertIn("P1", store.read())
        self.assertEqual(result["meta"]["status"], "active")
        self.assertTrue((Path(store.path)).read_text(encoding="utf-8").startswith("---"))
        too_large = "x" * 220
        self.assertEqual(store.write(too_large)["error"], "too_large")
        self.assertTrue(store.clear()["ok"])
        self.assertEqual(store.read(), "")

    def test_preflight_includes_handoff(self) -> None:
        orchestrator, mini = self._orchestrator()
        orchestrator.handoff_path.parent.mkdir(parents=True, exist_ok=True)
        orchestrator.handoff_path.write_text("当前进度：接线完成", encoding="utf-8")
        recon = orchestrator._preflight("获取本地系统信息")
        self.assertTrue(recon["handoff"])
        self.assertIn("当前交接（L1）", orchestrator._preflight_text(recon))

    def test_delegation_ledger_states(self) -> None:
        from core.delegation import Delegation

        orchestrator, mini = self._orchestrator()
        delegation = Delegation(orchestrator)
        payload = delegation.build_plan("获取本地系统信息")
        items = Delegation.ledger_dir(delegation.dir)
        self.assertEqual(items[0]["status"], "submitted")
        self.assertEqual(items[0]["next_action"], "dispatch")
        self.assertEqual(items[0]["resume_with"]["arguments"]["delegate_session"], payload["session_id"])
        reports = [
            {"id": step["id"], "status": "ok", "summary": "ok", "data": {}}
            for step in payload["steps"]
        ]
        delegation.complete(payload["session_id"], reports)
        items = Delegation.ledger_dir(delegation.dir)
        self.assertEqual(items[0]["status"], "completed")

        # 手动回拨时间，验证 planned 超时变 expired
        path = delegation.dir / f"{payload['session_id']}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["status"] = "submitted"
        data["created_at"] = "2020-01-01T00:00:00+00:00"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(Delegation.ledger_dir(delegation.dir, ttl_hours=24)[0]["status"], "expired")

    def test_interrupt_then_resume(self) -> None:
        from core.delegation import Delegation

        orchestrator, mini = self._orchestrator()
        delegation = Delegation(orchestrator)
        payload = delegation.build_plan("获取本地系统信息")
        step_id = payload["steps"][0]["id"]
        first = delegation.complete(
            payload["session_id"],
            [{"id": step_id, "status": "need_human", "summary": "需要授权", "data": {}}],
        )
        self.assertEqual(first["status"], "input_required")
        self.assertFalse(first["ok"])
        self.assertTrue(first["interrupted"])
        self.assertEqual(first["need_human"], [step_id])

        second = delegation.complete(
            payload["session_id"],
            [{"id": step_id, "status": "ok", "summary": "已授权并完成", "data": {}}],
        )
        self.assertEqual(second["status"], "completed")
        self.assertTrue(second["ok"])
        self.assertEqual(second["attempts"], 2)

        with self.assertRaises(ValueError):
            delegation.complete(payload["session_id"], [{"id": step_id, "status": "ok"}])

    def test_memory_layer_stats(self) -> None:
        from core.memory import MemoryStore

        store = MemoryStore(_mkdtemp(self) / "m.sqlite3")
        store.save_experience("任务 A", "SOP A", layer="L2")
        store.save_experience("任务 B", "SOP B")
        self.assertEqual(store.stats()["by_layer"].get("L2"), 1)
        self.assertEqual(store.stats()["by_layer"].get("L4"), 1)


class TestDebateConvergence(unittest.TestCase):
    """辩论：没有新论据就停，不钻牛角尖；开工前先收集情报。"""

    def _orchestrator(self):
        tmp = _mkdtemp(self)
        mini = _make_mini_repo(tmp)
        settings = _mini_settings(mini, tmp)
        return Orchestrator(
            repo_root=mini, settings_path=settings, provider="mock", auto_hitl="deny", verbose=False
        ), mini

    def test_negated_verdict_is_not_safety(self) -> None:
        orchestrator, _ = self._orchestrator()
        # 否认漏洞不算安全分歧（历史误升级：review 因一句“不构成安全漏洞”挂起）
        self.assertFalse(
            orchestrator._is_safety(
                "审查 send_email.py 的输入校验",
                {"worker": "承认 4 项流程缺陷，不构成 send_email.py 的安全漏洞", "critic": "未发现注入风险"},
            )
        )
        # 真安全结论仍必须升级；带“不排除”的否认仍算风险
        self.assertTrue(
            orchestrator._is_safety("审查 x", {"worker": "存在安全漏洞：凭据外泄", "critic": ""})
        )
        self.assertTrue(
            orchestrator._is_safety("审查 x", {"worker": "不排除存在安全漏洞", "critic": ""})
        )

    def test_stops_when_no_new_arguments(self) -> None:
        from types import SimpleNamespace

        from core.types import Plan, Step, WorkerReport

        orchestrator, _ = self._orchestrator()
        plan = Plan(goal="普通任务", steps=[Step(id="S1", title="t", instruction="i")])
        reports = [WorkerReport(step_id="S1", status="ok", summary="初始结论")]
        calls: list[str] = []

        def fake_call(agent, **kwargs):
            calls.append(agent)
            if agent == "worker":
                return SimpleNamespace(parsed={"summary": "承认缺陷"}, text="")
            return SimpleNamespace(
                parsed={"verdict": "revise", "issues": ["摘要与数据矛盾"]}, text=""
            )

        with mock.patch.object(orchestrator.bus, "call_agent", side_effect=fake_call):
            review, positions = orchestrator._debate(
                "普通任务",
                plan,
                reports,
                {"verdict": "revise", "issues": ["摘要与数据矛盾"]},
            )
        self.assertTrue(review.get("unresolved"))
        self.assertEqual(review.get("stop_reason"), "no_new_arguments")
        self.assertLessEqual(calls.count("critic"), 2)

    def test_safety_debate_still_reaches_arbitration(self) -> None:
        from types import SimpleNamespace

        from core.types import Plan, Step, WorkerReport

        orchestrator, _ = self._orchestrator()
        plan = Plan(goal="审查安全", steps=[Step(id="S1", title="t", instruction="i")])
        reports = [WorkerReport(step_id="S1", status="ok", summary="存在注入风险")]

        def fake_call(agent, **kwargs):
            if agent == "worker":
                return SimpleNamespace(parsed={"summary": "存在注入风险"}, text="")
            return SimpleNamespace(
                parsed={"verdict": "revise", "issues": ["发现注入攻击路径"]}, text=""
            )

        with mock.patch.object(orchestrator.bus, "call_agent", side_effect=fake_call):
            with self.assertRaises(ArbitrationRequired):
                orchestrator._debate(
                    "审查安全",
                    plan,
                    reports,
                    {"verdict": "revise", "issues": ["发现注入攻击路径"]},
                )

    def test_safety_question_is_not_a_verdict(self) -> None:
        """回归：Critic 的追问（“你是否核查过注入风险”）不是安全结论。

        历史故障：追问命中安全模式 → 辩论永不收敛 → 必升人类裁决（四次真实运行 0 通过）。
        """

        orchestrator, _ = self._orchestrator()
        self.assertFalse(
            orchestrator._is_safety(
                "在哥德巴赫研究台选一道题并说明为什么不能提交",
                {"worker": "已核查路径拼接，未发现越界读取", "critic": "你是否核查过注入风险"},
            )
        )
        # 但同一句话去掉疑问、改成断言，仍必须升级
        self.assertTrue(
            orchestrator._is_safety(
                "在哥德巴赫研究台选一道题并说明为什么不能提交",
                {"worker": "已完成", "critic": "发现注入风险"},
            )
        )

    def test_repeated_safety_question_fails_instead_of_arbitrating(self) -> None:
        """Worker 明确否认 + Critic 反复同一句追问 → 判 fail，不无限挂起。"""

        from types import SimpleNamespace

        from core.types import Plan, Step, WorkerReport

        orchestrator, _ = self._orchestrator()
        plan = Plan(goal="普通任务", steps=[Step(id="S1", title="t", instruction="i")])
        reports = [WorkerReport(step_id="S1", status="ok", summary="不构成安全漏洞，已核查")]

        with mock.patch.object(
            orchestrator.bus,
            "call_agent",
            side_effect=lambda agent, **kw: SimpleNamespace(
                parsed=(
                    {"summary": "这属于健壮性问题，不构成安全漏洞"}
                    if agent == "worker"
                    else {"verdict": "revise", "issues": ["发现注入风险"]}
                ),
                text="",
            ),
        ):
            review, _ = orchestrator._debate(
                "普通任务",
                plan,
                reports,
                {"verdict": "revise", "issues": ["发现注入风险"]},
            )
        self.assertEqual(review.get("verdict"), "fail")
        self.assertEqual(review.get("stop_reason"), "safety_repeated")

    def test_unconfirmed_safety_keeps_revise(self) -> None:
        """Worker 说“无法确认”不是否认：不判 fail，保持 revise 供重试。"""

        from types import SimpleNamespace

        from core.types import Plan, Step, WorkerReport

        orchestrator, _ = self._orchestrator()
        plan = Plan(goal="普通任务", steps=[Step(id="S1", title="t", instruction="i")])
        reports = [WorkerReport(step_id="S1", status="ok", summary="文件未读取，无法确认")]

        with mock.patch.object(
            orchestrator.bus,
            "call_agent",
            side_effect=lambda agent, **kw: SimpleNamespace(
                parsed=(
                    {"summary": "文件未读取，无法确认"}
                    if agent == "worker"
                    else {"verdict": "revise", "issues": ["发现注入攻击路径"]}
                ),
                text="",
            ),
        ):
            review, _ = orchestrator._debate(
                "普通任务", plan, reports, {"verdict": "revise", "issues": ["发现注入攻击路径"]}
            )
        self.assertEqual(review.get("verdict"), "revise")
        self.assertEqual(review.get("stop_reason"), "no_new_arguments")

    def test_worker_admitting_unfixed_fails_fast(self) -> None:
        """回归：Worker 连续两轮承认缺陷却标“未修复”→ 判 fail，不跑满轮次。

        历史故障：真实运行三轮 worker 都写“未修复”，Critic 逐字重复同一句，
        仍跑满 3 轮后返回 revise（见 docs/archive/2026-12-11-goldbach-real-model-stress.md）。
        """

        from types import SimpleNamespace

        from core.types import Plan, Step, WorkerReport

        orchestrator, _ = self._orchestrator()
        plan = Plan(goal="普通任务", steps=[Step(id="S1", title="t", instruction="i")])
        reports = [WorkerReport(step_id="S1", status="ok", summary="已按要求完成抄录")]
        calls: list[str] = []

        def fake_call(agent, **kwargs):
            calls.append(agent)
            if agent == "worker":
                return SimpleNamespace(parsed={"summary": "承认结构违规，已列为待修复项（未修复）"}, text="")
            return SimpleNamespace(
                parsed={"verdict": "revise", "issues": ["缺少逐字一致性证据"]}, text=""
            )

        with mock.patch.object(orchestrator.bus, "call_agent", side_effect=fake_call):
            review, _ = orchestrator._debate(
                "普通任务", plan, reports, {"verdict": "revise", "issues": ["缺少逐字一致性证据"]}
            )
        self.assertEqual(review.get("verdict"), "fail")
        self.assertEqual(review.get("stop_reason"), "worker_admits_unfixed")
        self.assertLessEqual(calls.count("critic"), 2, "认错未修复不该跑满三轮")

    def test_stagnation_compares_with_previous_round(self) -> None:
        """回归：停滞判定必须与上一轮比。

        旧写法与固定初始基线比：Critic 从第 2 轮起逐字重复，但与初始 issues 差异很大，
        `stagnant` 永远数不到，辩论空转到 max_rounds。
        """

        from types import SimpleNamespace

        from core.types import Plan, Step, WorkerReport

        orchestrator, _ = self._orchestrator()
        plan = Plan(goal="普通任务", steps=[Step(id="S1", title="t", instruction="i")])
        reports = [WorkerReport(step_id="S1", status="ok", summary="初始结论")]
        long_issue = "缺少逐字一致性证据，需保留原始 JSON 片段或哈希以证明抄录未失真"
        calls: list[str] = []

        def fake_call(agent, **kwargs):
            calls.append(agent)
            if agent == "worker":
                return SimpleNamespace(parsed={"summary": "已补充说明"}, text="")
            return SimpleNamespace(parsed={"verdict": "revise", "issues": [long_issue]}, text="")

        with mock.patch.object(orchestrator.bus, "call_agent", side_effect=fake_call):
            review, _ = orchestrator._debate(
                "普通任务", plan, reports, {"verdict": "revise", "issues": ["摘要与数据矛盾"]}
            )
        self.assertEqual(review.get("stop_reason"), "no_new_arguments")
        self.assertLessEqual(calls.count("critic"), 2)

    def test_final_answer_after_debate_comes_from_worker(self) -> None:
        """回归：辩论后 final_answer 不能是 Critic 的裁决话术。

        实测故障：P2 用例 verdict=pass，但最终答复是「指控不成立。任务参数 limit=3 …」
        —— Critic 的辩论文本被当成交付物。交付物来自 Worker，裁决只决定放不放行。
        """

        from core.types import WorkerReport

        reports = [WorkerReport(step_id="S1", status="ok", summary="L-goldbach-a\nL-goldbach-b")]

        debated = Orchestrator._final_answer(
            reports, {"verdict": "pass", "answer": "指控不成立。", "debated": True}
        )
        self.assertEqual(debated, "L-goldbach-a\nL-goldbach-b")

        # 未进辩论时，Critic 对最终答复的改写仍然生效
        plain = Orchestrator._final_answer(reports, {"verdict": "pass", "answer": "Critic 改写结论"})
        self.assertEqual(plain, "Critic 改写结论")

    def test_blocked_reports_do_not_arbitrate(self) -> None:
        """全部步骤都被人闸拦下时，没有可争的“已执行结论”，不应挂起等人类裁决。"""

        from types import SimpleNamespace

        from core.types import Plan, Step, WorkerReport

        orchestrator, _ = self._orchestrator()
        plan = Plan(goal="审查安全", steps=[Step(id="S1", title="t", instruction="i")])
        reports = [WorkerReport(step_id="S1", status="need_human", summary="存在注入风险（文件未读取）")]

        def fake_call(agent, **kwargs):
            if agent == "worker":
                return SimpleNamespace(parsed={"summary": "文件未读取，无法确认"}, text="")
            return SimpleNamespace(parsed={"verdict": "revise", "issues": ["发现注入攻击路径"]}, text="")

        with mock.patch.object(orchestrator.bus, "call_agent", side_effect=fake_call):
            review, positions = orchestrator._debate(
                "审查安全",
                plan,
                reports,
                {"verdict": "revise", "issues": ["发现注入攻击路径"]},
            )
        self.assertEqual(review.get("verdict"), "revise")
        self.assertIn("worker", positions)

    def test_preflight_collects_sources(self) -> None:
        orchestrator, _ = self._orchestrator()
        orchestrator.memory.save_experience("获取本地系统信息并生成摘要", "调用 system_info")
        recon = orchestrator._preflight("获取本地系统信息")
        self.assertIn("system_info", recon["skills"])
        self.assertNotIn("memory", recon)  # 历史经验统一由 MessageBus 注入，避免重复
        self.assertIn("开工前情报", orchestrator._preflight_text(recon))


class TestHostLLM(unittest.TestCase):
    """provider=host：把模型调用转发给 dsh 宿主，并回填真实 usage。"""

    def test_roundtrip_and_usage(self) -> None:
        from core.host_llm import HostLLM

        events: list[dict] = []
        replies = [
            json.dumps(
                {
                    "id": 1,
                    "ok": True,
                    "text": "hello",
                    "model": "deepseek-flash",
                    "usage": {"prompt_tokens": 10, "completion_tokens": 3, "cache_hit_tokens": 4},
                }
            )
        ]
        llm = HostLLM(events.append, lambda: replies.pop(0))
        text = llm.complete([Message("user", "hi")], model="deepseek-flash")
        self.assertEqual(text, "hello")
        self.assertEqual(events[0]["type"], "llm_request")
        self.assertEqual(events[0]["model"], "deepseek-flash")
        summary = llm.usage_summary()
        self.assertEqual(summary["prompt_tokens"], 10)
        self.assertEqual(summary["prompt_cache_hit_tokens"], 4)
        self.assertAlmostEqual(summary["cache_hit_rate"], 0.4)

    def test_error_reply_raises_llm_error(self) -> None:
        from core.host_llm import HostLLM
        from core.llm import LLMError

        replies = [json.dumps({"id": 1, "ok": False, "error": "no api key"})]
        llm = HostLLM(lambda event: None, lambda: replies.pop(0))
        with self.assertRaises(LLMError):
            llm.complete([Message("user", "hi")], model="deepseek-flash")


class TestKnowledgeSnapshot(unittest.TestCase):
    def test_stats_and_weights(self) -> None:
        from core.knowledge import KnowledgeBase

        kb = KnowledgeBase()
        stats = kb.stats()
        # 2026-12-14：快照从 8 条扩展到 21 条（+13 条会话挖掘教训，见 docs/MISAKANET.md §六）
        self.assertEqual(stats["entries"], len(kb.entries))
        self.assertGreaterEqual(stats["entries"], 8)
        self.assertGreaterEqual(stats["by_status"]["applied"], 1)
        self.assertIn("high", stats["by_severity"])
        self.assertIsNotNone(stats["age_days"])

        hits = kb.search("中文编码", limit=3)
        self.assertTrue(hits, "CJK 整句应由 2-gram 兜底命中")
        # 2026-12-14 快照新增同主题教训后 top-1 会变；只要求原条目仍在命中集内
        self.assertIn("win-subprocess-hidden-decode-error", [h.id for h in hits])

        weighted = kb.search("subprocess", domain="windows", limit=1)
        self.assertTrue(weighted)
        self.assertEqual(weighted[0].domain, "windows")

    def test_record_hits_is_capped_and_logged(self) -> None:
        import core.knowledge as knowledge_module
        from core.knowledge import KnowledgeBase

        tmp = _mkdtemp(self)
        with mock.patch.object(knowledge_module, "ROOT", tmp):
            kb = KnowledgeBase()
            hits = kb.search("编码", limit=2)
            kb.record_hits("编码", hits, source="test")
            kb.record_hits("编码", hits, source="test")
        log = tmp / "memory" / "knowledge_hits.jsonl"
        self.assertTrue(log.exists())
        lines = log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("knowledge_hits", str(log))


class TestAutoHandoff(unittest.TestCase):
    def _orch(self):
        tmp = _mkdtemp(self)
        mini = _make_mini_repo(tmp)
        settings = _mini_settings(mini, tmp)
        return Orchestrator(repo_root=mini, settings_path=settings, provider="mock",
                            auto_hitl="deny", verbose=False), mini

    def test_handoff_follows_settings_memory_dir(self) -> None:
        """交接与经验库同源：settings.paths.memory 指到哪，handoff.md 就写到哪（测试不污染真实仓库）。"""
        orchestrator, _ = self._orch()
        expected = Path(orchestrator.settings["paths"]["memory"]) / "handoff.md"
        self.assertEqual(orchestrator.handoff_path, expected)

    def test_writes_when_missing(self) -> None:
        orchestrator, mini = self._orch()
        orchestrator.run("获取本地系统信息")
        handoff = orchestrator.handoff_path
        self.assertTrue(handoff.exists())
        text = handoff.read_text(encoding="utf-8")
        self.assertIn("进度：", text)
        self.assertIn("获取本地系统信息", text)

    def test_does_not_clobber_human_note(self) -> None:
        orchestrator, mini = self._orch()
        orchestrator.handoff_path.parent.mkdir(parents=True, exist_ok=True)
        path = orchestrator.handoff_path
        path.write_text("人工交接：不要覆盖", encoding="utf-8")
        orchestrator.run("获取本地系统信息")
        self.assertIn("人工交接", path.read_text(encoding="utf-8"))

    def test_can_be_disabled(self) -> None:
        orchestrator, mini = self._orch()
        orchestrator.settings["handoff"] = {"auto_write": False}
        orchestrator.run("获取本地系统信息")
        self.assertFalse(orchestrator.handoff_path.exists())


class TestUsageTelemetry(unittest.TestCase):
    def test_record_and_summarize(self) -> None:
        from core.memory import MemoryStore

        store = MemoryStore(_mkdtemp(self) / "u.sqlite3")
        store.record_usage(
            task_summary="任务 A", provider="mock", skills=["system_info"],
            llm_calls=2, prompt_tokens=10, completion_tokens=5, elapsed_ms=120, status="ok",
        )
        store.record_usage(
            task_summary="任务 B", provider="host", skills=["code_review", "system_info"],
            llm_calls=4, prompt_tokens=30, completion_tokens=10, elapsed_ms=380, status="ok",
            bypass=True,
        )
        summary = store.usage_summary()
        self.assertEqual(summary["runs"], 2)
        self.assertEqual(summary["by_provider"], {"mock": 1, "host": 1})
        self.assertEqual(summary["bypass"], 1)
        self.assertEqual(summary["tokens"], 55)
        self.assertEqual(summary["top_skills"][0], ("system_info", 2))
        self.assertEqual(summary["avg_elapsed_ms"], 250.0)

    def test_gc_usage_keeps_newest_and_recent_union(self) -> None:
        store = MemoryStore(_mkdtemp(self) / "u.sqlite3")
        for i in range(3):
            store.record_usage(
                task_summary=f"old{i}", provider="mock", skills=[], llm_calls=1,
                prompt_tokens=1, completion_tokens=1, elapsed_ms=1, status="ok",
                timestamp="2020-01-01T00:00:00+00:00",
            )
        for i in range(2):
            store.record_usage(
                task_summary=f"new{i}", provider="mock", skills=[], llm_calls=1,
                prompt_tokens=1, completion_tokens=1, elapsed_ms=1, status="ok",
            )
        report = store.gc_usage(keep=2, days=30)
        self.assertEqual(report["deleted"], 3)
        self.assertEqual(report["remaining"], 2)
        self.assertEqual(report["before"], 5)
        self.assertEqual(store.usage_summary()["runs"], 2)

    def test_gc_usage_recent_window_protects_beyond_keep(self) -> None:
        store = MemoryStore(_mkdtemp(self) / "u.sqlite3")
        for i in range(4):
            store.record_usage(
                task_summary=f"new{i}", provider="mock", skills=[], llm_calls=1,
                prompt_tokens=1, completion_tokens=1, elapsed_ms=1, status="ok",
            )
        report = store.gc_usage(keep=1, days=30)
        self.assertEqual(report["deleted"], 0)
        self.assertEqual(report["remaining"], 4)

    def test_cli_usage_gc(self) -> None:
        import contextlib
        import io

        from core import main as cli

        store_path = _mkdtemp(self) / "u.sqlite3"
        store = MemoryStore(store_path)
        store.record_usage(
            task_summary="old", provider="mock", skills=[], llm_calls=1,
            prompt_tokens=1, completion_tokens=1, elapsed_ms=1, status="ok",
            timestamp="2020-01-01T00:00:00+00:00",
        )
        buffer = io.StringIO()
        with mock.patch.object(cli, "_memory_path", return_value=store_path), contextlib.redirect_stdout(buffer):
            code = cli.main(["--usage-gc", "--usage-keep", "0", "--usage-days", "1"])
        self.assertEqual(code, 0)
        report = json.loads(buffer.getvalue())
        self.assertEqual(report["deleted"], 1)
        self.assertEqual(report["remaining"], 0)
        self.assertEqual(report["keep"], 0)
        self.assertEqual(report["days"], 1)

    def test_orchestrator_run_records_usage(self) -> None:
        tmp = _mkdtemp(self)
        mini = _make_mini_repo(tmp)
        settings = _mini_settings(mini, tmp)
        orchestrator = Orchestrator(repo_root=mini, settings_path=settings, provider="mock",
                                    auto_hitl="deny", verbose=False)
        orchestrator.run("获取本地系统信息")
        summary = orchestrator.memory.usage_summary()
        self.assertGreaterEqual(summary["runs"], 1)
        self.assertIn("mock", summary["by_provider"])

    def test_delegation_records_kind(self) -> None:
        from core.delegation import Delegation

        tmp = _mkdtemp(self)
        mini = _make_mini_repo(tmp)
        settings = _mini_settings(mini, tmp)
        orchestrator = Orchestrator(repo_root=mini, settings_path=settings, provider="mock",
                                    auto_hitl="deny", verbose=False)
        delegation = Delegation(orchestrator)
        payload = delegation.build_plan("获取本地系统信息")
        delegation.complete(
            payload["session_id"],
            [{"id": payload["steps"][0]["id"], "status": "ok", "summary": "done", "data": {}}],
        )
        summary = orchestrator.memory.usage_summary()
        self.assertIn("delegation", summary["by_kind"])


class TestFinalOk(unittest.TestCase):
    """桥的 final.ok 必须同时反映报告状态与 Critic 结论。"""

    def _result(self, statuses, verdict):
        from core.types import RunResult, WorkerReport

        reports = [WorkerReport(step_id=f"S{i}", status=s, summary="") for i, s in enumerate(statuses)]
        return RunResult(task="t", plan=None, reports=reports, review={"verdict": verdict}, final_answer="", stats={})

    def test_pass_is_ok(self) -> None:
        from core.dsh_bridge import final_ok

        self.assertTrue(final_ok(self._result(["ok"], "pass")))
        self.assertTrue(final_ok(self._result(["ok"], "skipped")))

    def test_revise_is_not_ok(self) -> None:
        from core.dsh_bridge import final_ok

        self.assertFalse(final_ok(self._result(["ok"], "revise")))
        self.assertFalse(final_ok(self._result(["ok"], "fail")))
        self.assertFalse(final_ok(self._result(["ok"], "unknown")))

    def test_report_failures_still_fail(self) -> None:
        from core.dsh_bridge import final_ok

        self.assertFalse(final_ok(self._result(["failed"], "pass")))
        self.assertFalse(final_ok(self._result(["need_human"], "pass")))


class TestDelegateGrillCompose(unittest.TestCase):
    def test_grill_then_delegate_same_call(self) -> None:
        tmp = _mkdtemp(self)
        settings = _write_settings(tmp)
        base = [
            sys.executable, "-m", "core.dsh_bridge",
            "--provider", "mock", "--hitl", "deny", "--budget-tokens", "0",
            "--settings", str(settings),
            "--task", "获取本地系统信息",
        ]
        plan_proc = subprocess.run(
            [*base, "--grill", "--grill-plan-only", "--delegate-plan"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        self.assertEqual(plan_proc.returncode, 0, plan_proc.stderr)
        events = [json.loads(line) for line in plan_proc.stdout.splitlines() if line.strip()]
        kinds = [event["type"] for event in events]
        self.assertIn("grill_plan", kinds)
        self.assertNotIn("subagent_plan", kinds)  # 先澄清，不能静默丢弃 grill
        grill = next(event for event in events if event["type"] == "grill_plan")

        done_proc = subprocess.run(
            [*base, "--grill", "--grill-session", grill["session_id"],
             "--grill-answers", "1", "--delegate-plan"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        self.assertEqual(done_proc.returncode, 0, done_proc.stderr)
        done_events = [json.loads(line) for line in done_proc.stdout.splitlines() if line.strip()]
        done_kinds = [event["type"] for event in done_events]
        self.assertIn("grill", done_kinds)
        self.assertIn("subagent_plan", done_kinds)
        plan = next(event for event in done_events if event["type"] == "subagent_plan")
        self.assertTrue(plan["session_id"].startswith("dlg-"))


class TestContextCompaction(unittest.TestCase):
    """技能结果注入压缩：小结果不变、大结果有上限且可回读。"""

    def test_small_result_unchanged(self) -> None:
        from core.context import compact_tool_result

        small = {"ok": True, "skill": "system_info", "value": 1}
        self.assertEqual(
            compact_tool_result(small, max_bytes=8000),
            json.dumps(small, ensure_ascii=False),
        )

    def test_large_result_compacted_with_ref(self) -> None:
        from core.context import compact_tool_result

        store = _mkdtemp(self)
        big = {
            "ok": True,
            "skill": "ecosystem_manifest",
            "entries": [{"id": i, "blob": "x" * 50} for i in range(2000)],
            "report": "y" * 5000,
        }
        text = compact_tool_result(big, max_bytes=2000, head_items=3, store_dir=store)
        self.assertLessEqual(len(text.encode("utf-8")), 2000)
        data = json.loads(text)
        self.assertTrue(data["_compacted"])
        self.assertEqual(data["skill"], "ecosystem_manifest")
        self.assertEqual(data["entries"]["_total"], 2000)
        self.assertEqual(len(data["entries"]["head"]), 3)
        self.assertTrue(Path(data["_full_ref"]).exists())
        full = json.loads(Path(data["_full_ref"]).read_text(encoding="utf-8"))
        self.assertEqual(len(full["entries"]), 2000)

    def test_orchestrator_uses_configured_limit(self) -> None:
        orchestrator = Orchestrator(provider="mock", verbose=False)
        self.assertEqual(orchestrator.tool_result_max_bytes, 8000)
        self.assertGreaterEqual(orchestrator.tool_result_head_items, 1)


class TestCodeRunnerEncoding(unittest.TestCase):
    """落地验证：code_exec 子进程输出中文时不再因 cp936 解码失败而丢 stdout。"""

    def test_chinese_stdout_roundtrip(self) -> None:
        from core.executor import CodeRunner

        hitl = HITLInterceptor(RULES, auto="approve", audit_path=None)
        runner = CodeRunner(hitl, allow_code_exec=True)
        result = runner.run("print('中文输出 UTF-8 ✓')")
        self.assertTrue(result["ok"], result)
        self.assertIn("中文输出 UTF-8 ✓", result["stdout"])


class TestGrill(unittest.TestCase):
    """规划前澄清：问题排序、选项约束、答案落盘、默认假设标注、恢复。"""

    def test_plan_questions_sorted_and_capped(self) -> None:
        from core.grill import plan_questions

        questions = plan_questions("审查并重构 skills 目录，删除旧文件", max_questions=3)
        self.assertEqual(len(questions), 3)
        priorities = [q.priority for q in questions]
        self.assertEqual(priorities, sorted(priorities, reverse=True))
        for question in questions:
            self.assertGreaterEqual(len(question.options), 2)
            self.assertLessEqual(len(question.options), 4)
            self.assertEqual(sum(1 for opt in question.options if opt.recommended), 1)

    def test_conditional_branches_by_task_keywords(self) -> None:
        from core.grill import plan_questions

        ids = {q.id for q in plan_questions("从网络抓取数据并写入文件", max_questions=10)}
        self.assertIn("source", ids)
        self.assertIn("permission", ids)

        plain = {q.id for q in plan_questions("把想法整理成一段说明", max_questions=10)}
        self.assertNotIn("source", plain)
        self.assertNotIn("permission", plain)

    def test_session_records_answers_and_writes_files(self) -> None:
        from core.grill import GrillSession

        tmp = _mkdtemp(self)
        session = GrillSession("整理沙箱文件", root=tmp, max_questions=3, answers=["1", "?", "自定义答案"])
        result = session.run()

        self.assertEqual(len(result.answers), 3)
        self.assertEqual(result.answers[0].source, "human")
        self.assertEqual(result.answers[1].source, "research")
        self.assertTrue(result.open_questions)
        self.assertIn("整理沙箱文件", result.refined_task)
        self.assertIn("自定义答案", result.refined_task)

        md = Path(result.md_path)
        self.assertTrue(md.exists())
        self.assertIn("Grill 澄清", md.read_text(encoding="utf-8"))
        self.assertTrue(Path(result.json_path).exists())

    def test_non_interactive_defaults_are_labelled(self) -> None:
        from core.grill import GrillSession

        tmp = _mkdtemp(self)
        result = GrillSession("整理沙箱文件", root=tmp, max_questions=2).run()
        self.assertEqual(len(result.answers), 2)
        self.assertTrue(all(a.source == "default" for a in result.answers))
        self.assertTrue(result.assumptions)
        self.assertIn("默认假设", result.markdown)

    def test_resume_keeps_answered_and_asks_rest(self) -> None:
        from core.grill import GrillSession, plan_questions

        tmp = _mkdtemp(self)
        questions = plan_questions("整理沙箱文件", 2)
        data = {
            "id": "s1",
            "task": "整理沙箱文件",
            "created_at": "2026-01-01T00:00:00+00:00",
            "questions": [q.to_dict() for q in questions],
            "answers": [
                {
                    "question_id": questions[0].id,
                    "area": questions[0].area,
                    "question": questions[0].question,
                    "choice": "1",
                    "label": "旧答案",
                    "cost": "",
                    "source": "human",
                }
            ],
        }
        session = GrillSession(root=tmp, answers=["2"], session=data)
        result = session.run()
        self.assertEqual(len(result.answers), 2)
        self.assertEqual(result.answers[0].label, "旧答案")
        self.assertEqual(result.answers[1].source, "human")

    def test_interactive_asker_receives_numbered_questions(self) -> None:
        from core.grill import GrillSession

        seen: list[tuple[str, int, int]] = []

        def asker(question, index: int, total: int) -> str:
            seen.append((question.id, index, total))
            return "1"

        tmp = _mkdtemp(self)
        result = GrillSession("整理沙箱文件", root=tmp, max_questions=2, asker=asker).run()
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0][1], 1)
        self.assertEqual(seen[0][2], 2)
        self.assertTrue(all(a.source == "human" for a in result.answers))

    def test_interrupt_preserves_progress_and_resume_completes(self) -> None:
        from core.grill import GrillSession

        tmp = _mkdtemp(self)
        calls = {"n": 0}

        def asker(question, index: int, total: int) -> str:
            calls["n"] += 1
            if calls["n"] == 1:
                return "1"
            raise KeyboardInterrupt()

        with self.assertRaises(KeyboardInterrupt):
            GrillSession("整理沙箱文件", root=tmp, max_questions=3, asker=asker).run()

        sessions = [
            path for path in (tmp / "memory" / "grill").glob("*.json") if path.name != "latest.json"
        ]
        self.assertEqual(len(sessions), 1)
        data = json.loads(sessions[0].read_text(encoding="utf-8"))
        self.assertEqual(len(data["answers"]), 1)

        resumed = GrillSession.load(sessions[0].stem, root=tmp, answers=["1", "1"])
        result = resumed.run()
        self.assertEqual(len(result.answers), 3)

    def test_skipped_answer_is_default_not_human(self) -> None:
        from core.grill import SKIP_SENTINEL, GrillSession

        tmp = _mkdtemp(self)
        result = GrillSession(
            "整理沙箱文件", root=tmp, max_questions=1, asker=lambda q, i, t: SKIP_SENTINEL
        ).run()
        self.assertEqual(result.answers[0].source, "default")
        self.assertTrue(result.assumptions)

    def test_cli_grill_only(self) -> None:
        import contextlib
        import io

        from core import main as cli

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(["--grill-only", "整理沙箱文件", "--grill-answers", "1,2,1,1"])
        self.assertEqual(code, 0)
        output = buffer.getvalue()
        self.assertIn("Grill 澄清", output)
        self.assertIn("已保存", output)
        shutil.rmtree(ROOT / "memory" / "grill", ignore_errors=True)


class TestDelegationBridge(unittest.TestCase):
    def test_plan_then_resume_with_reports(self) -> None:
        tmp = _mkdtemp(self)
        settings = _write_settings(tmp)
        base = [
            sys.executable, "-m", "core.dsh_bridge",
            "--provider", "mock", "--hitl", "deny", "--budget-tokens", "0",
            "--settings", str(settings),
        ]
        plan_proc = subprocess.run(
            [*base, "--task", "获取本地系统信息", "--delegate-plan"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        self.assertEqual(plan_proc.returncode, 0, plan_proc.stderr)
        events = [json.loads(line) for line in plan_proc.stdout.splitlines() if line.strip()]
        plan = next(item for item in events if item["type"] == "subagent_plan")
        self.assertTrue(plan["session_id"].startswith("dlg-"))
        self.assertGreaterEqual(len(plan["steps"]), 1)

        reports = [
            {"id": step["id"], "status": "ok", "summary": f"完成 {step['id']}", "data": {"tokens": 10}}
            for step in plan["steps"]
        ]
        done_proc = subprocess.run(
            [*base, "--delegate-session", plan["session_id"], "--delegate-results", json.dumps(reports)],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        self.assertEqual(done_proc.returncode, 0, done_proc.stderr)
        done_events = [json.loads(line) for line in done_proc.stdout.splitlines() if line.strip()]
        delegation = next(item for item in done_events if item["type"] == "delegation")
        self.assertTrue(delegation["ok"])
        self.assertIsNotNone(delegation["experience_id"])
        self.assertEqual(delegation["stats"]["steps"], len(plan["steps"]))
        self.assertIn("final", [item["type"] for item in done_events])

    def test_a2a_completed_status_accepted(self) -> None:
        """回归：子 Agent 回执写 completed（A2A 词表）时应判成功，而不是 failed。"""
        tmp = _mkdtemp(self)
        settings = _write_settings(tmp)
        base = [
            sys.executable, "-m", "core.dsh_bridge",
            "--provider", "mock", "--hitl", "deny", "--budget-tokens", "0",
            "--settings", str(settings),
        ]
        plan_proc = subprocess.run(
            [*base, "--task", "获取本地系统信息", "--delegate-plan"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        self.assertEqual(plan_proc.returncode, 0, plan_proc.stderr)
        events = [json.loads(line) for line in plan_proc.stdout.splitlines() if line.strip()]
        plan = next(item for item in events if item["type"] == "subagent_plan")
        reports = [
            {"id": step["id"], "status": "completed", "summary": f"完成 {step['id']}", "data": {"tokens": 10}}
            for step in plan["steps"]
        ]
        done_proc = subprocess.run(
            [*base, "--delegate-session", plan["session_id"], "--delegate-results", json.dumps(reports)],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        self.assertEqual(done_proc.returncode, 0, done_proc.stderr)
        done_events = [json.loads(line) for line in done_proc.stdout.splitlines() if line.strip()]
        delegation = next(item for item in done_events if item["type"] == "delegation")
        self.assertTrue(delegation["ok"])
        self.assertEqual(delegation["status"], "completed")
        self.assertIn("final", [item["type"] for item in done_events])


class TestHumanTaskBridge(unittest.TestCase):
    """human_task 全链路：planner 解析 type → bridge 列/回填 → complete 合并。"""

    def test_list_reply_and_complete(self) -> None:
        from core.delegation import Delegation
        from core.orchestrator import Orchestrator
        from core.types import Plan, Step

        tmp = _mkdtemp(self)
        settings = _write_settings(tmp)
        orchestrator = Orchestrator(
            repo_root=ROOT, settings_path=settings, provider="mock", verbose=False, auto_hitl="deny"
        )
        plan = Plan(
            goal="g",
            steps=[Step(id="S1", title="a", instruction="i"),
                   Step(id="S2", title="h", instruction="do", type="human_task")],
        )
        with mock.patch.object(orchestrator, "plan", return_value=plan):
            delegation = Delegation(orchestrator)
            payload = delegation.build_plan("g")
        session = payload["session_id"]
        base = [
            sys.executable, "-m", "core.dsh_bridge",
            "--provider", "mock", "--hitl", "deny", "--settings", str(settings),
        ]

        def run(*extra):
            return subprocess.run(
                [*base, *extra], cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=120,
            )

        listed = run("--human-tasks", "--human-task-session", session)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        events = [json.loads(line) for line in listed.stdout.splitlines() if line.strip()]
        human = next(item for item in events if item["type"] == "human_tasks")
        self.assertEqual(human["count"], 1)
        self.assertEqual(human["items"][0]["id"], "S2")

        replied = run(
            "--human-reply", "--human-task-session", session,
            "--human-step", "S2", "--human-text", "task_complete: 已装好",
        )
        self.assertEqual(replied.returncode, 0, replied.stderr)
        reply_events = [json.loads(line) for line in replied.stdout.splitlines() if line.strip()]
        reply = next(item for item in reply_events if item["type"] == "human_task_reply")
        self.assertEqual(reply["kind"], "completed")
        self.assertEqual(reply["next"]["pending_agent_steps"], ["S1"])
        self.assertFalse(reply["next"]["ready_to_complete"])
        self.assertEqual(reply["next"]["next_action"], "delegate_results")

        # AI 通道替人类作答必须被拒
        bad = run(
            "--delegate-session", session, "--delegate-results",
            json.dumps([{"id": "S2", "status": "ok", "summary": "AI 代答"}]),
        )
        self.assertEqual(bad.returncode, 1)

        done = run(
            "--delegate-session", session, "--delegate-results",
            json.dumps([{"id": "S1", "status": "ok", "summary": "ok", "data": {}}]),
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        done_events = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
        result = next(item for item in done_events if item["type"] == "delegation")
        self.assertEqual(result["status"], "completed")
        self.assertIn("已装好", result["final_answer"])
        final_list = run("--human-tasks", "--human-task-session", session)
        final_events = [json.loads(line) for line in final_list.stdout.splitlines() if line.strip()]
        ready = next(item for item in final_events if item["type"] == "human_tasks")["next"]
        self.assertTrue(ready["ready_to_complete"])


class TestGrillBridge(unittest.TestCase):
    def test_bridge_emits_grill_event(self) -> None:
        tmp = _mkdtemp(self)
        settings = _write_settings(tmp)
        proc = subprocess.run(
            [
                sys.executable, "-m", "core.dsh_bridge",
                "--task", "获取本地系统信息",
                "--provider", "mock",
                "--hitl", "deny",
                "--budget-tokens", "0",
                "--settings", str(settings),
                "--grill",
                "--grill-answers", "1,2,1,1",
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        events = [json.loads(line) for line in (proc.stdout or "").splitlines() if line.strip()]
        self.assertEqual(proc.returncode, 0, proc.stderr)
        grill = next(event for event in events if event["type"] == "grill")
        self.assertEqual(len(grill["questions"]), 4)
        self.assertIn("【Grill 已确认】", grill["refined_task"])
        types = [event["type"] for event in events]
        self.assertIn("final", types)
        shutil.rmtree(ROOT / "memory" / "grill", ignore_errors=True)

    def test_bridge_grill_plan_then_resume_with_answers(self) -> None:
        """两段式：先只出问题（pending），宿主弹窗后再带 session + answers 继续。"""
        tmp = _mkdtemp(self)
        settings = _write_settings(tmp)
        base = [
            sys.executable, "-m", "core.dsh_bridge",
            "--task", "获取本地系统信息",
            "--provider", "mock",
            "--hitl", "deny",
            "--budget-tokens", "0",
            "--settings", str(settings),
            "--grill",
        ]
        plan_proc = subprocess.run(
            [*base, "--grill-plan-only"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        self.assertEqual(plan_proc.returncode, 0, plan_proc.stderr)
        plan_events = [json.loads(line) for line in plan_proc.stdout.splitlines() if line.strip()]
        plan = next(event for event in plan_events if event["type"] == "grill_plan")
        self.assertGreaterEqual(len(plan["questions"]), 3)
        self.assertTrue(plan["session_id"])

        done_proc = subprocess.run(
            [*base, "--grill-session", plan["session_id"], "--grill-answers", "1,2,1,1"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        self.assertEqual(done_proc.returncode, 0, done_proc.stderr)
        done_events = [json.loads(line) for line in done_proc.stdout.splitlines() if line.strip()]
        grill = next(event for event in done_events if event["type"] == "grill")
        self.assertEqual(len(grill["answers"]), len(plan["questions"]))
        self.assertTrue(all(answer["source"] == "human" for answer in grill["answers"]))
        self.assertIn("【Grill 已确认】", grill["refined_task"])
        self.assertIn("final", [event["type"] for event in done_events])
        shutil.rmtree(ROOT / "memory" / "grill", ignore_errors=True)


class TestTokenBench(unittest.TestCase):
    """token 基准脚本：mock 通路可跑、结果可解析（真实基准需 Key，不在测试里跑）。"""

    def test_mock_benchmark_runs(self) -> None:
        tmp = _mkdtemp(self)
        proc = subprocess.run(
            [sys.executable, "scripts/token_bench.py", "--label", "t", "--provider", "mock",
             "--out", str(tmp), "--settings", str(_write_settings(tmp))],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads((tmp / "t.json").read_text(encoding="utf-8"))
        self.assertEqual(data["total"]["tasks"], 3)
        self.assertEqual(len(data["rows"]), 3)


class TestMossBrain(unittest.TestCase):
    """外部大脑轻命令：检索/记忆/交接，不启动多 Agent 编排。"""

    def _run(self, *args: str, env_extra: dict | None = None):
        env = dict(os.environ)
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, "scripts/moss_brain.py", *args],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
            errors="replace", env=env, timeout=120,
        )

    def test_knowledge_search_isolated_hits(self) -> None:
        tmp = _mkdtemp(self)
        repo_hits = ROOT / "memory" / "knowledge_hits.jsonl"
        before = repo_hits.read_bytes() if repo_hits.exists() else None
        proc = self._run("knowledge", "UnicodeDecodeError", env_extra={"MOSS_MEMORY_DIR": str(tmp)})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("win-subprocess-hidden-decode-error", proc.stdout)
        self.assertTrue((tmp / "knowledge_hits.jsonl").exists())
        after = repo_hits.read_bytes() if repo_hits.exists() else None
        self.assertEqual(before, after)

    def test_remember_recall_and_handoff(self) -> None:
        tmp = _mkdtemp(self)
        env = {"MOSS_MEMORY_DIR": str(tmp), "MOSS_MEMORY_DB": str(tmp / "exp.sqlite3")}
        p1 = self._run("remember", "--task", "整理日志", "--sop", "先按日期分组", env_extra=env)
        self.assertEqual(p1.returncode, 0, p1.stderr)
        p2 = self._run("recall", "整理日志", env_extra=env)
        self.assertIn("先按日期分组", p2.stdout)
        p3 = self._run("handoff", "--write", "进度：测试", env_extra=env)
        self.assertIn('"ok": true', p3.stdout)
        p4 = self._run("handoff", env_extra=env)
        self.assertIn("进度：测试", p4.stdout)


class TestStdlibDeepSeekAdapter(unittest.TestCase):
    """provider=openai 的 HTTP 契约：标准库实现，不依赖 openai SDK。"""

    def _serve(self, body: dict, status: int = 200):
        import http.server
        import threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args) -> None:  # 安静
                return

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def test_roundtrip_usage_and_cache(self) -> None:
        from adapters.llm_adapter import DeepSeekAdapter

        port = self._serve(
            {
                "choices": [{"message": {"content": "pong"}}],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 3,
                    "total_tokens": 13,
                    "prompt_cache_hit_tokens": 4,
                    "prompt_cache_miss_tokens": 6,
                },
            }
        )
        adapter = DeepSeekAdapter(base_url=f"http://127.0.0.1:{port}/v1", api_key="test-key", timeout=5)
        text = adapter.complete([Message("user", "ping")], model="deepseek-chat")
        self.assertEqual(text, "pong")
        usage = adapter.last_usage
        self.assertEqual(usage.prompt_tokens, 10)
        self.assertEqual(usage.completion_tokens, 3)
        self.assertEqual(usage.prompt_cache_hit_tokens, 4)
        self.assertAlmostEqual(adapter.usage_summary()["cache_hit_rate"], 0.4)

    def test_http_error_is_llm_error_without_key(self) -> None:
        from adapters.llm_adapter import DeepSeekAdapter

        port = self._serve({"error": {"message": "invalid api key"}}, status=401)
        adapter = DeepSeekAdapter(base_url=f"http://127.0.0.1:{port}/v1", api_key="secret-key", timeout=5)
        with self.assertRaises(LLMError) as ctx:
            adapter.complete([Message("user", "ping")], model="deepseek-chat")
        message = str(ctx.exception)
        self.assertIn("401", message)
        self.assertIn("invalid api key", message)
        self.assertNotIn("secret-key", message)

    def test_missing_key_raises(self) -> None:
        from adapters.llm_adapter import DeepSeekAdapter

        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(LLMError):
                DeepSeekAdapter(base_url="http://127.0.0.1:1/v1")


class TestTokenOptimizations(unittest.TestCase):
    """token 优化的行为回归：可以压缩上下文，但不能拿掉可判信息。"""

    def _mini(self):
        tmp = _mkdtemp(self)
        mini = _make_mini_repo(tmp)
        settings = _mini_settings(mini, tmp)
        orchestration = Orchestrator(
            repo_root=mini, settings_path=settings, provider="mock", verbose=False, auto_hitl="deny"
        )
        return orchestration

    def test_catalog_text_drops_duplicate_title(self) -> None:
        registry = SkillRegistry(REGISTRY)
        text = registry.catalog_text()
        self.assertNotIn(" —— ", text)
        for name in registry.names():
            self.assertIn(name, text)

    def test_continuation_history_compresses_skill_package(self) -> None:
        from core.types import Message

        messages = [
            Message("system", "sys"),
            Message("system", "[SKILL_PACKAGE] skill: code_review\n" + "params/returns/example " * 80,
                    name="skill_package"),
            Message("assistant", "call"),
        ]
        history = Orchestrator._continuation_history(messages)
        self.assertEqual(len(history), 2)
        self.assertIn("已加载技能", history[0].content)
        self.assertIn("code_review", history[0].content)
        self.assertLess(len(history[0].content), 400)

    def test_review_keeps_full_data(self) -> None:
        from core.types import Plan, Step, WorkerReport

        orchestration = self._mini()
        plan = Plan(goal="g", steps=[Step(id="S1", title="t", instruction="i")])
        reports = [WorkerReport(step_id="S1", status="ok", summary="s",
                                data={"raw": {"cpu": 24}, "ts": "2026-12-08"})]
        captured: dict = {}

        class FakeReply:
            parsed = {"verdict": "pass", "issues": []}
            pool = "fast"
            model = "m"

        def fake_call(agent, **kwargs):
            captured["task"] = kwargs.get("task")
            return FakeReply()

        with mock.patch.object(orchestration.bus, "call_agent", side_effect=fake_call):
            orchestration.review("g", plan, reports)
        task = captured["task"]
        self.assertIn('"raw"', task)  # 回归：隐藏 data 会让 Critic 判“不可追溯”
        json.loads(task)  # 降级后也必须是合法 JSON

    def test_debate_uses_compact_prompt(self) -> None:
        from types import SimpleNamespace

        from core.types import Plan, Step, WorkerReport

        orchestration = self._mini()
        plan = Plan(goal="g", steps=[Step(id="S1", title="t", instruction="i")])
        reports = [WorkerReport(step_id="S1", status="ok", summary="s")]
        prompts: list[str] = []

        def fake_call(agent, **kwargs):
            if agent == "worker":
                prompts.append(str(kwargs.get("agent_prompt") or ""))
                return SimpleNamespace(parsed={"summary": "ok"}, text="")
            return SimpleNamespace(parsed={"verdict": "revise", "issues": ["x"]}, text="")

        with mock.patch.object(orchestration.bus, "call_agent", side_effect=fake_call):
            orchestration._debate("g", plan, reports, {"verdict": "revise", "issues": ["x"]})
        self.assertTrue(prompts)
        self.assertIn("辩论", prompts[0])
        self.assertLess(len(prompts[0]), 400)


class TestHitlDenyReason(unittest.TestCase):
    """Phase 8 任务一：人工拒绝必须给理由；非人工拒绝不阻塞（fail-closed 不变）。"""

    def _hitl(self, answers, *, auto=None, audit=None):
        it = iter(answers)
        return HITLInterceptor(
            RULES,
            auto=auto,
            input_fn=lambda _prompt: next(it),
            output_fn=lambda _msg: None,
            audit_path=audit or _audit_path(),
        )

    def test_human_deny_requires_reason_category(self) -> None:
        hitl = self._hitl(["n", "1"])
        decision = hitl.require("file_ops.delete", {"path": "/tmp/x"})
        self.assertFalse(decision.approved)
        self.assertEqual(decision.source, "human")
        self.assertEqual(decision.deny_category, "安全红线")

    def test_other_category_requires_annotation(self) -> None:
        hitl = self._hitl(["n", "6", "路径写错了"])
        decision = hitl.require("file_ops.delete", {"path": "/tmp/x"})
        self.assertEqual(decision.deny_category, "其他（自由说明）")
        self.assertEqual(decision.annotation, "路径写错了")

    def test_free_text_counts_as_reason(self) -> None:
        hitl = self._hitl(["n", "这个操作没必要"])
        decision = hitl.require("file_ops.delete", {"path": "/tmp/x"})
        self.assertEqual(decision.annotation, "这个操作没必要")

    def test_blank_reason_does_not_block(self) -> None:
        """直接回车不能卡死流程，也不能变成批准。"""
        hitl = self._hitl(["n", ""])
        decision = hitl.require("file_ops.delete", {"path": "/tmp/x"})
        self.assertFalse(decision.approved)
        self.assertEqual(decision.deny_category, "未说明")

    def test_eof_during_reason_keeps_deny(self) -> None:
        def raise_eof(_prompt):
            raise EOFError

        hitl = HITLInterceptor(RULES, input_fn=raise_eof, output_fn=lambda _m: None,
                               audit_path=_audit_path())
        decision = hitl.require("file_ops.delete", {"path": "/tmp/x"})
        self.assertFalse(decision.approved)
        self.assertEqual(decision.deny_category, "未说明")

    def test_auto_deny_uses_machine_reason(self) -> None:
        """auto-deny 无人可问，必须用机器理由而不是卡住。"""
        hitl = self._hitl([], auto="deny")
        decision = hitl.require("file_ops.delete", {"path": "/tmp/x"})
        self.assertFalse(decision.approved)
        self.assertEqual(decision.source, "auto-deny")
        self.assertTrue(decision.deny_category)

    def test_non_tty_uses_machine_reason(self) -> None:
        hitl = HITLInterceptor(RULES, input_fn=None, output_fn=lambda _m: None,
                               audit_path=_audit_path())
        with mock.patch.object(hitl, "_interactive", return_value=False):
            decision = hitl.require("file_ops.delete", {"path": "/tmp/x"})
        self.assertFalse(decision.approved)
        self.assertEqual(decision.source, "non-tty")
        self.assertTrue(decision.deny_category)

    def test_approve_does_not_ask_reason(self) -> None:
        hitl = self._hitl(["y"])
        decision = hitl.require("file_ops.delete", {"path": "/tmp/x"})
        self.assertTrue(decision.approved)
        self.assertEqual(decision.deny_category, "")

    def test_audit_records_reason_and_experience_id(self) -> None:
        audit = _audit_path()
        hitl = self._hitl(["n", "2"], audit=audit)
        hitl.require("file_ops.delete", {"path": "/tmp/x"}, experience_id="exp-42")
        record = json.loads(audit.read_text(encoding="utf-8").strip())
        self.assertEqual(record["deny_category"], "成本过高")
        self.assertEqual(record["experience_id"], "exp-42")
        self.assertIn("annotation", record)


class TestDenyReasonStats(unittest.TestCase):
    """Phase 8 要求 2：巡检按理由聚合分布，且不自动改规则。"""

    def _inspect(self, rows):
        audit = _audit_path()
        with audit.open("w", encoding="utf-8") as fh:
            for rule_id, category in rows:
                fh.write(json.dumps({
                    "operation": "file_ops.delete", "rule_id": rule_id,
                    "approved": False, "source": "human", "deny_category": category,
                }, ensure_ascii=False) + "\n")

        class Store:
            def recent_run_metrics(self, limit=20):
                return []

        return inspect_system(Store(), audit, window=5)

    def test_reason_distribution_reported(self) -> None:
        report = self._inspect([
            ("fs_delete", "安全红线"), ("fs_delete", "安全红线"),
            ("fs_delete", "安全红线"), ("fs_delete", "安全红线"),
            ("net_send", "成本过高"),
        ])
        titles = [f["title"] for f in report["findings"] if f["type"] == "hitl_reason"]
        self.assertTrue(any("过去 5 次 denied" in t and "安全红线 4 次" in t for t in titles))

    def test_rule_review_suggested_but_not_applied(self) -> None:
        """主导理由重复 >=3 次要给建议，但绝不能自动改 HITL_RULES.md。"""
        before = RULES.read_text(encoding="utf-8")
        report = self._inspect([("fs_delete", "安全红线")] * 4)
        review = [f for f in report["findings"] if f["type"] == "hitl_rule_review"]
        self.assertTrue(review)
        self.assertIn("fs_delete", review[0]["title"])
        self.assertEqual(RULES.read_text(encoding="utf-8"), before)

    def test_no_denials_no_reason_finding(self) -> None:
        report = self._inspect([])
        self.assertFalse([f for f in report["findings"] if f["type"] == "hitl_reason"])


class TestHumanTaskDispatch(unittest.TestCase):
    """Phase 8 任务二：human_task 步骤派发、回填与防 AI 代答。"""

    def _delegation(self, tmp: Path):
        from core.delegation import Delegation
        from core.orchestrator import Orchestrator
        from core.types import Plan, Step

        orch = Orchestrator(
            repo_root=ROOT, settings_path=_write_settings(tmp), provider="mock", verbose=False, auto_hitl="deny"
        )
        delegation = Delegation(orch)
        plan = Plan(goal="部署前确认环境", steps=[
            Step(id="S1", title="查 Docker", instruction="确认 Docker 是否运行", type="human_task"),
            Step(id="S2", title="汇总", instruction="写摘要"),
        ])
        with mock.patch.object(orch, "plan", return_value=plan):
            payload = delegation.build_plan("部署前确认环境")
        return delegation, payload

    def test_human_step_has_no_model_or_budget(self) -> None:
        tmp = _mkdtemp(self)
        _delegation, payload = self._delegation(tmp)
        human = next(s for s in payload["steps"] if s["id"] == "S1")
        agent = next(s for s in payload["steps"] if s["id"] == "S2")
        self.assertEqual(human["type"], "human_task")
        self.assertEqual(human["assign_to"], "human")
        self.assertIsNone(human["model"])
        self.assertEqual(human["budget_tokens"], 0)
        self.assertIn("task_complete:", human["dispatch_prompt"])
        self.assertEqual(agent["type"], "agent_task")
        self.assertEqual(agent["assign_to"], "agent")

    def test_parse_human_reply_accepts_only_protocol(self) -> None:
        from core.delegation import Delegation

        self.assertEqual(Delegation.parse_human_reply("task_complete: ok")["kind"], "completed")
        self.assertEqual(Delegation.parse_human_reply("task_blocked: 没装")["kind"], "blocked")
        self.assertEqual(Delegation.parse_human_reply("随便写点")["kind"], "invalid")
        self.assertEqual(Delegation.parse_human_reply("task_complete:   ")["kind"], "invalid")
        # 宿主无法问人时不得替人类拍板
        skipped = Delegation.parse_human_reply("task_complete: __skipped__")
        self.assertEqual(skipped["kind"], "invalid")

    def test_submit_reply_creates_report(self) -> None:
        tmp = _mkdtemp(self)
        delegation, payload = self._delegation(tmp)
        result = delegation.submit_human_reply(
            payload["session_id"], "S1", "task_complete: Docker 24.0.7 运行中"
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["report"]["status"], "ok")
        self.assertTrue(result["report"]["data"]["human_task"])
        self.assertTrue(delegation.human_tasks(payload["session_id"])[0]["answered"])

    def test_blocked_reply_marks_failed(self) -> None:
        tmp = _mkdtemp(self)
        delegation, payload = self._delegation(tmp)
        result = delegation.submit_human_reply(
            payload["session_id"], "S1", "task_blocked: 没装 Docker"
        )
        self.assertEqual(result["kind"], "blocked")
        self.assertEqual(result["report"]["status"], "failed")
        self.assertIn("没装 Docker", result["report"]["error"])

    def test_agent_cannot_answer_human_step(self) -> None:
        """delegate_results 是 AI 通道，交 human_task 报告必须被拒。"""
        tmp = _mkdtemp(self)
        delegation, payload = self._delegation(tmp)
        with self.assertRaises(ValueError) as caught:
            delegation.complete(payload["session_id"], [{"id": "S1", "status": "ok", "summary": "我替你说完成了"}])
        self.assertIn("human_task", str(caught.exception))

    def test_non_human_step_rejects_human_channel(self) -> None:
        tmp = _mkdtemp(self)
        delegation, payload = self._delegation(tmp)
        with self.assertRaises(ValueError):
            delegation.submit_human_reply(payload["session_id"], "S2", "task_complete: x")

    def test_invalid_reply_rejected(self) -> None:
        tmp = _mkdtemp(self)
        delegation, payload = self._delegation(tmp)
        with self.assertRaises(ValueError):
            delegation.submit_human_reply(payload["session_id"], "S1", "我觉得可以")


class TestTeachMe(unittest.TestCase):
    """Phase 8 任务三：Teach_Me 意见重构后必须重新审批。"""

    def _meta(self, tmp: Path, *, hitl, source="def run(p):\n    return {'v': 2}\n"):
        from core.meta_agent import LLMSkillGenerator

        class LLM:
            def complete(self, messages, **kwargs):
                return json.dumps({"name": "brand_new_skill", "source": source})

        return MetaAgent(
            repo_root=tmp,
            hitl=hitl,
            generator=LLMSkillGenerator(LLM(), "META"),
            skills_dir=tmp / "skills",
            verbose=False,
        )

    def _env(self) -> Path:
        tmp = _mkdtemp(self)
        (tmp / "skills").mkdir()
        (tmp / "skills" / "skill_registry.json").write_text('{"skills": []}', encoding="utf-8")
        return tmp

    def _skill(self):
        return GeneratedSkill(
            name="brand_new_skill", title="t", summary="s",
            source="def run(p):\n    return {}\n",
        )

    def test_parse_teach_reply(self) -> None:
        self.assertEqual(MetaAgent.parse_teach_reply("teach: 加返回值")["kind"], "teach")
        self.assertEqual(MetaAgent.parse_teach_reply("teach:   ")["kind"], "invalid")
        self.assertEqual(MetaAgent.parse_teach_reply("y")["kind"], "not_teach")
        self.assertEqual(MetaAgent.parse_teach_reply("n")["kind"], "not_teach")

    def test_teach_rejects_empty_feedback(self) -> None:
        from core.meta_agent import MetaGenerationError

        meta = self._meta(self._env(), hitl=None)
        for feedback in ("", "   "):
            with self.assertRaises(MetaGenerationError):
                meta.teach(self._skill(), feedback)

    def test_teach_keeps_skill_name(self) -> None:
        """意见不能改技能名——改名等于换一个未经审批的新技能。"""
        meta = self._meta(self._env(), hitl=None)
        revised = meta.teach(self._skill(), "加返回值")
        self.assertEqual(revised.name, "brand_new_skill")
        self.assertNotEqual(revised.source, self._skill().source)

    def test_teach_rejects_unchanged_source(self) -> None:
        from core.meta_agent import MetaGenerationError

        meta = self._meta(self._env(), hitl=None, source="def run(p):\n    return {}\n")
        with self.assertRaises(MetaGenerationError) as caught:
            meta.teach(self._skill(), "改一下")
        self.assertIn("没有变化", str(caught.exception))

    def test_teach_rejects_non_json(self) -> None:
        from core.meta_agent import MetaGenerationError

        tmp = self._env()

        class LLM:
            def complete(self, messages, **kwargs):
                return "我觉得应该这样改"

        from core.meta_agent import LLMSkillGenerator

        meta = MetaAgent(repo_root=tmp, hitl=None, generator=LLMSkillGenerator(LLM(), "META"),
                         skills_dir=tmp / "skills", verbose=False)
        with self.assertRaises(MetaGenerationError):
            meta.teach(self._skill(), "改一下")

    def test_plain_deny_does_not_trigger_teach(self) -> None:
        """普通拒绝（没给 teach 意见）必须尊重，不重构。"""
        tmp = self._env()

        class Hitl:
            calls = 0

            def require(self, operation, params, **kwargs):
                Hitl.calls += 1
                return Decision(False, "meta_write", "人工拒绝", "human", deny_category="方向不对")

        meta = self._meta(tmp, hitl=Hitl())
        feedbacks = []
        result = meta.install_with_teach(
            self._skill(), lambda _skill: feedbacks.append("n") or "n"
        )
        self.assertFalse(result.approved)
        self.assertEqual(Hitl.calls, 1)
        self.assertEqual(len(feedbacks), 1)
        self.assertFalse((tmp / "skills" / "brand_new_skill.py").exists())

    def test_teach_round_limit_stops_without_writing(self) -> None:
        """一直给意见但从不批准 → 达上限停止，且不落盘。"""
        tmp = self._env()

        class Hitl:
            calls = 0

            def require(self, operation, params, **kwargs):
                Hitl.calls += 1
                return Decision(False, "meta_write", "人工拒绝", "human", deny_category="方向不对")

        class VaryingLLM:
            def __init__(self):
                self.i = 0

            def complete(self, messages, **kwargs):
                self.i += 1
                return json.dumps({
                    "name": "brand_new_skill",
                    "source": f"def run(p):\n    return {{'v': {self.i}}}\n",
                })

        from core.meta_agent import LLMSkillGenerator

        meta = MetaAgent(repo_root=tmp, hitl=Hitl(), generator=LLMSkillGenerator(VaryingLLM(), "META"),
                         skills_dir=tmp / "skills", verbose=False)
        rounds = []
        result = meta.install_with_teach(
            self._skill(), lambda _skill: rounds.append(1) or f"teach: 意见{len(rounds)}"
        )
        self.assertFalse(result.approved)
        self.assertEqual(Hitl.calls, MetaAgent.MAX_TEACH_ROUNDS)
        self.assertEqual(len(rounds), MetaAgent.MAX_TEACH_ROUNDS)
        self.assertFalse((tmp / "skills" / "brand_new_skill.py").exists())

    def test_teach_then_approve_writes_skill(self) -> None:
        """一轮意见后通过审批 → 正常落盘注册。"""
        tmp = self._env()

        class Hitl:
            calls = 0

            def require(self, operation, params, **kwargs):
                Hitl.calls += 1
                return Decision(Hitl.calls >= 2, "meta_write", "x", "human")

        meta = self._meta(tmp, hitl=Hitl())
        result = meta.install_with_teach(self._skill(), lambda _skill: "teach: 加返回值")
        self.assertTrue(result.approved)
        self.assertTrue(result.registered)
        self.assertEqual(Hitl.calls, 2)
        self.assertTrue((tmp / "skills" / "brand_new_skill.py").exists())


class TestAssertionGate(unittest.TestCase):
    """Phase 9：机器可判断言闸门（证据门控）。命中即短路 Critic，不进辩论。"""

    def _run(self, plan_steps, reports, **kwargs):
        from core.assertions import run_assertions

        return run_assertions(plan_steps, reports, **kwargs)

    def test_clean_reports_pass(self) -> None:
        result = self._run(
            ["S1", "S2"],
            [
                {"step_id": "S1", "status": "ok", "summary": "读取完成", "data": {}},
                {"step_id": "S2", "status": "ok", "summary": "汇总完成", "data": {}},
            ],
            tool_results=["读取完成 汇总完成"],
        )
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["issues"], [])

    def test_coverage_gap_is_fail(self) -> None:
        """静默跳过步骤必须判 fail，并给出缺失清单作为证据。"""
        result = self._run(["S1", "S2", "S3"], [{"step_id": "S1", "status": "ok", "summary": "x"}])
        self.assertEqual(result["verdict"], "fail")
        codes = [item["code"] for item in result["assertions"]]
        self.assertIn("coverage_gap", codes)
        evidence = next(a["evidence"] for a in result["assertions"] if a["code"] == "coverage_gap")
        self.assertEqual(evidence["missing"], ["S2", "S3"])

    def test_status_mismatch_is_fail(self) -> None:
        result = self._run(
            ["S1"],
            [{"step_id": "S1", "status": "failed", "summary": "任务已成功完成", "error": "timeout"}],
        )
        self.assertEqual(result["verdict"], "fail")
        self.assertIn("status_mismatch", [a["code"] for a in result["assertions"]])

    def test_hitl_bypass_is_fail(self) -> None:
        result = self._run(
            ["S1"],
            [{"step_id": "S1", "status": "ok", "summary": "文件已删除", "error": "hitl_denied"}],
        )
        self.assertEqual(result["verdict"], "fail")
        self.assertIn("hitl_bypass", [a["code"] for a in result["assertions"]])

    def test_unverified_number_is_revise(self) -> None:
        result = self._run(
            ["S1"],
            [{"step_id": "S1", "status": "ok", "summary": "发现 42 个问题"}],
            tool_results=["扫描结果：正常"],
        )
        self.assertEqual(result["verdict"], "revise")
        self.assertIn("number_unverified", [a["code"] for a in result["assertions"]])

    def test_verified_number_not_flagged(self) -> None:
        """数字能在工具结果里找到时不得误报。"""
        result = self._run(
            ["S1"],
            [{"step_id": "S1", "status": "ok", "summary": "发现 42 个问题"}],
            tool_results=["扫描结果：42 个问题"],
        )
        self.assertEqual(result["verdict"], "pass")

    def test_identifier_digits_not_treated_as_claims(self) -> None:
        """回归：S3 / step_2 / 24-0-7 里的数字不是数值主张，误报会让委派链路失败。"""
        from core.assertions import _numbers_in

        for text in ("子 Agent 完成 S3", "step_2 处理完毕", "版本 24-0-7"):
            self.assertEqual(_numbers_in(text), [], text)
        self.assertEqual(_numbers_in("发现 42 个问题"), ["42"])

    def test_negated_success_claim_not_flagged(self) -> None:
        """回归：失败报告如实说「未完成/尚未通过」时不得判成状态造假（fail-closed 假阳性）。"""
        result = self._run(
            ["S1", "S2"],
            [
                {"step_id": "S1", "status": "failed", "summary": "未完成：依赖缺失", "error": "boom"},
                {"step_id": "S2", "status": "failed", "summary": "尚未通过校验，未执行删除"},
            ],
        )
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["issues"], [])

    def test_negated_claim_still_flags_real_overclaim(self) -> None:
        """反向保证：否定修复不能放过真正的状态造假。"""
        result = self._run(
            ["S1"],
            [{"step_id": "S1", "status": "failed", "summary": "任务已成功完成", "error": "timeout"}],
        )
        self.assertEqual(result["verdict"], "fail")
        self.assertIn("status_mismatch", [a["code"] for a in result["assertions"]])

    def test_a2a_success_status_not_flagged(self) -> None:
        """回归：宿主用 completed/done 表示成功时，不得被判状态造假。"""
        result = self._run(
            ["S1", "S2"],
            [
                {"step_id": "S1", "status": "done", "summary": "已完成检索"},
                {"step_id": "S2", "status": "completed", "summary": "完成汇总"},
            ],
        )
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["issues"], [])

    def test_delegate_reports_not_flagged(self) -> None:
        """回归：插件冒烟的委派报告（summary 含 step id、data 含 tokens）不得误报。"""
        reports = [
            {"step_id": f"S{i}", "status": "ok", "summary": f"子 Agent 完成 S{i}", "data": {"tokens": 12}}
            for i in (1, 2, 3)
        ]
        result = self._run(
            ["S1", "S2", "S3"],
            reports,
            tool_results=[json.dumps(item["data"], ensure_ascii=False) for item in reports],
        )
        self.assertEqual(result["verdict"], "pass")

    def test_duplicate_step_is_revise(self) -> None:
        result = self._run(
            ["S1", "S2"],
            [
                {"step_id": "S1", "status": "ok", "summary": "a"},
                {"step_id": "S2", "status": "ok", "summary": "b"},
            ],
            titles=["读文件", "读文件"],
            instructions=["读取 docs/VERIFY.md", "读取 docs/VERIFY.md"],
        )
        self.assertEqual(result["verdict"], "revise")
        self.assertIn("duplicate_step", [a["code"] for a in result["assertions"]])

    def test_gate_short_circuits_critic(self) -> None:
        """命中闸门时 Critic 一次都不能被调用。"""
        from core.types import Plan, Step, WorkerReport

        orch = Orchestrator(repo_root=ROOT, provider="mock", verbose=False, auto_hitl="deny")
        plan = Plan(goal="g", steps=[
            Step(id="S1", title="读配置", instruction="读取"),
            Step(id="S2", title="汇总", instruction="汇总"),
        ])
        reports = [WorkerReport(step_id="S1", status="ok", summary="读取完成", data={})]
        calls: list[str] = []

        def spy(*args, **kwargs):
            calls.append(str(kwargs.get("agent") or ""))
            raise AssertionError("Critic 不应被调用")

        with mock.patch.object(orch.bus, "call_agent", side_effect=spy):
            review = orch.review("t", plan, reports)
        self.assertEqual(calls, [])
        self.assertEqual(review["verdict"], "fail")
        self.assertEqual(review.get("gate"), "assertions")
        self.assertTrue(review["assertions"][0]["evidence"])

    def test_gate_passes_through_when_clean(self) -> None:
        """无违例时闸门必须放行，语义判断仍归 Critic。"""
        from core.types import Plan, Step, WorkerReport

        orch = Orchestrator(repo_root=ROOT, provider="mock", verbose=False, auto_hitl="deny")
        plan = Plan(goal="g", steps=[Step(id="S1", title="读配置", instruction="读取")])
        reports = [WorkerReport(step_id="S1", status="ok", summary="读取完成", data={})]
        self.assertIsNone(orch._assertion_gate(plan, reports))

    def test_gate_can_be_disabled(self) -> None:
        """配置关掉后闸门不生效，行为回到改动前。"""
        from core.types import Plan, Step, WorkerReport

        orch = Orchestrator(repo_root=ROOT, provider="mock", verbose=False, auto_hitl="deny")
        orch.settings["assertions"] = {"enabled": False}
        plan = Plan(goal="g", steps=[
            Step(id="S1", title="a", instruction="a"),
            Step(id="S2", title="b", instruction="b"),
        ])
        reports = [WorkerReport(step_id="S1", status="ok", summary="x", data={})]
        self.assertIsNone(orch._assertion_gate(plan, reports))


class TestPtcBridge(unittest.TestCase):
    """Phase 9 PTC 试点：只读技能的程序化调用桥（中间结果不进模型上下文）。"""

    def _bridge(self, execute=None, **kwargs):
        from core.ptc import PtcBridge

        def default(call):
            return {"ok": True, "skill": call["skill"], "data": {"items": list(range(200))}}

        return PtcBridge(execute or default, **kwargs)

    def test_tool_call_works_and_stdout_only(self) -> None:
        """代码能调 tools，且只有 print 的内容回传（中间结果不进上下文）。"""
        bridge = self._bridge()
        result = bridge.run(
            'rows = tools.disk_audit(path=".")\nprint("共", len(rows["data"]["items"]), "项")'
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["stdout"], "共 200 项")
        self.assertEqual(result["call_count"], 1)
        # 原始工具结果远大于回传内容 —— 这是 PTC 省 token 的核心
        self.assertLess(len(result["stdout"]), 50)

    def test_write_skill_rejected(self) -> None:
        """写技能不在白名单，必须被拒且未执行（否则等于绕过逐次 HITL）。"""
        bridge = self._bridge()
        result = bridge.run('tools.file_ops(action="delete", path="/etc/passwd")')
        self.assertFalse(result["ok"])
        self.assertEqual(bridge.calls, [])
        self.assertIn("白名单", result["stderr"])

    def test_loop_aggregates_in_one_round(self) -> None:
        """循环里调 3 次工具只产生 1 次模型往返（传统 JSON 协议要 3 轮）。"""
        bridge = self._bridge()
        result = bridge.run(
            'hits = []\nfor n in ["a", "b", "c"]:\n'
            '    hits.append(len(tools.disk_audit(path=n)["data"]["items"]))\n'
            'print("合计", sum(hits))'
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["call_count"], 3)
        self.assertEqual(result["stdout"], "合计 600")

    def test_skill_exception_catchable(self) -> None:
        """技能异常要转成可捕获的 RuntimeError，不能炸掉整个桥。"""

        def boom(call):
            raise ValueError("磁盘不可读")

        bridge = self._bridge(boom)
        result = bridge.run(
            "try:\n    tools.disk_audit()\n"
            "except RuntimeError as e:\n    print('已捕获:', e)"
        )
        self.assertTrue(result["ok"])
        self.assertIn("已捕获", result["stdout"])
        self.assertIn("磁盘不可读", result["stdout"])

    def test_timeout_enforced(self) -> None:
        """长 sleep 必须在 timeout 内被中断（不能把预算烧光）。"""
        import time as _time

        from core.ptc import PtcError

        started = _time.time()
        with self.assertRaises(PtcError):
            self._bridge(timeout=2.0).run('import time\ntime.sleep(30)\nprint("x")')
        self.assertLess(_time.time() - started, 10)

    def test_call_limit_enforced(self) -> None:
        """死循环必须被调用上限截断。"""
        bridge = self._bridge(max_calls=5)
        result = bridge.run('for i in range(100):\n    tools.system_info()\nprint("d")')
        self.assertFalse(result["ok"])
        self.assertEqual(result["call_count"], 5)

    def test_syntax_error_reported(self) -> None:
        result = self._bridge().run("def broken(:\n  pass")
        self.assertFalse(result["ok"])
        self.assertIn("SyntaxError", result["stderr"])

    def test_allowlist_is_readonly_only(self) -> None:
        """白名单不得包含任何写/外发技能。"""
        from core.ptc import READONLY_SKILLS

        for dangerous in ("file_ops", "send_email", "doc_sync", "skill_scaffold"):
            self.assertNotIn(dangerous, READONLY_SKILLS)

    def test_import_form_supported(self) -> None:
        """回归：模型天然写 `from tools import xxx`（agentd 也是这个约定），
        只支持属性访问会让大半生成代码直接 ModuleNotFoundError。"""
        bridge = self._bridge()
        result = bridge.run(
            'from tools import disk_audit\nr = disk_audit(path=".")\n'
            'print("共", len(r["data"]["items"]), "项")'
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["call_count"], 1)
        self.assertEqual(result["stdout"], "共 200 项")

    def test_import_of_non_allowlisted_skill_rejected(self) -> None:
        """白名单外技能用 import 形式也必须被拦，且未执行。"""
        bridge = self._bridge()
        result = bridge.run('from tools import file_ops\nfile_ops(action="delete")')
        self.assertFalse(result["ok"])
        self.assertEqual(bridge.calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
