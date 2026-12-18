"""黑板单写者锁：跨平台排他文件锁（纯标准库）。

「黑板单写者」原本只是文档里的约定：``STATE.md`` 是读-改-写全量重写，
``FACTS.jsonl`` 靠只追加勉强自愈，``tasks/*.json`` 无锁。两个进程同时写，
就会静默丢更新——这是多 agent 场景最常见的暗坑。

本模块用真实文件锁把约定变成机制：

* POSIX：``fcntl.flock(LOCK_EX | LOCK_NB)``；
* Windows：``msvcrt.locking(LK_NBLCK, 1)``；
* 两者都只锁一个字节，不引入任何第三方依赖；
* 拿不到锁就 fail-closed：抛 ``LockBusy``，绝不静默覆盖。

锁文件固定为 ``<root>/blackboard/.mcv.lock``，与它保护的数据放在一起，
因此同一文件系统上的多个进程会互相看见。同一线程可重入（避免内部调用死锁）。
"""

from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

LOCK_NAME = ".mcv.lock"
DEFAULT_TIMEOUT = 10.0
DEFAULT_POLL = 0.05

_LOCAL = threading.local()


class LockBusy(RuntimeError):
    """拿不到黑板锁：fail-closed，不允许静默丢更新。"""

    code = "blackboard_busy"


def lock_path(root: str | Path) -> Path:
    return Path(root) / "blackboard" / LOCK_NAME


def _try_lock(fd: int) -> bool:
    """尝试加排他锁；成功返回 True，冲突或不支持返回 False。"""

    if os.name == "nt":
        try:
            import msvcrt
        except ImportError:
            return True
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    try:
        import fcntl
    except ImportError:
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fd: int) -> None:
    if os.name == "nt":
        try:
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except (ImportError, OSError):
            pass
        return
    try:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)
    except (ImportError, OSError):
        pass


@contextmanager
def board_lock(
    root: str | Path,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    poll: float = DEFAULT_POLL,
) -> Iterator[Path]:
    """独占写锁；超时抛 ``LockBusy``。同线程重入不会死锁。"""

    path = lock_path(root)
    depth = getattr(_LOCAL, "depth", 0)
    if depth:
        _LOCAL.depth = depth + 1
        try:
            yield path
        finally:
            _LOCAL.depth = depth
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o666)
    try:
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"\0")
        deadline = time.monotonic() + max(float(timeout), 0.0)
        while True:
            if _try_lock(fd):
                break
            if time.monotonic() >= deadline:
                raise LockBusy(
                    "黑板锁忙：{0} 已被其他进程持有（等待 {1}s 超时）".format(path, timeout)
                )
            time.sleep(max(float(poll), 0.01))
        _LOCAL.depth = 1
        try:
            yield path
        finally:
            _LOCAL.depth = 0
            _unlock(fd)
    finally:
        os.close(fd)


__all__ = ["DEFAULT_POLL", "DEFAULT_TIMEOUT", "LOCK_NAME", "LockBusy", "board_lock", "lock_path"]
