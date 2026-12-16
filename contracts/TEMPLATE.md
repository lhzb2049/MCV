# Task Contract

- task_id: T-XXX
- goal: <一句话目标>
- deliverable: <产物路径/摘要要求>
- write_scope: <可改路径 glob，逗号分隔>
- read_scope: <可选只读依赖>
- gate_cmd: <确定性命令；退出码 0 才算通过>
- gate_timeout_sec: 300
- retry_limit: 3
- trigger_explicit: <若涉及 GUI/CUA/联网搜索，必须显式声明触发>
- constraints: <禁改路径/禁操作/正式书面约束>
- risk_notes: <不可逆/高危操作；交宿主原生审批>
- context_refs: <可选 INDEX/lessons 关键词>
- retrieval:
  - allow_external: false
  - allowed_sources: docs, web
  - require_citations: true
  - max_retrieval_rounds: 3

## 完成回执要求
只返回最小 JSON：
{"status":"done|failed|need_human","artifact":"...","gate_exit":0,"evidence":"...","note":""}
