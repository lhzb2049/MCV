"""技能模块包。

约定：每个技能模块暴露一个 `run(params: dict) -> dict` 入口，
返回 `{"ok": bool, ...}`；出错时返回 `{"ok": False, "error": "..."}`，
不要向外抛异常（Executor 会兜底，但结构化返回更利于 Agent 消费）。
"""

__all__ = ["system_info", "file_ops", "http_fetch", "send_email"]
