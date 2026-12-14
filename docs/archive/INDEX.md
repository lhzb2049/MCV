# 任务归档索引

> 由 `AGENTS.md` §5 要求：每个任务收尾时在底部追加一行。只追加，不改写历史行。

| 日期 | 任务 | 状态 | 归档 |
| --- | --- | --- | --- |
| 2026-12-08 | 真实使用埋点 + 文档漂移检查 | 完成 | [2026-12-08-usage-telemetry-and-docs.md](2026-12-08-usage-telemetry-and-docs.md) |
| 2026-12-08 | 记忆去重/自动交接 + MisakaNet 可评估化 | 完成 | [2026-12-08-memory-and-misakanet.md](2026-12-08-memory-and-misakanet.md) |
| 2026-12-08 | 初始基线 + usage GC + 真实任务压测 | 完成 | [2026-12-08-daily-baseline-and-gc.md](2026-12-08-daily-baseline-and-gc.md) |
| 2026-12-08 | Agent Teams 混合流程 | 完成 | [2026-12-08-agent-team-hybrid.md](2026-12-08-agent-team-hybrid.md) |
| 2026-12-08 | WorkBuddy 评审整改（真实模型/副作用/计数） | 完成 | [2026-12-08-workbuddy-review-fixes.md](2026-12-08-workbuddy-review-fixes.md) |
| 2026-12-08 | verify 内容级隔离（WorkBuddy 协作） | 完成 | [2026-12-08-verify-isolation-content.md](2026-12-08-verify-isolation-content.md) |
| 2026-12-08 | token 性价比优化轮（真实复测） | 完成（部分结论未证实） | [2026-12-08-token-opt-round.md](2026-12-08-token-opt-round.md) |
| 2026-12-08 | Phase 8：HITL 认知摩擦 / 人类任务派发 / 反向教学 | 完成（CLI 接入待做） | [2026-12-08-phase8-hitl-cognitive.md](2026-12-08-phase8-hitl-cognitive.md) |
| 2026-12-08 | 整合为 moss-collab skill（复杂协作 / 日常检索） | 完成 | [2026-12-08-moss-collab-skill.md](2026-12-08-moss-collab-skill.md) |
| 2026-12-08 | human_task 全链路（planner→桥→moss_human） | 完成 | [2026-12-08-human-task-chain.md](2026-12-08-human-task-chain.md) |
| 2026-12-09 | Phase 9：证据门控 + PTC 试点 | 完成（PTC 未接主链路） | [2026-12-09-phase9-evidence-gate-ptc.md](2026-12-09-phase9-evidence-gate-ptc.md) |
| 2026-12-10 | 修复 %TEMP% 运行沙箱泄漏（BUG-2026-12-10-01） | 完成 | [2026-12-10-temp-sandbox-leak-fix.md](2026-12-10-temp-sandbox-leak-fix.md) |
| 2026-12-10 | 整合 WorkBuddy Phase 9（断言闸门 / PTC 只读桥）到 main | 完成（PTC 未接主链路） | [2026-12-10-phase9-merge.md](2026-12-10-phase9-merge.md) |
| 2026-12-10 | 试装评估 sugar（队列/证据链/看板） | 完成（DSH 插件未激活） | [2026-12-10-sugar-eval.md](2026-12-10-sugar-eval.md) |
| 2026-12-10 | 哥德巴赫工作台路线验证（选题/认领/预检/交还） | 完成（未装 Lean、未提交证明） | [2026-12-10-goldbach-route-validation.md](2026-12-10-goldbach-route-validation.md) |
| 2026-12-10 | 体系效果对照 Phase 1（A/B 三任务）+ MOSS 终态缺陷修复 | 完成（未重跑真实 B 臂） | [2026-12-10-moss-effect-phase1.md](2026-12-10-moss-effect-phase1.md) |
| 2026-12-11 | 哥德巴赫工作台：装 Lean 工具链 + FLT 题实测 + 「r32-a0 蕴含哥德巴赫」形式化证明 | 完成（未提交平台任务） | [2026-12-11-goldbach-task-selection.md](2026-12-11-goldbach-task-selection.md) |
| 2026-12-11 | 哥德巴赫研究台压测（goldbach_desk 技能 + HITL 规则 + 4 轮真实选题） | 完成（未真实提交） | [2026-12-11-goldbach-moss-stress.md](2026-12-11-goldbach-moss-stress.md) |
| 2026-12-11 | 真模型压测：MOSS 四次运行全不通过（字段缺陷已修 / 辩论必升裁决未修） | 完成（0 通过，缺陷 3 待裁决） | [2026-12-11-goldbach-real-model-stress.md](2026-12-11-goldbach-real-model-stress.md) |
| 2026-12-11 | 辩论永不收敛的修复（疑问不算安全结论 / 停滞比上一轮 / 认错未修复判 fail / tool_turns 3→6） | 完成（3 次真模型复测，仍 0 通过但不再误升裁决） | [2026-12-11-goldbach-debate-fix.md](2026-12-11-goldbach-debate-fix.md) |
| 2026-12-11 | 端到端验收探针：三条可判定用例，**首次真正跑通**（P1/P2 pass，N1 拦住假数字） | 完成（3 例全部符合预期） | [2026-12-11-moss-acceptance-probe.md](2026-12-11-moss-acceptance-probe.md) |
| 2026-12-11 | 研究台真实尝试：CLI 更新 → 选题 → prepare → report(lease 25459) → 停在开放猜想 | 完成（流程全通，命题无解） | [2026-12-11-goldbach-real-attempt.md](2026-12-11-goldbach-real-attempt.md) |
| 2026-12-11 | 三路 agent 交叉复核 123 道（cut 42 / 代数环 15 / brief 空 66）：**0 可做**，附 Lean 级证据与 2 条疑似假题 | 完成（0/123） | [2026-12-11-goldbach-three-way-audit.md](2026-12-11-goldbach-three-way-audit.md) |
| 2026-12-11 | 追查两道疑似假题（证伪路线）：deconvolution 疑似假但不可证伪 / fermat-kernel 被推翻（依赖哥德巴赫） | 完成（两条路线均关闭） | [2026-12-11-goldbach-false-task-hunt.md](2026-12-11-goldbach-false-task-hunt.md) |
| 2026-12-11 | polylog-prime-window-majority 攻关：证通换序/覆盖数/θ下界/均值归约，两条路线均否于 large sieve（Mathlib 无）；黑板 dlg-20261211-130004 | 完成（结构全通，缺基础设施） | [2026-12-11-goldbach-polylog-attempt.md](2026-12-11-goldbach-polylog-attempt.md) |
| 2026-12-11 | Large Sieve 基础设施：L1 正交 / L2 Parseval / Farey 分离 / 几何级数界 四块落地（全部 #print axioms 仅三条标准公理）；A、C 已闭合只缺 B | 完成（4 块，剩 L3~L6） | [2026-12-11-goldbach-largesieve-infra.md](2026-12-11-goldbach-largesieve-infra.md) |
| 2026-12-11 | (b2) 核心积分 `∫₀¹e(kt)dt=δ_{k0}` 证通（零 error 零 warning）；确认 (b) 路线无根本障碍，主定理剩 150–250 行 | 完成（基础通，主定理未写） | [2026-12-11-goldbach-b2-core-integral.md](2026-12-11-goldbach-b2-core-integral.md) |
| 2026-12-12 | polylog 短窗题收口：b1 右锚定接线 / 闸门 0（δ=1、闭式 Vc）/ 平台资产盘点（53k .lean，发现已有解析数论库）/ B 判决不可证（纯筛 ≤1.5%，需 15%）/ release + 发诊断 | 完成（题已交回） | [2026-12-12-goldbach-polylog-close.md](2026-12-12-goldbach-polylog-close.md) |
| 2026-12-12 | 技能治理：否决登记 + 技能自检 + 子代理首行规则 | 完成（AGENTS 指针待补） | [2026-12-12-skill-governance.md](2026-12-12-skill-governance.md) |
| 2026-12-14 | 协作拓扑改造：Owner/Lead/Sub-lead/Eye（可被拉取） | 完成（技能与记忆后置） | [2026-12-14-collab-topology.md](2026-12-14-collab-topology.md) |
| 2026-12-14 | Eye 记忆与经验摘要 + 仓库差异检查 | 完成（Eye 会话未实跑） | [2026-12-14-eye-memory-digest.md](2026-12-14-eye-memory-digest.md) |
| 2026-12-14 | 本地分支与技能检查 + 审计提示词 | 完成 | [2026-12-14-branch-skill-audit.md](2026-12-14-branch-skill-audit.md) |
| 2026-12-14 | 流程简化（AGENTS/技能/拓扑瘦身）+ 陈旧分支清理 | 完成 | [2026-12-14-process-simplify.md](2026-12-14-process-simplify.md) |
| 2026-12-14 | 体检修复：测试不再写真实 memory/，隔离自检改全量 | 完成（F2 未做） | [2026-12-14-checkup-fix-isolation.md](2026-12-14-checkup-fix-isolation.md) |
| 2026-12-14 | 修复 CI：cp1252 控制台下中文输出 UnicodeEncodeError | 完成（待 Actions 验证） | [2026-12-14-ci-cp1252-fix.md](2026-12-14-ci-cp1252-fix.md) |
| 2026-12-14 | 清理测试垃圾（台账 1286→5、经验库 58→9）+ 有用记忆快照入私有仓库 | 完成 | [2026-12-14-cleanup-sync.md](2026-12-14-cleanup-sync.md) |
| 2026-12-14 | 会话挖掘：110 个会话 → 13 条教训下沉到 misakanet 快照（非记忆，非 SQLite） | 完成 | [2026-12-14-session-mining.md](2026-12-14-session-mining.md) |
