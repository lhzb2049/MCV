/**
 * MOSS-Lite —— 把本地多智能体引擎暴露为 dsh 的原生工具 `moss`。
 *
 * 设计要点：
 * - 不引入任何第三方依赖，也不 import @deepseek-ai/*（宿主可能不在解析路径上）；
 * - 工具定义直接使用 dsh 的 ToolDefinition 形状（name/description/parameters/output/execute）；
 * - 执行时启动 `python -m core.dsh_bridge`，按 JSONL 事件流式转发执行过程；
 * - 高危操作（HITL）通过 dsh 的 approval 服务请求人类批准，拒绝或不可用时 fail-closed。
 */
import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { readFile, writeFile, unlink } from 'node:fs/promises'

export const name = 'moss-lite'

/** 只依赖 tools；approval 通过 ctx.get('approval') 可选获取。 */
export const inject = ['tools']

const PLUGIN_DIR = dirname(fileURLToPath(import.meta.url))
const DEFAULT_PROJECT_DIR = resolve(PLUGIN_DIR, '..')

const DEFAULTS = {
  projectDir: '',
  python: '',
  provider: 'mock',
  budgetTokens: 120000,
  hitl: 'ask',
  hostProvider: '',
  hostModel: '',
  timeoutMs: 600000,
  maxRecords: 100,
}

const MAX_TRACE = 60
const MAX_STDERR = 4000

function resolveConfig(config) {
  const merged = { ...DEFAULTS, ...(config || {}) }
  return {
    ...merged,
    projectDir: merged.projectDir ? resolve(String(merged.projectDir)) : DEFAULT_PROJECT_DIR,
    python: String(merged.python || process.env.MOSS_PYTHON || 'python'),
  }
}

/** 把一条结构化事件翻译成一行人类可读的进度。 */
function humanLine(event) {
  switch (event.type) {
    case 'plan': {
      const steps = Array.isArray(event.steps) ? event.steps : []
      return `[计划] ${event.goal || ''}（${steps.length} 步）\n${
        steps.map(step => `  · ${step.id} ${step.title}（复杂度 ${step.complexity}）`).join('\n')
      }`
    }
    case 'step_start':
      return `[步骤] ${event.id} ${event.title}`
    case 'skill':
      return `[技能] ${event.skill || '?'} → ${event.ok ? 'ok' : event.error || 'failed'}`
    case 'meta':
      return `[Meta] ${event.skill || '?'} 批准=${event.approved} 注册=${event.registered}（${event.reason || ''}）`
    case 'step':
      return `[完成] ${event.id} ${event.status}：${event.summary || ''}`
    case 'memory':
      return `[记忆] 已写入经验库 id=${event.id}`
    case 'review':
      return `[审查] ${event.verdict}${event.issues?.length ? `，问题 ${event.issues.length} 条` : ''}`
    case 'recon': {
      const skills = Array.isArray(event.skills) ? event.skills : []
      const memory = Array.isArray(event.memory) ? event.memory : []
      const knowledge = Array.isArray(event.knowledge) ? event.knowledge : []
      return `[情报] 可复用技能 ${skills.length} / 历史经验 ${memory.length} / 已知教训 ${knowledge.length}`
        + (skills.length ? `：${skills.join('、')}` : '')
    }
    case 'inspection':
      return `[巡检] ${event.title || ''} → ${event.suggestion || ''}`
    case 'ecosystem_required':
      return `[挂起] 需要 ${event.ecosystem_required} 接管：${event.reason || ''}`
    case 'bypass':
      return `[极速通道] 命中经验 #${event.experience_id}（相似度 ${Math.round((event.similarity || 0) * 100)}%）`
    case 'workbuddy':
      return `[WorkBuddy] ${event.action} ${event.ok ? 'ok' : 'failed'}${event.simulated ? '（mock 模拟）' : '（物理操作）'}`
    case 'debate_round':
      return `[辩论 ${event.round}/${event.max_rounds}]\n  Worker：${event.worker}\n  Critic：${event.critic} → ${event.verdict}`
    case 'human_arbitration':
      return `[裁决] 需要人类裁定：${event.question || ''}`
    case 'learning_brief':
      return `[学习] ${event.keyword}（来源：${event.source}${event.simulated ? '，离线模拟' : ''}）\n${event.markdown || ''}`
    case 'learning_absorbed':
      return `[学习] 已吸收 ${event.result?.project} → 技能 ${event.result?.skill}（注册=${event.result?.registered}）`
    case 'grill': {
      const questions = Array.isArray(event.questions) ? event.questions : []
      const assumptions = Array.isArray(event.assumptions) ? event.assumptions : []
      const open = Array.isArray(event.open_questions) ? event.open_questions : []
      return `[澄清] ${questions.length} 个问题，${assumptions.length} 个默认假设${open.length ? `，${open.length} 项待调研` : ''}（会话 ${event.session_id || '?'}）`
    }
    default:
      return ''
  }
}

