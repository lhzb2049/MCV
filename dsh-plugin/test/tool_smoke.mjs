/**
 * dsh 插件冒烟测试（不加载 dsh，直接驱动工具定义）：
 *   node dsh-plugin/test/tool_smoke.mjs
 *
 * 覆盖：apply 注册工具、execute 端到端调用 Python 桥、预算熔断、HITL 拒绝。
 */
import { randomUUID } from 'node:crypto'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { apply, __testResumeValidate } from '../index.js'

// 冒烟必须隔离：复制仓库代码到临时目录，避免污染真实经验库/交接/委派台账。
const repoDir = fileURLToPath(new URL('../../', import.meta.url))
const projectDir = fs.mkdtempSync(path.join(os.tmpdir(), 'moss-smoke-'))
for (const name of ['core', 'skills', 'config', 'agents', 'adapters']) {
  fs.cpSync(path.join(repoDir, name), path.join(projectDir, name), { recursive: true })
}
fs.mkdirSync(path.join(projectDir, 'memory'), { recursive: true })
fs.copyFileSync(path.join(repoDir, 'memory', 'README.md'), path.join(projectDir, 'memory', 'README.md'))
process.on('exit', () => {
  try {
    fs.rmSync(projectDir, { recursive: true, force: true })
  } catch {
    /* Windows 偶发占用忽略 */
  }
})

function makeCtx(services = {}) {
  const registered = []
  return {
    registered,
    tools: { register: (definition) => registered.push(definition) },
    get: (name) => services[name],
  }
}

function assert(condition, message) {
  if (!condition) {
    console.error(`FAIL: ${message}`)
    process.exit(1)
  }
  console.log(`PASS: ${message}`)
}

const ctx = makeCtx()
apply(ctx, { projectDir, provider: 'mock', hitl: 'deny', budgetTokens: 0 })
const tool = ctx.registered[0]
assert(tool && tool.name === 'moss', 'apply 注册了 moss 工具')
assert(typeof tool.execute === 'function', '工具带 execute')
assert(tool.output && typeof tool.output.render === 'function', '工具带 output.render')

const exec = { signal: new AbortController().signal, callId: 'smoke-1', agent: { id: 'smoke-agent' } }

const ok = await tool.execute({ task: `获取本地系统信息 ${Date.now()}` }, exec)
assert(ok.ok === true, '系统信息任务成功')
assert(typeof ok.summary === 'string' && ok.summary.length > 0, '返回摘要')
assert(Array.isArray(ok.trace) && ok.trace.length > 0, '返回执行轨迹')
assert(ok.stats.experience_id !== null, '任务写入经验库')

const uniqueTask = `获取本地系统信息 ${randomUUID()}`
const first = await tool.execute({ task: uniqueTask }, exec)
const bypass = await tool.execute({ task: uniqueTask }, exec)
assert(first.stats.bypass === false, '首次任务走常规 Planner')
assert(bypass.stats.bypass === true, '第二次相同任务走极速通道')
assert(String(bypass.summary).includes('极速通道'), '极速通道结果带来源说明')

const ctxBudget = makeCtx()
apply(ctxBudget, { projectDir, provider: 'mock', hitl: 'deny', budgetTokens: 5 })
let budgetRejected = false
try {
  await ctxBudget.registered[0].execute({ task: `获取本地系统信息 ${randomUUID()}` }, exec)
} catch (error) {
  budgetRejected = /budget_exceeded/.test(String(error.message))
}
assert(budgetRejected, '预算超限时抛异常交还控制权')

const ctxDeny = makeCtx()
apply(ctxDeny, { projectDir, provider: 'mock', hitl: 'ask', budgetTokens: 0 })
const denied = await ctxDeny.registered[0].execute({ task: '删除沙箱里的 demo.txt' }, exec)
assert(denied.ok === false, 'HITL 不可用时 fail-closed')
assert(denied.stats.hitl_denials >= 1, '记录 HITL 拒绝次数')

