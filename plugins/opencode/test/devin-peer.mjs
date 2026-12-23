import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { createHmac, randomBytes, randomUUID } from 'node:crypto'
import { once } from 'node:events'
import { cpSync, existsSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { attach } from '../src/daemon.ts'
import { launcher } from './devin-launcher.ts'

const key = randomBytes(32)
export const daemonEnv = env => ({ ...env, BIFFD_ACCOUNT_KEYS: JSON.stringify({ devin: key.toString('hex') }) })

// An independent observer may join an existing run but cannot create or replace it.
function observerProof(id, run, cwd) {
  const stamp = `${Math.floor(Date.now() / 1000)}.${randomBytes(16).toString('hex')}`
  const fields = ['biff-account-v1', 'devin', 'observe', id, run, cwd, stamp]
  const message = `[${fields.map(value => JSON.stringify(value)).join(', ')}]`
  return `${stamp}.${createHmac('sha256', key).update(message).digest('hex')}`
}

export async function withDevin({ root, repo, directory, env }, exercise) {
  const plugin = join(root, `Devin plugin ${randomUUID()}`)
  cpSync(new URL('../../../devin-plugin/', import.meta.url), plugin, { recursive: true })
  const { command, args, start, prompt, end } = launcher(plugin)
  const span = randomUUID().replaceAll('-', '').slice(0, 16)
  const trace = randomUUID().replaceAll('-', '')
  const options = { cwd: directory, env: { ...env, DEVIN_PROJECT_DIR: repo, BIFF_ACCOUNT_KEY: key.toString('hex'),
    DEVIN_TRACEPARENT: `00-${trace}-${span}-01`, DEVIN_PLUGIN_ROOT: plugin } }
  const session_id = `peer-${randomUUID()}`
  const hook = (event, script, fields = {}) => execFileSync('/bin/sh', ['-c', script], {
    ...options, timeout: 15000, input: JSON.stringify({ hook_event_name: event, cwd: directory, session_id, ...fields }),
  })
  const record = join(env.HOME, '.punt-labs/biff/devin', span)
  assert.equal(process.env.HOME, env.HOME)
  const ctrl = new AbortController()
  try {
    assert.match(hook('SessionStart', start).toString(), /Check \/biff:status/)
    const handle = join(env.HOME, '.punt-labs/biff/sessions', session_id, 'handle')
    const hooks = JSON.parse(readFileSync(join(plugin, 'hooks.json'), 'utf8'))
    const guard = hooks.PreToolUse?.[0]
    assert.ok(guard, 'Missing preflight for wrong mailboxes')
    const check = (tool, sid) => hook('PreToolUse', guard.hooks[0].command, {
      tool_name: 'mcp_call_tool', tool_input: { server_name: 'biff', tool_name: tool },
      session_id: sid,
    }).toString()
    assert.equal(JSON.parse(check('read_messages', 'another-session')).decision, 'block')
    const run = join(env.HOME, '.punt-labs/biff/sessions', session_id, 'run')
    assert.equal(readFileSync(run, 'utf8'), BigInt(`0x${span}`).toString())
    assert.equal(statSync(run).mode & 0o777, 0o600)
    assert.match(readFileSync(handle, 'utf8'), /^devin:[a-zA-Z0-9_-]{1,20}$/)
    assert.equal(check('read_messages', session_id), '')
    assert.equal(JSON.parse(readFileSync(record, 'utf8')).session_id, session_id)
    const child = spawn(command, args, { ...options, stdio: ['pipe', 'pipe', 'inherit'] })
    await once(child, 'spawn')
    const closed = once(child, 'close')
    try {
      const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]()
      const send = message => child.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n')
      let sequence = 0
      async function request(method, params) {
        const id = ++sequence
        const timeout = setTimeout(() => child.kill('SIGKILL'), 15000)
        try {
          send({ id, method, params })
          while (true) {
            const line = await lines.next()
            assert.ok(!line.done, `Devin launcher closed during ${method}`)
            const reply = JSON.parse(line.value)
            if (reply.id === undefined) continue // asynchronous channel notice
            assert.equal(reply.id, id)
            assert.ok(!reply.error && !reply.result.isError, `Devin MCP failed: ${method}`)
            return reply.result
          }
        } finally {
          clearTimeout(timeout)
        }
      }
      await request('initialize', { protocolVersion: '2025-11-25', capabilities: {},
        clientInfo: { name: 'biff-peer-test', version: '1' } })
      send({ method: 'notifications/initialized' })
      const status = await request('tools/call', { name: 'status', arguments: {} })
      const runId = BigInt(`0x${span}`).toString()
      const owner = await attach({ id: session_id, user: 'devin', run: runId, cwd: repo,
        observerProof: observerProof(session_id, runId, repo) }, ctrl.signal)
      const address = (await owner.snapshot()).address
      assert.match(address, /^devin:tty\d+$/)
      assert.equal((await owner.command('read')).error, true)
      assert.ok(status.content[0].text.split('\n').includes(`Biff mailbox: ${address}`),
        'Devin MCP status must identify the attached session, not the checkout default')
      await exercise(async (name, args = {}) => {
        const result = await request('tools/call', { name, arguments: args })
        return result.content[0].text
      }, owner, () => hook('UserPromptSubmit', prompt).toString().trim())
    } finally {
      child.stdin.end()
      const timeout = setTimeout(() => child.kill('SIGKILL'), 3000)
      await closed
      clearTimeout(timeout)
    }
  } finally {
    try {
      hook('SessionEnd', end)
      assert.ok(!existsSync(record), 'Devin SessionEnd did not clean up')
    } finally {
      ctrl.abort()
    }
  }
}
