"""TaskContract 的读写与确定性校验（Markdown，零第三方依赖）。"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


class ContractError(ValueError):
    """契约不合法。调用方应 fail-closed，不执行门禁。"""

    code = "contract_error"


TASK_ID_RE = re.compile(r"^T-[A-Za-z0-9][A-Za-z0-9_-]*$")
LIST_KEYS = {"write_scope", "read_scope", "context_refs"}
STR_KEYS = {
    "task_id",
    "goal",
    "deliverable",
    "gate_cmd",
    "trigger_explicit",
    "constraints",
    "risk_notes",
}
INT_KEYS = {"gate_timeout_sec", "retry_limit"}


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off", ""}:
        return False
    raise ContractError(f"无法解析布尔值：{value!r}")


def _split_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        items = [str(x) for x in value]
    else:
        text = str(value).strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ContractError(f"列表字段不是合法 JSON：{text!r}") from exc
            if not isinstance(data, list):
                raise ContractError(f"列表字段必须是数组：{text!r}")
            items = [str(x) for x in data]
        else:
            items = re.split(r"[,，;；]", text)
    return [item.strip() for item in items if item.strip()]


@dataclass
class RetrievalPolicy:
    """TaskContract 的 retrieval 段。"""

    allow_external: bool = False
    allowed_sources: list[str] = field(default_factory=list)
    require_citations: bool = True
    max_retrieval_rounds: int = 3

    def to_dict(self) -> dict[str, Any]:
        return {
            "allow_external": self.allow_external,
            "allowed_sources": list(self.allowed_sources),
            "require_citations": self.require_citations,
            "max_retrieval_rounds": self.max_retrieval_rounds,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "RetrievalPolicy":
        data = data or {}
        rounds = data.get("max_retrieval_rounds", 3)
        try:
            rounds_int = int(rounds)
        except (TypeError, ValueError) as exc:
            raise ContractError(f"retrieval.max_retrieval_rounds 不是整数：{rounds!r}") from exc
        return cls(
            allow_external=_as_bool(data.get("allow_external"), False),
            allowed_sources=_split_list(data.get("allowed_sources")),
            require_citations=_as_bool(data.get("require_citations"), True),
            max_retrieval_rounds=rounds_int,
        )


@dataclass
class TaskContract:
    task_id: str
    goal: str
    deliverable: str = ""
    write_scope: list[str] = field(default_factory=list)
    read_scope: list[str] = field(default_factory=list)
    gate_cmd: str = ""
    gate_timeout_sec: int = 300
    retry_limit: int = 3
    trigger_explicit: str = ""
    constraints: str = ""
    risk_notes: str = ""
    context_refs: list[str] = field(default_factory=list)
    retrieval: RetrievalPolicy = field(default_factory=RetrievalPolicy)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["retrieval"] = self.retrieval.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskContract":
        policy_raw = data.get("retrieval")
        if isinstance(policy_raw, str):
            policy_raw = _parse_inline_retrieval(policy_raw)
        retrieval = RetrievalPolicy.from_dict(policy_raw if isinstance(policy_raw, dict) else {})
        timeout = data.get("gate_timeout_sec", 300)
        retry = data.get("retry_limit", 3)
        try:
            timeout_int = int(timeout)
            retry_int = int(retry)
        except (TypeError, ValueError) as exc:
            raise ContractError("gate_timeout_sec / retry_limit 必须是整数") from exc
        contract = cls(
            task_id=str(data.get("task_id") or "").strip(),
            goal=str(data.get("goal") or "").strip(),
            deliverable=str(data.get("deliverable") or "").strip(),
            write_scope=_split_list(data.get("write_scope")),
            read_scope=_split_list(data.get("read_scope")),
            gate_cmd=str(data.get("gate_cmd") or "").strip(),
            gate_timeout_sec=timeout_int,
            retry_limit=retry_int,
            trigger_explicit=str(data.get("trigger_explicit") or "").strip(),
            constraints=str(data.get("constraints") or "").strip(),
            risk_notes=str(data.get("risk_notes") or "").strip(),
            context_refs=_split_list(data.get("context_refs")),
            retrieval=retrieval,
        )
        contract.validate()
        return contract

    def validate(self) -> None:
        if not TASK_ID_RE.match(self.task_id):
            raise ContractError(f"非法 task_id：{self.task_id!r}（应形如 T-001）")
        if not self.goal:
            raise ContractError("TaskContract 缺少 goal")
        if not self.gate_cmd:
            raise ContractError("TaskContract 缺少 gate_cmd（确定性门禁命令）")
        if not self.write_scope:
            raise ContractError("TaskContract 缺少 write_scope（AT Field 边界不能为空）")
        if self.gate_timeout_sec <= 0:
            raise ContractError("gate_timeout_sec 必须 > 0")
        if self.retry_limit < 0:
            raise ContractError("retry_limit 必须 >= 0")
        if self.retrieval.max_retrieval_rounds < 1:
            raise ContractError("retrieval.max_retrieval_rounds 必须 >= 1")
        if self.retrieval.allow_external and not self.trigger_explicit:
            raise ContractError(
                "allow_external=true 时必须在 trigger_explicit 显式声明联网检索/外部资料触发"
            )


def _parse_inline_retrieval(text: str) -> dict[str, Any]:
    text = text.strip()
    if not text:
        return {}
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ContractError(f"retrieval JSON 不合法：{text!r}") from exc
        if not isinstance(data, dict):
            raise ContractError("retrieval 必须是对象")
        return data
    result: dict[str, Any] = {}
    for part in re.split(r"[;；]", text):
        if not part.strip():
            continue
        if "=" in part:
            key, value = part.split("=", 1)
        elif ":" in part:
            key, value = part.split(":", 1)
        else:
            raise ContractError(f"无法解析 retrieval 片段：{part!r}")
        result[key.strip()] = value.strip()
    return result


def parse_contract(text: str) -> TaskContract:
    """解析 TaskContract Markdown。只读第一个 `## ` 标题之前的字段。"""

    data: dict[str, Any] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        i += 1
        if stripped.startswith("## "):
            break
        if not stripped or stripped.startswith("#"):
            continue
        match = re.match(r"^[-*]\s+([A-Za-z_]+)\s*:\s*(.*)$", stripped)
        if not match:
            continue
        indent = len(raw) - len(raw.lstrip(" \t"))
        if indent > 0:
            continue
        key, value = match.group(1), match.group(2).strip()
        if key == "retrieval":
            if value:
                data["retrieval"] = _parse_inline_retrieval(value)
                continue
            nested: dict[str, Any] = {}
            while i < len(lines):
                nxt = lines[i]
                nxt_stripped = nxt.strip()
                if not nxt_stripped:
                    i += 1
                    continue
                nxt_indent = len(nxt) - len(nxt.lstrip(" \t"))
                if nxt_indent == 0:
                    break
                nm = re.match(r"^[-*]?\s*([A-Za-z_]+)\s*:\s*(.*)$", nxt_stripped)
                if nm:
                    nested[nm.group(1)] = nm.group(2).strip()
                i += 1
            data["retrieval"] = nested
        elif key in LIST_KEYS:
            data[key] = _split_list(value)
        elif key in INT_KEYS:
            try:
                data[key] = int(value)
            except ValueError as exc:
                raise ContractError(f"{key} 必须是整数：{value!r}") from exc
        elif key in STR_KEYS:
            data[key] = value
        # 未知字段忽略：允许宿主扩展，不阻塞工作流。
    return TaskContract.from_dict(data)


def render_contract(contract: TaskContract) -> str:
    """把 TaskContract 渲染为可读 Markdown。"""

    contract.validate()

    def one_line(value: str) -> str:
        return " ".join(str(value).splitlines()).strip()

    def scope(values: list[str]) -> str:
        return ", ".join(one_line(item) for item in values)

    policy = contract.retrieval
    lines = [
        "# Task Contract",
        "",
        f"- task_id: {contract.task_id}",
        f"- goal: {one_line(contract.goal)}",
        f"- deliverable: {one_line(contract.deliverable)}",
        f"- write_scope: {scope(contract.write_scope)}",
        f"- read_scope: {scope(contract.read_scope)}",
        f"- gate_cmd: {one_line(contract.gate_cmd)}",
        f"- gate_timeout_sec: {contract.gate_timeout_sec}",
        f"- retry_limit: {contract.retry_limit}",
        f"- trigger_explicit: {one_line(contract.trigger_explicit)}",
        f"- constraints: {one_line(contract.constraints)}",
        f"- risk_notes: {one_line(contract.risk_notes)}",
        f"- context_refs: {scope(contract.context_refs)}",
        "- retrieval:",
        f"  - allow_external: {'true' if policy.allow_external else 'false'}",
        f"  - allowed_sources: {', '.join(policy.allowed_sources)}",
        f"  - require_citations: {policy.require_citations}".replace("True", "true").replace("False", "false"),
        f"  - max_retrieval_rounds: {policy.max_retrieval_rounds}",
        "",
        "## 完成回执要求",
        "只返回最小 JSON：",
        '{"status":"done|failed|need_human","artifact":"...","gate_exit":0,"evidence":"...","note":""}',
        "",
    ]
    return "\n".join(lines)


def contract_path(root: str | Path, task_id: str) -> Path:
    if not TASK_ID_RE.match(task_id):
        raise ContractError(f"非法 task_id：{task_id!r}")
    return Path(root) / "contracts" / f"{task_id}.md"


def load_contract(path: str | Path) -> TaskContract:
    file_path = Path(path)
    if not file_path.is_file():
        raise ContractError(f"TaskContract 不存在：{file_path}")
    return parse_contract(file_path.read_text(encoding="utf-8"))


def load_task_contract(root: str | Path, task_id: str) -> TaskContract:
    return load_contract(contract_path(root, task_id))


def save_contract(path: str | Path, contract: TaskContract) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(render_contract(contract), encoding="utf-8")
    return file_path


def next_task_id(root: str | Path) -> str:
    """扫描 contracts/T-*.md，返回下一个 T-NNN（不复用空洞）。"""

    folder = Path(root) / "contracts"
    highest = 0
    if folder.is_dir():
        for path in folder.glob("T-*.md"):
            match = re.match(r"^T-(\d+)$", path.stem)
            if match:
                highest = max(highest, int(match.group(1)))
    return f"T-{highest + 1:03d}"


__all__ = [
    "ContractError",
    "RetrievalPolicy",
    "TaskContract",
    "contract_path",
    "load_contract",
    "load_task_contract",
    "next_task_id",
    "parse_contract",
    "render_contract",
    "save_contract",
]