const ctxEco = makeCtx()
apply(ctxEco, { projectDir, provider: 'mock', hitl: 'deny', budgetTokens: 0 })
const pending = await ctxEco.registered[0].execute(
  { task: `帮我用 GUI 在文件管理器里找到 moss-smoke-${Date.now()}.pdf` },
  exec,
)
assert(pending.pending === true, 'GUI 任务返回挂起状态')
assert(pending.ecosystem_required === 'workbuddy', '挂起生态为 workbuddy')

const ctxDebate = makeCtx()
apply(ctxDebate, { projectDir, provider: 'mock', hitl: 'deny', budgetTokens: 0 })
const arbitration = await ctxDebate.registered[0].execute(
  { task: '审查 core/router.py：辩论它是否存在安全漏洞' },
  exec,
)
assert(arbitration.human_arbitration === true, '安全分歧触发人类裁决')
assert(arbitration.positions && /Worker/.test(arbitration.positions.worker), '返回双方核心论点')

const ctxLearn = makeCtx()
apply(ctxLearn, { projectDir, provider: 'mock', hitl: 'deny', budgetTokens: 0 })
const learning = await ctxLearn.registered[0].execute(
  { task: '学习 LLM agent memory', offline: true },
  exec,
)
assert(learning.pending === true, '学习任务返回挂起选择')
assert(learning.learning_selection?.candidates?.length === 5, '学习简报返回 5 个候选项目')

const ctxGrill = makeCtx()
apply(ctxGrill, { projectDir, provider: 'mock', hitl: 'deny', budgetTokens: 0 })
const grilled = await ctxGrill.registered[0].execute(
  { task: `获取本地系统信息 ${randomUUID()}`, grill: true, grill_answers: '1,2,1,1' },
  exec,
)
assert(grilled.ok === true, 'Grill 澄清后任务成功')
assert(grilled.grill && grilled.grill.questions.length >= 3, '返回澄清问题列表')
assert(String(grilled.grill.refined_task).includes('【Grill 已确认】'), '精炼任务包含已确认约束')
assert(grilled.trace.some((line) => line.startsWith('[澄清]')), '执行轨迹包含澄清摘要')

const ctxGrillPlan = makeCtx()
apply(ctxGrillPlan, { projectDir, provider: 'mock', hitl: 'deny', budgetTokens: 0 })
const grillTask = `获取本地系统信息 ${randomUUID()}`
const grillPlan = await ctxGrillPlan.registered[0].execute({ task: grillTask, grill: true }, exec)
assert(grillPlan.pending === true, 'grill 首次调用挂起等待用户回答')
assert(grillPlan.grill_plan && grillPlan.grill_plan.questions.length >= 3, '返回待确认问题')
assert(Boolean(grillPlan.grill_plan.session_id), '返回澄清会话 id')

const grillDone = await ctxGrillPlan.registered[0].execute(
  {
    task: grillTask,
    grill: true,
    grill_session: grillPlan.grill_plan.session_id,
    grill_answers: '1,2,1,1',
  },
  exec,
)
assert(grillDone.ok === true, '带答案继续后任务成功')
assert(grillDone.grill.answers.every((answer) => answer.source === 'human'), '答案记为人工确认')
assert(String(grillDone.grill.refined_task).includes('【Grill 已确认】'), '精炼任务包含已确认约束')

assert(
  JSON.stringify(tool.parameters.properties.hitl.enum) === JSON.stringify(['ask', 'deny']),
  'hitl=approve 不再对模型开放',
)

const ctxApprove = makeCtx()
apply(ctxApprove, { projectDir, provider: 'mock', hitl: 'deny', budgetTokens: 0 })
const escalated = await ctxApprove.registered[0].execute(
  { task: '删除沙箱里的 demo.txt', hitl: 'approve' },
  exec,
)
assert(escalated.ok === false, '模型传 hitl=approve 会被降级，不会自动批准')
assert(escalated.stats.hitl_denials >= 1, '降级后仍走审批并 fail-closed')

