/**
 * MCV —— dsh Host 插件，把 MCV 薄层暴露为原生工具。
 *
 * - 唯一工具：`mcv`（TaskContract / 确定性门禁 / 黑板 / 证据 / Handoff / 检索 / AT Field）
 * - 旧的 `moss` 别名与 MOSS-Lite 引擎已彻底移除，不再保留兼容入口
 * - 不引入任何第三方依赖；只 spawn `python -m mcv --json --root <projectDir> ...`
 * - 代码根（mcv 包所在，spawn 的 cwd）与数据根（工作区，黑板所在）显式分离：
 *   codeRoot 向上找含 mcv/__main__.py 的目录，projectDir 向上找 .mcv-root 标记。
 * - 宿主负责 approval / 沙箱；本插件不执行高危动作，也不伪造审批。
 */
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'mcv'
export const inject = ['tools']

const PLUGIN_DIR = dirname(fileURLToPath(import.meta.url))
const DEFAULTS = {
  projectDir: '',
  codeRoot: '',
  python: '',
  timeoutMs: 600000,
}

/** 从 start 向上找包含 mcv/__main__.py 的目录：代码根（python -m mcv 可导入的位置）。 */
function findCodeRoot(start) {
  let dir = resolve(start)
  for (;;) {
    if (existsSync(join(dir, 'mcv', '__main__.py'))) return dir
    const parent = dirname(dir)
    if (parent === dir) return ''
    dir = parent
  }
}

/** 从 start 向上找 .mcv-root 标记：数据根（工作区，黑板所在）。 */
function findMarkerRoot(start) {
  let dir = resolve(start)
  for (;;) {
    if (existsSync(join(dir, '.mcv-root'))) return dir
    const parent = dirname(dir)
    if (parent === dir) return ''
    dir = parent
  }
}

function resolveConfig(config) {
  const merged = { ...DEFAULTS, ...(config || {}) }
  const pluginParent = resolve(PLUGIN_DIR, '..')
  // 代码根：mcv 包所在目录（spawn 的 cwd），可用 codeRoot / MCV_CODE_ROOT 覆盖。
  const codeRoot = merged.codeRoot
    ? resolve(String(merged.codeRoot))
    : (findCodeRoot(process.env.MCV_CODE_ROOT || pluginParent) || pluginParent)
  // 数据根：工作区（黑板所在），优先显式 projectDir，其次最近的 .mcv-root 标记。
  const projectDir = merged.projectDir
    ? resolve(String(merged.projectDir))
    : (findMarkerRoot(codeRoot) || codeRoot)
  return {
    ...merged,
    codeRoot,
    projectDir,
    python: String(merged.python || process.env.MCV_PYTHON || process.env.MOSS_PYTHON || 'python'),
  }
}

/** 跑 `python -u -m mcv <args>` 并收集 stdout/stderr/退出码；不抛异常，交给调用方处理。 */
function runMcvModule(cfg, args, exec, timeoutMs) {
  return new Promise((resolvePromise) => {
    const child = spawn(cfg.python, ['-u', '-m', 'mcv', ...args], {
      cwd: cfg.codeRoot,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    })
    let stdout = ''
    let stderr = ''
    let settled = false
    const finish = (value) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolvePromise(value)
    }
    child.stdout.on('data', (chunk) => {
      stdout += chunk
      if (stdout.length > 1_000_000) stdout = stdout.slice(-1_000_000)
    })
    child.stderr.on('data', (chunk) => {
      stderr += chunk
      if (stderr.length > 200_000) stderr = stderr.slice(-200_000)
    })
    child.stdin?.on('error', () => {})
    const timer = setTimeout(() => {
      try { child.kill() } catch { /* ignore */ }
      finish({ code: -1, stdout, stderr, timeout: true, error: 'timeout' })
    }, timeoutMs)
    if (exec?.signal) {
      if (exec.signal.aborted) {
        try { child.kill() } catch { /* ignore */ }
        finish({ code: -1, stdout, stderr, aborted: true, error: 'aborted' })
        return
      }
      exec.signal.addEventListener('abort', () => {
        try { child.kill() } catch { /* ignore */ }
        finish({ code: -1, stdout, stderr, aborted: true, error: 'aborted' })
      }, { once: true })
    }
    child.on('error', (error) => {
      finish({ code: -1, stdout, stderr, error: String(error?.message || error) })
    })
    child.on('close', (code) => {
      finish({ code, stdout, stderr })
    })
  })
}

