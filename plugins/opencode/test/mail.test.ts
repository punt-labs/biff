import assert from 'node:assert/strict'
import test from 'node:test'
import { mailbox, request } from '../src/mail.ts'
import { randomUUID } from 'node:crypto'

function fixture(): {
  run: (action: Parameters<ReturnType<typeof mailbox>>[0], token?: string) => Promise<{ text: string }>
  calls: string[][]
  allowed: string[]
} {
  const store = new Map<string, unknown>()
  const calls: string[][] = []
  const allowed: string[] = []
  const invoke = mailbox({
    get: async key => store.get(key),
    set: async (key, value) => { store.set(key, value) },
    authorize: async (id, verb) => {
      if (id === 'blocked') throw Error('denied')
      allowed.push(`${id}:${verb}`)
    },
    cli: async args => {
      calls.push(args)
      if (args.includes('new')) return JSON.stringify({ id: `cli-${String(calls.length).padStart(16, '0')}` })
      if (args.includes('write')) throw Error('private text')
      return '\x1b[31mresult\x1b[0m\x07'
    },
  })
  const secret = randomUUID()
  const run = (action: Parameters<typeof invoke>[0], token: string = secret) => invoke(action, undefined, token)
  return { run, calls, allowed }
}

test('knowing another session ID never authorizes its mailbox', async () => {
  const { run, calls } = fixture()
  await run({ sessionID: 'a', verb: 'connect' })
  const count = calls.length
  for (const verb of ['connect', 'read', 'detach'] as const) {
    assert.match((await run({ sessionID: 'a', verb }, randomUUID())).text, /denied/i)
  }
  assert.equal(calls.length, count)
})

test('two sessions use different daemon IDs; concurrent connects are idempotent', async () => {
  const { run, calls, allowed } = fixture()
  await Promise.all(['a', 'b', 'a'].map(sessionID => run({ sessionID, verb: 'connect' })))
  assert.equal(calls.filter(args => args.includes('new')).length, 2)
  for (const sessionID of ['a', 'b', 'a']) {
    assert.deepEqual(await run({ sessionID, verb: 'who' }), { text: 'result' })
  }
  const ids = calls.slice(-3).map(args => args[1])
  assert.equal(ids[0], ids[2])
  assert.notEqual(ids[0], ids[1])
  assert.deepEqual(allowed.slice(-3), ['a:who', 'b:who', 'a:who'])
})

test('no default mailbox, no command on denied permission or forged identity', async () => {
  const { run, calls } = fixture()
  assert.match((await run({ sessionID: 'blocked', verb: 'connect' })).text, /denied/i)
  assert.match((await run({ sessionID: 'b', verb: 'read' })).text, /connect/i)
  assert.equal(request.safeParse({ sessionID: 'b', verb: 'who', user: 'bob' }).success, false)
  assert.equal(request.safeParse({ sessionID: 'b', verb: 'write', to: '--help', message: 'x' }).success, false)
  assert.equal(calls.length, 0)
})

test('literal write arguments, no automatic retry or leaked errors', async () => {
  const { run, calls } = fixture()
  const message = '--help $(echo unsafe)'
  await run({ sessionID: 'a', verb: 'connect' })
  const result = await run({ sessionID: 'a', verb: 'write', to: 'kai:tty2', message })
  assert.deepEqual(calls.filter(args => args.includes('write')), [
    ['--session', 'cli-0000000000000001', 'write', '--', 'kai:tty2', message],
  ])
  assert.match(result.text, /Delivery unknown/)
  assert.doesNotMatch(result.text, /private/)
})

test('an interrupted creation never creates another session on retry', async () => {
  let stored: unknown
  let creations = 0
  const run = mailbox({
    authorize: async () => {},
    get: async () => stored,
    set: async (_, value) => { stored = value },
    cli: async () => { creations++; throw Error('timeout') },
  })
  const token = randomUUID()
  const action = { sessionID: 'a', verb: 'connect' } as const
  await run(action, undefined, token)
  assert.match((await run(action, undefined, token)).text, /uncertain/)
  assert.equal(creations, 1)
})

test('a transient storage failure after detach does not strand the next connect', async () => {
  let stored: unknown
  let fail = true
  let creations = 0
  const run = mailbox({
    authorize: async () => {},
    get: async () => stored,
    set: async (_, value) => {
      if (!value && fail) { fail = false; throw Error('storage failed') }
      stored = value
    },
    cli: async args => {
      if (args.includes('new')) {
        creations++
        return JSON.stringify({ id: `cli-${String(creations).padStart(16, '0')}` })
      }
      return 'done'
    },
  })
  const token = randomUUID()
  for (const verb of ['connect', 'detach', 'connect'] as const) {
    await run({ sessionID: 'a', verb }, undefined, token)
  }
  assert.equal(creations, 2)
})

test('after both removals fail, a reloaded plugin verifies the end before reconnecting', async () => {
  let stored: unknown
  let removals = 0
  let creations = 0
  let ends = 0
  let state = 'unknown'
  const first = 'cli-0000000000000001'
  const second = 'cli-0000000000000002'
  const statuses: string[] = []
  const host: Parameters<typeof mailbox>[0] = {
    authorize: async () => {},
    get: async () => stored,
    set: async (_, value) => {
      if (!value && ++removals <= 2) throw Error('storage offline')
      stored = value
    },
    cli: async args => {
      if (args.includes('new')) return JSON.stringify({ id: ++creations === 1 ? first : second })
      if (args.includes('end')) { ends++; return 'ended tty1' }
      if (args.includes('ls')) {
        assert.deepEqual(args, ['--json', 'session', 'ls', '--all'])
        return JSON.stringify([{ id: first, state }])
      }
      statuses.push(args[1])
      return args[1]
    },
  }
  const token = randomUUID()
  const connect = { sessionID: 'a', verb: 'connect' } as const
  const run = mailbox(host)
  await run(connect, undefined, token)
  await run({ sessionID: 'a', verb: 'detach' }, undefined, token)
  assert.equal(removals, 2)
  const retry = mailbox(host)
  assert.match((await retry(connect, undefined, randomUUID())).text, /denied/)
  await retry(connect, undefined, token)
  assert.deepEqual(statuses, [first])
  assert.equal(creations, 1)
  state = 'ended'
  assert.equal((await retry(connect, undefined, token)).text, second)
  assert.deepEqual(statuses, [first, second])
  assert.equal(ends, 1)
  assert.equal(creations, 2)
})