function renderResult(value) {
  const lines = [`MOSS-Lite：${value.summary || '(无结论)'}`]
  if (value.pending) {
    if (value.grill_plan) {
      lines.push('状态：等待用户回答澄清问题（用 ask_user_question 逐题询问，再带 grill_answers + grill_session 续跑）')
    } else {
      lines.push(`状态：已挂起，等待 ${value.ecosystem_required || (value.human_arbitration ? '人类裁决' : '外部生态')} 接管`)
    }
  }
  if (value.grill_plan) {
    const questions = Array.isArray(value.grill_plan.questions) ? value.grill_plan.questions : []
    lines.push('', `澄清会话：${value.grill_plan.session_id}`)
    questions.forEach((item, index) => {
      const options = (item.options || []).map((option, pos) =>
        `  ${pos + 1}) ${option.label}${option.recommended ? ' ★推荐' : ''}（代价：${option.cost}）`).join('\n')
      lines.push('', `[${index + 1}/${questions.length}] ${item.area}：${item.question}`, options)
    })
  }
  if (value.human_arbitration && value.positions) {
    lines.push(`Worker 论点：${value.positions.worker || ''}`)
    lines.push(`Critic 论点：${value.positions.critic || ''}`)
  }
  if (value.learning_selection) {
    lines.push('', '学习简报：', String(value.learning_selection.markdown || '').slice(0, 2000))
  }
  if (value.subagent_plan) {
    lines.push('', `派生会话：${value.subagent_plan.session_id}`)
    for (const [index, step] of (value.subagent_plan.steps || []).entries()) {
      lines.push('', `[${index + 1}] ${step.id} ${step.title}（model=${step.model}, 预算=${step.budget_tokens}）`)
      lines.push(`  ${step.instruction}`)
    }
    lines.push('', '子 Agent 完成后，用 delegate_session + delegate_results(JSON 数组) 再次调用 moss。')
  }
  if (Array.isArray(value.trace) && value.trace.length > 0) {
    lines.push('', '执行过程：', ...value.trace.slice(-20))
  }
  const usage = value.stats?.usage || {}
  if (usage.total_tokens) {
    lines.push('', `token: prompt=${usage.prompt_tokens} completion=${usage.completion_tokens} cache_hit=${usage.prompt_cache_hit_tokens}（${usage.cache_hit_rate}）`)
  }
  const budget = value.stats?.budget || {}
  if (budget.enabled) lines.push(`预算: ${budget.total_tokens}/${budget.limit}`)
  if (value.stats?.experience_id) lines.push(`经验库: id=${value.stats.experience_id}`)
  if (value.error) lines.push('', `error: ${value.error}`)
  return [{ type: 'text', text: lines.join('\n') }]
}

/** 把一次 MOSS 模型调用转发给宿主 llm 服务（复用会话的真实 DeepSeek，token 由宿主 usage 提供）。 */
async function runHostLLM(llm, cfg, event, exec, defaultModel) {
  if (!llm || typeof llm.stream !== 'function') return { ok: false, error: 'llm-unavailable' }
  let providers = []
  try {
    providers = typeof llm.listProviders === 'function' ? await llm.listProviders() : []
  } catch {
    providers = []
  }
  let sessionProvider = ''
  let sessionModel = ''
  try {
    const selection = typeof defaultModel?.currentSelection === 'function'
      ? await defaultModel.currentSelection()
      : null
    sessionProvider = String(selection?.provider || '')
    sessionModel = String(selection?.model || '')
  } catch {
    /* 默认模型服务不可用则回退配置 */
  }
  const preferred = String(cfg.hostProvider || '').trim() || sessionProvider
  const found = providers.find((item) => item.id === preferred)
    || providers.find((item) => /deepseek/i.test(item.id))
    || providers[0]
  const provider = found ? found.id : preferred
  if (!provider) return { ok: false, error: 'no-llm-provider' }

  let modelIds = []
  try {
    modelIds = (await llm.listModels(provider)).map((item) => item.id)
  } catch {
    modelIds = []
  }
  const configured = String(cfg.hostModel || '').trim() || sessionModel
  const model = modelIds.includes(configured)
    ? configured
    : (modelIds.includes(event.model) ? event.model : (modelIds[0] || configured || event.model))

  const rawMessages = Array.isArray(event.messages) ? event.messages : []
  const systemText = rawMessages
    .filter((message) => message.role === 'system')
    .map((message) => String(message.content || ''))
    .join('\n\n')
  // 宿主 RequestMessage 对 assistant/tool 要求 source/metadata；v1 统一压成 user 文本，
  // 内容不丢，避免 replayState 元数据缺失导致宿主侧异常。
  const messages = rawMessages
    .filter((message) => message.role !== 'system')
    .map((message) => ({
      role: 'user',
      content: String(message.content || ''),
      label: message.role,
    }))

  const collect = async (requestMessages) => {
    let text = ''
    let usage = null
    let failure = ''
    for await (const chunk of llm.stream({
      provider,
      model,
      messages: requestMessages,
      ...(systemText ? { system: systemText } : {}),
      maxTokens: event.max_tokens,
      temperature: event.temperature,
      signal: exec.signal,
    })) {
      if (chunk.type === 'text-delta') text += chunk.text || ''
      else if (chunk.type === 'usage') usage = chunk.usage
      else if (chunk.type === 'finish' && chunk.reason && chunk.reason.kind === 'error') {
        failure = chunk.reason.failure?.message || 'stream-error'
      }
    }
    return { text, usage, failure }
  }

  try {
    // 宿主请求消息的 content 以 text block 数组表达
    const result = await collect(messages.map((message) => ({
      role: message.role,
      content: [{ type: 'text', text: message.content }],
    })))
    if (result.failure) return { ok: false, error: result.failure }
    return {
      ok: true,
      text: result.text,
      provider,
      model,
      usage: (() => {
        // DeepSeek 的 inputTokens 不含缓存命中；总输入 = input + cacheRead
        const input = result.usage?.inputTokens || 0
        const cached = result.usage?.cacheReadTokens || 0
        return {
          prompt_tokens: input + cached,
          completion_tokens: result.usage?.outputTokens || 0,
          cache_hit_tokens: cached,
        }
      })(),
    }
  } catch (error) {
    return { ok: false, error: String(error && error.message ? error.message : error) }
  }
}

