import assert from 'node:assert/strict'
import test from 'node:test'
import { mailbox, request } from '../src/mail.ts'

function fixture() {
  const store = new Map<string, unknown>()
  const calls: string[][] = []
  const allowed: string[] = []
  const run = mailbox({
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
  return { run, calls, allowed }
}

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