/** 把工具参数整理为 `--json --root <projectDir> <subcommand> ...`；缺参抛错。 */
function buildMcvArgv(cfg, args) {
  const action = String(args?.action || 'status').trim()
  const out = ['--json', '--root', cfg.projectDir]
  const add = (flag, value) => {
    if (value !== undefined && value !== null && String(value).trim() !== '') out.push(flag, String(value))
  }
  const list = (value) => {
    if (Array.isArray(value)) return value.map((item) => String(item).trim()).filter(Boolean)
    return String(value || '').split(',').map((item) => item.trim()).filter(Boolean)
  }
  const need = (name, value) => {
    if (!String(value ?? '').trim()) throw new Error(`mcv ${action}: 缺少 ${name}`)
  }
  const taskId = String(args?.task_id || '').trim()
  switch (action) {
    case 'status':
      out.push('status')
      add('--task', taskId)
      break
    case 'retrieve': {
      out.push('retrieve')
      const fullRef = String(args?.full_ref || '').trim()
      if (fullRef) {
        add('--full', fullRef)
        add('--max-chars', args?.max_chars)
        break
      }
      need('query', args?.query)
      out.push(String(args.query))
      add('--scope', args?.scope || 'internal')
      add('--top-k', args?.top_k)
      add('--max-chars-per-hit', args?.max_chars_per_hit)
      add('--max-total-chars', args?.max_total_chars)
      add('--source', args?.source)
      add('--task', taskId)
      if (args?.allow_external === true) out.push('--allow-external')
      if (args?.allow_full_ref === false) out.push('--no-full-ref')
      break
    }
    case 'new_task': {
      out.push('new-task')
      add('--task-id', taskId)
      need('goal', args?.goal)
      need('gate_cmd', args?.gate_cmd)
      const scopes = list(args?.write_scope)
      if (!scopes.length) throw new Error('mcv new_task: 缺少 write_scope')
      add('--goal', args.goal)
      add('--deliverable', args?.deliverable)
      for (const scope of scopes) out.push('--write-scope', scope)
      for (const scope of list(args?.read_scope)) out.push('--read-scope', scope)
      add('--gate-cmd', args.gate_cmd)
      add('--gate-timeout', args?.gate_timeout)
      add('--retry-limit', args?.retry_limit)
      add('--trigger-explicit', args?.trigger_explicit)
      add('--constraints', args?.constraints)
      add('--risk-notes', args?.risk_notes)
      add('--context-refs', list(args?.context_refs).join(','))
      if (args?.allow_external === true) out.push('--allow-external')
      add('--allowed-sources', list(args?.allowed_sources).join(','))
      if (args?.require_citations === false) out.push('--no-require-citations')
      add('--max-retrieval-rounds', args?.max_retrieval_rounds)
      break
    }
    case 'gate': {
      const gateCmd = String(args?.gate_cmd || '').trim()
      if (taskId && gateCmd) throw new Error('mcv gate: task_id 与 gate_cmd 二选一')
      if (!taskId && !gateCmd) throw new Error('mcv gate: 需要 task_id 或 gate_cmd')
      out.push('gate')
      if (taskId) add('--task', taskId)
      else {
        add('--cmd', gateCmd)
        add('--task-id', args?.task_id || 'T-000')
      }
      add('--timeout', args?.gate_timeout)
      if (args?.no_record === true) out.push('--no-record')
      break
    }
    case 'promote_fact':
      need('task_id', taskId)
      need('fact', args?.fact)
      need('evidence', args?.evidence)
      out.push('promote-fact', '--task', taskId, '--text', String(args.fact), '--evidence', String(args.evidence))
      add('--gate-exit', args?.gate_exit ?? 0)
      break
    case 'handoff':
      out.push('handoff')
      if (taskId) {
        need('ask', args?.ask)
        add('--task', taskId)
        add('--reason', args?.reason || 'ambiguous')
        add('--ask', args.ask)
        add('--current-state', args?.current_state)
        for (const option of list(args?.options)) out.push('--option', option)
        for (const item of list(args?.evidence)) out.push('--evidence', item)
      }
      break
    case 'check_scope':
      need('task_id', taskId)
      out.push('check-scope', '--task', taskId)
      for (const item of list(args?.paths)) out.push('--path', item)
      if (args?.no_evidence === true) out.push('--no-evidence')
      break
    default:
      throw new Error(`mcv: 未知 action ${action}`)
  }
  return out
}