/** 向 dsh approval 服务请求一次高危操作批准；不可用即拒绝（fail-closed）。 */
async function askApproval(approval, exec, event) {
  if (!approval || typeof approval.request !== 'function' || !exec.agent) {
    return { approved: false, source: 'approval-unavailable' }
  }
  try {
    const detail = summarizeHITLParams(event)
    const outcome = await approval.request({
      agent: exec.agent,
      toolName: 'moss',
      callId: exec.callId,
      reason: `MOSS-Lite 高危操作 ${event.operation}：${event.reason || ''}${detail}`,
      displayReason: {
        en: `Approve ${event.operation}?`,
        zh: `是否批准 ${event.operation}？`,
      },
      signal: exec.signal,
    })
    return { approved: outcome === 'allowed-once', source: String(outcome) }
  } catch {
    return { approved: false, source: 'request-failed' }
  }
}

/** 把审批参数压缩成一行可读摘要（路径 / 目标 / 技能名 / 代码预览），避免"盲批"。 */
function summarizeHITLParams(event) {
  const params = event && typeof event.params === 'object' && event.params ? event.params : {}
  const keys = ['path', 'action', 'to', 'url', 'skill', 'bytes', 'operation']
  const parts = []
  for (const key of keys) {
    if (params[key] !== undefined && params[key] !== null && params[key] !== '') {
      parts.push(`${key}=${String(params[key]).slice(0, 200)}`)
    }
  }
  let preview = ''
  if (typeof params.source === 'string' && params.source) {
    preview = `\n代码预览：\n${params.source.slice(0, 800)}`
  } else if (typeof params.code === 'string' && params.code) {
    preview = `\n代码预览：\n${params.code.slice(0, 800)}`
  }
  if (!parts.length && !preview) return ''
  return `\n参数：${parts.join(', ')}${preview}`
}

function buildCanonicalValue(finalEvent, trace) {
  const result = finalEvent.result || {}
  const stats = result.stats || {}
  return {
    ok: finalEvent.ok === true,
    summary: String(result.final_answer || finalEvent.summary || ''),
    trace: trace.slice(-MAX_TRACE),
    stats: {
      provider: String(stats.provider || ''),
      steps: Number(stats.steps || 0),
      tool_calls: Number(stats.tool_calls || 0),
      hitl_denials: Number(stats.hitl_denials || 0),
      experience_id: stats.experience_id ?? null,
      elapsed_s: Number(stats.elapsed_s || 0),
      budget: stats.budget || {},
      usage: stats.usage || {},
      routes: Array.isArray(stats.routes) ? stats.routes : [],
      dsh_model: stats.dsh_model || null,
      bypass: Boolean(stats.bypass),
      bypass_experience_id: stats.bypass_experience_id ?? null,
    },
    error: finalEvent.ok === true ? '' : 'task_failed',
  }
}

function buildPendingValue(event, trace) {
  if (event.type === 'subagent_plan') {
    const steps = Array.isArray(event.steps) ? event.steps : []
    return {
      ok: true,
      summary: `MOSS 已完成拆解，请求 dsh 派生 ${steps.length} 个子 Agent：${steps
        .map((step) => step.id)
        .join(', ')}。请用原生 subagent 逐个执行，然后带 delegate_results 与 delegate_session 再次调用 moss。`,
      trace: trace.slice(-MAX_TRACE),
      stats: {},
      error: '',
      pending: true,
      subagent_plan: {
        session_id: String(event.session_id || ''),
        task: String(event.task || ''),
        goal: String(event.goal || ''),
        steps,
      },
    }
  }
  if (event.type === 'grill_plan') {
    const questions = Array.isArray(event.questions) ? event.questions : []
    return {
      ok: true,
      summary: `规划前澄清：${questions.length} 个问题待确认。请用 ask_user_question 逐题询问用户，`
        + '然后带 grill_answers 与 grill_session 再次调用 moss 继续。',
      trace: trace.slice(-MAX_TRACE),
      stats: {},
      error: '',
      pending: true,
      grill_plan: {
        session_id: String(event.session_id || ''),
        task: String(event.task || ''),
        questions,
      },
    }
  }
  if (event.type === 'learning_selection') {
    const candidates = (event.candidates || []).map((item) => `${item.rank}. ${item.project}`).join('\n')
    return {
      ok: true,
      summary: `学习简报已生成（${event.keyword}），等待选择项目：\n${candidates}`,
      trace: trace.slice(-MAX_TRACE),
      stats: {},
      error: '',
      pending: true,
      learning_selection: {
        keyword: event.keyword,
        candidates: event.candidates || [],
        markdown: event.markdown || '',
      },
    }
  }
  const humanArbitration = event.human_arbitration === true
  return {
    ok: true,
    summary: humanArbitration
      ? `需要人类裁决（${event.rounds || 0} 轮辩论未收敛）：${event.question || ''}`
      : `已挂起：等待 ${event.ecosystem_required} 接管（${event.reason || '任务需要外部生态能力'}）`,
    trace: trace.slice(-MAX_TRACE),
    stats: {},
    error: '',
    ecosystem_required: event.ecosystem_required ? String(event.ecosystem_required) : '',
    pending: true,
    human_arbitration: humanArbitration,
    positions: event.positions || {},
  }
}

