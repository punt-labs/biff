import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { once } from 'node:events'
import { cpSync, existsSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { z } from 'zod'
import { attach } from '../src/daemon.ts'
import { launcher } from './devin-launcher.ts'

/** @typedef {(name: string, args?: object) => Promise<string>} Peer */
/** @typedef {(peer: Peer, owner: import('../src/daemon.ts').Attachment, prompt: () => string) => Promise<void>} Exercise */
const response = z.object({
  id: z.number().optional(),
  error: z.unknown().optional(),
  result: z.unknown().optional(),
})
const textResult = z.object({ content: z.tuple([z.object({ text: z.string() })]).rest(z.unknown()) })

/**
 * Simulate the host. Only the packaged plugin may open the session.
 * @param {{root: string, repo: string, directory: string, env: NodeJS.ProcessEnv & {HOME: string}}} config
 * @param {Exercise} exercise
 * @returns {Promise<void>}
 */
export async function withDevin({ root, repo, directory, env }, exercise) {
  const plugin = join(root, `Devin plugin ${randomUUID()}`)
  cpSync(new URL('../../devin/', import.meta.url), plugin, { recursive: true })
  const { command, args, start, prompt, end } = launcher(plugin)
  const span = randomUUID().replaceAll('-', '').slice(0, 16)
  const trace = randomUUID().replaceAll('-', '')
  const options = {
    cwd: directory,
    env: {
      ...env,
      DEVIN_PROJECT_DIR: repo,
      DEVIN_TRACEPARENT: `00-${trace}-${span}-01`,
      DEVIN_PLUGIN_ROOT: plugin,
    },
  }
  const session_id = `peer-${randomUUID()}`
  /** @type {(event: string, script: string, fields?: object) => Buffer} */
  const hook = (event, script, fields = {}) =>
    execFileSync('/bin/sh', ['-c', script], {
      ...options,
      timeout: 15000,
      input: JSON.stringify({ hook_event_name: event, cwd: directory, session_id, ...fields }),
    })
  const record = join(env.HOME, '.punt-labs/biff/devin', span)
  assert.equal(process.env.HOME, env.HOME)
  const ctrl = new AbortController()
  try {
    assert.match(hook('SessionStart', start).toString(), /Check \/biff:status/)
    const handle = join(env.HOME, '.punt-labs/biff/sessions', session_id, 'handle')
    const hooks = z
      .object({ PreToolUse: z.array(z.object({ hooks: z.array(z.object({ command: z.string() })) })) })
      .parse(JSON.parse(readFileSync(join(plugin, 'hooks.json'), 'utf8')))
    const guard = hooks.PreToolUse?.[0]
    assert.ok(guard, 'Missing preflight for wrong mailboxes')
    const preflight = guard.hooks[0]
    assert.ok(preflight)
    /** @type {(tool: string, sid: string) => string} */
    const check = (tool, sid) =>
      hook('PreToolUse', preflight.command, {
        tool_name: 'mcp_call_tool',
        tool_input: { server_name: 'biff', tool_name: tool },
        session_id: sid,
      }).toString()
    assert.equal(
      z.object({ decision: z.string() }).parse(JSON.parse(check('read_messages', 'another-session')))
        .decision,
      'block',
    )
    const run = join(env.HOME, '.punt-labs/biff/sessions', session_id, 'run')
    assert.equal(readFileSync(run, 'utf8'), BigInt(`0x${span}`).toString())
    assert.equal(statSync(run).mode & 0o777, 0o600)
    assert.match(readFileSync(handle, 'utf8'), /^devin:[a-zA-Z0-9_-]{1,20}$/)
    assert.equal(check('read_messages', session_id), '')
    assert.equal(
      z.object({ session_id: z.string() }).parse(JSON.parse(readFileSync(record, 'utf8'))).session_id,
      session_id,
    )
    const child = spawn(command, args, { ...options, stdio: ['pipe', 'pipe', 'inherit'] })
    await once(child, 'spawn')
    const closed = once(child, 'close')
    try {
      const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]()
      /** @type {(message: {method: string, id?: number, params?: object}) => boolean} */
      const send = (message) => child.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n')
      let sequence = 0
      /** @param {string} method @param {object} params @returns {Promise<unknown>} */
      async function request(method, params) {
        const id = ++sequence
        const timeout = setTimeout(() => child.kill('SIGKILL'), 15000)
        try {
          send({ id, method, params })
          while (true) {
            const line = await lines.next()
            assert.ok(!line.done, `Devin launcher closed during ${method}`)
            const reply = response.parse(JSON.parse(line.value))
            if (reply.id === undefined) continue // asynchronous channel notice
            assert.equal(reply.id, id)
            assert.ok(!reply.error, `Devin MCP failed: ${method}`)
            if (z.object({ isError: z.boolean().optional() }).parse(reply.result).isError) {
              const tool = z.object({ name: z.string() }).parse(params).name
              const text = textResult.parse(reply.result).content[0].text
              assert.fail(`Devin MCP ${tool}: ${text}`)
            }
            return reply.result
          }
        } finally {
          clearTimeout(timeout)
        }
      }
      await request('initialize', {
        protocolVersion: '2025-11-25',
        capabilities: {},
        clientInfo: { name: 'biff-peer-test', version: '1' },
      })
      send({ method: 'notifications/initialized' })
      /** @type {Peer} */
      const peer = async (name, args = {}) =>
        textResult.parse(await request('tools/call', { name, arguments: args })).content[0].text
      const status = await peer('status')
      const mailbox = /^Biff mailbox: (devin:(tty\d+))$/m.exec(status)
      assert.ok(mailbox?.[1] && mailbox[2], status)
      const finger = await peer('finger', { user: mailbox[1] })
      assert.match(finger, /Login: devin \[agent\]/)
      // Finger reports the OS launcher. The human manager is in the roster.
      assert.match(finger, /Launched by: \S+/)
      assert.ok(finger.includes(`on ${mailbox[2]},`))
      assert.match(await peer('who'), new RegExp(`${mailbox[1]}\\s+\\[A\\]\\s+manager\\s+repo`))
      // Join only after the launcher has proved its address without an observer.
      const owner = await attach(
        { id: session_id, user: 'devin', run: BigInt(`0x${span}`).toString(), cwd: repo },
        ctrl.signal,
      )
      const address = (await owner.snapshot()).address
      assert.ok(
        status.split('\n').includes(`Biff mailbox: ${address}`),
        'Devin MCP status must identify the attached session, not the checkout default',
      )
      await exercise(peer, owner, () => hook('UserPromptSubmit', prompt).toString().trim())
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
