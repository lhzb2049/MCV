"""PTC 试点：只读技能的程序化调用桥（Programmatic Tool Calling）。

为什么只做只读：PTC 的形态是「一段代码里可能调 N 次工具」。若把写操作放进来，
HITL 的审批粒度会从「每次调用」退化成「整段代码」——审批时看不到代码里会循环
多少次 delete，等于绕过 HITL。所以本模块只放行只读技能，写操作仍走老链路逐次审批。

实现（零依赖，标准库）：
- 子进程里跑模型写的代码，注入一个 `tools` 代理对象；
- `tools.xxx(**params)` 通过**管道**把调用发给父进程，父进程执行技能后把结果写回；
- 中间结果留在子进程内存，**不进模型上下文**——只有最终 stdout 返回给模型；
- 超时、异常、越权（白名单外技能）都在父进程侧判定，子进程无法绕过。

与 Anthropic 官方 PTC 的差别：官方用容器 + `allowed_callers`，本模块用
subprocess + 管道自建，因此 DeepSeek 等任意 provider 都能用，且不破零依赖。
代价是隔离强度弱于容器（子进程能读写工作区），所以只允许只读技能进这条通道。
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

#: 允许进 PTC 通道的只读技能白名单。
#: 入选标准：只读 + 结果体积大/需要聚合（扇出型），正是 PTC 受益的形态。
READONLY_SKILLS = frozenset(
    {
        "disk_audit",  # 扫全盘 → 大量条目 → 只需统计/Top-N
        "dependency_audit",  # 多文件扫描后聚合
        "ecosystem_manifest",  # 130KB+ 结果，只需摘要
        "system_info",  # 本机指标
        "code_review",  # 静态审查
    }
)

#: 单次 PTC 执行的调用上限，防止模型写死循环把预算烧光
MAX_CALLS = 50

#: 子进程侧注入的 runner 模板。tools 是代理对象，调用走管道。
_RUNNER = '''
import json, sys, types

_in = sys.stdin
_out = sys.stdout


def _emit(obj):
    _out.write(json.dumps(obj, ensure_ascii=False) + "\\n")
    _out.flush()


class _Tools:
    """把 tools.xxx(**params) 转成管道请求；父进程执行后把结果写回。"""

    def __getattr__(self, name):
        def call(**params):
            _emit({"kind": "call", "skill": name, "params": params})
            line = _in.readline()
            if not line:
                raise RuntimeError(f"技能 {name} 调用失败：桥已关闭")
            reply = json.loads(line)
            if reply.get("kind") == "error":
                raise RuntimeError(reply.get("message") or "技能调用失败")
            return reply.get("result")

        return call


tools = _Tools()

# 模型天然会写 `from tools import disk_audit`（agentd 也是这个约定），
# 只支持属性访问会让大半生成代码直接 ModuleNotFoundError。这里注册一个
# 假模块，让 import 形式与 tools.xxx() 形式都可用。
_module = types.ModuleType("tools")
for _name in __ALLOWLIST__:
    setattr(_module, _name, getattr(tools, _name))
sys.modules["tools"] = _module


def print(*args, **kwargs):
    """print 的内容作为最终结果回给模型（这是唯一进上下文的部分）。"""
    _emit({"kind": "stdout", "text": " ".join(str(a) for a in args)})


_emit({"kind": "ready"})
exec(compile(__CODE__, "<ptc>", "exec"), {"tools": tools, "print": print})
_emit({"kind": "done"})
'''


class PtcError(RuntimeError):
    """PTC 执行失败（越权、超时、桥异常）。"""


class PtcBridge:
    """只读技能的程序化调用桥。"""

    def __init__(
        self,
        execute_skill: Callable[[dict[str, Any]], dict[str, Any]],
        *,
        allowlist: frozenset[str] = READONLY_SKILLS,
        timeout: float = 30.0,
        max_calls: int = MAX_CALLS,
    ) -> None:
        self._execute = execute_skill
        self.allowlist = allowlist
        self.timeout = timeout
        self.max_calls = max_calls
        #: 本次执行的实际调用记录（供审计与测试断言）
        self.calls: list[dict[str, Any]] = []

    def run(self, code: str, *, cwd: str | Path | None = None) -> dict[str, Any]:
        """跑一段能调 tools 的代码，返回最终 stdout。

        中间结果留在子进程，不回传给模型——这是 PTC 省 token 的核心。
        """

        self.calls = []
        runner = _RUNNER.replace(
            "__ALLOWLIST__", json.dumps(sorted(self.allowlist), ensure_ascii=False)
        ).replace("__CODE__", json.dumps(code, ensure_ascii=False))
        env = dict(os.environ)
        # MisakaNet 教训：两端钉死 UTF-8，否则中文输出会假阴性
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"

        proc = subprocess.Popen(
            [sys.executable, "-u", "-c", runner],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(cwd) if cwd else None,
            env=env,
        )
        assert proc.stdin and proc.stdout and proc.stderr
        stdout_parts: list[str] = []
        deadline = time.monotonic() + self.timeout
        try:
            # readline() 会阻塞到子进程输出或关闭管道——长 sleep / 死循环时它不会自己
            # 醒来。所以用后台线程读，主线程只管 deadline，才能真正按时中断。
            lines: "queue.Queue[str | None]" = queue.Queue()

            def _pump() -> None:
                try:
                    for line in proc.stdout:  # type: ignore[union-attr]
                        lines.put(line)
                finally:
                    lines.put(None)

            pump = threading.Thread(target=_pump, daemon=True)
            pump.start()

            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise PtcError(f"PTC 执行超时（{self.timeout}s）")
                try:
                    line = lines.get(timeout=min(remaining, 0.5))
                except queue.Empty:
                    if proc.poll() is not None and lines.empty():
                        break
                    continue
                if line is None:
                    break
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = msg.get("kind")
                if kind == "stdout":
                    stdout_parts.append(str(msg.get("text") or ""))
                elif kind == "done":
                    break
                elif kind == "call":
                    reply = self._handle_call(msg)
                    try:
                        proc.stdin.write(json.dumps(reply, ensure_ascii=False) + "\n")
                        proc.stdin.flush()
                    except (BrokenPipeError, ValueError):
                        break
            proc.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            raise PtcError(f"PTC 执行超时（{self.timeout}s）") from exc
        except PtcError:
            proc.kill()
            raise
        finally:
            if proc.poll() is None:
                proc.kill()

        # 必须在读取完 stderr 之后再关管道，否则 read() 会失败
        try:
            stderr = (proc.stderr.read() if proc.stderr else "")[:2000]
        except Exception:
            stderr = ""
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass

        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": "\n".join(stdout_parts)[:8000],
            "stderr": stderr,
            "calls": list(self.calls),
            "call_count": len(self.calls),
        }

    def _handle_call(self, msg: dict[str, Any]) -> dict[str, Any]:
        """父进程侧执行一次技能调用。越权与超限都在这里拦。"""

        skill = str(msg.get("skill") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        if skill not in self.allowlist:
            return {
                "kind": "error",
                "message": (
                    f"技能 {skill!r} 不在 PTC 只读白名单内（{'、'.join(sorted(self.allowlist))}）；"
                    "写操作必须走逐次 HITL 审批，不能进代码块"
                ),
            }
        if len(self.calls) >= self.max_calls:
            return {"kind": "error", "message": f"调用次数超过上限 {self.max_calls}"}

        try:
            result = self._execute({"skill": skill, "params": params})
        except Exception as exc:  # 技能异常不能炸掉整个桥
            self.calls.append({"skill": skill, "params": params, "ok": False})
            return {"kind": "error", "message": f"技能 {skill} 执行异常：{exc}"}

        self.calls.append({"skill": skill, "params": params, "ok": bool(result.get("ok"))})
        return {"kind": "result", "result": result}
