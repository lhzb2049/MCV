"""asset_recon 技能的验收：只读、离线、命中可判定。

每个用例针对一处「给错就会误导」的点：
- 关键词在**文件名**里命中 / 只在**内容**里命中，两种来源要能区分（via 字段）；
- 关键词不命中必须如实给 0，不能编；
- 扩展名过滤要真的生效（非目标扩展名不进 scoped）；
- root 缺参数 / 不存在时给结构化错误，不抛异常；
- 逗号分隔（含全角逗号）的关键词要能正确切分。

假仓库用临时目录注入，不依赖 git、不联网。

运行：
    python -m unittest tests.test_asset_recon -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from skills import asset_recon  # noqa: E402


def _make_repo(base: Path) -> Path:
    """构造一个能覆盖三类命中的假仓库。"""

    (base / "lean" / "Goldbach").mkdir(parents=True, exist_ok=True)
    (base / "lean" / "Sieve").mkdir(parents=True, exist_ok=True)
    (base / "docs").mkdir(parents=True, exist_ok=True)

    # 文件名命中
    (base / "lean" / "Goldbach" / "WeightedFareySieve.lean").write_text(
        "theorem weighted_farey_large_sieve : True := trivial\n", encoding="utf-8")
    (base / "lean" / "Sieve" / "PrimePairSelberg.lean").write_text(
        "theorem primePairCount_selberg : True := trivial\n", encoding="utf-8")
    # 只在内容里命中（文件名不含关键词）
    (base / "lean" / "Goldbach" / "Core.lean").write_text(
        "-- elementary Gallagher L2 short-interval inequality\n", encoding="utf-8")
    # 非目标扩展名
    (base / "docs" / "notes.md").write_text(
        "Farey and Gallagher are discussed here\n", encoding="utf-8")
    return base


class AssetReconTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = _make_repo(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_filename_hit(self) -> None:
        out = asset_recon.run({"root": str(self.root), "keywords": "Farey", "exts": ".lean"})
        self.assertTrue(out["ok"], out)
        hit = out["hits"]["Farey"]
        self.assertEqual(hit["via"], "filename")
        self.assertEqual(hit["count"], 1)
        self.assertTrue(hit["samples"][0].endswith("WeightedFareySieve.lean"))

    def test_content_hit(self) -> None:
        out = asset_recon.run({"root": str(self.root), "keywords": "Gallagher", "exts": ".lean"})
        hit = out["hits"]["Gallagher"]
        self.assertEqual(hit["via"], "content")
        self.assertEqual(hit["count"], 1)
        self.assertTrue(hit["samples"][0].endswith("Core.lean"))

    def test_missing_keyword_is_zero(self) -> None:
        out = asset_recon.run({"root": str(self.root), "keywords": "Deshouillers"})
        hit = out["hits"]["Deshouillers"]
        self.assertEqual(hit["count"], 0)
        self.assertEqual(hit["via"], "none")
        self.assertEqual(hit["dirs"], {})

    def test_ext_filter_excludes_other_files(self) -> None:
        out = asset_recon.run({"root": str(self.root), "keywords": "Farey", "exts": ".lean"})
        # docs/notes.md 也含 Farey，但不在 .lean 范围内
        self.assertEqual(out["scoped_files"], 3)
        self.assertGreater(out["total_files"], out["scoped_files"])

    def test_keyword_split_fullwidth_comma(self) -> None:
        out = asset_recon.run({
            "root": str(self.root),
            "keywords": "Farey，Gallagher , PrimePair",
        })
        self.assertEqual(out["keywords"], ["Farey", "Gallagher", "PrimePair"])
        self.assertEqual(out["hits"]["PrimePair"]["count"], 1)

    def test_top_dir_aggregation(self) -> None:
        out = asset_recon.run({"root": str(self.root), "keywords": "PrimePair"})
        self.assertIn("lean/Sieve", out["by_top_dir"])
        self.assertEqual(out["by_top_dir"]["lean/Sieve"], 1)

    def test_missing_root_param(self) -> None:
        out = asset_recon.run({})
        self.assertFalse(out["ok"])
        self.assertIn("root", out["error"])

    def test_nonexistent_root(self) -> None:
        out = asset_recon.run({"root": str(self.root / "no-such-dir")})
        self.assertFalse(out["ok"])
        self.assertIn("不存在", out["error"])

    def test_report_is_markdown(self) -> None:
        out = asset_recon.run({"root": str(self.root), "keywords": "Farey"})
        self.assertIn("# 资产侦察报告", out["report"])
        self.assertIn("| 关键词 | 命中文件 |", out["report"])


if __name__ == "__main__":
    unittest.main()
