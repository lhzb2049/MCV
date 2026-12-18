"""极简黑板：STATE.md / FACTS.jsonl / tasks/T-XXX.json / handoff/T-XXX.json。

黑板是信息素，不是数据库：
- STATE.md 与 tasks/*.json 由主控单写者更新；
- FACTS.jsonl 只追加，且只能引用门禁绿（passed=true, exit_code=0）的证据；
- handoff 只在 retry 超限 / 真歧义 / 高危时生成。
"""

from __future__ import annotations

import functools
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from . import claims, rooting
from .locking import board_lock
from .contracts import (
    TASK_ID_RE,
    ContractError,
    TaskContract,
    contract_path,
    load_contract,
    load_task_contract,
    save_contract,
)


class BoardError(RuntimeError):
    code = "board_error"


class FactRejected(BoardError):
    code = "fact_rejected"


class HandoffError(BoardError):
    code = "handoff_error"


class TaskNotFound(BoardError):
    code = "task_not_found"


STATE_KEYS = [
    "project",
    "goal",
    "active_task",
    "current_stage",
    "gate_status",
    "blocked",
    "last_evidence",
    "next_hint",
    "updated_by",
    "updated_at",
]
STATE_BOOL_KEYS = {"blocked"}
STATE_TITLE = "# Blackboard State"
HANDOFF_REASONS = {"retry_exceeded", "ambiguous", "high_risk"}
_REPO_ROOT = Path(__file__).resolve().parents[1]
_SEED_COPY = (
    "contracts/TEMPLATE.md",
    "handoff/TEMPLATE.json",
    "toolbox/INDEX.md",
)
_SEED_FALLBACKS = {
    "contracts/TEMPLATE.md": (
        "# Task Contract\n\n- task_id: T-XXX\n- goal: <一句话目标>\n- deliverable: <产物路径/摘要要求>\n"
        "- write_scope: <可改路径 glob，逗号分隔>\n- read_scope: <可选只读依赖>\n"
        "- gate_cmd: <确定性命令；退出码 0 才算通过>\n- gate_timeout_sec: 300\n- retry_limit: 3\n"
        "- trigger_explicit: <若涉及 GUI/CUA/联网搜索，必须显式声明触发>\n"
        "- constraints: <禁改路径/禁操作/正式书面约束>\n- risk_notes: <不可逆/高危操作；交宿主原生审批>\n"
        "- context_refs: <可选 INDEX/lessons 关键词>\n- retrieval:\n  - allow_external: false\n"
        "  - allowed_sources: docs, web\n  - require_citations: true\n  - max_retrieval_rounds: 3\n\n"
        "## 完成回执要求\n只返回最小 JSON：\n"
        '{"status":"done|failed|need_human","artifact":"...","gate_exit":0,"evidence":"...","note":""}\n'
    ),
    "contracts/CR-TEMPLATE.md": (
        "# Change Request\n\n- cr_id: CR-XXX\n- task_id: T-XXX\n- requested_by: owner\n"
        "- change: <Goal / DoD / Scope 的变更>\n- reason: <为什么现在变>\n"
        "- scope_impact: <受影响的合同/门禁/分支>\n- cost: <作废的门禁、Token、时间估算>\n"
        "- decision: pending\n- decided_by:\n- decided_at:\n"
    ),
    "handoff/TEMPLATE.json": (
        '{\n  "task_id": "T-XXX",\n  "reason": "retry_exceeded | ambiguous | high_risk",\n'
        '  "evidence": ["evidence/T-XXX-YYYYMMDD-HHMMSS.json"],\n'
        '  "ask": "一句话说明需要人类决定什么",\n  "current_state": "已完成到哪、卡在哪",\n'
        '  "options": ["可选方案 A", "可选方案 B"]\n}\n'
    ),
    "toolbox/INDEX.md": (
        "# Toolbox Index（只收稳定尺规，不收草稿）\n\n"
        "（空。候选级工具须经门禁通过率、复用次数、跨项目达标 + 人工 HITL 才可毕业。）\n\n"
        "### 登记格式\n\n"
        "每个工具占一个 `## <name>` 小节，只放名称 + 一句话摘要 + 适用场景；\n"
        "入围候选后必须能用 `full_ref` 回读完整说明，不得只凭一句话调用。\n\n"
        "```text\n## <name>\n- summary: <一句话：做什么、何时用>\n"
        "- full: <toolbox/<name>/SKILL.md>\n- entry: <入口命令/函数>\n"
        "- support: <依赖/辅助工具，逗号分隔>\n- check: <建议门禁/断言，逗号分隔>\n"
        "- avoid: <常见失败模式，逗号分隔>\n```\n"
    ),
}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _check_task_id(task_id: str) -> str:
    if not isinstance(task_id, str) or not TASK_ID_RE.match(task_id):
        raise BoardError(f"非法 task_id：{task_id!r}")
    return task_id


