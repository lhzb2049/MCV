"""MOSS-Lite：本地多智能体协作框架（主从架构 / 按需加载 / 人在回路 / 记忆沉淀）。

模块一览：
- orchestrator.Orchestrator   主脑：拆解任务、生成 Worker、汇总汇报
- message_bus.MessageBus      通信总线：调用模型、解析 JSON、处理 [Load_Skill: xxx]
- skill_registry.SkillRegistry 技能目录：两级加载（目录摘要 + 详情包）
- hitl.HITLInterceptor        人在回路：高危操作拦截与审批
- executor.SkillExecutor      技能执行器（执行前过 HITL 闸门）
- memory.MemoryStore          经验库 + summarize_context 上下文压缩
- router.ModelRouter          异构模型池调度（HR 机制）
"""

__version__ = "0.1.0"
