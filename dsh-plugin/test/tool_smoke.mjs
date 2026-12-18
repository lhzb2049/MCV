/**
 * dsh 插件冒烟（不加载 dsh，直接驱动工具定义）：
 *   node dsh-plugin/test/tool_smoke.mjs
 *
 * 覆盖：apply 注册 mcv + moss 别名、mcv 全动作端到端调用 Python CLI、
 * 外部检索策略、AT Field 越界、旧 moss 参数拒绝、输出渲染。
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { apply } from '../index.js'

const repoDir = fileURLToPath(new URL('../../', import.meta.url))
// 工作区放在仓库内的 .tmp-tests/（已 gitignore），不用系统临时目录：
// Windows 上系统 %TEMP% 可能被安全策略 / 索引服务锁住，Node 20 的 mkdtemp 与
// writeFile 在那里会直接 EPERM（Node 24 不会），CI 用的正是 Node 20。
const tmpRoot = path.join(repoDir, '.tmp-tests')
fs.mkdirSync(tmpRoot, { recursive: true })
const projectDir = path.join(tmpRoot, 'smoke-' + process.pid + '-' + Date.now())
fs.mkdirSync(projectDir, { recursive: true })

const sleep = (ms) => {
  const shared = new SharedArrayBuffer(4)
  Atomics.wait(new Int32Array(shared), 0, 0, ms)
}

/** 拷贝静态模板：Windows 上瞬时 EPERM / EBUSY（文件被占用）重试几次。 */
function copyWithRetry(src, dest, tries = 5) {
  for (let attempt = 1; attempt <= tries; attempt += 1) {
    try {
      fs.cpSync(src, dest, { recursive: true })
      return
    } catch (error) {
      const code = error && error.code
      const transient = code === 'EPERM' || code === 'EBUSY' || code === 'EACCES'
      if (!transient || attempt === tries) throw error
      sleep(80 * attempt)
    }
  }
}
// 只复制静态模板：工作区骨架自己搭，不复制仓库的运行态黑板，也不复制 mcv 包。
// 前者会让测试依赖仓库当前状态，后者会掩盖「代码根与数据根分离」这条新约定。
for (const name of ['gates', 'contracts', 'toolbox']) {
  copyWithRetry(path.join(repoDir, name), path.join(projectDir, name))
}
fs.mkdirSync(path.join(projectDir, 'blackboard', 'tasks'), { recursive: true })
fs.writeFileSync(path.join(projectDir, 'blackboard', 'STATE.md'), [
  '# Blackboard State',
  '',
  '- project: smoke',
  '- goal: smoke goal',
  '- active_task: ',
  '- current_stage: idle',
  '- gate_status: none',
  '- blocked: false',
  '- last_evidence: ',
  '- next_hint: smoke',
  '- updated_by: mcv',
  '- updated_at: ',
  '',
].join('\n'))
fs.writeFileSync(path.join(projectDir, 'blackboard', 'FACTS.jsonl'), '')
fs.writeFileSync(path.join(projectDir, 'lessons.jsonl'), '')
fs.writeFileSync(
  path.join(projectDir, '.mcv-root'),
  JSON.stringify({ mcv_version: '1.0.0', project: 'smoke', code_root: repoDir }, null, 2) + '\n',
)
process.on('exit', () => {
  try {
    fs.rmSync(projectDir, { recursive: true, force: true })
  } catch {
    /* Windows 偶发占用忽略 */
  }
  try {
    fs.rmdirSync(tmpRoot)
  } catch {
    /* 非空就留着（gitignore 的临时目录） */
  }
})