function runMoss(args, exec, cfg, approval, llm, defaultModel) {
  const task = String(args?.task ?? '').trim()
  if (!task) return Promise.reject(new Error('moss: task 不能为空'))

  const provider = String(args.provider || cfg.provider || 'mock')
  // 安全：approve 模式只允许由人工通过插件配置开启，模型传参一律降级为 ask（fail-closed）
  const requestedHitl = String(args.hitl || '').trim().toLowerCase()
  const configuredHitl = String(cfg.hitl || 'ask').trim().toLowerCase()
  const hitl = requestedHitl === 'deny' || requestedHitl === 'ask'
    ? requestedHitl
    : (configuredHitl === 'approve' ? 'approve' : 'ask')
  const budget = Number(args.budget_tokens ?? cfg.budgetTokens ?? 0)
  const maxRecords = Number(args.max_records ?? cfg.maxRecords ?? 100)
  const learnPick = Number(args.learn_pick ?? 0)
  const offline = Boolean(args.offline)
  const grill = Boolean(args.grill)
  const grillAnswers = String(args.grill_answers ?? '').trim()
  const grillSession = String(args.grill_session ?? '').trim()
  const delegate = Boolean(args.delegate)
  const delegateSession = String(args.delegate_session ?? '').trim()
  const delegateResults = String(args.delegate_results ?? '').trim()
  const parentSession = String(args.parent_session ?? '').trim()

  return new Promise((resolvePromise, rejectPromise) => {
    const child = spawn(
      cfg.python,
      [
        '-u', '-m', 'core.dsh_bridge',
        '--task', task,
        '--provider', provider,
        '--budget-tokens', String(budget),
        '--hitl', hitl,
        '--max-records', String(maxRecords),
        '--project-dir', cfg.projectDir,
        ...(Number.isFinite(learnPick) && learnPick > 0 ? ['--learn-pick', String(learnPick)] : []),
        ...(offline ? ['--offline'] : []),
        ...(grill || grillSession ? ['--grill'] : []),
        ...(grill && !grillAnswers && !grillSession ? ['--grill-plan-only'] : []),
        ...(grillSession ? ['--grill-session', grillSession] : []),
        ...(grillAnswers ? ['--grill-answers', grillAnswers] : []),
        ...(delegate && !delegateSession ? ['--delegate-plan'] : []),
        ...(delegateSession ? ['--delegate-session', delegateSession] : []),
        ...(delegateResults ? ['--delegate-results', delegateResults] : []),
        ...(parentSession ? ['--parent-session', parentSession] : []),
      ],
      {
        cwd: cfg.projectDir,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
        stdio: ['pipe', 'pipe', 'pipe'],
        windowsHide: true,
      },
    )

    const trace = []
    let finalEvent = null
    let errorEvent = null
    let pendingEvent = null
    let grillEvent = null
    let delegationEvent = null
    let stderrTail = ''
    let settled = false

    const settle = (fn, value) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      fn(value)
    }

    const timer = setTimeout(() => {
      try { child.kill() } catch { /* ignore */ }
      settle(rejectPromise, new Error(`moss 执行超时（${cfg.timeoutMs}ms）`))
    }, Number(cfg.timeoutMs) || 600000)

    if (exec?.signal) {
      if (exec.signal.aborted) {
        try { child.kill() } catch { /* ignore */ }
      } else {
        exec.signal.addEventListener('abort', () => {
          try { child.kill() } catch { /* ignore */ }
        }, { once: true })
      }
    }

    // MisakaNet 教训 py-node-utf8-bridge-contract：Python 父/子与 Node 之间必须两端钉死
    // UTF-8。Python 侧已注入 PYTHONIOENCODING/PYTHONUTF8；Node 侧显式 setEncoding，
    // 它内部用 StringDecoder，能正确处理跨 chunk 被截断的多字节中文。
    child.stdout.setEncoding('utf8')
    child.stderr.setEncoding('utf8')

    // stdin 可能因超时/中止提前关闭；不监听 error 会让 EPIPE 变成宿主级未捕获异常
    child.stdin.on('error', () => {})

    child.stderr.on('data', (chunk) => {
      stderrTail = (stderrTail + chunk).slice(-MAX_STDERR)
    })

    child.on('error', (error) => {
      settle(rejectPromise, new Error(`moss 无法启动 Python（${cfg.python}）：${error.message}`))
    })

    const lines = createInterface({ input: child.stdout })
    lines.on('line', (line) => {
      const text = line.trim()
      if (!text) return
      let event
      try {
        event = JSON.parse(text)
      } catch {
        return
      }

      if (event.type === 'llm_request') {
        runHostLLM(llm, cfg, event, exec, defaultModel).then((reply) => {
          try {
            child.stdin.write(JSON.stringify({ id: event.id, ...reply }) + '\n')
          } catch {
            /* 桥已退出 */
          }
          const note = reply.ok
            ? `[宿主LLM] ${reply.model} in=${reply.usage.prompt_tokens} out=${reply.usage.completion_tokens} cache=${reply.usage.cache_hit_tokens}`
            : `[宿主LLM] 调用失败：${reply.error}`
          trace.push(note)
          process.stderr.write(note + '\n')
        })
        return
      }

      if (event.type === 'hitl_request') {
        askApproval(approval, exec, event).then((decision) => {
          const note = `[HITL] ${event.operation} → ${decision.approved ? '批准' : '拒绝'}（${decision.source}）`
          trace.push(note)
          process.stderr.write(note + '\n')
          try {
            child.stdin.write(JSON.stringify({
              id: event.id,
              approved: decision.approved,
              source: decision.source,
            }) + '\n')
          } catch {
            /* 桥已退出，close 事件会给出最终错误 */
          }
        })
        return
      }

      if (event.type === 'final') {
        finalEvent = event
        return
      }
      if (event.type === 'ecosystem_required' || event.type === 'human_arbitration' || event.type === 'learning_selection' || event.type === 'grill_plan' || event.type === 'subagent_plan') {
        pendingEvent = event
      }
      if (event.type === 'error') {
        errorEvent = event
        return
      }
      if (event.type === 'grill') {
        grillEvent = event
      }
      if (event.type === 'delegation') {
        delegationEvent = event
      }

      const human = humanLine(event)
      if (human) {
        trace.push(human)
        process.stderr.write(human + '\n')
      }
    })

    child.on('close', (code) => {
      if (finalEvent) {
        const value = buildCanonicalValue(finalEvent, trace)
        if (delegationEvent) {
          value.delegation = {
            session_id: delegationEvent.session_id,
            status: delegationEvent.status || '',
            interrupted: Boolean(delegationEvent.interrupted),
            need_human: delegationEvent.need_human || [],
            attempts: delegationEvent.attempts ?? 0,
            review: delegationEvent.review || {},
            experience_id: delegationEvent.experience_id ?? null,
            steps: delegationEvent.stats?.steps ?? 0,
            child_tokens: delegationEvent.stats?.child_tokens ?? 0,
          }
        }
        if (grillEvent) {
          value.grill = {
            session_id: grillEvent.session_id,
            questions: grillEvent.questions || [],
            answers: grillEvent.answers || [],
            assumptions: grillEvent.assumptions || [],
            open_questions: grillEvent.open_questions || [],
            refined_task: grillEvent.refined_task || '',
          }
        }
        settle(resolvePromise, value)
        return
      }
      if (pendingEvent) {
        settle(resolvePromise, buildPendingValue(pendingEvent, trace))
        return
      }
      if (errorEvent) {
        const detail = errorEvent.detail ? `：${errorEvent.detail}` : ''
        settle(rejectPromise, new Error(`moss ${errorEvent.error || 'error'}${detail}`))
        return
      }
      const tail = trace.slice(-10).join('\n')
      settle(rejectPromise, new Error(
        `moss 进程退出码 ${code}，没有返回最终结果${tail ? `\n${tail}` : ''}${stderrTail ? `\n${stderrTail}` : ''}`,
      ))
    })
  })
}

