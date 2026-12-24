// Run explicitly with node test/notice-host.mjs. No service discovery or inherited credentials.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdirSync, mkdtempSync, writeFileSync, rmSync } from 'node:fs'
import { jsonServer, port, required } from './fixture-http.mjs'
import { z } from 'zod'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { OpenCode } from '@opencode/client'
import { WebSocketServer } from 'ws'

const root = mkdtempSync(join(tmpdir(), 'biff-notices-'))
const directory = join(root, 'project')
const env = { HOME: root, PATH: process.env.PATH, OPENCODE_DISABLE_MODELS_FETCH: '1' }
const model = { providerID: 'fixture', id: 'small' }
/** @type {unknown[]} */
const calls = []
/** @type {Map<string, import('ws').WebSocket>} */
const sockets = new Map()
/** @type {number[]} */
const acks = []
const feed = new WebSocketServer({ host: '127.0.0.1', port: 0 })
feed.on('connection', (socket, req) => {
  const key = required(req.headers.authorization).slice('Session '.length)
  sockets.set(key, socket)
  socket.on('message', (data) => acks.push(z.object({ seq: z.number() }).parse(JSON.parse(String(data))).seq))
  socket.send(JSON.stringify({ type: 'snapshot', count: 0 }))
})
let hold = false
const server = jsonServer((body, _req, res) => {
  calls.push(body)
  if (hold) return
  res.writeHead(200, { 'content-type': 'text/event-stream' })
  const chunk = { id: 'chatcmpl-test', object: 'chat.completion.chunk', created: 1, model: model.id }
  res.write(
    `data: ${JSON.stringify({ ...chunk, choices: [{ index: 0, delta: { role: 'assistant', content: 'done' }, finish_reason: null }] })}\n\n`,
  )
  res.end(
    `data: ${JSON.stringify({ ...chunk, choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] })}\n\ndata: [DONE]\n\n`,
  )
})
/** @param {() => boolean | Promise<boolean>} probe @returns {Promise<void>} */
async function until(probe) {
  for (let i = 0; i < 200; i++) {
    if (await probe()) return
    await delay(50)
  }
  throw Error(`Timed out: ${probe}`)
}
let child
try {
  await once(feed, 'listening')
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  mkdirSync(directory)
  mkdirSync(join(root, '.config/opencode'), { recursive: true })
  const plugin = join(root, 'fixture')
  mkdirSync(plugin)
  writeFileSync(
    join(plugin, 'package.json'),
    JSON.stringify({
      name: 'notice-fixture',
      version: '1.0.0',
      type: 'module',
      exports: { '.': './index.ts' },
    }),
  )
  writeFileSync(
    join(plugin, 'index.ts'),
    `
    import { setupNotices } from ${JSON.stringify(new URL('../src/notices.ts', import.meta.url).href)}
    export default {
      id: 'notice-fixture',
      setup(ctx) {
        const stop = new AbortController()
        const notices = setupNotices(ctx, {
          connect: async sessionID => ({ port: ${port(feed.address())}, binding: sessionID }),
          changed: async () => {},
          eligible: async () => 'untrusted-fixture-token',
        }, stop.signal)
        void (async () => {
          for await (const event of ctx.event.subscribe({ types: ['session.created'], signal: stop.signal })) {
            if (event.data.location.directory !== ctx.location.directory) continue
            const { sessionID } = event.data
            notices.watch(sessionID, 'g')
            if (event.data.title === 'approval') {
              void ctx.permission.assert({ sessionID, action: 'fixture', resources: ['one'] }).catch(() => {})
            }
          }
        })().catch(() => {})
        return () => stop.abort()
      },
    }
  `,
  )
  writeFileSync(
    join(root, '.config/opencode/opencode.json'),
    JSON.stringify({
      plugins: [plugin],
      model: 'fixture/small',
      providers: {
        fixture: {
          package: '@opencode/ai/providers/openai-compatible',
          name: 'Fixture',
          settings: { baseURL: `http://127.0.0.1:${port(server.address())}/v1`, apiKey: 'test' },
          models: { small: { name: 'Small', limit: { context: 16384, output: 1024 } } },
        },
      },
    }),
  )
  child = spawn('opencode', ['serve', '--hostname', '127.0.0.1', '--port', '0'], { cwd: directory, env })
  let output = ''
  for (const stream of [child.stdout, child.stderr])
    stream.on('data', (chunk) => {
      output += chunk
    })
  await until(() => output.includes('server password ') && /http:\/\/127.0.0.1:\d+/.test(output))
  const password = required(output.match(/server password (\S+)/)?.[1])
  const client = OpenCode.make({
    baseUrl: required(output.match(/http:\/\/127.0.0.1:\d+/)?.[0]),
    headers: {
      Authorization: `Basic ${Buffer.from(`opencode:${password}`).toString('base64')}`,
    },
  })
  const stop = new AbortController()
  /** @type {import('@opencode/client').OpenCodeEvent[]} */
  const events = []
  void (async () => {
    for await (const event of client.event.subscribe({ signal: stop.signal })) {
      if (event.type.startsWith('session.execution.') || event.type === 'session.idle') events.push(event)
    }
  })().catch(
    /** @param {unknown} error */ (error) => {
      if (!stop.signal.aborted) console.error(error)
    },
  )
  const location = { directory }
  await until(async () =>
    (await client.plugin.list({ location })).data.some((p) => {
      if (!['active', 'loading'].includes(p.state.status)) throw Error(JSON.stringify(p.state))
      return p.id === 'notice-fixture' && p.state.status === 'active'
    }),
  )
  const create = async (title = 'Private test') =>
    (
      await client.session.create({
        location,
        title,
        model,
        permissions: [{ action: 'fixture', resource: '*', effect: 'ask' }],
      })
    ).id
  const sessionID = await create()
  const sibling = await create()
  await until(() => sockets.has(sessionID) && sockets.has(sibling))
  /** @type {(id: string, seq: number) => void} */
  const send = (id, seq) =>
    required(sockets.get(id)).send(JSON.stringify({ type: 'notice', kind: 'mail', seq }))
  send(sessionID, 1)
  send(sessionID, 1)
  send(sessionID, 2)
  /** @type {(id: string, outcome: 'succeeded' | 'interrupted') => Promise<boolean>} */
  const finished = async (id, outcome) => {
    const session = await client.session.get({ sessionID: id })
    const { idle, busy } = session.time
    return session.outcome === outcome && idle !== undefined && busy !== undefined && idle > busy
  }
  await until(() => finished(sessionID, 'succeeded'))
  assert.deepEqual(acks, [1, 1, 2])
  assert.equal(calls.length, 1)
  assert.match(JSON.stringify(calls), /Biff: unread mail/)
  assert.doesNotMatch(JSON.stringify(calls), /untrusted-fixture-token/)
  assert.equal((await client.session.get({ sessionID: sibling })).time.busy, undefined)
  console.log('One headless synthetic queue wake; sibling idle; no sender text')

  await client.session.synthetic({ sessionID, text: 'silent', delivery: 'queue', resume: false })
  await delay(500)
  assert.equal(calls.length, 1)
  assert.equal((await client.session.inbox.list({ sessionID })).length, 1)
  await client.session.prompt({ sessionID, text: 'fixture', delivery: 'queue' })
  await until(async () => calls.length === 3 && (await finished(sessionID, 'succeeded')))
  console.log('resume:false stayed queued; prompt drained both queued inputs')
  hold = true
  const before = calls.length
  await client.session.prompt({ sessionID: sibling, text: 'busy' })
  await until(() => calls.length > before)
  send(sibling, 1)
  await until(() => acks.length === 4)
  await delay(350)
  assert.equal((await client.session.inbox.list({ sessionID: sibling })).length, 0)
  await client.session.interrupt({ sessionID: sibling, resume: false })
  await until(() => finished(sibling, 'interrupted'))
  hold = false
  send(sibling, 2)
  await until(() => acks.length === 5)
  await delay(2300)
  assert.equal(calls.length, before + 1)
  assert.equal((await client.session.inbox.list({ sessionID: sibling })).length, 0)
  assert.ok(events.some((e) => e.type === 'session.execution.succeeded' && e.data.sessionID === sessionID))
  assert.ok(
    events.some(
      (e) =>
        e.type === 'session.execution.interrupted' &&
        e.data.sessionID === sibling &&
        e.data.reason === 'user',
    ),
  )
  console.log(
    'Busy and interrupted: zero admissions. Events:',
    events.map((e) => e.type),
  )
  const compact = await create()
  await client.session.prompt({ sessionID: compact, text: 'compact this' })
  await until(() => finished(compact, 'succeeded'))
  hold = true
  const prior = calls.length
  await client.session.compact({ sessionID: compact, delivery: 'queue' })
  await until(() => calls.length > prior)
  send(compact, 1)
  await until(() => acks.length === 6)
  await delay(350)
  assert.equal((await client.session.inbox.list({ sessionID: compact })).length, 0)
  assert.equal(calls.length, prior + 1)
  console.log('Compaction: zero notice admissions')
  // Direct SDK comparison only. Biff never steers or submits during an active execution.
  await client.session.synthetic({ sessionID: compact, text: 'queue probe', delivery: 'queue' })
  await client.session.prompt({ sessionID: compact, text: 'steer probe', delivery: 'steer' })
  const queued = await client.session.inbox.list({ sessionID: compact })
  assert.deepEqual(queued.map((item) => item.delivery).sort(), ['queue', 'steer'])
  assert.equal(calls.length, prior + 1)
  console.log('Active compaction held both direct SDK probes in the inbox')
  await client.session.interrupt({ sessionID: compact, resume: false })
  await until(() => finished(compact, 'interrupted'))
  hold = false
  const approval = await create('approval')
  await until(
    async () => sockets.has(approval) && (await client.permission.list({ sessionID: approval })).length === 1,
  )
  send(approval, 1)
  await until(() => acks.length === 7)
  await delay(350)
  assert.equal(calls.length, prior + 1)
  assert.equal((await client.session.inbox.list({ sessionID: approval })).length, 0)
  console.log('Pending permission: zero admissions')
  stop.abort()
} finally {
  for (const socket of feed.clients) socket.terminate()
  feed.close()
  if (child && child.exitCode === null) {
    child.kill()
    await once(child, 'exit')
  }
  server.closeAllConnections()
  server.close()
  rmSync(root, { recursive: true, force: true })
}