function makeCtx() {
  const registered = []
  return {
    registered,
    tools: { register: (definition) => registered.push(definition) },
    get: () => undefined,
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
apply(ctx, { projectDir, timeoutMs: 120000 })
assert(ctx.registered.length === 1, 'apply 只注册 mcv 一个工具')
assert(ctx.registered.some((tool) => tool.name === 'mcv'), '注册 mcv 工具')
assert(!ctx.registered.some((tool) => tool.name === 'moss'), '不再注册 moss 兼容别名')

const mcv = ctx.registered.find((tool) => tool.name === 'mcv')
assert(mcv.parameters && mcv.parameters.properties.action.enum.includes('retrieve'), 'mcv schema 声明 action 枚举')
assert(mcv.output && typeof mcv.output.render === 'function', 'mcv 带 output.render')

const exec = { signal: new AbortController().signal, callId: 'smoke-1', agent: { id: 'smoke-agent' } }

const status0 = await mcv.execute({ action: 'status' }, exec)
assert(status0.ok === true && status0.data.state.current_stage === 'idle', 'mcv status 读取 seed STATE')
assert(status0.data.state.project === 'smoke', '插件按 projectDir 读黑板（数据根与代码根分离）')

// 未显式配置 projectDir 时，插件应回落到最近的 .mcv-root 标记根（此处即仓库根）。
const ctxDefault = makeCtx()
apply(ctxDefault, {})
const mcvDefault = ctxDefault.registered.find((tool) => tool.name === 'mcv')
const defaultFull = await mcvDefault.execute({ action: 'retrieve', full_ref: 'moss/INDEX.md' }, exec)
assert(
  defaultFull.ok === true && String(defaultFull.data.content).includes('MCV Index'),
  '未配置 projectDir 时回落到 .mcv-root 标记根',
)
const scopedFull = await mcv.execute({ action: 'retrieve', full_ref: 'moss/INDEX.md' }, exec)
assert(scopedFull.ok === false, '显式 projectDir 时不会误读代码根的文件')

const created = await mcv.execute({
  action: 'new_task',
  task_id: 'T-900',
  goal: '修复解析器空输入',
  write_scope: 'src/parser/**',
  gate_cmd: 'python -c "print(\'ok\')"',
  retry_limit: 1,
  context_refs: '空输入,解析器',
}, exec)
assert(created.ok === true && created.data.contract === 'contracts/T-900.md', 'mcv new_task 写入 TaskContract')
assert(
  fs.readFileSync(path.join(projectDir, 'contracts', 'T-900.md'), 'utf-8').includes('context_refs'),
  'mcv new_task 把 context_refs 写进 TaskContract',
)
assert(created.data.data && created.data.data.status === 'in_progress', 'mcv new_task 写入任务黑板')
assert(fs.existsSync(path.join(projectDir, 'contracts', 'T-900.md')), 'TaskContract 文件真实落盘')

const statusTask = await mcv.execute({ action: 'status', task_id: 'T-900' }, exec)
assert(statusTask.ok === true && statusTask.data.task.task_id === 'T-900', 'mcv status 读取单个任务')

const retrieved = await mcv.execute({ action: 'retrieve', query: '空输入', scope: 'internal' }, exec)
assert(
  retrieved.ok === true
    && retrieved.data.hits.some((hit) => hit.kind === 'contract' && hit.ref === 'contracts/T-900.md'),
  'mcv retrieve 命中内部合同并带 provenance',
)
assert(retrieved.data.hits[0].full_ref, 'mcv retrieve 返回 full_ref')

const full = await mcv.execute({ action: 'retrieve', full_ref: 'contracts/T-900.md' }, exec)
assert(full.ok === true && String(full.data.content).includes('修复解析器空输入'), 'mcv retrieve full_ref 回读全文')

const gate = await mcv.execute({ action: 'gate', task_id: 'T-900' }, exec)
assert(gate.ok === true && gate.data.passed === true, 'mcv gate 运行确定性门禁')
assert(gate.data.board && gate.data.board.task.status === 'done', 'mcv gate 写回黑板为 done')
assert(Boolean(gate.data.evidence), 'mcv gate 写出证据路径')

const fact = await mcv.execute({
  action: 'promote_fact',
  task_id: 'T-900',
  fact: '修复后门禁通过',
  evidence: gate.data.evidence,
  gate_exit: 0,
}, exec)
assert(fact.ok === true && fact.data.entry.fact === '修复后门禁通过', 'mcv promote_fact 写 FACTS')

const scopeOk = await mcv.execute({
  action: 'check_scope',
  task_id: 'T-900',
  paths: ['src/parser/x.py'],
}, exec)
assert(scopeOk.ok === true && scopeOk.data.checked === 1, 'mcv check_scope 放行 write_scope 内路径')

const scopeBad = await mcv.execute({
  action: 'check_scope',
  task_id: 'T-900',
  paths: ['config/x.json'],
}, exec)
assert(scopeBad.ok === false && scopeBad.data.error === 'path_denied', 'mcv check_scope 越界 fail-closed')
assert(Boolean(scopeBad.data.evidence), 'mcv check_scope 写出 scope 证据')

const external = await mcv.execute({
  action: 'retrieve',
  query: '空输入',
  scope: 'external',
  source: 'docs/x.md',
  task_id: 'T-900',
}, exec)
assert(
  external.ok === true && external.data.hits.length === 0
    && String(external.data.reason).includes('allow_external=false'),
  'TaskContract 默认拒绝外部检索',
)

const handoff = await mcv.execute({
  action: 'handoff',
  task_id: 'T-900',
  reason: 'ambiguous',
  ask: '选 A 还是 B？',
  options: ['A', 'B'],
}, exec)
assert(handoff.ok === true && handoff.data.handoff === 'handoff/T-900.json', 'mcv handoff 写出交接包')

const bad = await mcv.execute({ action: 'new_task', goal: '缺参数' }, exec)
assert(bad.ok === false && bad.error === 'invalid_args', 'mcv 缺少必要参数时报错')

const rendered = mcv.output.render({}, statusTask)
assert(Array.isArray(rendered) && rendered[0].type === 'text' && rendered[0].text.includes('MCV 状态'), 'mcv 输出渲染正常')

console.log('\nall plugin smoke checks passed')
