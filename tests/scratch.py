"""测试暂存根：显式钉在「仓库之外、也不在任何 git 工作树里」的位置。

导入本模块即完成安装（副作用），测试文件只要 import scratch 即可。

为什么必须显式钉住：测试用 tempfile 建工作区，而系统临时目录落在哪里不是我们能定的。
某些环境（受管控的 Windows、CI runner）里 tempfile 发现系统临时目录不可写时会
回退到当前目录 —— 于是暂存区落进仓库内部，引出两个与代码逻辑无关的假故障：

1. 仓库根的 .mcv-root 标记被「向上找标记」命中，「祖先没有标记时回退当前目录」
   这条规则不再成立（tests/test_mcv_rooting.py 会红）；
2. 暂存区落在 git 工作树内，git status 会把测试自己写的文件当成变更，
   「git 不可用时给出清晰报错」这条路径不再成立（tests/test_mcv.py 会红）。

所以这里显式挑一个干净的暂存根（仓库外 + 没有 git 祖先），并把它指给 tempfile；
挑不到就直接报错，不让用例随机红。

新增测试文件时请在文件头 import scratch（或 from . import scratch）。
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def has_git_ancestor(path: str | Path) -> bool:
    """True 表示 path 或它的某个祖先是 git 工作树（含 .git 文件形式的 worktree）。"""

    current = Path(path).resolve()
    for candidate in [current, *current.parents]:
        if (candidate / ".git").exists():
            return True
    return False


def candidate_bases() -> list[Path]:
    """候选暂存根：系统临时目录 → 仓库父目录 → 盘符根目录。"""

    bases: list[Path] = []
    for env_name in ("TMPDIR", "TEMP", "TMP"):
        value = os.environ.get(env_name, "").strip()
        if value:
            bases.append(Path(value))
    bases.append(REPO_ROOT.parent)
    bases.append(Path(REPO_ROOT.anchor))
    return bases


def pick_scratch_base() -> Path:
    """挑一个既在仓库外、也不在任何 git 工作树里的可写目录。"""

    for base in candidate_bases():
        try:
            if not base.is_dir():
                continue
            if has_git_ancestor(base):
                continue
        except OSError:
            continue
        return base
    raise RuntimeError(
        "找不到可用的测试暂存根：候选目录都不在仓库外或都在 git 工作树内"
        "（{0}）".format(", ".join(str(b) for b in candidate_bases()))
    )


def install_scratch_root() -> Path:
    """建立暂存根并指给 tempfile；返回暂存根本身。"""

    base = pick_scratch_base()
    scratch = Path(tempfile.mkdtemp(prefix="mcv-test-", dir=str(base)))
    tempfile.tempdir = str(scratch)
    for env_name in ("TMPDIR", "TEMP", "TMP"):
        os.environ[env_name] = str(scratch)
    atexit.register(shutil.rmtree, str(scratch), True)
    return scratch


SCRATCH_ROOT = install_scratch_root()

__all__ = ["REPO_ROOT", "SCRATCH_ROOT", "candidate_bases", "has_git_ancestor", "install_scratch_root"]