def _truthy(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _locked_method(func):
    """把「黑板单写者」从约定变成机制：写路径持排他锁。

    同一线程可重入（内部调用不会死锁）；拿不到锁则 fail-closed 抛 LockBusy。
    """

    @functools.wraps(func)
    def wrapper(self, *args, **kwargs):
        with board_lock(self.root):
            return func(self, *args, **kwargs)

    return wrapper


class Blackboard:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    # ---------------------------------------------------------------- paths
    @property
    def state_path(self) -> Path:
        return self.root / "blackboard" / "STATE.md"

    @property
    def facts_path(self) -> Path:
        return self.root / "blackboard" / "FACTS.jsonl"

    @property
    def tasks_dir(self) -> Path:
        return self.root / "blackboard" / "tasks"

    @property
    def handoff_dir(self) -> Path:
        return self.root / "handoff"

    @property
    def evidence_dir(self) -> Path:
        return self.root / "evidence"

    def task_path(self, task_id: str) -> Path:
        return self.tasks_dir / f"{_check_task_id(task_id)}.json"

    def handoff_path(self, task_id: str) -> Path:
        return self.handoff_dir / f"{_check_task_id(task_id)}.json"

    # --------------------------------------------------------------- helpers
    def ensure_dirs(self) -> None:
        for folder in (
            self.root / "contracts",
            self.root / "blackboard",
            self.tasks_dir,
            self.handoff_dir,
            self.evidence_dir,
        ):
            folder.mkdir(parents=True, exist_ok=True)

    def init(self, project: str | None = None, goal: str = "") -> dict[str, Any]:
        """幂等初始化项目骨架；不覆盖已有文件。新项目自动生成模板与导航。"""

        created: list[str] = []
        for folder in (
            self.root / "contracts",
            self.root / "blackboard",
            self.tasks_dir,
            self.handoff_dir,
            self.evidence_dir,
            self.root / "toolbox",
            self.root / "moss",
            self.root / "evidence",
            self.root / "memory",
        ):
            if not folder.exists():
                folder.mkdir(parents=True, exist_ok=True)
                created.append(folder.relative_to(self.root).as_posix() + "/")
        if not self.state_path.exists():
            state = self.default_state(project or self.root.name, goal)
            self.write_state(state)
            created.append("blackboard/STATE.md")
        if not self.facts_path.exists():
            self.facts_path.write_text("", encoding="utf-8")
            created.append("blackboard/FACTS.jsonl")
        lessons = self.root / "lessons.jsonl"
        if not lessons.exists():
            lessons.write_text("", encoding="utf-8")
            created.append("lessons.jsonl")

        # 复制基础模板（契约 / handoff 格式 / toolbox 说明）。若包被单独分发导致
        # 仓库模板不可用，则使用内置最小后备文本。
        for rel in _SEED_COPY:
            target = self.root / rel
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = _REPO_ROOT / rel
            if source.is_file():
                text = source.read_text(encoding="utf-8")
            else:
                text = _SEED_FALLBACKS.get(rel, "")
            target.write_text(text, encoding="utf-8")
            created.append(rel)

        toolbox_index = self.root / "toolbox" / "INDEX.md"
        if not toolbox_index.exists():
            toolbox_index.write_text(
                "# Toolbox Index（只收稳定尺规，不收草稿）\n\n（空）\n", encoding="utf-8"
            )
            created.append("toolbox/INDEX.md")
        moss_index = self.root / "moss" / "INDEX.md"
        if not moss_index.exists():
            moss_index.write_text(
                "# MCV Index\n\n"
                "> 初始只读导航，不注入全量。`moss` 只是 `mcv` 的兼容别名。\n\n"
                "- `contracts/`: 每个任务的目标 / write_scope / gate_cmd；模板 `contracts/TEMPLATE.md`\n"
                "- `contracts/CR-TEMPLATE.md`: 变更请求（CR）模板\n"
                "- `blackboard/`: `STATE.md` / `FACTS.jsonl` / `tasks/T-XXX.json`\n"
                "- `handoff/`: 超限 / 歧义 / 高危时的人工交接包（`TEMPLATE.json`）\n"
                "- `lessons.jsonl`: 成功 SOP / 失败反例（一行一条）\n"
                "- `toolbox/INDEX.md`: 稳定尺规索引（摘要 + `full_ref` 全文）\n\n"
                "## 下一步（在本目录直接用 `mcv.cmd` / `bin/mcv`；代码根已钉在启动器里）\n\n"
                "1. `mcv.cmd --json new-task ...` 创建合同与任务黑板\n"
                "2. 工蜂在 write_scope 内工作，然后 `mcv.cmd --json gate --task T-XXX`\n"
                "3. 绿门禁后 `promote-fact`；交付前 `check-scope`；按需 `retrieve` / `handoff`\n",
                encoding="utf-8",
            )
            created.append("moss/INDEX.md")

        # 根标记 + 工作区内启动器：让「在工作区里直接跑 mcv」不依赖 cwd 恰好是代码根。
        if rooting.read_marker(self.root) is None:
            rooting.write_marker(self.root, project=project or self.root.name)
            created.append(rooting.ROOT_MARKER_NAME)
        created.extend(rooting.write_launchers(self.root))
        return {"ok": True, "root": str(self.root), "created": created}

    def default_state(self, project: str = "", goal: str = "") -> dict[str, Any]:
        return {
            "project": project,
            "goal": goal,
            "active_task": "",
            "current_stage": "idle",
            "gate_status": "none",
            "blocked": False,
            "last_evidence": "",
            "next_hint": "读 moss/INDEX.md；用 python -m mcv new-task 创建 TaskContract 后开工",
            "updated_by": "mcv",
            "updated_at": now_iso(),
        }

    def read_state(self) -> dict[str, Any]:
        state = self.default_state()
        if not self.state_path.is_file():
            return state
        for line in self.state_path.read_text(encoding="utf-8").splitlines():
            match = re.match(r"^-\s+([A-Za-z_]+)\s*:\s*(.*)$", line.strip())
            if not match:
                continue
            key, value = match.group(1), match.group(2).strip()
            if key in STATE_BOOL_KEYS:
                state[key] = _truthy(value)
            else:
                state[key] = value
        return state

    @_locked_method
    def write_state(self, state: dict[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [STATE_TITLE, ""]
        for key in STATE_KEYS:
            value = state.get(key, "")
            if key in STATE_BOOL_KEYS:
                rendered = "true" if _truthy(value) else "false"
            else:
                rendered = " ".join(str(value).splitlines()).strip()
            lines.append(f"- {key}: {rendered}")
        for key in sorted(set(state) - set(STATE_KEYS)):
            lines.append(f"- {key}: {state[key]}")
        tmp = self.state_path.with_name(self.state_path.name + ".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_path)

    @_locked_method
    def _update_state(self, **updates: Any) -> dict[str, Any]:
        state = self.read_state()
        state.update(updates)
        state["updated_by"] = "mcv"
        state["updated_at"] = now_iso()
        self.write_state(state)
        return state

    def _write_task(self, task: dict[str, Any]) -> None:
        task_id = _check_task_id(str(task.get("task_id", "")))
        task["updated_at"] = now_iso()
        path = self.task_path(task_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(task, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def read_task(self, task_id: str) -> dict[str, Any]:
        path = self.task_path(task_id)
        if not path.is_file():
            raise TaskNotFound(f"任务不存在：{task_id}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise BoardError(f"任务黑板 JSON 损坏：{task_id}") from exc
        if not isinstance(data, dict):
            raise BoardError(f"任务黑板不是对象：{task_id}")
        return data

    def list_tasks(self) -> list[dict[str, Any]]:
        tasks: list[dict[str, Any]] = []
        if not self.tasks_dir.is_dir():
            return tasks
        for path in sorted(self.tasks_dir.glob("T-*.json")):
            if path.name.endswith(".tmp"):
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict):
                tasks.append(data)
        return tasks

    # ---------------------------------------------------------- contract/task
    @_locked_method
    def create_task(self, contract: TaskContract, *, project: str | None = None) -> dict[str, Any]:
        contract.validate()
        self.ensure_dirs()
        c_path = contract_path(self.root, contract.task_id)
        t_path = self.task_path(contract.task_id)
        if c_path.exists():
            raise BoardError(f"契约已存在：{c_path.relative_to(self.root).as_posix()}")
        if t_path.exists():
            raise BoardError(f"任务黑板已存在：{t_path.relative_to(self.root).as_posix()}")
        save_contract(c_path, contract)
        now = now_iso()
        task: dict[str, Any] = {
            "task_id": contract.task_id,
            "status": "in_progress",
            "contract": f"contracts/{contract.task_id}.md",
            "write_scope": list(contract.write_scope),
            "last_gate": None,
            "open_issues": [],
            "handoff_note": "",
            "retry_count": 0,
            "retry_limit": contract.retry_limit,
            "handoff": "",
            "created_at": now,
            "updated_at": now,
        }
        self._write_task(task)
        state = self.read_state()
        self._update_state(
            project=project or state.get("project") or self.root.name,
            goal=contract.goal,
            active_task=contract.task_id,
            current_stage="contract ready",
            gate_status="not_run",
            blocked=False,
            last_evidence="",
            next_hint="在 write_scope 内完成工作，然后运行 mcv gate --task " + contract.task_id,
        )
        return {
            "contract": c_path.relative_to(self.root).as_posix(),
            "task": t_path.relative_to(self.root).as_posix(),
            "data": task,
        }

    # -------------------------------------------------------------- evidence
    def _evidence_path(self, evidence_path: str | Path) -> tuple[Path, str]:
        """证据必须位于 <root>/evidence/ 内，防止任意文件冒充证据。"""

        candidate = Path(evidence_path)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        ev_root = self.evidence_dir.resolve()
        try:
            rel = resolved.relative_to(ev_root)
        except ValueError as exc:
            raise FactRejected("证据路径必须位于 evidence/ 内") from exc
        if not resolved.is_file():
            raise FactRejected(f"证据文件不存在：{rel.as_posix()}")
        return resolved, "evidence/" + rel.as_posix()

    def _load_gate_evidence(self, task_id: str, evidence_path: str | Path) -> tuple[dict[str, Any], str]:
        resolved, rel = self._evidence_path(evidence_path)
        try:
            data = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise FactRejected(f"证据不是合法 JSON：{rel}") from exc
        if not isinstance(data, dict):
            raise FactRejected(f"证据不是对象：{rel}")
        if data.get("task_id") != task_id:
            raise FactRejected(
                f"证据 task_id 不匹配：期望 {task_id}，实际 {data.get('task_id')!r}"
            )
        if "passed" not in data or "exit_code" not in data:
            raise FactRejected(f"证据缺少 passed / exit_code：{rel}")
        return data, rel

    # ------------------------------------------------------------------ gate
    @_locked_method
    def apply_gate(self, task_id: str, evidence_path: str | Path) -> dict[str, Any]:
        """把一次门禁结果写回黑板；红且超 retry_limit 时自动生成 Handoff。"""

        task = self.read_task(task_id)
        evidence, rel = self._load_gate_evidence(task_id, evidence_path)
        exit_code = evidence.get("exit_code")
        passed = evidence.get("passed") is True and exit_code == 0
        timed_out = evidence.get("timed_out") is True
        previous_rounds = int(task.get("rounds", 0) or 0) + 1
        task["rounds"] = previous_rounds
        task["last_gate"] = {
            "exit": exit_code,
            "evidence": rel,
            "passed": passed,
            "timed_out": timed_out,
        }

        handoff_rel = ""
        contract_goal = ""
        try:
            contract = load_contract(self.root / str(task.get("contract", "")))
            contract_goal = contract.goal
        except ContractError:
            pass

        if passed:
            task["status"] = "done"
            task["open_issues"] = []
            task.pop("last_failure", None)
            task["handoff_note"] = "gate green; deliver receipt"
            self._write_task(task)
            self._update_state(
                goal=contract_goal or self.read_state().get("goal", ""),
                active_task=task_id,
                current_stage="gate passed — deliver",
                gate_status="green",
                blocked=False,
                last_evidence=rel,
                next_hint="交付最小回执：artifact + evidence；随后可 promote-fact",
            )
        else:
            task["retry_count"] = int(task.get("retry_count", 0) or 0) + 1
            tail = str(evidence.get("stderr_tail") or "").strip()
            if not tail:
                tail = str(evidence.get("stdout_tail") or "").strip()
            failure_line = next((ln.strip() for ln in tail.splitlines() if ln.strip()), "")
            if not failure_line:
                failure_line = "gate timeout" if timed_out else f"gate exit {exit_code}"
            failure_line = failure_line[:300]
            task["last_failure"] = failure_line
            issues = task.get("open_issues")
            if not isinstance(issues, list):
                issues = []
            if failure_line not in issues:
                issues.append(failure_line)
            task["open_issues"] = issues[-10:]
            retry_limit = int(task.get("retry_limit", 3) or 0)
            retry_count = int(task["retry_count"])
            if retry_count > retry_limit:
                ask = (
                    f"{task_id} 连续门禁失败 {retry_count} 次，超过 retry_limit={retry_limit}；"
                    "请给出新约束、缩小范围或决定放弃。"
                )
                handoff_rel, _ = self._write_handoff(
                    task,
                    "retry_exceeded",
                    ask,
                    evidence=[rel],
                    current_state=(
                        f"retry_count={retry_count}/{retry_limit}; latest_failure={failure_line}"
                    ),
                    options=["调整契约/范围后重新开始", "人工接管排查", "放弃任务"],
                )
                task["status"] = "blocked"
                task["handoff_note"] = ask
                self._write_task(task)
                self._update_state(
                    goal=contract_goal or self.read_state().get("goal", ""),
                    active_task=task_id,
                    current_stage="retry_limit exceeded — awaiting human",
                    gate_status="red",
                    blocked=True,
                    last_evidence=rel,
                    next_hint=f"读取 {handoff_rel} 后请人类裁决",
                )
            else:
                task["status"] = "in_progress"
                task["handoff"] = ""
                task["handoff_note"] = ""
                self._write_task(task)
                remaining = max(retry_limit - retry_count + 1, 0)
                self._update_state(
                    goal=contract_goal or self.read_state().get("goal", ""),
                    active_task=task_id,
                    current_stage="gate red — retry",
                    gate_status="red",
                    blocked=False,
                    last_evidence=rel,
                    next_hint=(
                        f"读取证据 {rel}：{failure_line}；修复后重试"
                        f"（再失败 {remaining} 次将触发 Handoff）"
                    ),
                )
        return {
            "passed": passed,
            "blocked": task.get("status") == "blocked",
            "handoff": handoff_rel,
            "task": task,
            "evidence": rel,
        }

    # -------------------------------------------------------------- handoff
    def _write_handoff(
        self,
        task: dict[str, Any],
        reason: str,
        ask: str,
        *,
        evidence: list[str] | None,
        current_state: str,
        options: list[str] | None,
    ) -> tuple[str, dict[str, Any]]:
        task_id = _check_task_id(str(task.get("task_id", "")))
        if reason not in HANDOFF_REASONS:
            raise HandoffError(f"非法 handoff reason：{reason!r}")
        if not ask.strip():
            raise HandoffError("handoff.ask 不能为空")
        evidence_list: list[str] = []
        for item in evidence or []:
            resolved, rel = self._evidence_path(item)
            if resolved.is_file() and rel not in evidence_list:
                evidence_list.append(rel)
        payload = {
            "task_id": task_id,
            "reason": reason,
            "evidence": evidence_list,
            "ask": ask.strip(),
            "current_state": current_state.strip(),
            "options": [str(x) for x in (options or ["人工接管", "放弃任务"])],
            "created_at": now_iso(),
        }
        path = self.handoff_path(task_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        task["status"] = "blocked"
        task["handoff"] = path.relative_to(self.root).as_posix()
        task["handoff_note"] = payload["ask"]
        return task["handoff"], payload

    @_locked_method
    def create_handoff(
        self,
        task_id: str,
        reason: str = "ambiguous",
        ask: str = "",
        *,
        evidence: list[str] | None = None,
        current_state: str = "",
        options: list[str] | None = None,
    ) -> dict[str, Any]:
        task = self.read_task(task_id)
        if not ask.strip():
            raise HandoffError("handoff.ask 不能为空")
        if evidence is None:
            last = task.get("last_gate")
            evidence = [last.get("evidence")] if isinstance(last, dict) and last.get("evidence") else []
        if not current_state:
            issues = task.get("open_issues") or []
            current_state = "; ".join(str(x) for x in issues[-3:]) or str(task.get("status", ""))
        rel, payload = self._write_handoff(
            task,
            reason,
            ask,
            evidence=evidence,
            current_state=current_state,
            options=options,
        )
        self._write_task(task)
        last_evidence = rel and (payload["evidence"][-1] if payload["evidence"] else "")
        self._update_state(
            active_task=task_id,
            current_stage=f"awaiting human ({reason})",
            blocked=True,
            gate_status="blocked",
            last_evidence=str(last_evidence or self.read_state().get("last_evidence", "")),
            next_hint=ask.strip(),
        )
        return {"ok": True, "handoff": rel, "data": payload, "task": task}

    def read_handoff(self, task_id: str) -> dict[str, Any]:
        path = self.handoff_path(task_id)
        if not path.is_file():
            raise HandoffError(f"handoff 不存在：{task_id}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise HandoffError(f"handoff JSON 损坏：{task_id}") from exc
        return {"ok": True, "handoff": path.relative_to(self.root).as_posix(), "data": data}

    # ----------------------------------------------------------------- facts
    @_locked_method
    def promote_fact(
        self, task_id: str, fact: str, evidence_path: str | Path, gate_exit: int = 0
    ) -> dict[str, Any]:
        """追加一条 FACTS；无门禁证据或非绿证据一律 fail-closed。"""

        _check_task_id(task_id)
        fact_text = " ".join(str(fact).splitlines()).strip()
        if not fact_text:
            raise FactRejected("fact 不能为空")
        try:
            gate_exit_int = int(gate_exit)
        except (TypeError, ValueError) as exc:
            raise FactRejected("gate_exit 必须是整数") from exc
        evidence, rel = self._load_gate_evidence(task_id, evidence_path)
        if evidence.get("passed") is not True or evidence.get("exit_code") != 0:
            raise FactRejected("只有 passed=true 且 exit_code=0 的门禁证据才能提升为事实")
        if gate_exit_int != 0 or evidence.get("exit_code") != gate_exit_int:
            raise FactRejected("gate_exit 与证据不一致（必须为 0）")
        # 引用真实性：合同要求引用时，事实里点名的路径必须真的存在（防伪造引用）。
        citations: dict[str, Any] = {"cited": [], "missing": [], "urls": [], "ok": True}
        contract: TaskContract | None = None
        try:
            contract = load_task_contract(self.root, task_id)
        except (ContractError, OSError):
            contract = None
        if contract is not None and contract.retrieval.require_citations:
            citations = claims.check_citations(self.root, fact_text)
            if citations["missing"]:
                raise FactRejected(
                    "事实里引用的路径不存在：{0}（require_citations=true 时引用必须真实）".format(
                        ", ".join(citations["missing"])
                    )
                )
        entry = {
            "task_id": task_id,
            "fact": fact_text,
            "evidence": rel,
            "gate_exit": 0,
            "ts": now_iso(),
            "citations": {
                "cited": [
                    str(item.get("path") or item.get("url") or "") for item in citations["cited"]
                ],
                "missing": list(citations["missing"]),
            },
        }
        self.facts_path.parent.mkdir(parents=True, exist_ok=True)
        needs_newline = False
        if self.facts_path.is_file() and self.facts_path.stat().st_size > 0:
            with self.facts_path.open("rb") as handle:
                handle.seek(-1, os.SEEK_END)
                needs_newline = handle.read(1) not in {b"\n", b"\r"}
        with self.facts_path.open("a", encoding="utf-8", newline="\n") as handle:
            if needs_newline:
                handle.write("\n")
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def read_facts(self) -> list[dict[str, Any]]:
        facts: list[dict[str, Any]] = []
        if not self.facts_path.is_file():
            return facts
        for line in self.facts_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                facts.append(entry)
        return facts


__all__ = [
    "Blackboard",
    "BoardError",
    "FactRejected",
    "HandoffError",
    "TaskNotFound",
    "now_iso",
]