function mcvSummary(action, data) {
  switch (action) {
    case 'status': {
      const state = data.state || {}
      const count = Array.isArray(data.tasks) ? data.tasks.length : 0
      return `MCV 状态：${state.current_stage || 'unknown'}；gate=${state.gate_status || 'none'}；blocked=${Boolean(state.blocked)}；任务 ${count} 个`
    }
    case 'retrieve': {
      const hits = Array.isArray(data.hits) ? data.hits : []
      return `MCV 检索（${data.scope || ''}）命中 ${hits.length} 条${data.reason ? `；${data.reason}` : ''}`
    }
    case 'gate':
      return data.passed === true
        ? `MCV 门禁绿：${data.evidence || ''}`
        : `MCV 门禁红：exit=${data.exit_code}${data.timed_out ? '（timeout）' : ''}`
    case 'promote_fact':
      return `事实已写入 FACTS：${data.entry?.fact || ''}`
    case 'new_task':
      return `已创建 ${data.data?.task_id || ''}：${data.contract || ''}`
    case 'handoff':
      return data.handoff ? `已创建 Handoff：${data.handoff}` : `Handoff ${Array.isArray(data.handoffs) ? data.handoffs.length : 0} 个`
    case 'check_scope':
      return data.ok === true
        ? `AT Field 通过：检查 ${data.checked ?? 0} 个路径`
        : `AT Field 拒绝：${(data.violations || []).join(', ') || data.reason || 'path_denied'}`
    default:
      return 'MCV'
  }
}

