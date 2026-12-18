"""教训总结机制（证据阶梯 + intake）与记忆机制（事件唯一真相 + 遗忘）的测试。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

try:  # 顶层模块发现（默认 -s tests）：导入即固定暂存根，必须在仓库外
    import scratch  # noqa: F401
except ImportError:  # pragma: no cover - 以包方式发现时（-t .）
    from . import scratch  # noqa: F401

from mcv import intake, lesson_ladder
from mcv.lessons import LessonError, LessonStore
from mcv.memory import MemoryError, MemoryStore


class TestEvidenceLadder(unittest.TestCase):
    def test_normalize_levels(self):
        self.assertEqual(lesson_ladder.normalize_level("e2"), "E2")
        self.assertEqual(lesson_ladder.normalize_level("3"), "E3")
        self.assertEqual(lesson_ladder.normalize_level(""), "E0")
        self.assertEqual(lesson_ladder.normalize_level("乱写"), "E0")

    def test_cannot_skip_level(self):
        ok, reason = lesson_ladder.can_promote("E0", "E2")
        self.assertFalse(ok)
        self.assertIn("跳级", reason)

    def test_cannot_downgrade(self):
        ok, reason = lesson_ladder.can_promote("E2", "E1")
        self.assertFalse(ok)

    def test_e4_requires_two_distinct_clients(self):
        ok, reason = lesson_ladder.can_promote("E3", "E4", reuse_clients=["a"])
        self.assertFalse(ok)
        self.assertIn("E4", reason)
        ok2, _ = lesson_ladder.can_promote("E3", "E4", reuse_clients=["a", "b"])
        self.assertTrue(ok2)

    def test_intake_is_e0(self):
        draft = intake.build_intake("database is locked")
        self.assertEqual(draft["level"], "E0")
        self.assertEqual(draft["type"], "intake")


class TestLessonSummary(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        self.store = LessonStore(self.root)

    def test_added_lesson_gets_id_and_level(self):
        entry = self.store.add(gate="pytest", result="fail", cause="空输入", fix="加 guard")
        self.assertTrue(str(entry["id"]).startswith("les-"))
        self.assertEqual(entry["level"], "E1")

    def test_search_finds_and_filters_by_level(self):
        self.store.add(gate="pytest", result="fail", cause="sqlite database is locked", fix="close conn")
        hit = self.store.search("database locked")
        self.assertFalse(hit["no_match"])
        self.assertEqual(hit["hits"][0]["cause"], "sqlite database is locked")
        strict = self.store.search("database locked", level="E3")
        self.assertTrue(strict["no_match"])

    def test_search_miss_returns_intake_draft(self):
        result = self.store.search("完全没出现过的词")
        self.assertTrue(result["no_match"])
        self.assertIsNotNone(result["intake"])
        self.assertEqual(result["intake"]["level"], "E0")

    def test_promote_appends_record_and_raises_level(self):
        entry = self.store.add(gate="pytest", result="fail", cause="c", fix="f", level="E0")
        lesson_id = str(entry["id"])
        before = len(self.store.entries())
        result = self.store.promote(lesson_id, "E1", who="tester", reason="复核过")
        self.assertTrue(result["ok"])
        self.assertEqual(result["effective"]["level"], "E1")
        self.assertEqual(len(self.store.entries()), before + 1)
        self.assertEqual(self.store.entries()[-1]["type"], "promotion")

    def test_promote_cannot_skip_level(self):
        entry = self.store.add(gate="pytest", result="fail", cause="c", fix="f", level="E0")
        with self.assertRaises(LessonError):
            self.store.promote(str(entry["id"]), "E2")

    def test_usage_from_two_clients_unlocks_e4(self):
        entry = self.store.add(gate="pytest", result="fail", cause="c", fix="f", level="E3")
        lesson_id = str(entry["id"])
        with self.assertRaises(LessonError):
            self.store.promote(lesson_id, "E4")
        self.store.record_usage(lesson_id, outcome="solved", client="agent-a")
        with self.assertRaises(LessonError):
            self.store.promote(lesson_id, "E4")
        self.store.record_usage(lesson_id, outcome="solved", client="agent-b")
        result = self.store.promote(lesson_id, "E4", who="tester", reason="两个 client 复用过")
        self.assertEqual(result["effective"]["level"], "E4")
        self.assertEqual(result["effective"]["reuse_client_count"], 2)

    def test_usage_requires_known_lesson(self):
        with self.assertRaises(LessonError):
            self.store.record_usage("les-nope", outcome="solved", client="a")


class TestMemoryMechanism(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        self.store = MemoryStore(self.root)

    def test_remember_appends_event(self):
        event = self.store.append(kind="learn", title="端口要和网关一起改", weight=70, client="host")
        self.assertTrue(str(event["id"]).startswith("evt-"))
        self.assertEqual(len(self.store.events()), 1)
        self.assertTrue(self.store.path.is_file())

    def test_remember_rejects_unknown_kind(self):
        with self.assertRaises(MemoryError):
            self.store.append(kind="乱写", title="x")

    def test_never_forget_kinds_do_not_decay(self):
        event = self.store.append(
            kind="accident", title="改端口把网关弄挂了", weight=95, ts="2020-01-01T00:00:00+00:00"
        )
        self.assertGreater(self.store.strength(event), 0.9)
        self.assertFalse(self.store.is_sleeping(event))

    def test_normal_event_decays_into_sleep(self):
        event = self.store.append(
            kind="decision", title="临时决定", weight=30, ts="2020-01-01T00:00:00+00:00"
        )
        self.assertLess(self.store.strength(event), 0.2)
        self.assertTrue(self.store.is_sleeping(event))
        self.assertEqual(self.store.recall("临时决定")["hits"], [])
        self.assertEqual(len(self.store.recall("临时决定", include_sleeping=True)["hits"]), 1)

    def test_forget_marks_sleeping_but_keeps_the_row(self):
        event = self.store.append(kind="decision", title="换个做法试试", weight=80)
        result = self.store.forget(str(event["id"]))
        self.assertTrue(result["ok"])
        self.assertEqual(len(self.store.events()), 1)
        self.assertEqual(len(self.store.tombstones()), 1)
        self.assertEqual(self.store.recall("换个做法")["hits"], [])

    def test_forget_refuses_accidents(self):
        event = self.store.append(kind="accident", title="别忘的坑", weight=90)
        with self.assertRaises(MemoryError):
            self.store.forget(str(event["id"]))

    def test_brief_separates_prohibitions_incidents_and_lessons(self):
        self.store.append(kind="correction", title="不要直接改生产配置", detail="先灰度", weight=90)
        self.store.append(kind="accident", title="改生产配置导致回滚", weight=95)
        self.store.append(kind="learn", title="生产配置要先灰度", weight=70)
        brief = self.store.brief("我要改生产配置")
        self.assertTrue(brief["prohibitions"])
        self.assertTrue(brief["incidents"])
        self.assertTrue(brief["lessons"])
        self.assertTrue(brief["risks"])

    def test_recall_ranks_by_relevance_times_strength(self):
        self.store.append(kind="learn", title="网关重启要先摘流量", weight=30)
        self.store.append(kind="learn", title="网关重启要先摘流量再重启", weight=95)
        hits = self.store.recall("网关 重启")["hits"]
        self.assertEqual(hits[0]["weight"], 95)

    def test_consolidate_merges_duplicates_without_deleting(self):
        self.store.append(kind="decision", title="用灰度发布", weight=80)
        self.store.append(kind="decision", title="用灰度发布", weight=80)
        report = self.store.consolidate()
        self.assertEqual(len(self.store.events()), 2)
        self.assertEqual(report["facts"][0]["occurrences"], 2)

    def test_stats_reports_kinds_and_sleeping(self):
        self.store.append(kind="accident", title="a", weight=90)
        self.store.append(kind="decision", title="b", weight=20, ts="2020-01-01T00:00:00+00:00")
        stats = self.store.stats()
        self.assertEqual(stats["events"], 2)
        self.assertEqual(stats["by_kind"]["accident"], 1)
        self.assertGreaterEqual(stats["sleeping"], 1)


if __name__ == "__main__":
    unittest.main()
