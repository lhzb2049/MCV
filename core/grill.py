"""规划前澄清（`--grill`，Phase 5+++）。

借鉴 grill-me 的交互协议（一次一问、2-4 个具体选项、能查就不问），但补齐它缺的
工程化部分：

1. **先列分支再排序**：按「影响 × 不确定性」排序，只问前 N 个高价值问题，不无限盘问；
2. **选项带代价**：每个选项一行代价，并标出推荐项，避免"逼选"；
3. **支持"不知道"**：`?` = 先调研/做实验，记为未决项而不是假装决定；
4. **答案即时落盘**：`memory/grill/<id>.json|md`，可跨会话 resume；
5. **非交互有兜底**：管道/CI 下按推荐项取默认值，并显式标注为「默认假设」，
   绝不静默替用户拍板。

澄清结束产出 `refined_task`（原始任务 + 已确认约束 + 默认假设 + 未决项），
交给规划器使用。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MAX_QUESTIONS = 5
# 宿主无法弹窗/用户跳过时，由桥传给 _parse 的哨兵值：按默认假设处理，而不是伪装成人工确认
SKIP_SENTINEL = "__skipped__"

Answerer = Callable[["GrillQuestion", int, int], str]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", (text or "").lower()).strip("-")
    return (value or "task")[:24]


def _short(text: str, limit: int = 24) -> str:
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= limit else text[:limit] + "…"


# --------------------------------------------------------------------------- 数据模型


@dataclass(frozen=True)
class GrillOption:
    label: str
    cost: str
    recommended: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"label": self.label, "cost": self.cost, "recommended": self.recommended}


@dataclass(frozen=True)
class GrillQuestion:
    id: str
    area: str
    question: str
    impact: int
    uncertainty: int
    options: tuple[GrillOption, ...]

    @property
    def priority(self) -> int:
        return self.impact * self.uncertainty

    @property
    def recommended(self) -> GrillOption:
        return next((o for o in self.options if o.recommended), self.options[0])

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "area": self.area,
            "question": self.question,
            "impact": self.impact,
            "uncertainty": self.uncertainty,
            "priority": self.priority,
            "options": [o.to_dict() for o in self.options],
        }


@dataclass
class GrillAnswer:
    question_id: str
    area: str
    question: str
    choice: str
    label: str
    cost: str
    source: str  # human | default | research
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "area": self.area,
            "question": self.question,
            "choice": self.choice,
            "label": self.label,
            "cost": self.cost,
            "source": self.source,
            "note": self.note,
        }


@dataclass
class GrillResult:
    session_id: str
    task: str
    questions: list[GrillQuestion]
    answers: list[GrillAnswer]
    assumptions: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    refined_task: str = ""
    markdown: str = ""
    json_path: str = ""
    md_path: str = ""
    interactive: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "task": self.task,
            "interactive": self.interactive,
            "questions": [q.to_dict() for q in self.questions],
            "answers": [a.to_dict() for a in self.answers],
            "assumptions": list(self.assumptions),
            "open_questions": list(self.open_questions),
            "refined_task": self.refined_task,
            "markdown": self.markdown,
            "json_path": self.json_path,
            "md_path": self.md_path,
        }


# --------------------------------------------------------------------------- 问题规划


def plan_questions(task: str, max_questions: int = DEFAULT_MAX_QUESTIONS) -> list[GrillQuestion]:
    """规则式决策树 v1：覆盖范围/验收/失败/交付，并按任务关键词追加数据源/权限/预算分支。

    刻意保持确定性（离线可测）。真实模型接入时替换本函数即可，接口不变。
    """

    task = (task or "").strip()
    snippet = _short(task)
    questions: list[GrillQuestion] = []

    questions.append(
        GrillQuestion(
            id="scope",
            area="范围",
            question=f"「{snippet}」做到什么边界？",
            impact=3,
            uncertainty=3,
            options=(
                GrillOption("只做最小闭环", "可能留下后续返工", recommended=True),
                GrillOption("连带相关链路一起做", "本轮耗时更长、面更大"),
                GrillOption("先调研再定范围", "本轮不产出代码，只出结论"),
            ),
        )
    )
    questions.append(
        GrillQuestion(
            id="acceptance",
            area="验收标准",
            question="什么算完成？",
            impact=3,
            uncertainty=3,
            options=(
                GrillOption("能跑通且现有用例全绿", "不覆盖边缘场景", recommended=True),
                GrillOption("再补端到端/真实数据验证", "更慢，但证据更硬"),
                GrillOption("达到可演示即可", "欠打磨，后续要补"),
            ),
        )
    )
    questions.append(
        GrillQuestion(
            id="failure",
            area="失败策略",
            question="中途失败怎么处理？",
            impact=2,
            uncertainty=2,
            options=(
                GrillOption("立即中止并如实报告", "需要人再发起一次", recommended=True),
                GrillOption("重试一次后降级继续", "可能掩盖根因"),
                GrillOption("记录失败点，继续其余步骤", "最终结果可能不完整"),
            ),
        )
    )
    questions.append(
        GrillQuestion(
            id="deliverable",
            area="交付形态",
            question="结果以什么形式交付？",
            impact=2,
            uncertainty=2,
            options=(
                GrillOption("直接答复 + 关键证据", "不落文件", recommended=True),
                GrillOption("写文件/文档", "多一次文件写入审批"),
                GrillOption("代码 + 测试 + 说明", "最完整，也最费时"),
            ),
        )
    )

    if any(k in task for k in ("数据", "搜索", "抓取", "网络", "学习", "github", "GitHub", "数据库", "sqlite")):
        questions.append(
            GrillQuestion(
                id="source",
                area="数据来源",
                question="数据从哪里来？",
                impact=3,
                uncertainty=2,
                options=(
                    GrillOption("用本地已有数据/快照", "可能过期", recommended=True),
                    GrillOption("现网抓取（需要网络）", "受网络与限流影响"),
                    GrillOption("先用离线样例跑通", "不代表真实分布"),
                ),
            )
        )

    if any(k in task for k in ("删除", "写入", "发送", "邮件", "gui", "GUI", "桌面", "执行", "安装", "改配置")):
        questions.append(
            GrillQuestion(
                id="permission",
                area="危险动作",
                question="涉及写/删/外发/执行时怎么审批？",
                impact=3,
                uncertainty=1,
                options=(
                    GrillOption("每一步都人工确认", "交互多，最安全", recommended=True),
                    GrillOption("本次会话全部批准", "快，但风险集中"),
                    GrillOption("一律拒绝，只做只读分析", "无法完成写操作"),
                ),
            )
        )

    if any(k in task for k in ("全量", "批量", "所有", "扫描整个", "重构")):
        questions.append(
            GrillQuestion(
                id="batch",
                area="执行规模",
                question="一次处理多少？",
                impact=2,
                uncertainty=2,
                options=(
                    GrillOption("先小样本验证再全量", "多一轮", recommended=True),
                    GrillOption("直接全量跑", "失败代价大"),
                    GrillOption("分片处理并记录进度", "实现更复杂"),
                ),
            )
        )

    # 影响 × 不确定性降序；并列时保持声明顺序（稳定排序）
    ordered = sorted(questions, key=lambda q: (-q.priority, questions.index(q)))
    limit = max(1, min(int(max_questions or DEFAULT_MAX_QUESTIONS), 12))
    return ordered[:limit]


# --------------------------------------------------------------------------- 会话


class GrillSession:
    """一次澄清会话：规划问题 → 逐题收集 → 落盘 → 生成精炼任务。"""

    def __init__(
        self,
        task: str = "",
        *,
        root: str | Path = ROOT,
        dir: str | Path | None = None,
        max_questions: int = DEFAULT_MAX_QUESTIONS,
        asker: Answerer | None = None,
        answers: list[str] | None = None,
        session: dict[str, Any] | None = None,
    ) -> None:
        self.root = Path(root)
        # dir 显式给出时优先（dsh_bridge 用它跟随 settings.paths.memory，避免写真实 memory/grill）
        self.dir = Path(dir) if dir else self.root / "memory" / "grill"
        self.asker = asker
        self.answers_input = list(answers or [])
        self.max_questions = int(max_questions or DEFAULT_MAX_QUESTIONS)

        if session:
            self.session_id = str(session.get("id") or "")
            self.task = str(session.get("task") or "")
            self.created_at = str(session.get("created_at") or _now())
            self.questions = [_question_from_dict(item) for item in session.get("questions") or []]
            self.answers = [_answer_from_dict(item) for item in session.get("answers") or []]
        else:
            self.task = (task or "").strip()
            if not self.task:
                raise ValueError("澄清任务不能为空")
            self.session_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{_slug(self.task)}"
            self.created_at = _now()
            self.questions = plan_questions(self.task, self.max_questions)
            self.answers = []

    # ---------------------------------------------------------------- 持久化
    @property
    def json_path(self) -> Path:
        return self.dir / f"{self.session_id}.json"

    @property
    def md_path(self) -> Path:
        return self.dir / f"{self.session_id}.md"

    @property
    def latest_path(self) -> Path:
        return self.dir / "latest.json"

    def _payload(self) -> dict[str, Any]:
        return {
            "id": self.session_id,
            "task": self.task,
            "created_at": self.created_at,
            "updated_at": _now(),
            "max_questions": self.max_questions,
            "questions": [q.to_dict() for q in self.questions],
            "answers": [a.to_dict() for a in self.answers],
        }

    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.json_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._payload(), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.json_path)
        self.md_path.write_text(self._markdown(), encoding="utf-8")
        self.latest_path.write_text(
            json.dumps({"id": self.session_id, "json": str(self.json_path), "md": str(self.md_path)},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def save(self) -> None:
        """只落盘、不答题（plan-only / 中断前存档）。"""
        self._save()

    @classmethod
    def load(cls, path: str | Path = "latest", *, root: str | Path = ROOT,
             dir: str | Path | None = None,
             asker: Answerer | None = None, answers: list[str] | None = None) -> "GrillSession":
        base = Path(root)
        grill_dir = Path(dir) if dir else base / "memory" / "grill"
        text = str(path or "")
        target: Path
        if text in ("latest", ""):
            pointer = grill_dir / "latest.json"
            if not pointer.exists():
                raise FileNotFoundError("没有可恢复的澄清会话（memory/grill/latest.json 不存在）")
            target = Path(json.loads(pointer.read_text(encoding="utf-8"))["json"])
        else:
            # 安全：只接受会话 id（`YYYYMMDD-HHMMSS-<slug>`），拒绝任意路径读取
            if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-z\u4e00-\u9fff-]+", text):
                raise ValueError(f"非法会话 id：{text!r}（只接受 memory/grill/ 下的会话 id 或 latest）")
            target = grill_dir / f"{text}.json"
            if not target.exists():
                raise FileNotFoundError(f"会话不存在：{text}")
        data = json.loads(target.read_text(encoding="utf-8"))
        return cls(root=root, dir=grill_dir, asker=asker, answers=answers, session=data)

    # ---------------------------------------------------------------- 收集答案
    @staticmethod
    def _parse(question: GrillQuestion, raw: str, *, interactive: bool) -> GrillAnswer:
        text = (raw or "").strip()
        if text == SKIP_SENTINEL:
            option = question.recommended
            return GrillAnswer(
                question_id=question.id,
                area=question.area,
                question=question.question,
                choice="skipped",
                label=option.label,
                cost=option.cost,
                source="default",
                note="宿主未获得回答（跳过/不可用），按推荐项记为默认假设",
            )
        if text in ("?", "？", "调研", "research"):
            default = question.recommended
            return GrillAnswer(
                question_id=question.id,
                area=question.area,
                question=question.question,
                choice="research",
                label="先调研再定",
                cost="本轮先不决定，按推荐项暂跑",
                source="research",
                note=f"暂按推荐项：{default.label}",
            )
        if text.isdigit():
            pos = int(text)
            if 1 <= pos <= len(question.options):
                option = question.options[pos - 1]
                return GrillAnswer(
                    question_id=question.id,
                    area=question.area,
                    question=question.question,
                    choice=str(pos),
                    label=option.label,
                    cost=option.cost,
                    source="human" if interactive or text else "default",
                )
        if not text:
            option = question.recommended
            return GrillAnswer(
                question_id=question.id,
                area=question.area,
                question=question.question,
                choice="recommended",
                label=option.label,
                cost=option.cost,
                source="human" if interactive else "default",
                note="" if interactive else "非交互环境，按推荐项记录为默认假设",
            )
        # 自定义文本
        return GrillAnswer(
            question_id=question.id,
            area=question.area,
            question=question.question,
            choice="custom",
            label=text[:200],
            cost="（用户自定义）",
            source="human",
        )

    # ---------------------------------------------------------------- 运行
    def run(self) -> GrillResult:
        answered = {a.question_id for a in self.answers}
        pending = [q for q in self.questions if q.id not in answered]
        for offset, question in enumerate(pending):
            raw: str | None = self.answers_input[offset] if offset < len(self.answers_input) else None
            from_asker = False
            if raw is None and self.asker is not None:
                raw = self.asker(question, offset + 1, len(pending))
                from_asker = True
            self.answers.append(self._parse(question, raw or "", interactive=from_asker))
            self._save()

        assumptions = [
            f"{a.area}：未回答，暂按「{a.label}」（默认假设）"
            for a in self.answers if a.source in ("default", "research")
        ]
        open_questions = [
            f"{a.area}：{a.question} → 待调研/实验确认"
            for a in self.answers if a.source == "research"
        ]
        refined = self._refined_task()
        markdown = self._markdown()
        self._save()

        return GrillResult(
            session_id=self.session_id,
            task=self.task,
            questions=self.questions,
            answers=self.answers,
            assumptions=assumptions,
            open_questions=open_questions,
            refined_task=refined,
            markdown=markdown,
            json_path=str(self.json_path),
            md_path=str(self.md_path),
            interactive=self.asker is not None,
        )

    # ---------------------------------------------------------------- 渲染
    def _refined_task(self) -> str:
        decided = [a for a in self.answers if a.source == "human"]
        defaults = [a for a in self.answers if a.source == "default"]
        research = [a for a in self.answers if a.source == "research"]
        lines = [self.task, "", "【Grill 已确认】"]
        if decided:
            lines.extend(f"- {a.area}：{a.label}（代价：{a.cost}）" for a in decided)
        else:
            lines.append("- （无人工确认项）")
        if defaults:
            lines.append("【默认假设】")
            lines.extend(f"- {a.area}：{a.label}（未回答，按推荐项）" for a in defaults)
        if research:
            lines.append("【未决/待调研】")
            lines.extend(f"- {a.area}：{a.question}" for a in research)
        return "\n".join(lines)

    def _markdown(self) -> str:
        by_id = {a.question_id: a for a in self.answers}
        lines = [
            f"# Grill 澄清：{self.task}",
            "",
            f"- 会话：`{self.session_id}`",
            f"- 时间：{self.created_at}",
            f"- 问题数：{len(self.questions)}（按 影响×不确定性 排序）",
            "",
            "## 决策",
            "",
            "| # | 分支 | 问题 | 选择 | 来源 |",
            "| --- | --- | --- | --- | --- |",
        ]
        for index, question in enumerate(self.questions, start=1):
            answer = by_id.get(question.id)
            if answer is None:
                lines.append(f"| {index} | {question.area} | {question.question} | （未回答） | - |")
                continue
            source = {"human": "人工确认", "default": "默认假设", "research": "待调研"}[answer.source]
            label = answer.label + (f"（代价：{answer.cost}）" if answer.cost else "")
            lines.append(f"| {index} | {answer.area} | {answer.question} | {label} | {source} |")

        defaults = [a for a in self.answers if a.source == "default"]
        research = [a for a in self.answers if a.source == "research"]
        if defaults:
            lines += ["", "## 默认假设（非交互/未回答）", ""]
            lines += [f"- {a.area}：{a.label}" for a in defaults]
        if research:
            lines += ["", "## 未决项（先调研再定）", ""]
            lines += [f"- {a.area}：{a.question}（暂按推荐项）" for a in research]
        lines += ["", "## 精炼后的任务", "", "```text", self._refined_task(), "```"]
        return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- 反序列化


def _question_from_dict(item: dict[str, Any]) -> GrillQuestion:
    return GrillQuestion(
        id=str(item.get("id") or ""),
        area=str(item.get("area") or ""),
        question=str(item.get("question") or ""),
        impact=int(item.get("impact") or 1),
        uncertainty=int(item.get("uncertainty") or 1),
        options=tuple(
            GrillOption(
                label=str(opt.get("label") or ""),
                cost=str(opt.get("cost") or ""),
                recommended=bool(opt.get("recommended")),
            )
            for opt in item.get("options") or []
        ),
    )


def _answer_from_dict(item: dict[str, Any]) -> GrillAnswer:
    return GrillAnswer(
        question_id=str(item.get("question_id") or ""),
        area=str(item.get("area") or ""),
        question=str(item.get("question") or ""),
        choice=str(item.get("choice") or ""),
        label=str(item.get("label") or ""),
        cost=str(item.get("cost") or ""),
        source=str(item.get("source") or "human"),
        note=str(item.get("note") or ""),
    )