function mcvTool(cfg) {
  return {
    name: 'mcv',
    description:
      'MCV thin layer (Misaka-CentralDogma-Vehicle): TaskContract + deterministic gates + minimal blackboard '
      + '+ evidence-backed retrieval. Actions: status (STATE + tasks), new_task (write TaskContract + blackboard), '
      + 'gate (run contract gate or ad-hoc gate command and record evidence), promote_fact (append FACTS only with green '
      + 'evidence), handoff (create/list human handoff packs), retrieve (internal lessons/facts/contracts, skills index -> '
      + 'full_ref, or explicit external single-source fetch; provenance + context budgets), check_scope (AT Field: changed '
      + 'paths must stay inside write_scope; fail-closed). Host dsh handles sandbox, approvals and subagents.',
    parameters: {
      type: 'object',
      properties: {
        action: {
          type: 'string',
          enum: ['status', 'new_task', 'gate', 'promote_fact', 'handoff', 'retrieve', 'check_scope'],
          description: 'MCV operation. Defaults to status.',
        },
        task_id: { type: 'string', description: 'Task id such as T-001.' },
        goal: { type: 'string', description: 'new_task: one-line goal.' },
        deliverable: { type: 'string', description: 'new_task: deliverable path / receipt requirement.' },
        write_scope: { type: 'string', description: 'new_task: comma-separated write scope globs, e.g. "src/parser/**, tests/test_parser.py".' },
        read_scope: { type: 'string', description: 'new_task: optional read-only dependencies.' },
        gate_cmd: { type: 'string', description: 'new_task: deterministic gate command; gate: ad-hoc command when task_id is omitted.' },
        gate_timeout: { type: 'integer', description: 'Gate timeout seconds (default contract value or 300).' },
        retry_limit: { type: 'integer', description: 'new_task: retry limit before automatic handoff.' },
        trigger_explicit: { type: 'string', description: 'Explicit trigger for GUI/CUA/external search. Required when allow_external=true.' },
        constraints: { type: 'string', description: 'new_task: formal constraints.' },
    context_refs: { type: 'string', description: 'new_task: optional keywords fed into retrieval (context_refs).' },
        risk_notes: { type: 'string', description: 'new_task: high-risk notes; host approval still applies.' },
        allow_external: { type: 'boolean', description: 'Explicitly allow external retrieval or set TaskContract.retrieval.allow_external.' },
        allowed_sources: { type: 'string', description: 'Comma-separated allowed external sources: docs, web, github, ...' },
        require_citations: { type: 'boolean', description: 'Require citations for external claims (default true).' },
        max_retrieval_rounds: { type: 'integer', description: 'Max retrieval rounds for the task (default 3).' },
        no_record: { type: 'boolean', description: 'gate: run and write evidence without updating blackboard.' },
        query: { type: 'string', description: 'retrieve: search query.' },
        scope: { type: 'string', enum: ['internal', 'skills', 'external', 'all'], description: 'retrieve: source scope.' },
        top_k: { type: 'integer', description: 'retrieve: max hits (default 5).' },
        source: { type: 'string', description: 'retrieve: external URL or local document path.' },
        full_ref: { type: 'string', description: 'retrieve: read full text behind a ref/full_ref.' },
        allow_full_ref: { type: 'boolean', description: 'retrieve: set false to hide full_ref pointers.' },
        max_chars_per_hit: { type: 'integer', description: 'retrieve: summary budget per hit.' },
        max_total_chars: { type: 'integer', description: 'retrieve: total summary budget across hits.' },
        max_chars: { type: 'integer', description: 'retrieve full_ref: max characters returned.' },
        fact: { type: 'string', description: 'promote_fact: one-line fact backed by green evidence.' },
        evidence: { type: 'string', description: 'promote_fact: evidence/*.json path (or handoff evidence list item).' },
        gate_exit: { type: 'integer', description: 'promote_fact: recorded gate exit code (must be 0).' },
        reason: { type: 'string', enum: ['ambiguous', 'retry_exceeded', 'high_risk'], description: 'handoff reason.' },
        ask: { type: 'string', description: 'handoff: one-line question for the human.' },
        current_state: { type: 'string', description: 'handoff: what is done / where blocked.' },
        options: { type: 'array', items: { type: 'string' }, description: 'handoff options.' },
        paths: { type: 'array', items: { type: 'string' }, description: 'check_scope: explicit changed paths; omit to read git status.' },
        no_evidence: { type: 'boolean', description: 'check_scope: suppress scope evidence file (debug only).' },
      },
      required: ['action'],
      additionalProperties: false,
    },
    output: {
      schema: {
        type: 'object',
        required: ['ok', 'summary'],
        properties: {
          ok: { type: 'boolean' },
          summary: { type: 'string' },
          data: { type: 'object' },
          error: { type: 'string' },
        },
      },
      render(_args, value) {
        const body = JSON.stringify(value?.data ?? {}, null, 2)
        return [{ type: 'text', text: `${value?.summary || 'MCV'}${body.length > 2 ? `\n${body.slice(0, 4000)}` : ''}` }]
      },
    },
    async execute(args, exec) {
      const action = String(args?.action || 'status').trim()
      let argv
      try {
        argv = buildMcvArgv(cfg, args || {})
      } catch (error) {
        return { ok: false, summary: `mcv 参数错误：${String(error?.message || error)}`, error: 'invalid_args' }
      }
      const timeoutMs = Number(cfg.timeoutMs) || 600000
      const result = await runMcvModule(cfg, argv, exec, timeoutMs)
      let data = null
      try { data = JSON.parse(String(result.stdout || '').trim() || 'null') } catch { data = null }
      if (!data || typeof data !== 'object') {
        return {
          ok: false,
          summary: `mcv ${action} 执行失败（exit=${result.code ?? 'unknown'}）`,
          error: String(result.stderr || result.error || '').slice(-1000) || 'invalid_json',
        }
      }
      const error = data.ok === false ? String(data.reason || data.error || result.stderr || 'mcv_error') : ''
      return {
        ok: data.ok !== false,
        summary: mcvSummary(action, data),
        data,
        ...(error ? { error } : {}),
      }
    },
  }
}

export function apply(ctx, config) {
  const cfg = resolveConfig(config)
  ctx.tools.register(mcvTool(cfg))
}
