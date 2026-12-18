"""MCV 检索薄层测试：内部/技能/外部、预算、provenance、回读、失败回退。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

try:  # 顶层模块发现（默认 -s tests）：导入即固定暂存根，必须在仓库外
    import scratch  # noqa: F401
except ImportError:  # pragma: no cover - 以包方式发现时（-t .）
    from . import scratch  # noqa: F401

from mcv.retrieval import read_full, retrieve
from mcv.retrieval.retrieve import EVIDENCE_DIR, tokenize


class TestMcvRetrieval(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        (self.root / "contracts").mkdir()
        (self.root / "blackboard" / "tasks").mkdir(parents=True)
        (self.root / "toolbox" / "parser_fix").mkdir(parents=True)
        (self.root / "docs").mkdir()

        lessons = [
            {
                "type": "lesson",
                "gate": "pytest tests/parser -q",
                "result": "fail",
                "cause": "parser 空输入未处理",
                "fix": "在 parse() 开头加 guard clause",
                "scope": "src/parser/**",
                "ts": "2026-12-16T10:00:00+08:00",
            },
            {
                "type": "lesson",
                "gate": "pytest tests/cache -q",
                "result": "pass",
                "fix": "使用缓存稳定前缀，避免检索破坏 cache",
                "scope": "src/cache/**",
                "ts": "2026-12-16T10:01:00+08:00",
            },
        ]
        (self.root / "lessons.jsonl").write_text(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in lessons) + "\n", encoding="utf-8"
        )
        (self.root / "contracts" / "T-001.md").write_text(
            "# Task Contract\n\n"
            "- task_id: T-001\n"
            "- goal: 修复 parser 空输入崩溃\n"
            "- write_scope: src/parser/**\n"
            "- gate_cmd: pytest tests/parser -q\n",
            encoding="utf-8",
        )
        (self.root / "contracts" / "TEMPLATE.md").write_text(
            "- goal: 模板不应被检索\n", encoding="utf-8"
        )
        (self.root / "blackboard" / "FACTS.jsonl").write_text(
            json.dumps(
                {
                    "task_id": "T-001",
                    "fact": "parser 空输入修复后 pytest 通过",
                    "evidence": "evidence/T-001-20261216-100000.json",
                    "gate_exit": 0,
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        (self.root / "blackboard" / "tasks" / "T-001.json").write_text(
            json.dumps(
                {
                    "task_id": "T-001",
                    "status": "in_progress",
                    "contract": "contracts/T-001.md",
                    "open_issues": ["空输入分支未覆盖"],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.root / "toolbox" / "INDEX.md").write_text(
            "# Toolbox Index\n\n"
            "## parser_fix\n"
            "- summary: 修复解析器空输入并校验边界\n"
            "- full: toolbox/parser_fix/SKILL.md\n"
            "- entry: python -m toolbox.parser_fix\n"
            "- support: pytest, guard-helper\n"
            "- check: pytest tests/parser -q\n"
            "- avoid: 重写 parser 主流程\n\n"
            "### 登记格式\n\n"
            "每个工具占一个 `## <name>` 小节。\n\n"
            "```text\n"
            "## <name>\n"
            "- summary: <一句话：做什么、何时用>\n"
            "- full: <toolbox/<name>/SKILL.md>\n"
            "- entry: <入口命令/函数>\n"
            "```\n",
            encoding="utf-8",
        )
        (self.root / "toolbox" / "parser_fix" / "SKILL.md").write_text(
            "# parser_fix\n\n修复解析器空输入时，先加 guard clause，再补空输入测试。\n",
            encoding="utf-8",
        )
        (self.root / "docs" / "guide.md").write_text(
            "证据链：解析器空输入的外部资料必须给出 source 与 sha256。缓存稳定前缀。\n",
            encoding="utf-8",
        )

    def test_tokenize_handles_cjk_bigrams_and_ascii(self):
        tokens = tokenize("Parser 空输入")
        self.assertIn("parser", tokens)
        self.assertIn("空输", tokens)
        self.assertIn("输入", tokens)

    def test_internal_chinese_query_returns_provenance_and_pointer(self):
        result = retrieve(self.root, "空输入", scope="internal", top_k=10)
        self.assertTrue(result["hits"])
        self.assertEqual(result["reason"], "")
        kinds = {hit["kind"] for hit in result["hits"]}
        self.assertIn("lesson", kinds)
        self.assertIn("contract", kinds)
        self.assertIn("fact", kinds)
        scores = [hit["score"] for hit in result["hits"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for hit in result["hits"]:
            self.assertTrue(hit["ref"])
            self.assertTrue(hit["summary"])
            self.assertGreater(hit["score"], 0)
            self.assertEqual(hit["provenance"]["source"], "internal")
            self.assertEqual(len(hit["provenance"]["sha256"]), 64)
            self.assertTrue(hit["full_ref"])
        lesson = next(hit for hit in result["hits"] if hit["kind"] == "lesson")
        self.assertTrue(lesson["ref"].startswith("lessons.jsonl#L"))
        self.assertIn("guard clause", lesson["summary"])
        self.assertFalse(any("模板不应被检索" in hit["summary"] for hit in result["hits"]))

    def test_missing_sources_and_empty_query_degrade_without_raising(self):
        with tempfile.TemporaryDirectory() as empty:
            result = retrieve(empty, "空输入")
            self.assertEqual(result["hits"], [])
            self.assertTrue(result["reason"])
        empty_query = retrieve(self.root, "   ")
        self.assertEqual(empty_query["hits"], [])
        self.assertIn("query is empty", empty_query["reason"])
        bad_scope = retrieve(self.root, "空输入", scope="bogus")
        self.assertEqual(bad_scope["hits"], [])
        self.assertIn("invalid scope", bad_scope["reason"])
        bad_budget = retrieve(self.root, "空输入", max_chars_per_hit=0)
        self.assertEqual(bad_budget["hits"], [])
        self.assertIn("must be positive", bad_budget["reason"])

    def test_top_k_and_budget_truncation(self):
        one = retrieve(self.root, "空输入", top_k=1)
        self.assertEqual(len(one["hits"]), 1)
        clipped = retrieve(self.root, "空输入", top_k=10, max_chars_per_hit=12)
        self.assertTrue(clipped["hits"])
        self.assertTrue(all(len(hit["summary"]) <= 12 for hit in clipped["hits"]))
        self.assertTrue(clipped["truncated"])
        budgeted = retrieve(self.root, "空输入", top_k=10, max_total_chars=30, max_chars_per_hit=1000)
        self.assertTrue(budgeted["hits"])
        self.assertLessEqual(sum(len(hit["summary"]) for hit in budgeted["hits"]), 30)
        self.assertTrue(budgeted["truncated"])

    def test_allow_full_ref_false_hides_pointers(self):
        result = retrieve(self.root, "空输入", allow_full_ref=False)
        self.assertTrue(result["hits"])
        self.assertTrue(all(hit["full_ref"] is None for hit in result["hits"]))

    def test_read_full_line_anchor_and_path_safety(self):
        self.assertIn("parser 空输入未处理", read_full(self.root, "lessons.jsonl#L1"))
        both = read_full(self.root, "lessons.jsonl#L1-L2")
        self.assertIn("空输入未处理", both)
        self.assertIn("稳定前缀", both)
        self.assertIn("修复 parser 空输入崩溃", read_full(self.root, "contracts/T-001.md"))
        with self.assertRaises(ValueError):
            read_full(self.root, "../outside.txt")
        with self.assertRaises(ValueError):
            read_full(self.root, str(self.root / "lessons.jsonl"))
        with self.assertRaises(FileNotFoundError):
            read_full(self.root, "no-such-file.md#L1")
        with self.assertRaises(ValueError):
            read_full(self.root, "lessons.jsonl#chunk-1")

    def test_skills_scope_returns_roles_and_full_text_after_shortlist(self):
        result = retrieve(self.root, "解析器 空输入", scope="skills", top_k=5)
        self.assertTrue(result["hits"])
        hit = next(item for item in result["hits"] if item.get("name") == "parser_fix")
        self.assertEqual(hit["kind"], "skill")
        self.assertEqual(hit["full_ref"], "toolbox/parser_fix/SKILL.md")
        self.assertEqual(hit["entry"], "python -m toolbox.parser_fix")
        self.assertIn("pytest", hit["support"])
        self.assertIn("guard-helper", hit["support"])
        self.assertEqual(hit["check"], ["pytest tests/parser -q"])
        self.assertIn("重写 parser 主流程", hit["avoid"])
        self.assertEqual(hit["provenance"]["source"], "toolbox")
        self.assertIn("guard clause", read_full(self.root, hit["full_ref"]))
        template_hits = retrieve(self.root, "登记格式 SKILL", scope="skills")["hits"]
        self.assertTrue(all(item.get("name") == "parser_fix" for item in template_hits))

    def test_legacy_skill_registry_is_gone_and_not_indexed(self):
        (self.root / "skills").mkdir()
        (self.root / "skills" / "skill_registry.json").write_text(
            json.dumps(
                {
                    "skills": [
                        {
                            "name": "legacy_parser",
                            "title": "旧解析器审计",
                            "summary": "审查解析器空输入并生成断言",
                            "module": "skills.legacy_parser",
                            "entry": "run",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        result = retrieve(self.root, "旧解析器审计", scope="skills", top_k=5)
        self.assertFalse(
            any(
                hit.get("name") == "legacy_parser"
                or (hit.get("provenance") or {}).get("source") == "legacy_registry"
                for hit in result["hits"]
            )
        )

    def test_contract_denies_external_even_with_explicit_flag(self):
        policy = {"allow_external": False, "allowed_sources": [], "require_citations": True, "max_retrieval_rounds": 3}
        result = retrieve(
            self.root,
            "证据链",
            scope="external",
            source="docs/guide.md",
            allow_external=True,
            contract=policy,
        )
        self.assertEqual(result["hits"], [])
        self.assertIn("allow_external=false", result["reason"])
        self.assertFalse((self.root / EVIDENCE_DIR).exists())

    def test_contract_allowed_sources_denies_mismatch_before_fetch(self):
        policy = {"allow_external": True, "allowed_sources": ["web"], "require_citations": True, "max_retrieval_rounds": 3}
        result = retrieve(
            self.root,
            "证据链",
            scope="external",
            source="docs/guide.md",
            allow_external=True,
            contract=policy,
        )
        self.assertEqual(result["hits"], [])
        self.assertIn("allowed_sources", result["reason"])
        self.assertFalse((self.root / EVIDENCE_DIR).exists())

    def test_contract_allow_external_authorizes_allowed_doc(self):
        policy = {"allow_external": True, "allowed_sources": ["docs"], "require_citations": True, "max_retrieval_rounds": 3}
        result = retrieve(
            self.root,
            "证据链",
            scope="external",
            source="docs/guide.md",
            allow_external=False,
            contract=policy,
        )
        self.assertTrue(result["hits"])
        self.assertTrue(result["hits"][0]["provenance"]["untrusted"])

    def test_external_local_doc_stored_as_untrusted_evidence(self):
        result = retrieve(
            self.root, "证据链", scope="external", source="docs/guide.md", allow_external=True
        )
        self.assertTrue(result["hits"])
        hit = result["hits"][0]
        self.assertEqual(hit["kind"], "doc")
        self.assertIn("证据链", hit["summary"])
        self.assertTrue(hit["full_ref"])
        self.assertTrue(hit["ref"].startswith(EVIDENCE_DIR + "/"))
        self.assertRegex(hit["ref"], r"#chunk-\d+$")
        prov = hit["provenance"]
        self.assertEqual(prov["source"], "external")
        self.assertEqual(prov["origin"], "doc")
        self.assertEqual(prov["url"], "docs/guide.md")
        self.assertTrue(prov["untrusted"])
        self.assertEqual(len(prov["sha256"]), 64)
        self.assertTrue(prov["retrieved_at"])
        evidence_path = self.root / hit["ref"].split("#")[0]
        self.assertTrue(evidence_path.is_file())
        payload = json.loads(evidence_path.read_text(encoding="utf-8"))
        self.assertTrue(payload["untrusted"])
        self.assertIn("证据链", payload["text"])
        self.assertEqual(payload["sha256"], prov["sha256"])
        self.assertIn("证据链", read_full(self.root, hit["ref"]))
        self.assertEqual(read_full(self.root, hit["ref"], max_chars=5), read_full(self.root, hit["ref"])[:5])

    def test_external_url_fetcher_cleans_html_and_records_provenance(self):
        calls = []

        def fetcher(url):
            calls.append(url)
            return (
                "https://example.test/final",
                "<html><body><script>evil()</script><p>MCV 证据链 与 citation 示例</p></body></html>",
                "text/html; charset=utf-8",
            )

        result = retrieve(
            self.root,
            "证据链",
            scope="external",
            source="https://example.test/page",
            allow_external=True,
            fetcher=fetcher,
        )
        self.assertEqual(calls, ["https://example.test/page"])
        self.assertTrue(result["hits"])
        hit = result["hits"][0]
        self.assertEqual(hit["kind"], "web")
        self.assertIn("证据链", hit["summary"])
        self.assertNotIn("evil()", hit["summary"])
        prov = hit["provenance"]
        self.assertEqual(prov["origin"], "web")
        self.assertEqual(prov["url"], "https://example.test/page")
        self.assertEqual(prov["final_url"], "https://example.test/final")
        self.assertTrue(prov["untrusted"])
        self.assertIn("text/html", prov["content_type"])
        payload = json.loads((self.root / hit["ref"].split("#")[0]).read_text(encoding="utf-8"))
        self.assertIn("证据链", payload["text"])
        self.assertNotIn("evil()", payload["text"])
        self.assertNotIn("evil()", read_full(self.root, hit["ref"]))

    def test_external_fetch_failures_return_empty_with_reason(self):
        def boom(url):
            raise RuntimeError("network down")

        failed = retrieve(
            self.root,
            "证据链",
            scope="external",
            source="https://example.test/page",
            allow_external=True,
            fetcher=boom,
        )
        self.assertEqual(failed["hits"], [])
        self.assertIn("external retrieval failed", failed["reason"])
        self.assertIn("network down", failed["reason"])

        missing = retrieve(
            self.root, "证据链", scope="external", source="docs/missing.md", allow_external=True
        )
        self.assertEqual(missing["hits"], [])
        self.assertIn("FileNotFoundError", missing["reason"])

        no_source = retrieve(self.root, "证据链", scope="external", allow_external=True)
        self.assertEqual(no_source["hits"], [])
        self.assertIn("requires --source", no_source["reason"])

    def test_scope_all_combines_internal_skills_and_external(self):
        policy = {"allow_external": True, "allowed_sources": ["docs"], "require_citations": True, "max_retrieval_rounds": 3}
        result = retrieve(
            self.root,
            "空输入",
            scope="all",
            top_k=20,
            source="docs/guide.md",
            contract=policy,
        )
        kinds = {hit["kind"] for hit in result["hits"]}
        self.assertIn("lesson", kinds)
        self.assertIn("skill", kinds)
        self.assertIn("doc", kinds)
        external = next(hit for hit in result["hits"] if hit["kind"] == "doc")
        self.assertTrue(external["provenance"]["untrusted"])

    def test_long_external_doc_chunks_and_readback_slice(self):
        tail_text = "填充 " * 700 + " 目标证据链位于第二块尾部"
        long_text = "开头占位 " + tail_text
        (self.root / "docs" / "long.md").write_text(long_text, encoding="utf-8")
        result = retrieve(
            self.root,
            "目标证据链",
            scope="external",
            source="docs/long.md",
            allow_external=True,
            max_chars_per_hit=100,
            top_k=5,
        )
        self.assertTrue(result["hits"])
        refs = [hit["ref"] for hit in result["hits"]]
        self.assertTrue(any(ref.endswith("#chunk-2") or ref.endswith("#chunk-3") for ref in refs))
        hit = result["hits"][0]
        evidence_path = self.root / hit["ref"].split("#")[0]
        payload = json.loads(evidence_path.read_text(encoding="utf-8"))
        chunk_size = payload["chunk_size"]
        idx = int(hit["ref"].rsplit("chunk-", 1)[1])
        expected = payload["text"][(idx - 1) * chunk_size : idx * chunk_size]
        self.assertEqual(read_full(self.root, hit["ref"]), expected)
        self.assertIn("目标证据链", read_full(self.root, hit["ref"]))
        self.assertLessEqual(len(hit["summary"]), 100)


if __name__ == "__main__":
    unittest.main()
