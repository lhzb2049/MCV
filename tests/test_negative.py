"""负样本验收：已知坏输入必须 fail-closed（纯标准库、全程离线）。

每个用例针对一处“坏输入被放行就会造成真实事故”的防护点：
审批字符串、沙箱路径、token 预算、澄清会话、委派会话、上下文体积、CLI 参数。
所有临时目录/临时文件都在用例结束后清理，不依赖网络与真实 API Key。

运行：
    python -m unittest tests.test_negative -v
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

RULES = ROOT / "agents" / "HITL_RULES.md"


def _mkdtemp(case: unittest.TestCase) -> Path:
    """建一个临时目录，并登记清理，避免测试之间互相污染。"""
    path = Path(tempfile.mkdtemp(prefix="moss-negative-"))
    case.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


class TestHitlStringFalse(unittest.TestCase):
    """1. core/hitl.py：字符串 "false" 绝不能被当成批准。"""

    def test_stdin_approval_string_false_is_denied(self) -> None:
        # 若无此防护：dsh 宿主回 {"approved": "false"} 时，按真值判断会把非空
        # 字符串 "false" 当成批准，删除/外发等高危操作会静默放行、无法收回。
        from core.dsh_bridge import StdinApproval
        from core.hitl import HitlRule

        rule = HitlRule(
            id="fs_delete",
            operations=["file_ops.delete"],
            severity="critical",
            reason="删除不可逆",
        )
        stdout = io.StringIO()
        with mock.patch(
            "sys.stdin", io.StringIO('{"id": 1, "approved": "false", "source": "host"}\n')
        ), contextlib.redirect_stdout(stdout):
            decision = StdinApproval()(rule, "file_ops.delete", {"path": "x"})

        self.assertIs(decision.approved, False)
        self.assertTrue(decision.source.startswith("dsh"))

    def test_interceptor_typed_false_is_denied(self) -> None:
        # 若无此防护：人类（或管道）输入 "false"/"no"/"0" 时，若用“非空即同意”
        # 的宽松判断，拒绝会被读成批准，HITL 拦截形同虚设。
        from core.hitl import HITLInterceptor

        hitl = HITLInterceptor(
            RULES,
            auto="ask",
            input_fn=lambda prompt: "false",
            output_fn=lambda *args, **kwargs: None,
        )
        decision = hitl.require("file_ops.delete", {"path": "x"})
        self.assertIs(decision.approved, False)
        self.assertEqual(decision.source, "human")


class TestSandboxPathEscape(unittest.TestCase):
    """2. 沙箱/仓库路径解析必须拒绝越界与受保护目录。"""

    def test_file_ops_rejects_escape_paths(self) -> None:
        # 若无此防护：`../` 或绝对路径可让 file_ops 读写/删除沙箱外的任意文件，
        # 即使 HITL 被误批准，也会越过沙箱边界破坏宿主文件。
        from skills import file_ops

        sandbox = _mkdtemp(self)
        outside = _mkdtemp(self)
        escape_cases = [
            "../x",
            "a/../../x",
            str((outside / "x.txt").resolve()),
        ]
        with mock.patch.dict(os.environ, {"MOSS_SANDBOX": str(sandbox)}):
            # 正向对照：沙箱内的普通相对路径仍必须可用，避免测试因“全部拒绝”假绿。
            inside = file_ops._resolve("ok.txt")
            self.assertEqual(inside.parent, sandbox.resolve())
            for raw in escape_cases:
                with self.subTest(raw=raw):
                    with self.assertRaises(ValueError):
                        file_ops._resolve(raw)

    def test_code_review_rejects_escape_and_protected_dir(self) -> None:
        # 若无此防护：code_review 会被诱导读取仓库外的任意文件，或把 memory/
        # 下的运行期数据（可能含敏感内容）当代码读出来，只读技能变成外泄通道。
        from skills import code_review

        for raw in ("../x", "memory/README.md"):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    code_review._resolve(raw)


class TestBudgetFailClosed(unittest.TestCase):
    """3. core/budget.py：超出 token 上限必须立刻抛 BudgetExceeded。"""

    def test_charge_over_limit_raises(self) -> None:
        # 若无此防护：一次任务可以无限烧 token，熔断器失效，成本直接失控，
        # 也无法把控制权交还 dsh 主脑。
        from core.budget import BudgetExceeded, BudgetGuard

        guard = BudgetGuard(1)
        with self.assertRaises(BudgetExceeded) as ctx:
            guard.charge(1, 1)
        self.assertEqual(ctx.exception.limit, 1)
        self.assertGreater(ctx.exception.used, 1)


class TestGrillSessionIdOnly(unittest.TestCase):
    """4. core/grill.py：GrillSession.load 只接受会话 id，不接受任意路径。"""

    def test_absolute_settings_path_is_rejected(self) -> None:
        # 若无此防护：load 接受任意路径后，调用方可借“恢复会话”读取仓库内外
        # 任意 JSON 文件，路径参数变成任意文件读取原语。
        from core.grill import GrillSession

        target = str((ROOT / "config" / "settings.json").resolve())
        with self.assertRaises(ValueError):
            GrillSession.load(target, root=ROOT)


class TestDelegationUnknownSession(unittest.TestCase):
    """5. core/delegation.py：未知委派会话必须抛 FileNotFoundError。"""

    def test_unknown_session_raises_filenotfound(self) -> None:
        # 若无此防护：回收不存在的会话时会用空计划/空步骤继续跑审查与记忆，
        # 把“没有执行过的工作”沉淀成成功 SOP，污染经验库。
        from core.delegation import Delegation

        root = _mkdtemp(self)
        # Delegation 只依赖 orchestrator.root 定位 memory/delegation，用轻量替身
        # 即可，不构造真实 Orchestrator，避免无关副作用。
        delegation = Delegation(types.SimpleNamespace(root=root))
        with self.assertRaises(FileNotFoundError):
            delegation.complete("dlg-20000101-000000-abcdef", [])
        self.assertFalse(
            (root / "memory" / "delegation" / "dlg-20000101-000000-abcdef.json").exists()
        )


class TestContextCompaction(unittest.TestCase):
    """6. core/context.py：超大结果必须被压缩到 max_bytes 内。"""

    def test_oversized_result_compacted_within_limit(self) -> None:
        # 若无此防护：单次技能结果（生态清单可达 130KB+）整段注入下一轮上下文，
        # 一次就烧掉数万 token 并挤爆窗口，任务直接失败。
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
        payload = json.loads(text)
        self.assertIs(payload.get("_compacted"), True)
        self.assertEqual(payload.get("skill"), "ecosystem_manifest")


class TestBridgeArgparse(unittest.TestCase):
    """7. core/dsh_bridge.py：非法 --provider 必须由 argparse 拒绝。"""

    def test_invalid_provider_exits(self) -> None:
        # 若无此防护：拼错的 provider 会一路传到适配器工厂，触发 KeyError 或
        # 静默回落到真实 provider，用意外凭据/额度发起真实调用。
        from core import dsh_bridge

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as ctx:
            dsh_bridge.main(["--provider", "evil", "任务"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("--provider", stderr.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
