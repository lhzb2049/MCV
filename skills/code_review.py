"""code_review 技能：对仓库内的单个代码文件做只读静态检查。

安全边界：
- 只允许读取本仓库内的文本代码文件；
- 拒绝 memory/、.git/、node_modules/、.env、凭据文件；
- 只读，不写任何文件，不执行被检查的代码。

返回结构：
    {"ok": True, "path": ..., "lines": N, "bytes": ..., "functions": K,
     "mode": "read|scan|all", "findings": [{line, rule, severity, message, snippet}],
     "stats": {...}, "excerpt": "start..end 区间（默认前 60 行）", "range": {...}, "hint": "..."}

分页：默认只回前 60 行（省 token，但足够扫一眼）；要审查深处实现时传
`start`/`end`（1 基、含端点）按区间读取，单次上限 400 行。
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 200_000
MAX_FINDINGS = 500
DENY_PARTS = {"memory", ".git", "node_modules", "__pycache__", ".venv", "venv", ".tmp-dsh-docs"}
DENY_NAMES = {".env", ".credentials.yaml", "skill_registry.json"}
ALLOWED_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".md", ".json", ".yml", ".yaml", ".toml"}

RULES: list[tuple[str, re.Pattern[str], str, str]] = [
    ("long_line", re.compile(r".{121,}"), "low", "行长度超过 120 字符，建议拆分或提取常量"),
    ("todo", re.compile(r"\b(TODO|FIXME|HACK|XXX)\b"), "low", "存在 TODO/FIXME 等未完成标记"),
    ("eval_exec", re.compile(r"\b(eval|exec)\s*\("), "high", "动态执行代码，存在注入/逃逸风险"),
    ("console_log", re.compile(r"\bconsole\.log\s*\("), "low", "生产代码中保留 console.log 调试输出"),
    ("empty_catch", re.compile(r"catch\s*(?:\([^)]*\))?\s*\{\s*(?:/\*.*?\*/\s*)?\}"), "medium", "空 catch 会静默吞掉异常"),
    ("except_exception", re.compile(r"except\s+Exception(\s+as\s+\w+)?\s*:"), "medium", "过宽异常捕获，掩盖真实错误"),
    ("hardcoded_path", re.compile(r"[A-Za-z]:\\\\"), "low", "硬编码 Windows 绝对路径，建议配置化"),
    ("inner_html", re.compile(r"innerHTML\s*="), "high", "直接拼接 innerHTML，存在 XSS 风险"),
    ("shell_true", re.compile(r"shell\s*=\s*True"), "medium", "shell=True 拼接命令需谨慎"),
    ("bare_except", re.compile(r"^\s*except\s*:"), "medium", "裸 except 会吞掉 SystemExit/KeyboardInterrupt"),
    # ---- 安全规则（Phase 6：吸收 codex-security 的确定性检查项） ----
    (
        "hardcoded_secret",
        re.compile(
            r"(?i)(AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}|"
            r"(api[_-]?key|secret|token|passwd|password)\s*[:=]\s*['\"][^'\"]{8,}['\"])"
        ),
        "high",
        "疑似硬编码密钥/口令，应移入环境变量或凭据管理",
    ),
    (
        "private_key",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
        "high",
        "私钥内容不能进代码仓库",
    ),
    (
        "sql_string_build",
        re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE)\b[^\n]{0,120}(\+|%|\{|\bformat\s*\()"),
        "medium",
        "SQL 由字符串拼接/格式化构造，存在注入风险；用参数化查询",
    ),
    ("pickle_load", re.compile(r"\bpickle\.loads?\s*\("), "high", "pickle 反序列化不可信数据可执行任意代码"),
    (
        "yaml_unsafe_load",
        re.compile(r"\byaml\.load\s*\((?![^)]*Loader)"),
        "medium",
        "yaml.load 未指定 SafeLoader，可能构造任意对象",
    ),
    ("verify_disabled", re.compile(r"\bverify\s*=\s*False\b"), "high", "关闭 TLS 校验会暴露中间人风险"),
    ("weak_hash", re.compile(r"\bhashlib\.(md5|sha1)\s*\("), "low", "弱哈希，敏感场景应使用 sha256 及以上"),
    ("tempfile_mktemp", re.compile(r"\btempfile\.mktemp\s*\("), "medium", "mktemp 存在竞态，应使用 NamedTemporaryFile/mkdtemp"),
    ("debug_true", re.compile(r"\bdebug\s*=\s*True\b"), "low", "生产配置开启 debug 可能泄露堆栈"),
]


def _resolve(rel: str) -> Path:
    raw = (rel or "").strip().replace("\\", "/")
    if not raw:
        raise ValueError("必须提供文件路径")
    target = (ROOT / raw).resolve()
    if target != ROOT and ROOT not in target.parents:
        raise ValueError(f"路径越界：{raw}")
    parts = set(target.relative_to(ROOT).parts)
    if parts & DENY_PARTS:
        raise ValueError(f"拒绝读取受保护目录：{raw}")
    if target.name in DENY_NAMES:
        raise ValueError(f"拒绝读取敏感文件：{raw}")
    if target.suffix.lower() not in ALLOWED_SUFFIXES:
        raise ValueError(f"不支持的文件类型：{target.suffix}")
    if not target.is_file():
        raise ValueError(f"文件不存在：{raw}")
    if target.stat().st_size > MAX_BYTES:
        raise ValueError(f"文件过大（>{MAX_BYTES} bytes）：{raw}")
    return target


def _count_functions(text: str, suffix: str) -> int:
    if suffix == ".py":
        return len(re.findall(r"^\s*(?:async\s+)?def\s+\w+\s*\(", text, re.M))
    return len(re.findall(r"\bfunction\s+\w+\s*\(|\b(?:const|let|var)\s+\w+\s*=\s*(?:async\s*)?\(|\b\w+\s*\([^)]*\)\s*\{", text))


def _excerpt_range(params: dict, total: int, *, span: int = 60, cap: int = 400) -> tuple[int, int, bool]:
    """解析 start/end（1 基、含端点），返回 (start, end, capped)。

    默认只回前 60 行；显式区间最多 400 行，避免一次把大文件塞进上下文。
    """
    def _int(value, default: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    start = _int(params.get("start"), 1)
    if start < 1:
        start = 1
    end = _int(params.get("end"), 0)
    if end <= 0:
        end = start + span - 1
    end = min(end, total)
    if start > total:
        start = max(1, total - span + 1)
        end = total
    capped = end - start + 1 > cap
    if capped:
        end = start + cap - 1
    return start, max(start, end), capped


def run(params: dict | None = None) -> dict:
    params = params or {}
    mode = str(params.get("mode") or "all").lower()
    if mode not in {"read", "scan", "all"}:
        mode = "all"

    try:
        target = _resolve(str(params.get("path") or ""))
    except ValueError as exc:
        return {"ok": False, "error": "invalid_path", "detail": str(exc)}

    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"ok": False, "error": "read_failed", "detail": str(exc)}

    rel = target.relative_to(ROOT).as_posix()
    lines = text.splitlines()
    suffix = target.suffix.lower()

    findings: list[dict] = []
    findings_truncated = False
    if mode in {"scan", "all"}:
        for number, line in enumerate(lines, 1):
            for rule, pattern, severity, message in RULES:
                if not pattern.search(line):
                    continue
                if len(findings) >= MAX_FINDINGS:
                    findings_truncated = True
                    continue
                findings.append(
                    {
                        "line": number,
                        "rule": rule,
                        "severity": severity,
                        "message": message,
                        "snippet": line.strip()[:160],
                    }
                )

    severities = Counter(item["severity"] for item in findings)
    by_rule = Counter(item["rule"] for item in findings)
    stats = {
        "lines": len(lines),
        "bytes": len(text.encode("utf-8")),
        "functions": _count_functions(text, suffix),
        "long_lines": sum(1 for line in lines if len(line) > 120),
        "blank_lines": sum(1 for line in lines if not line.strip()),
        "findings": len(findings),
        "by_severity": dict(severities),
        "by_rule": dict(by_rule),
    }

    start, end, range_capped = _excerpt_range(params, len(lines))
    excerpt = "\n".join(f"{i:>4}| {line}" for i, line in enumerate(lines[start - 1 : end], start))
    hint = ""
    if start > 1 or end < len(lines):
        hint = (
            f"excerpt 只含第 {start}-{end} 行（共 {len(lines)} 行）；"
            f"需要更多请传 start/end 分页，单次最多 400 行"
        )
    return {
        "ok": True,
        "skill": "code_review",
        "path": rel,
        "mode": mode,
        "lines": len(lines),
        "bytes": stats["bytes"],
        "functions": stats["functions"],
        "findings": findings,
        "stats": stats,
        "findings_truncated": findings_truncated,
        "excerpt": excerpt,
        "range": {"start": start, "end": end, "total": len(lines), "capped": range_capped},
        "hint": hint,
        "read_only": True,
    }