/** dsh 原生工具定义（与 defineTool 产物同形）。 */

function runCoreMain(args, cfg, exec, timeoutMs = 30000) {
  return runPythonModule('core.main', args, cfg, exec, timeoutMs)
}

/** 直接跑 `python -m core.main <args>` 并收集输出（台账/交接这类轻量查询用）。 */
function runPythonModule(moduleName, args, cfg, exec, timeoutMs = 30000) {
  return new Promise((resolvePromise) => {
    const child = spawn(cfg.python, ['-u', '-m', moduleName, ...args], {
      cwd: cfg.projectDir,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
      windowsHide: true,
    })
    let stdout = ''
    let stderr = ''
    child.stdout.on('data', (chunk) => {
      stdout += chunk
      if (stdout.length > 1_000_000) stdout = stdout.slice(-1_000_000)
    })
    child.stderr.on('data', (chunk) => {
      stderr += chunk
      if (stderr.length > 200_000) stderr = stderr.slice(-200_000)
    })
    child.stdin.on('error', () => {})
    const timer = setTimeout(() => {
      try { child.kill() } catch { /* ignore */ }
      resolvePromise({ code: -1, stdout, stderr, timeout: true })
    }, timeoutMs)
    if (exec && exec.signal) {
      exec.signal.addEventListener('abort', () => {
        try { child.kill() } catch { /* ignore */ }
      })
    }
    child.on('error', (error) => {
      clearTimeout(timer)
      resolvePromise({ code: -1, stdout, stderr, error: String(error) })
    })
    child.on('close', (code) => {
      clearTimeout(timer)
      resolvePromise({ code, stdout, stderr })
    })
  })
}

/** 委派台账：谁还没回执，一眼可见。 */
function delegationsTool(cfg) {
  return {
    name: 'moss_delegations',
    description: 'List MOSS native-delegation sessions with A2A-aligned status (submitted / working / input_required / completed / failed / rejected / canceled / expired). Use it to find dispatches that were never reported back; input_required sessions can be resumed with the same delegate_session.',
    parameters: {
      type: 'object',
      properties: {
        limit: { type: 'number', description: 'Max rows to return (default 20, max 100).' },
      },
      additionalProperties: false,
    },
    output: {
      schema: {
        type: 'object',
        required: ['ok', 'summary', 'items'],
        properties: {
          ok: { type: 'boolean' },
          summary: { type: 'string' },
          count: { type: 'number' },
          pending: { type: 'number' },
          items: { type: 'array' },
          error: { type: 'string' },
        },
      },
      render(_args, value) {
        const lines = [value?.summary || 'MOSS 委派台账']
        for (const item of (value?.items || []).slice(0, 10)) {
          lines.push(`  · ${item.session_id} ${item.status}  ${item.task || ''}`)
        }
        return [{ type: 'text', text: lines.join('\n') }]
      },
    },
    async execute(args) {
      const result = await runCoreMain(['--delegations'], cfg, undefined, 30000)
      if (result.code !== 0) {
        return { ok: false, summary: '读取委派台账失败', items: [], count: 0, error: (result.stderr || result.error || '').slice(-500) }
      }
      let data = {}
      try { data = JSON.parse(result.stdout || '{}') } catch { data = {} }
      const limit = Math.max(1, Math.min(100, Number(args?.limit) || 20))
      const items = Array.isArray(data.items) ? data.items.slice(0, limit) : []
      const pending = items.filter((item) => ['submitted', 'working', 'input_required', 'expired'].includes(item.status)).length
      return {
        ok: true,
        summary: `委派 ${items.length} 条，未回执 ${pending} 条（submitted/working/input_required/expired）`,
        count: items.length,
        pending,
        items,
      }
    },
  }
}

