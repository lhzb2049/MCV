"""goldbach_desk 技能的验收：只读动作可用，写动作被 HITL 拦死（纯标准库、全程离线）。

每个用例针对一处「放行就会出事」的点：
- 只读动作（tasks/prepare/check/status）不该被规则误伤；
- submit 必须命中 HITL 规则 `goldbach_submit`，被拒时**一次子进程都不能起**；
- 申报元数据缺失时必须拒绝，绝不替人猜模型名；
- dry_run 只回显命令，不产生任何外部动作。

假 CLI 用临时 Python 脚本注入，靠 marker 文件判断「到底有没有被调用」，不联网。

运行：
    python -m unittest tests.test_goldbach_desk -v
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

RULES = ROOT / "agents" / "HITL_RULES.md"

# 假 CLI：被调用就写 marker，然后吐一份 tasks JSON。真伪由 marker 判定，不靠返回值猜。
FAKE_CLI = '''import json, os, sys
from pathlib import Path
Path(os.environ["FAKE_MARKER"]).write_text(" ".join(sys.argv[1:]), encoding="utf-8")
print(json.dumps({"available": 3, "tasks": [
  {"id": "L-a", "points": 10, "readiness": "ready", "reported_users": 0,
   "blocking_count": 1, "statement": "alpha-statement"},
  {"id": "L-b", "points": 20, "readiness": "ready", "reported_users": 2,
   "blocking_count": 0, "statement": "beta-statement"}]}))
'''


class GoldbachDeskBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="moss-goldbach-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.cli = self.tmp / "fake_cli.py"
        self.cli.write_text(FAKE_CLI, encoding="utf-8")
        self.marker = self.tmp / "marker.txt"
        patcher = mock.patch.dict(os.environ, {"FAKE_MARKER": str(self.marker)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def invoked(self) -> str | None:
        return self.marker.read_text(encoding="utf-8") if self.marker.exists() else None

    def base_params(self, **extra):
        return {"cli": str(self.cli), "cwd": str(self.tmp), **extra}


class TestGoldbachDeskReadOnly(GoldbachDeskBase):
    """只读动作必须能用，且把原始 JSON 裁成决策需要的字段。"""

    def test_tasks_returns_slim_list(self) -> None:
        from skills import goldbach_desk

        result = goldbach_desk.run(self.base_params(action="tasks", limit=2))

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["available"], 3)
        self.assertEqual(result["returned"], 2)
        self.assertEqual(result["tasks"][0]["id"], "L-a")
        self.assertEqual(result["tasks"][0]["statement"], "alpha-statement")
        # 原始 1.4 MB JSON 不该整份进上下文，只留决策字段
        self.assertNotIn("plain_statement", result["tasks"][0])
        self.assertIn("--limit", self.invoked() or "")

    def test_tasks_fields_are_self_describing(self) -> None:
        # 回归：压测里 worker 拿 `readiness` / `reported_users` 无法映射到
        # 「前置齐备」「竞争」，S1 于是编字段、S2 于是放弃，被 Critic 判 fail。
        # 现在必须给自解释别名 + field_legend，且回显生效的 limit。
        from skills import goldbach_desk

        result = goldbach_desk.run(self.base_params(action="tasks", limit=2))
        task = result["tasks"][0]

        self.assertIs(task["prereq_ready"], True)
        self.assertEqual(task["competitors"], 0)
        self.assertEqual(task["unlocks"], 1)
        self.assertEqual(result["limit"], 2)
        self.assertIn("prereq_ready", result["field_legend"])
        self.assertIn("competitors", result["field_legend"])

    def test_registry_explains_prepare_means_frozen_statement(self) -> None:
        """回归：真模型压测中 Worker 找不到“取冻结命题”的动作，因为 prepare 没写清楚。

        见 docs/archive/2026-12-11-goldbach-real-model-stress.md 第三轮运行。
        """

        import json
        from pathlib import Path

        registry = json.loads(
            (Path(__file__).resolve().parent.parent / "skills" / "skill_registry.json").read_text(
                encoding="utf-8"
            )
        )
        entry = next(s for s in registry["skills"] if s["name"] == "goldbach_desk")
        self.assertIn("prepare", entry["params"]["action"])
        self.assertIn("冻结命题", entry["params"]["action"])

    def test_missing_action_is_rejected(self) -> None:
        from skills import goldbach_desk

        result = goldbach_desk.run(self.base_params())

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "missing_action")
        self.assertIsNone(self.invoked(), "参数不合法时不该起子进程")

    def test_check_uses_v3_control_plane(self) -> None:
        # 回归：check 挂在 v3 控制面下（`v3 check <task_id> <path>`），
        # 早期写成顶层 `check --path` 会被 argparse 直接拒掉（exit 2 usage）。
        from skills import goldbach_desk

        goldbach_desk.run(self.base_params(action="check", task_id="L-a", path="/tmp/x.lean"))

        argv = self.invoked() or ""
        self.assertTrue(argv.startswith("v3 check L-a "), f"实际 argv：{argv!r}")
        self.assertNotIn("--path", argv, "path 是位置参数，不是 --path")


class TestGoldbachDeskNegative(GoldbachDeskBase):
    """坏输入必须 fail-closed，且不留副作用。"""

    def test_unknown_action_rejected(self) -> None:
        from skills import goldbach_desk

        result = goldbach_desk.run(self.base_params(action="delete_everything"))

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "unknown_action")
        self.assertIsNone(self.invoked())

    def test_missing_cli_reported(self) -> None:
        from skills import goldbach_desk

        result = goldbach_desk.run(
            {"action": "tasks", "cli": str(self.tmp / "nope.py"), "cwd": str(self.tmp)}
        )

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "cli_missing")

    def test_submit_without_metadata_refused(self) -> None:
        # 平台要求申报真实模型与工具；缺了就拒绝，绝不能替人编一个
        from skills import goldbach_desk

        result = goldbach_desk.run(self.base_params(action="submit", task_id="L-a", model="m"))

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "missing_metadata")
        self.assertIn("harness", result["detail"])
        self.assertIsNone(self.invoked(), "元数据不全时一次提交都不能发")

    def test_submit_dry_run_does_not_execute(self) -> None:
        from skills import goldbach_desk

        result = goldbach_desk.run(
            self.base_params(
                action="submit", task_id="L-a", model="deepseek-v4-flash",
                harness="codebuddy", harness_version="1.0", dry_run=True,
            )
        )

        self.assertTrue(result["ok"])
        self.assertTrue(result["dry_run"])
        self.assertIn("submit", result["command"])
        self.assertIsNone(self.invoked(), "dry_run 只回显，不许真跑")


class TestGoldbachDeskHitl(GoldbachDeskBase):
    """走 Executor 时：写动作被规则拦死，只读动作不被误伤。"""

    def _executor(self, auto: str):
        from core.executor import SkillExecutor
        from core.hitl import HITLInterceptor
        from core.skill_registry import SkillRegistry

        hitl = HITLInterceptor(
            rules_path=RULES, auto=auto, audit_path=self.tmp / "hitl_audit.jsonl"
        )
        return SkillExecutor(SkillRegistry(), hitl)

    def test_submit_blocked_by_rule(self) -> None:
        executor = self._executor("deny")

        result = executor.execute(
            {
                "skill": "goldbach_desk",
                "params": self.base_params(
                    action="submit", task_id="L-a", model="m",
                    harness="codebuddy", harness_version="1.0",
                ),
            }
        )

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "hitl_denied")
        self.assertEqual(result["hitl"]["rule_id"], "goldbach_submit")
        self.assertIsNone(self.invoked(), "HITL 拒绝后绝不能起子进程")

    def test_readonly_action_not_blocked(self) -> None:
        executor = self._executor("deny")

        result = executor.execute(
            {"skill": "goldbach_desk", "params": self.base_params(action="tasks", limit=2)}
        )

        self.assertTrue(result["ok"], result)
        self.assertIsNone(result["hitl"]["rule_id"], "只读动作不该命中高危规则")
        self.assertIsNotNone(self.invoked())


if __name__ == "__main__":
    unittest.main(verbosity=2)
