import assert from 'node:assert/strict'
import test from 'node:test'
import { randomUUID } from 'node:crypto'
import { sessions } from '../src/sessions.ts'
import { request, type Action } from '../src/mail.ts'
import type { Identity } from '../src/daemon.ts'

function fixture() {
  const store = new Map<string, unknown>()
  const commands: [string, object][] = []
  const attached: Identity[] = []
  const state = { fail: false, removal: false, confirmed: 0 }
  const stop = new AbortController()
  const host: Parameters<typeof sessions>[0] = {
    cwd: '/repo', user: 'opencode', stop: stop.signal,
    notices: { watch() {}, unwatch() {}, status: () => ({ mode: 'push', seq: 1 }) },
    async authorize(id) { if (id === 'blocked') throw Error('denied') },
    get: async id => store.get(id),
    async set(id, record) {
      if (record) store.set(id, record)
      else if (state.removal) throw Error('storage offline')
      else store.delete(id)
    },
    async attach(identity) {
      attached.push(identity)
      if (state.fail) throw Error('connection lost')
      const cancel = new AbortController()
      return {
        signal: cancel.signal, close: () => cancel.abort(), host: '127.0.0.1:8424', binding: 'local',
        async snapshot() { return { address: 'opencode:tty1', unread: 1, enabled: true, wall: false, talk: false, manager: 'kai' } },
        async call() { return { content: [] } },
        async command(method, params = {}) {
          commands.push([method, params])
          if (method === 'write') throw Error('private text')
          return { error: false, text: '\x1b[31mresult\x1b[0m\x07', data: null, confirm: async () => { state.confirmed++ } }
        },
      }
    },
  }
  const service = sessions(host)
  const key = randomUUID()
  const run = (action: Action, token: string = key) => service.run(action, stop.signal, token)
  return { store, host, run, key, state, attached, commands, service }
}

const connect = { sessionID: 'a', verb: 'connect' } as const
test('knowing another session ID never authorizes its mailbox', async () => {
  const { run, commands } = fixture()
  await run(connect)
  for (const verb of ['connect', 'read', 'snapshot', 'detach'] as const) {
    assert.match((await run({ sessionID: 'a', verb }, randomUUID())).text, /denied/i)
  }
  assert.equal(commands.length, 1)
})

test('two sessions have distinct daemon identities and simultaneous connects are idempotent', async () => {
  const { run, attached } = fixture()
  await Promise.all(['a', 'b', 'a'].map(sessionID => run({ sessionID, verb: 'connect' })))
  assert.equal(attached.length, 2)
  assert.notEqual(attached[0].id, attached[1].id)
  assert.deepEqual(await run({ sessionID: 'a', verb: 'who' }), { text: 'result' })
})

test('no default mailbox, no command on denied permission or forged identity', async () => {
  const { run, attached } = fixture()
  assert.match((await run({ sessionID: 'blocked', verb: 'connect' })).text, /denied/i)
  assert.match((await run({ sessionID: 'b', verb: 'read' })).text, /connect/i)
  assert.equal(request.safeParse({ sessionID: 'b', verb: 'who', user: 'bob' }).success, false)
  assert.equal(request.safeParse({ sessionID: 'b', verb: 'write', to: '--help', message: 'x' }).success, false)
  assert.equal(attached.length, 0)
})

test('literal writes never retry or leak errors', async () => {
  const { run, commands } = fixture()
  await run(connect)
  const message = '--help $(echo unsafe)'
  const result = await run({ sessionID: 'a', verb: 'write', to: 'kai:tty2', message })
  assert.deepEqual(commands.slice(1), [['write', { to: 'kai:tty2', message }]])
  assert.match(result.text, /Delivery unknown/)
  assert.doesNotMatch(result.text, /private/)
})

test('a failed attachment retries with the same identity and run', async () => {
  const { run, state, attached } = fixture()
  state.fail = true
  await run(connect)
  state.fail = false
  await run(connect)
  assert.equal(attached.length, 2)
  assert.deepEqual(attached[1], attached[0])
})

test('reloading never reopens a session from a passive snapshot', async () => {
  const { run, attached, key, host } = fixture()
  await run(connect)
  const next = sessions(host)
  await next.run({ ...connect, verb: 'snapshot' }, host.stop, key)
  assert.equal(attached.length, 1)
  await next.run(connect, host.stop, key)
  assert.deepEqual(attached[1], attached[0])
})

test('an interrupted detach retains ownership and never transfers a mailbox', async () => {
  const { run, state, attached, host } = fixture()
  await run(connect)
  state.removal = true
  assert.match((await run({ ...connect, verb: 'detach' })).text, /unavailable/)
  assert.match((await sessions(host).run(connect, host.stop, randomUUID())).text, /denied/)
  assert.equal(attached.length, 1)
})