const SESSION_RE = /^dlg-\d{8}-\d{6}-[0-9a-f]{6}$/

/** 校验续跑请求（纯函数，供 node 测试与 HTTP 处理共用）。 */
export function __testResumeValidate(body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return { error: 'bad_body' }
  const sessionId = String(body.session_id || '').trim()
  if (!SESSION_RE.test(sessionId)) return { error: 'bad_session', detail: 'session_id 必须是 dlg-YYYYMMDD-HHMMSS-xxxxxx' }
  let reports = body.reports
  if (typeof reports === 'string') {
    try { reports = JSON.parse(reports) } catch { return { error: 'bad_reports', detail: 'reports 不是合法 JSON' } }
  }
  if (!Array.isArray(reports) || reports.length === 0 || reports.length > 100) {
    return { error: 'bad_reports', detail: 'reports 必须是 1-100 条数组' }
  }
  const compact = JSON.stringify(reports)
  if (Buffer.byteLength(compact, 'utf8') > 64 * 1024) {
    return { error: 'reports_too_large', detail: 'reports 超过 64KB' }
  }
  return { sessionId, reports: compact }
}

function parseLastEvent(stdout, type) {
  let found = null
  for (const line of String(stdout || '').split('\n')) {
    if (!line.trim()) continue
    try {
      const event = JSON.parse(line)
      if (event && event.type === type) found = event
    } catch { /* 非 JSON 行忽略 */ }
  }
  return found
}

/** 用原会话的 provider 调桥续跑，返回 delegation 事件。 */
async function resumeDelegation(cfg, sessionId, reportsJson) {
  let provider = cfg.provider || 'mock'
  try {
    const raw = await readFile(join(cfg.projectDir, 'memory', 'delegation', sessionId + '.json'), 'utf8')
    provider = JSON.parse(raw).provider || provider
  } catch { /* 缺会话文件时交给桥报错 */ }
  const tmp = join(tmpdir(), `moss-resume-${process.pid}-${Date.now()}-${Math.random().toString(16).slice(2)}.json`)
  await writeFile(tmp, reportsJson, 'utf8')
  try {
    const result = await runPythonModule(
      'core.dsh_bridge',
      ['--delegate-session', sessionId, '--delegate-results', '@' + tmp,
        '--provider', provider, '--hitl', 'deny', '--budget-tokens', '0'],
      cfg, undefined, 120000,
    )
    const delegation = parseLastEvent(result.stdout, 'delegation')
    if (result.code !== 0 || !delegation) {
      return { ok: false, error: 'resume_failed', detail: (result.stderr || result.stdout || '').slice(-600) }
    }
    return { ok: true, delegation }
  } finally {
    unlink(tmp).catch(() => {})
  }
}

/** L1 交接：读 / 写（≤4KB）/ 清空。 */
function humanTaskTool(cfg) {
  return {
    name: 'moss_human',
    description:
      'List pending human_task steps of a MOSS delegation session, or submit a human reply (task_complete: ... / task_blocked: ...). human_task steps must be answered by the human — never by an AI subagent.',
    parameters: {
      type: 'object',
      properties: {
        action: { type: 'string', enum: ['list', 'reply'], description: 'list: 列出待人类回填的步骤；reply: 提交人类回填。' },
        session_id: { type: 'string', description: 'Delegation session id (dlg-...).' },
        step_id: { type: 'string', description: 'human_task 步骤 id（reply 必填）。' },
        text: {
          type: 'string',
          description: '人类回填文本：task_complete: <结果描述> 或 task_blocked: <原因>（reply 必填）。',
        },
      },
      required: ['action', 'session_id'],
      additionalProperties: false,
    },
    output: {
      schema: {
        type: 'object',
        required: ['ok', 'summary'],
        properties: {
          ok: { type: 'boolean' },
          summary: { type: 'string' },
          count: { type: 'number' },
          items: { type: 'array' },
          step_id: { type: 'string' },
          kind: { type: 'string' },
          next: { type: 'object' },
          error: { type: 'string' },
        },
      },
      render(_args, value) {
        return [{ type: 'text', text: value?.summary || 'moss_human' }]
      },
    },
    async execute(args) {
      const action = String(args?.action || 'list').trim()
      const session = String(args?.session_id || '').trim()
      if (!session) throw new Error('moss_human: session_id 不能为空')
      const bridgeArgs = ['--project-dir', cfg.projectDir, '--human-task-session', session]
      if (action === 'list') {
        bridgeArgs.push('--human-tasks')
      } else if (action === 'reply') {
        const step = String(args?.step_id || '').trim()
        const text = String(args?.text || '').trim()
        if (!step || !text) throw new Error('moss_human: reply 需要 step_id 与 text')
        bridgeArgs.push('--human-reply', '--human-step', step, '--human-text', text)
      } else {
        throw new Error(`moss_human: 未知 action ${action}`)
      }
      const result = await runPythonModule('core.dsh_bridge', bridgeArgs, cfg, undefined, 30000)
      const events = String(result.stdout || '')
        .split('\n')
        .filter(Boolean)
        .map((line) => {
          try {
            return JSON.parse(line)
          } catch {
            return null
          }
        })
        .filter(Boolean)
      const event = events.find((item) => ['human_tasks', 'human_task_reply', 'error'].includes(item.type)) || {}
      if (event.type === 'error') {
        return { ok: false, summary: String(event.detail || 'human 操作失败'), error: String(event.error || '') }
      }
      if (event.type === 'human_tasks') {
        const next = event.next && typeof event.next === 'object' ? event.next : {}
        return {
          ok: true,
          summary: `待人类回填 ${event.count ?? 0} 步${next.hint ? `；${next.hint}` : ''}`,
          count: event.count ?? 0,
          items: event.items || [],
          next,
        }
      }
      const next = event.next && typeof event.next === 'object' ? event.next : {}
      return {
        ok: true,
        summary: `已记录人类回填（${event.kind || 'unknown'}）${next.hint ? `；${next.hint}` : ''}`,
        step_id: event.step_id,
        kind: event.kind,
        next,
      }
    },
  }
}

