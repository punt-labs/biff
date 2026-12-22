import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { once } from 'node:events'
import { cpSync, existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { launcher } from './devin-launcher.ts'

// Run the distributed commands outside the source tree. The host supplies the
// hook payload and trace, never a proxy ticket, run directory or account.
export async function withDevin({ root, repo, directory, env }, exercise) {
  const plugin = join(root, `Devin plugin ${randomUUID()}`)
  cpSync(new URL('../../../devin-plugin/', import.meta.url), plugin, { recursive: true })
  const { command, args, start, end } = launcher(plugin)
  const span = randomUUID().replaceAll('-', '').slice(0, 16)
  const trace = randomUUID().replaceAll('-', '')
  const options = { cwd: directory, env: { ...env, DEVIN_PROJECT_DIR: repo,
    DEVIN_TRACEPARENT: `00-${trace}-${span}-01`, DEVIN_PLUGIN_ROOT: plugin } }
  const session_id = `peer-${randomUUID()}`
  const hook = (event, script) => execFileSync('sh', ['-c', script], {
    ...options, timeout: 15000, input: JSON.stringify({ hook_event_name: event, cwd: directory, session_id }),
  })
  const record = join(env.HOME, '.punt-labs/biff/devin', span)
  hook('SessionStart', start)
  try {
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
      await exercise(async (name, args = {}) => {
        const result = await request('tools/call', { name, arguments: args })
        return result.content[0].text
      })
    } finally {
      child.stdin.end()
      const timeout = setTimeout(() => child.kill('SIGKILL'), 3000)
      await closed
      clearTimeout(timeout)
    }
  } finally {
    hook('SessionEnd', end)
    assert.ok(!existsSync(record), 'Devin SessionEnd did not clean up')
  }
}