const ctxDelegate = makeCtx()
apply(ctxDelegate, { projectDir, provider: 'mock', hitl: 'deny', budgetTokens: 0 })
const delegatePlan = await ctxDelegate.registered[0].execute(
  { task: `审查 dsh-plugin/index.js ${randomUUID()}`, delegate: true },
  exec,
)
assert(delegatePlan.pending === true, 'delegate 首次调用挂起等待子 Agent')
assert(delegatePlan.subagent_plan && delegatePlan.subagent_plan.steps.length >= 1, '返回派生计划')
assert(Boolean(delegatePlan.subagent_plan.session_id), '返回派发会话 id')
assert(
  delegatePlan.subagent_plan.steps.every((step) => typeof step.system_constraints === 'string'),
  '每步注入沙箱/预算约束',
)

const delegateReports = delegatePlan.subagent_plan.steps.map((step) => ({
  id: step.id,
  status: 'ok',
  summary: `子 Agent 完成 ${step.id}`,
  data: { tokens: 12 },
  skills_used: [],
}))
const delegateDone = await ctxDelegate.registered[0].execute(
  {
    task: `审查 dsh-plugin/index.js ${randomUUID()}`,
    delegate: true,
    delegate_session: delegatePlan.subagent_plan.session_id,
    delegate_results: JSON.stringify(delegateReports),
  },
  exec,
)
assert(delegateDone.ok === true, '回收子 Agent 报告后任务成功')
assert(delegateDone.delegation && delegateDone.delegation.experience_id !== null, '审查通过后写入经验库')

const delegationsTool = ctxDelegate.registered.find((tool) => tool.name === 'moss_delegations')
assert(Boolean(delegationsTool), '注册 moss_delegations 工具')
const ledger = await delegationsTool.execute({ limit: 5 })
assert(ledger.ok === true, '读取委派台账')
assert(typeof ledger.count === 'number', '台账含 count')
assert(ledger.items.every((item) => typeof item.status === 'string'), '每条台账都有状态')

const humanTool = ctxDelegate.registered.find((tool) => tool.name === 'moss_human')
assert(Boolean(humanTool), '注册 moss_human 工具')
const humanList = await humanTool.execute({ action: 'list', session_id: delegatePlan.subagent_plan.session_id })
assert(humanList.ok === true, '列出 human_task')
assert(humanList.count === 0, '无人类步骤时 count=0')
assert(humanList.next && humanList.next.ready_to_complete === true, '列表返回下一步提示')
const humanBad = await humanTool.execute({
  action: 'reply',
  session_id: delegatePlan.subagent_plan.session_id,
  step_id: 'S1',
  text: 'task_complete: x',
})
assert(humanBad.ok === false, 'AI 步骤不能用人类回填通道')

const handoffTool = ctxDelegate.registered.find((tool) => tool.name === 'moss_handoff')
assert(Boolean(handoffTool), '注册 moss_handoff 工具')
const handoffWrite = await handoffTool.execute({ content: 'smoke：进度 / 下一步 / 卡点' })
assert(handoffWrite.ok === true, '写交接成功')
const handoffRead = await handoffTool.execute({})
assert(handoffRead.text.includes('smoke：'), '读回交接内容')
const handoffClear = await handoffTool.execute({ clear: true })
assert(handoffClear.ok === true, '清空交接')

assert(__testResumeValidate({ session_id: 'bad' }).error === 'bad_session', '拒绝非法会话 id')
assert(__testResumeValidate({ session_id: 'dlg-20261208-102758-961595', reports: '[]' }).error === 'bad_reports', '拒绝空报告')
assert(__testResumeValidate({ session_id: 'dlg-20261208-102758-961595', reports: 'not-json' }).error === 'bad_reports', '拒绝非法 JSON')
const resumeOk = __testResumeValidate({
  session_id: 'dlg-20261208-102758-961595',
  reports: [{ id: 'S1', status: 'ok', summary: 'done' }],
})
assert(resumeOk.sessionId === 'dlg-20261208-102758-961595', '合法续跑请求通过校验')
assert(resumeOk.reports.includes('S1'), '规范化 reports JSON')

fs.rmSync(path.join(projectDir, 'memory', 'grill'), { recursive: true, force: true })
console.log('\nall plugin smoke checks passed')
