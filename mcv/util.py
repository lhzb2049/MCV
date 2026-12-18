"""跨模块小工具：标准输出编码、时间戳、原子写盘与 JSONL 读写。

这里只放**无业务语义**的通用函数，避免同一段样板在 CLI / 门禁 / 黑板 /
检索 / 脚本里各写一份（此前 ``_utf8_stdio`` 有 5 份、原子写 JSON 有 6 处、
宽松读 JSONL 有 2 份）。本模块不得 import 其他 ``mcv.*`` 模块，避免循环依赖。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


def utf8_stdio() -> None:
    """把 stdout / stderr 切到 UTF-8（Windows 控制台默认编码不稳）。"""

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def now_iso() -> str:
    """本地时区、秒级精度的 ISO 时间戳。"""

    return datetime.now().astimezone().isoformat(timespec="seconds")


def utc_now() -> str:
    """UTC、秒级精度的 ISO 时间戳（检索 provenance 用）。"""

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def one_line(text: Any) -> str:
    """把多行文本压成一行（保留行内空白，仅把换行折成空格）。"""

    return " ".join(str(text or "").splitlines()).strip()


def collapse_ws(text: Any) -> str:
    """把文本压成单行并折叠所有连续空白。"""

    return re.sub(r"\s+", " ", str(text or "")).strip()


def sha256_text(text: Any) -> str:
    """文本的 SHA-256 十六进制摘要（UTF-8，坏字节替换）。"""

    return hashlib.sha256(str(text or "").encode("utf-8", errors="replace")).hexdigest()


def atomic_write_text(path: str | Path, text: str, *, encoding: str = "utf-8") -> None:
    """原子写文本：先写同目录 ``*.tmp`` 再 ``os.replace``，父目录自动创建。"""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(text, encoding=encoding, newline="\n")
    os.replace(tmp, target)


def atomic_write_json(path: str | Path, payload: Any) -> None:
    """原子写 JSON（UTF-8、2 空格缩进、结尾换行）。"""

    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def read_jsonl(path: str | Path, *, with_line: bool = True) -> list[dict[str, Any]]:
    """宽松读取 JSONL：跳过空行 / 坏行 / 非对象行；默认附 1-based ``line``。

    文件不存在返回空列表；这是「只追加日志」的共用读法（lessons / memory / facts）。
    """

    log_path = Path(path)
    rows: list[dict[str, Any]] = []
    if not log_path.is_file():
        return rows
    for index, line in enumerate(log_path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            data = dict(data)
            if with_line:
                data.setdefault("line", index)
            rows.append(data)
    return rows


def append_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> None:
    """向 JSONL 追加一行或多行；文件末尾缺换行时先补一个换行。"""

    log_path = Path(path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    needs_newline = False
    if log_path.is_file() and log_path.stat().st_size > 0:
        with log_path.open("rb") as handle:
            handle.seek(-1, os.SEEK_END)
            needs_newline = handle.read(1) not in {b"\n", b"\r"}
    with log_path.open("a", encoding="utf-8", newline="\n") as handle:
        if needs_newline:
            handle.write("\n")
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


__all__ = [
    "append_jsonl",
    "atomic_write_json",
    "atomic_write_text",
    "collapse_ws",
    "now_iso",
    "one_line",
    "read_jsonl",
    "sha256_text",
    "utc_now",
    "utf8_stdio",
]
