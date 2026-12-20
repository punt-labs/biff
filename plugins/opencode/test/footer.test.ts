import assert from 'node:assert/strict'
import test from 'node:test'
import { footer, observe, listen, rows } from '../src/footer.ts'

const status = JSON.stringify({ address: 'kai:tty3', unread: 4, talk: true, wall: true,
  enabled: false, manager: 'jane' })

test('change events refresh only the active session and unsubscribe on disposal', () => {
  let notify!: (event: { data: { sessionID: string } }) => void
  let updates = 0
  let stopped = false
  const dispose = listen({ on(name, handler) {
    assert.equal(name, 'changed')
    notify = handler
    return () => { stopped = true }
  } }, () => 'active', async () => { updates++ })
  notify({ data: { sessionID: 'other' } })
  assert.equal(updates, 0)
  notify({ data: { sessionID: 'active' } })
  assert.equal(updates, 1)
  dispose()
  assert.equal(stopped, true)
})

test('a change event recovers an unavailable footer after either transport or server failure', async () => {
  for (const fail of [async () => { throw Error('timeout') }, async () => 'Biff unavailable.']) {
    let notify!: (event: { data: { sessionID: string } }) => void
    let count = 0
    const watch = observe(() => 'bound', async () => ++count === 1 ? fail() : status)
    const dispose = listen({ on(_, handler) { notify = handler; return () => {} } }, () => 's1', watch.refresh)
    await watch.refresh()
    assert.equal(watch.text(), 'Biff unavailable')
    notify({ data: { sessionID: 's1' } })
    await new Promise(resolve => setImmediate(resolve))
    assert.match(watch.text(), /4 unread/)
    dispose()
  }
})

test('no polling when the host has no event stream', t => {
  const interval = t.mock.method(globalThis, 'setInterval')
  const dispose = listen(undefined, () => 's1', async () => {})
  dispose()
  assert.equal(interval.mock.callCount(), 0)
})

test('footer shows mailbox metadata only, and clears denied or malformed replies', () => {
  assert.equal(footer(status), 'Biff kai:tty3 · 4 unread · mesg n · talk · wall · manager jane')
  assert.match(footer(status.replace('jane', 'Jane Doe')), /manager Jane Doe/)
  for (const delivery of ['offline', 'stale', 'push']) {
    assert.ok(footer(JSON.stringify({ ...JSON.parse(status), delivery })).includes(delivery))
  }
  assert.equal(footer('Access denied'), 'Biff access denied')
  assert.equal(footer('Run /biff connect first.'), '/biff connect')
  for (const text of ['{}', status.replace('jane', 'bad\\u001b'), status.replace('4', '-2')]) {
    assert.equal(footer(text), 'Biff unavailable')
  }
})

test('returning to a session never lets an older refresh overwrite its new count', async () => {
  let key = 'a'
  const replies: ((text: string) => void)[] = []
  const watch = observe(() => key, () => new Promise(resolve => replies.push(resolve)))
  const old = watch.refresh()
  key = 'b'
  const other = watch.refresh()
  key = 'a'
  const recent = watch.refresh()
  replies[2](status)
  await recent
  replies[0]('Access denied')
  replies[1]('Access denied')
  await Promise.all([old, other])
  assert.match(watch.text(), /4 unread/)
})

test('denied snapshots stop background requests until another explicit action', async () => {
  let count = 0
  const watch = observe(() => 'bound', async () => ++count === 1 ? 'Access denied.' : status)
  await watch.refresh()
  await watch.refresh()
  assert.equal(count, 1)
  assert.equal(watch.text(), 'Biff access denied')
  await watch.refresh(true)
  assert.match(watch.text(), /4 unread/)
})

test('two stable rows separate address, count, manager and connection from activity', () => {
  const state = { address: 'opencode:tty1', unread: 0, enabled: true, manager: 'jfreeman',
    talk: false, wall: false, delivery: 'push' as const }
  const lines = (parts: ReturnType<typeof rows>) => parts.map(line => line.map(part => part.text).join(''))
  assert.deepEqual(lines(rows(state)), ['opencode:tty1 (0) · jfreeman · ●', '▶'])
  assert.equal(rows(state)[0].at(-1)?.tone, 'success')
  const active = rows({ ...state, unread: 3, talk: true, peer: 'devin', wall: true })
  assert.deepEqual(lines(active), ['opencode:tty1 (3) · jfreeman · ●', '▶ TALK: devin · WALL'])
  assert.equal(active[0][1].tone, 'warning')
  assert.equal(active[1].at(-1)?.tone, 'error')
  assert.deepEqual(lines(rows({ ...state, enabled: false, delivery: 'offline' })),
    ['opencode:tty1 (n) · jfreeman · offline', '▶'])
})

test('events during an outstanding snapshot schedule one follow-up for the latest count', async () => {
  let resolve!: (value: string) => void
  let count = 0
  const watch = observe(() => 'active', async () => ++count === 1
    ? new Promise<string>(done => { resolve = done }) : status)
  const first = watch.refresh()
  void watch.refresh()
  void watch.refresh()
  resolve(status.replace('4', '3'))
  await first
  assert.equal(count, 2)
  assert.match(watch.text(), /4 unread/)
})

test('no token means no request; overlapping refreshes coalesce and obsolete responses stay hidden', async () => {
  let token: string | undefined
  const replies: ((text: string) => void)[] = []
  const watch = observe(() => token, () => new Promise(resolve => replies.push(resolve)))
  await watch.refresh()
  assert.equal(replies.length, 0)
  assert.match(watch.text(), /connect/)
  token = 'first'
  const first = watch.refresh()
  void watch.refresh()
  assert.equal(replies.length, 1)
  token = 'second'
  replies[0](status)
  await first
  assert.doesNotMatch(watch.text(), /kai/)
  const second = watch.refresh()
  replies[1](status)
  await second
  assert.match(watch.text(), /kai/)
  token = undefined
  assert.doesNotMatch(watch.text(), /kai/)
})