function handoffTool(cfg) {
  return {
    name: 'moss_handoff',
    description: 'Read or write the MOSS L1 handoff note (memory/handoff.md, hard cap 4KB, YAML front-matter with updated_at/status). Write the current progress/next-step/blocker here before a session ends so the next session starts informed.',
    parameters: {
      type: 'object',
      properties: {
        content: { type: 'string', description: 'Text to write. Omit to read.' },
        clear: { type: 'boolean', description: 'Clear the handoff file.' },
      },
      additionalProperties: false,
    },
    output: {
      schema: {
        type: 'object',
        required: ['ok', 'summary'],
        properties: {
          ok: { type: 'boolean' },
          summary: { type: 'string' },
          text: { type: 'string' },
          meta: { type: 'object' },
          bytes: { type: 'number' },
          error: { type: 'string' },
        },
      },
      render(_args, value) {
        const body = value?.text ? `交接（L1）\n${String(value.text).split('\n').slice(0, 20).join('\n')}` : (value?.summary || '交接')
        return [{ type: 'text', text: body }]
      },
    },
    async execute(args) {
      if (args?.clear) {
        const result = await runCoreMain(['--handoff-clear'], cfg, undefined, 30000)
        return result.code === 0
          ? { ok: true, summary: '交接已清空' }
          : { ok: false, summary: '清空交接失败', error: (result.stderr || '').slice(-500) }
      }
      if (typeof args?.content === 'string' && args.content.trim()) {
        const result = await runCoreMain(['--handoff-write', args.content], cfg, undefined, 30000)
        let data = {}
        try { data = JSON.parse(result.stdout || '{}') } catch { data = {} }
        if (result.code !== 0 || data.ok !== true) {
          return { ok: false, summary: '写入交接失败', error: String(data.detail || result.stderr || '').slice(-500) }
        }
        return { ok: true, summary: `交接已写入 ${data.bytes ?? 0} 字节（上限 4096）`, bytes: data.bytes ?? 0 }
      }
      const result = await runCoreMain(['--handoff-json'], cfg, undefined, 30000)
      if (result.code !== 0) {
        return { ok: false, summary: '读取交接失败', error: (result.stderr || '').slice(-500) }
      }
      let data = {}
      try { data = JSON.parse(result.stdout || '{}') } catch { data = {} }
      const text = String(data.body || '').trim()
      const meta = data.meta && typeof data.meta === 'object' ? data.meta : {}
      return text
        ? { ok: true, summary: `交接 ${text.length} 字（updated_at=${meta.updated_at || '未知'}）`, text, meta }
        : { ok: true, summary: '暂无交接', text: '', meta }
    },
  }
}

