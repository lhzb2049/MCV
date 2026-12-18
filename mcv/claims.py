"""声明型字段的机械校验：让合同里「只是写给人看」的部分开始产生效果。

本模块只做**确定性的事实核对**，不做智能判断：

* **引用真实性**：事实 / 说明里点名的仓库路径必须真实存在（防伪造引用）；
* **交付物存在性**：`deliverable` 里点名的产物路径是否存在（缺失只提示，不阻断）；
* **只读依赖存在性**：`read_scope` 声明的路径是否存在（缺失只提示）；
* **风险提示**：`constraints` / `risk_notes` / `context_refs` 非空时给出该怎么用的提示。

「怎么写、写多细、谁来拍板」仍然由人与 agent 协商——本模块只提供事实层，
语义约定与操作 how-to 见 `docs/CONVENTIONS.md`。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# 只把这些扩展名当作「文件引用」；避免把 e.g. / i.e. 之类的散文误判成路径。
KNOWN_EXTENSIONS = {
    "bat", "cfg", "cmd", "conf", "css", "csv", "html", "ini", "js", "json",
    "lock", "log", "md", "mjs", "mp3", "ps1", "py", "rst", "sh", "svg",
    "toml", "ts", "tsv", "txt", "wav", "xml", "yaml", "yml",
}

_TOKEN_SPLIT = re.compile(r"[\s,;:，。；：、（）()\[\]「」『』\"'`*<>《》]+")
_SAFE_CHARS = re.compile(r"^[A-Za-z0-9_./\\@+~-]+$")


def _tokens(text: str) -> list[str]:
    """切成候选 token；只保留像路径的片段。"""

    out: list[str] = []
    for raw in _TOKEN_SPLIT.split(str(text or "")):
        token = raw.strip().strip("\"'`")
        if token:
            out.append(token)
    return out


def _split_anchor(token: str) -> tuple[str, str]:
    """拆出路径与锚点：`docs/DESIGN.md#9.1` → ("docs/DESIGN.md", "9.1")。"""

    base, sep, frag = token.partition("#")
    if not sep:
        base, sep, frag = token.rpartition(":")
        if not sep or not frag.isdigit():
            return token, ""
        base, frag = base, frag
    return base.strip(), frag.strip()


def _looks_like_path(base: str) -> bool:
    if not base or "://" in base or not _SAFE_CHARS.match(base):
        return False
    if "." not in base:
        return False
    ext = base.rsplit(".", 1)[-1].lower()
    has_dir = "/" in base or "\\" in base
    return has_dir or ext in KNOWN_EXTENSIONS


def _resolve(root: Path, base: str) -> tuple[bool, bool]:
    """返回 (是否可核验, 是否存在)。

    不可核验 = 没有目录层级且不是仓库根下的真实文件（多半是散文里的词）。
    """

    candidate = Path(base)
    if candidate.is_absolute():
        return True, candidate.exists()
    if "/" in base or "\\" in base:
        return True, (root / candidate).exists()
    return False, (root / candidate).exists()


def extract_references(text: str) -> list[dict[str, Any]]:
    """把一段文本里的文件引用抽出来（不判定真假）。"""

    refs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for token in _tokens(text):
        if token.lower().startswith(("http://", "https://", "mailto:")):
            if token not in seen:
                seen.add(token)
                refs.append({"raw": token, "url": token, "path": "", "anchor": ""})
            continue
        base, anchor = _split_anchor(token)
        if not _looks_like_path(base):
            continue
        if base in seen:
            continue
        seen.add(base)
        refs.append({"raw": token, "url": "", "path": base, "anchor": anchor})
    return refs


def check_citations(root: str | Path, text: str) -> dict[str, Any]:
    """核对文本里的文件引用是否真实存在。

    只对「可核验」的引用做判定（带目录层级、或就是仓库根下的真实文件）；
    散文里的普通词不误判。返回 missing = 引用了但仓库里找不到的路径。
    """

    root_path = Path(root).resolve()
    cited: list[dict[str, Any]] = []
    missing: list[str] = []
    urls: list[str] = []
    for ref in extract_references(text):
        if ref.get("url"):
            urls.append(str(ref["url"]))
            cited.append({**ref, "verifiable": False, "exists": True})
            continue
        verifiable, exists = _resolve(root_path, str(ref["path"]))
        cited.append({**ref, "verifiable": verifiable, "exists": exists})
        if verifiable and not exists and str(ref["path"]) not in missing:
            missing.append(str(ref["path"]))
    return {
        "cited": cited,
        "missing": missing,
        "urls": urls,
        "ok": not missing,
    }


def check_declared_paths(root: str | Path, text: str) -> dict[str, Any]:
    """核对一段「产物要求」里点名的路径是否存在（缺失只提示，不阻断）。"""

    result = check_citations(root, text)
    declared = [str(item["path"]) for item in result["cited"] if item.get("path")]
    return {
        "declared": declared,
        "missing": result["missing"],
        "ok": result["ok"],
    }


def check_read_scope(root: str | Path, patterns: list[str]) -> dict[str, Any]:
    """核对 read_scope 声明的路径 / glob 是否真的存在（缺失只提示）。"""

    root_path = Path(root).resolve()
    declared: list[str] = []
    missing: list[str] = []
    for pattern in patterns or []:
        raw = str(pattern).strip()
        if not raw:
            continue
        declared.append(raw)
        if any(ch in raw for ch in "*?["):
            if not list(root_path.glob(raw)):
                missing.append(raw)
            continue
        if not (root_path / raw).exists():
            missing.append(raw)
    return {"declared": declared, "missing": missing, "ok": not missing}


def risk_hints(contract: Any) -> list[str]:
    """把合同里「只是声明」的高危 / 约束字段翻译成可执行提示。

    不自动生成 Handoff：什么时候该叫人类，仍由人与 agent 协商。
    """

    hints: list[str] = []
    constraints = str(getattr(contract, "constraints", "") or "").strip()
    risk_notes = str(getattr(contract, "risk_notes", "") or "").strip()
    context_refs = list(getattr(contract, "context_refs", []) or [])
    if constraints:
        hints.append(
            "合同声明了正式约束（constraints）：改动要逐条对照；无法同时满足时用 "
            "mcv handoff --reason ambiguous 交人类裁决，不要自行放宽",
        )
    if risk_notes:
        hints.append(
            "合同声明了高危说明（risk_notes）：相关操作必须走宿主 approval，模型不得自批；"
            "必要时 mcv handoff --reason high_risk",
        )
    if context_refs:
        hints.append(
            "合同声明了取材关键词（context_refs）：检索时用 "
            "python -m mcv --json --root <root> retrieve --task <id> \"<query>\"，"
            "这些词会自动并入查询",
        )
    return hints


__all__ = [
    "KNOWN_EXTENSIONS",
    "check_citations",
    "check_declared_paths",
    "check_read_scope",
    "extract_references",
    "risk_hints",
]