function mossTool(cfg, approval, llm, defaultModel) {
  return {
    name: 'moss',
    description:
      'Run the local MOSS-Lite multi-agent engine: the master agent plans the task, one-shot workers '
      + 'load skills on demand, high-risk operations wait for human approval, successful SOPs are stored '
      + 'in a local SQLite experience library, and a token budget stops runaway tasks. '
      + 'Real code review scans repository files read-only; tasks needing GUI/desktop automation pause '
      + 'with ecosystem_required=workbuddy for an external scheduler; proactive inspection reports token '
      + 'anomalies and frequent HITL denials. Learning runs (task starts with "学习 ") search GitHub, '
      + 'produce a briefing and can absorb a chosen project into a new hot-loaded skill. Tasks mentioning '
      + 'MisakaNet lessons/教训 retrieve the curated offline experience snapshot (applied/compliant/partial '
      + 'status per entry). Optional grill=true runs a pre-planning clarification: the first call returns a '
      + 'pending grill_plan with high-value design questions; ask them with ask_user_question, then call moss '
      + 'again with the same grill_session plus grill_answers to run the refined task. Unanswered items become '
      + 'explicit default assumptions. Returns a summary and the execution trace.',
    parameters: {
      type: 'object',
      properties: {
        task: {
          type: 'string',
          description: 'Natural-language task for MOSS-Lite, e.g. "统计沙箱里的文件" or "获取本地系统信息并生成一句话摘要".',
        },
        provider: {
          type: 'string',
          enum: ['mock', 'openai', 'host'],
          description: 'Model provider. host routes every model call through the dsh host llm service (real tokens, no MOSS API key). mock runs fully offline with the deterministic mock model; openai uses the DeepSeek-compatible adapter and MOSS_API_KEY.',
        },
        budget_tokens: {
          type: 'integer',
          description: 'Per-task token budget. Exceeding it aborts the run and returns control to dsh. 0 disables the breaker.',
        },
        hitl: {
          type: 'string',
          enum: ['ask', 'deny'],
          description: 'Approval mode for high-risk operations. ask routes each request to dsh approval; deny fails closed. approve is intentionally not model-selectable; a human may enable it via the plugin config.',
        },
        max_records: {
          type: 'integer',
          description: 'Memory GC ceiling applied before the run (similar tasks are merged, oldest records trimmed).',
        },
        learn_pick: {
          type: 'integer',
          description: 'For learning runs (task starts with "学习 "): absorb the Nth candidate from the generated briefing (1-N). Omit to only produce the briefing.',
        },
        offline: {
          type: 'boolean',
          description: 'Use clearly labelled offline demo data for GitHub sourcing (automatic fallback when the network is unavailable).',
        },
        grill: {
          type: 'boolean',
          description: 'Pre-planning clarification: ask the highest-value design questions first (impact x uncertainty), then run the refined task. Unanswered items are recorded as explicit default assumptions.',
        },
        grill_answers: {
          type: 'string',
          description: 'Comma-separated answers for the clarification questions in order: option number, empty (accept recommendation), or ? (research first).',
        },
        delegate: {
          type: 'boolean',
          description: 'Delegate execution to dsh native subagents: first call returns a pending subagent_plan; run each step with the subagent tool, then call again with delegate_session + delegate_results.',
        },
        delegate_session: {
          type: 'string',
          description: 'Delegation session id from a pending subagent_plan.',
        },
        delegate_results: {
          type: 'string',
          description: 'JSON array of child reports [{id,status,summary,data,skills_used,error}] matched to step ids.',
        },
        parent_session: {
          type: 'string',
          description: 'Only when this delegated subagent itself delegates further: the parent delegation session id, recorded in the ledger for the observer.',
        },
        grill_session: {
          type: 'string',
          description: 'Clarification session id returned in a pending grill_plan. Pass it together with grill_answers to continue the same session.',
        },
      },
      required: ['task'],
    },
    output: {
      schema: {
        type: 'object',
        properties: {
          ok: { type: 'boolean' },
          summary: { type: 'string' },
          trace: { type: 'array', items: { type: 'string' } },
          stats: { type: 'object' },
          error: { type: 'string' },
          ecosystem_required: { type: 'string' },
          pending: { type: 'boolean' },
          human_arbitration: { type: 'boolean' },
          positions: { type: 'object' },
          learning_selection: { type: 'object' },
          grill_plan: {
            type: 'object',
            properties: {
              session_id: { type: 'string' },
              task: { type: 'string' },
              questions: { type: 'array' },
            },
          },
          subagent_plan: {
            type: 'object',
            properties: {
              session_id: { type: 'string' },
              task: { type: 'string' },
              goal: { type: 'string' },
              steps: { type: 'array' },
            },
          },
          delegation: { type: 'object' },
          grill: {
            type: 'object',
            properties: {
              session_id: { type: 'string' },
              questions: { type: 'array' },
              answers: { type: 'array' },
              assumptions: { type: 'array', items: { type: 'string' } },
              open_questions: { type: 'array', items: { type: 'string' } },
              refined_task: { type: 'string' },
            },
          },
        },
        required: ['ok', 'summary'],
      },
      render: (_args, value) => renderResult(value),
    },
    async execute(args, exec) {
      return runMoss(args || {}, exec, cfg, approval, llm, defaultModel)
    },
  }
}

export function apply(ctx, config) {
  const cfg = resolveConfig(config)
  const approval = typeof ctx.get === 'function' ? ctx.get('approval') : undefined
  const llm = typeof ctx.get === 'function' ? ctx.get('llm') : undefined
  const defaultModel = typeof ctx.get === 'function' ? ctx.get('agentDefaultModel') : undefined
  ctx.tools.register(mossTool(cfg, approval, llm, defaultModel))
  ctx.tools.register(delegationsTool(cfg))
  ctx.tools.register(handoffTool(cfg))
  ctx.tools.register(humanTaskTool(cfg))

  // 供 Web UI / 外部面板消费的只读数据接口（不依赖 client bundle）。
  // webServer 可能晚于本插件就绪：用 ctx.inject 等待服务声明，避免静默丢路由。
  const mountRoutes = (scope) => {
    const server = scope && typeof scope.get === 'function' ? scope.get('webServer') : scope?.webServer
    if (!server || typeof server.register !== 'function') return
    const own = typeof scope.effect === 'function' ? scope.effect.bind(scope) : ctx.effect.bind(ctx)
    const route = (path, args) => own(() => server.register({
      kind: 'exact',
      path,
      resource: async () => {
        const result = await runCoreMain(args, cfg, undefined, 30000)
        return new Response(result.stdout || '{}', {
          headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' },
        })
      },
    }))
    try {
      route('/moss-ledger', ['--delegations'])
      route('/moss-handoff', ['--handoff-json'])
      own(() => server.register({
        kind: 'exact',
        path: '/moss-resume',
        handler: async (req, res) => {
          const send = (status, payload) => {
            res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' })
            res.end(JSON.stringify(payload))
          }
          if (req.method !== 'POST') return send(405, { ok: false, error: 'method_not_allowed' })
          let size = 0
          const chunks = []
          for await (const chunk of req) {
            size += chunk.length
            if (size > 64 * 1024) return send(413, { ok: false, error: 'too_large' })
            chunks.push(chunk)
          }
          let body = null
          try { body = JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}') } catch {
            return send(400, { ok: false, error: 'bad_json' })
          }
          const checked = __testResumeValidate(body)
          if (checked.error) return send(400, checked)
          try {
            const result = await resumeDelegation(cfg, checked.sessionId, checked.reports)
            return send(result.ok ? 200 : 502, result)
          } catch (error) {
            return send(500, { ok: false, error: 'resume_exception', detail: String(error && error.message ? error.message : error) })
          }
        },
      }))
    } catch (error) {
      try { console.warn('moss-lite: 路由注册失败：' + (error && error.message ? error.message : error)) } catch { /* ignore */ }
    }
  }
  if (typeof ctx.inject === 'function') {
    try {
      ctx.inject(['webServer'], (scope) => mountRoutes(scope || ctx))
    } catch {
      mountRoutes(ctx)
    }
  } else {
    mountRoutes(ctx)
  }
}
