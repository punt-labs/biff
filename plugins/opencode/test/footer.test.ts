import type { TestContext } from 'node:test'
import type { Segment } from '../src/footer.ts'
import assert from 'node:assert/strict'
import { required } from './required.ts'
import test from 'node:test'
import { footer, observe, listen, rows } from '../src/footer.ts'

const mailbox = { address: 'kai:tty3', unread: 4, talk: true, wall: true, enabled: false, manager: 'jane' }
const status = JSON.stringify(mailbox)
const deniedHint = 'Biff access denied. Check permissions.'

void test('failed snapshots back off through the cap, recover and reset without events', async (t: TestContext) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const delays = [500, 1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000]
  for (const failure of [
    'Biff unavailable. Reconnecting…',
    'Access denied. Private detail',
    'Biff unavailable.',
  ]) {
    let calls = 0
    const watch = observe(
      () => 'bound',
      async () => (++calls === delays.length + 1 ? status : failure),
    )
    await watch.refresh()
    for (const [index, delay] of delays.entries()) {
      assert.doesNotMatch(watch.text(), /Private detail|kai/)
      t.mock.timers.tick(delay - 1)
      assert.equal(calls, index + 1)
      t.mock.timers.tick(1)
      await new Promise<void>((resolve: () => void): void => {
        setImmediate(resolve)
      })
      assert.equal(calls, index + 2, failure)
    }
    assert.match(watch.text(), /4 unread/)
    t.mock.timers.tick(60000)
    assert.equal(calls, delays.length + 1)
    await watch.refresh()
    t.mock.timers.tick(500)
    assert.equal(calls, delays.length + 3)
    watch.dispose()
  }
})

void test('a durable disconnect cancels recovery even after a restart', async (t: TestContext): Promise<void> => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let calls = 0
  const watch = observe(
    () => 'bound',
    async (): Promise<string> => {
      calls++
      return 'Biff disconnected. Run /biff/connect.'
    },
  )
  await watch.refresh()
  t.mock.timers.tick(60000)
  assert.equal(calls, 1)
  watch.dispose()
})

void test('explicit detach cancels a scheduled snapshot retry', async (t: TestContext) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let calls = 0
  const watch = observe(
    () => 'bound',
    async () => (++calls === 1 ? 'Biff unavailable. Reconnecting…' : 'Run /biff/connect first.'),
  )
  await watch.refresh()
  assert.equal(watch.text(), 'Biff unavailable. Reconnecting…')
  await watch.refresh(true)
  assert.equal(watch.text(), '/biff/connect')
  t.mock.timers.tick(60000)
  assert.equal(calls, 2)
  watch.dispose()
})

void test('change events refresh only the active session and unsubscribe on disposal', () => {
  let notify: (event: { data: { sessionID: string } }) => void = () => assert.fail('No change listener')
  let updates = 0
  let stopped = false
  const dispose = listen(
    {
      on(name: 'changed', handler: typeof notify): () => void {
        assert.equal(name, 'changed')
        notify = handler
        return () => {
          stopped = true
        }
      },
    },
    () => 'active',
    async () => {
      updates++
    },
  )
  notify({ data: { sessionID: 'other' } })
  assert.equal(updates, 0)
  notify({ data: { sessionID: 'active' } })
  assert.equal(updates, 1)
  dispose()
  assert.equal(stopped, true)
})

void test('a change event recovers an unavailable footer after either transport or server failure', async () => {
  for (const fail of [
    async () => {
      throw Error('timeout')
    },
    async () => 'Biff unavailable.',
  ]) {
    let notify: (event: { data: { sessionID: string } }) => void = () => assert.fail('No change listener')
    let count = 0
    const watch = observe(
      () => 'bound',
      async () => (++count === 1 ? fail() : status),
    )
    const dispose = listen(
      {
        on(_: 'changed', handler: typeof notify): () => void {
          notify = handler
          return (): void => {
            /* No live subscription. */
          }
        },
      },
      () => 's1',
      watch.refresh,
    )
    await watch.refresh()
    assert.equal(watch.text(), 'Biff unavailable. Reconnecting…')
    notify({ data: { sessionID: 's1' } })
    await new Promise((resolve: (value: unknown) => void) => setImmediate(resolve))
    assert.match(watch.text(), /4 unread/)
    dispose()
  }
})

void test('no polling when the host has no event stream', (t: TestContext) => {
  const interval = t.mock.method(globalThis, 'setInterval')
  const dispose = listen(
    undefined,
    () => 's1',
    async (): Promise<void> => {
      /* No footer data needed to check timers. */
    },
  )
  dispose()
  assert.equal(interval.mock.callCount(), 0)
})

void test('a dropped startup RPC retries without a notification and cancels on disposal', async (t: TestContext): Promise<void> => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let calls = 0
  const watch = observe(
    (): string => 'a',
    async (): Promise<string> => {
      if (++calls !== 2) throw Error('server restarting')
      return status
    },
  )
  await watch.refresh()
  t.mock.timers.tick(1000)
  await new Promise<void>((resolve: () => void): void => {
    setImmediate(resolve)
  })
  assert.match(watch.text(), /4 unread/)
  await watch.refresh()
  watch.dispose()
  t.mock.timers.tick(60000)
  assert.equal(calls, 3)
})

void test('changing sessions resets snapshot backoff', async (t: TestContext): Promise<void> => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let key = 'first',
    attempts = 0
  const view = observe(
    (): string => key,
    async (): Promise<string> => {
      if (key === 'second' && ++attempts === 2) return status
      throw Error('server offline')
    },
  )
  await view.refresh()
  key = 'second'
  await view.refresh()
  t.mock.timers.tick(500)
  await new Promise<void>((resolve: () => void): void => {
    setImmediate(resolve)
  })
  assert.match(view.text(), /4 unread/)
  view.dispose()
})

void test('roster expiry is silent and independent of the mailbox and wall', async (t: TestContext) => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 1000000 })
  let observedAt = Date.now()
  let calls = 0
  const watch = observe(
    () => 'a',
    async () => {
      calls++
      return JSON.stringify({
        ...mailbox,
        enabled: true,
        wake: true,
        delivery: 'push',
        online: 21,
        observedAt,
        wallText: 'Announcement',
        expiresAt: 1180000,
      })
    },
  )
  const paint = (placement: 'sidebar' | 'compact'): string =>
    watch
      .rows(placement, 64)
      .flat()
      .map((part: Segment) => part.text)
      .join('')
  await watch.refresh()
  assert.match(paint('sidebar'), /21 sessions online/)
  assert.doesNotMatch(paint('sidebar'), /\d\d:\d\d/)
  t.mock.timers.tick(120000)
  for (const placement of ['sidebar', 'compact'] as const) {
    assert.doesNotMatch(paint(placement), /online|ago|polling|stale|offline|\d\d:\d\d/i)
    assert.match(paint(placement), /4 unread/)
    assert.equal(
      watch
        .rows(placement, 64)
        .flat()
        .find((p: Segment) => p.text === '• ')?.tone,
      'success',
    )
  }
  assert.match(paint('sidebar'), /Announcement/)
  assert.equal(calls, 1)
  await watch.refresh()
  assert.doesNotMatch(paint('sidebar'), /online/)
  observedAt = Date.now()
  await watch.refresh()
  assert.match(paint('sidebar'), /21 sessions online/)
  t.mock.timers.tick(60000)
  assert.doesNotMatch(paint('sidebar'), /Announcement/)
  assert.match(paint('sidebar'), /21 sessions online/)
  watch.dispose()
})

void test('an attached mailbox with interrupted push has no transport diagnostics', () => {
  const state: Parameters<typeof rows>[0] = { ...mailbox, wake: true, enabled: true, delivery: 'push' }
  const view = (): string =>
    rows(state, 'sidebar', 37)
      .flat()
      .map((s: Segment) => s.text)
      .join('')
  assert.match(view(), /Wake on/)
  state.delivery = 'stale'
  assert.match(view(), /Wake paused/)
  assert.doesNotMatch(view(), /polling|stale|offline|unknown/i)
  assert.equal(rows(state, 'sidebar', 37)[1]?.[0]?.tone, 'success')
})

void test('footer shows mailbox metadata only, and clears denied or malformed replies', () => {
  assert.equal(footer(status), 'Biff kai:tty3 · 4 unread · mesg n · talk · wall · manager jane')
  assert.match(footer(status.replace('jane', 'Jane Doe')), /manager Jane Doe/)
  for (const delivery of ['offline', 'stale', 'push']) {
    assert.ok(footer(JSON.stringify({ ...mailbox, delivery })).includes(delivery))
  }
  assert.equal(footer('Access denied'), deniedHint)
  assert.equal(footer('Biff disconnected. Run /biff/connect.'), 'Biff disconnected. Run /biff/connect.')
  assert.equal(footer('Run /biff/connect first.'), '/biff/connect')
  for (const text of ['{}', status.replace('jane', 'bad\\u001b'), status.replace('4', '-2')]) {
    assert.equal(footer(text), 'Biff unavailable')
  }
})

void test('returning to a session never lets an older refresh overwrite its new count', async () => {
  let key = 'a'
  const replies: ((text: string) => void)[] = []
  const watch = observe(
    () => key,
    () => new Promise((resolve: (value: string | PromiseLike<string>) => void) => replies.push(resolve)),
  )
  const old = watch.refresh()
  key = 'b'
  const other = watch.refresh()
  key = 'a'
  const recent = watch.refresh()
  required(replies[2])(status)
  await recent
  required(replies[0])('Access denied')
  required(replies[1])('Access denied')
  await Promise.all([old, other])
  assert.match(watch.text(), /4 unread/)
})

void test('events cannot bypass permission backoff but explicit actions can', async (t: TestContext) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let count = 0
  const watch = observe(
    () => 'bound',
    async () => (++count === 1 ? 'Access denied.' : status),
  )
  await watch.refresh()
  await watch.refresh()
  assert.equal(count, 1)
  assert.equal(watch.text(), deniedHint)
  const hints = watch
    .rows('sidebar', 32)
    .flat()
    .map((part: Segment) => part.text.trim())
  assert.doesNotMatch(hints.join(' '), /access denied|check permissions/i)
  assert.match(hints.join(' '), /\/biff\/status/)
  const recovery = watch.refresh(true)
  void watch.refresh()
  await recovery
  assert.match(watch.text(), /4 unread/)
  t.mock.timers.tick(60000)
  assert.equal(count, 2)
})

void test('an explicit recovery after denial can retry a dropped snapshot', async (t: TestContext): Promise<void> => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let attempts = 0
  const view = observe(
    (): string => 'a',
    async (): Promise<string> => {
      if (++attempts === 1) return 'Access denied.'
      if (attempts === 2) throw Error('transport failed')
      return status
    },
  )
  await view.refresh()
  await view.refresh(true)
  t.mock.timers.tick(500)
  await new Promise<void>((resolve: () => void): void => {
    setImmediate(resolve)
  })
  assert.match(view.text(), /4 unread/)
  view.dispose()
})

void test('an event during a denied snapshot cannot skip the retry delay', async (): Promise<void> => {
  let count = 0
  const watch = observe(
    () => 'a',
    async (): Promise<string> => {
      count++
      return 'Access denied.'
    },
  )
  await Promise.all([watch.refresh(), watch.refresh()])
  assert.equal(count, 1)
  assert.equal(watch.text(), deniedHint)
  watch.dispose()
})

void test('a denial while viewing another tab revokes the old preview', async () => {
  let key = 'a'
  let deny: (reply: string) => void = () => assert.fail('No pending snapshot')
  let first = true
  const watch = observe(
    () => key,
    async () => {
      if (!first)
        return new Promise<string>((resolve: (value: string | PromiseLike<string>) => void) => {
          deny = resolve
        })
      first = false
      return JSON.stringify({ ...mailbox, wallText: 'Old preview', online: 5, delivery: 'push' })
    },
  )
  await watch.refresh()
  assert.match(JSON.stringify(watch.rows('sidebar', 32)), /Old preview/)
  const pending = watch.refresh()
  key = 'b'
  deny('Access denied')
  await pending
  key = 'a'
  await watch.refresh()
  assert.equal(watch.text(), deniedHint)
  assert.doesNotMatch(JSON.stringify(watch.rows('sidebar', 32)), /Old preview|online/)
  watch.dispose()
})

void test('sidebar shows only session totals, with a single compact fallback', () => {
  const state = {
    address: 'opencode:tty1',
    unread: 0,
    enabled: true,
    manager: 'jfreeman',
    talk: false,
    wall: false,
    delivery: 'push' as const,
    online: 8,
    observedAt: Date.now(),
  }
  const lines = (parts: ReturnType<typeof rows>): string[] =>
    parts.map((line: Segment[]) => line.map((part: Segment) => part.text).join(''))
  const quiet = lines(rows(state, 'sidebar', 34))
  assert.equal(quiet.length, 3)
  assert.match(required(quiet[0]), /Biff/)
  assert.match(required(quiet[1]), /^• opencode:tty1 +0 unread$/)
  const [heading, identity] = rows(state, 'sidebar', 34)
  assert.ok(heading && identity)
  assert.equal(heading[0]?.text, '▼ ')
  assert.equal(heading[1]?.bold, true)
  assert.equal(identity[1]?.bold, true)
  assert.equal(identity.at(-1)?.tone, 'muted')
  assert.match(required(quiet[2]), /8 sessions online/)
  const busy = {
    ...state,
    unread: 3,
    talk: true,
    peer: 'devin:tty4',
    wall: true,
    wallText: 'Release freeze until 5pm. '.repeat(19),
  }
  const active = lines(rows(busy, 'sidebar', 34))
  assert.match(required(active[3]), /Talk +devin:tty4/)
  assert.match(required(active[4]), /WALL +\/biff\/wall/)
  assert.equal(active.length, 7)
  assert.match(required(active[6]), /…$/)
  assert.deepEqual(lines(rows(busy, 'compact', 80)), ['• opencode:tty1 · 8 online · 3 unread · TALK · WALL'])
  assert.match(required(lines(rows(busy, 'compact', 25))[0]), /3 unread/)
  assert.doesNotMatch(lines(rows({ ...state, online: undefined }, 'sidebar', 34)).join(''), /online/)
  assert.doesNotMatch(required(lines(rows({ ...state, delivery: 'offline' }, 'compact', 32))[0]), /offline/)
  assert.doesNotMatch(lines(rows({ ...state, observedAt: undefined }, 'sidebar', 34)).join(''), /online/)
  assert.match(lines(rows('Biff unavailable. Reconnecting…', 'sidebar', 34)).join(''), /Offline/)
})

void test('the unread count fits even the smallest fallback without wrapping', () => {
  for (let width = 1; width <= 15; width++) {
    const [line] = rows(
      { address: 'opencode:tty1', enabled: true, unread: 3, wall: true, talk: true },
      'compact',
      width,
    )
    assert.ok(line)
    const text = line.map((part: Segment) => part.text).join('')
    assert.ok(text.length <= width, `${text} exceeds ${width}`)
    assert.match(text, /3/)
  }
})

void test('collapsed sidebar keeps the unread count without exposing content', () => {
  const state = {
    address: 'opencode:tty1',
    enabled: true,
    unread: 3,
    wall: true,
    wallText: 'Release freeze',
    talk: true,
    peer: 'devin:tty4',
    online: 9,
  }
  const folded = rows(state, 'sidebar', 32, false)
  assert.equal(folded.length, 1)
  assert.equal(
    required(folded[0])
      .map((s: Segment) => s.text)
      .join(''),
    '▶ Biff (3 unread)',
  )
  for (const [placement, open] of [
    ['sidebar', false],
    ['sidebar', true],
    ['compact', true],
  ] as const) {
    const muted = rows({ ...state, enabled: false }, placement, 34, open)
      .flat()
      .map((segment: Segment) => segment.text)
      .join('')
    assert.match(muted, /3 unread/)
    assert.match(muted, /mesg off/)
  }
  assert.deepEqual(rows(state, 'compact', 60, false), rows(state, 'compact', 60, true))
  assert.equal(
    required(rows(state, 'sidebar', 32, true)[0])
      .map((s: Segment) => s.text)
      .join(''),
    '▼ Biff',
  )
})

void test('an idle wall expires in the sidebar and panel without fetching or polling', async (t: TestContext) => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 1000 })
  let calls = 0
  const watch = observe(
    () => 'a',
    async () => {
      calls++
      return JSON.stringify({ ...mailbox, wallText: 'Short notice', expiresAt: 3000 })
    },
  )
  await watch.refresh()
  assert.match(watch.text(), /wall/)
  assert.match(JSON.stringify(watch.rows('sidebar', 32)), /Short notice/)
  t.mock.timers.tick(2001)
  assert.doesNotMatch(watch.text(), /wall/)
  assert.doesNotMatch(JSON.stringify(watch.rows('sidebar', 32)), /Short notice|WALL/)
  assert.equal(calls, 1)
})

void test('wall preview is two terminal lines with no control characters or split emoji', () => {
  for (const wallText of ['界'.repeat(512), '👩‍💻'.repeat(90), 'one\ntwo\tthree\u001b[31m'.repeat(20)]) {
    const result = rows(
      { address: 'a:tty1', enabled: true, talk: false, wall: true, unread: 5, wallText },
      'sidebar',
      30,
    )
    const preview = result.slice(-2).map((line: Segment[]) => line.map((part: Segment) => part.text).join(''))
    assert.match(required(preview[1]), /…$/)
    for (const line of preview) {
      assert.doesNotMatch(line, /[\u0000-\u001f]|\u200d…|👩…/u)
      if (line.includes('界')) assert.ok(required(line.match(/界/g)).length <= 14)
    }
  }
})

void test('events during an outstanding snapshot schedule one follow-up for the latest count', async () => {
  let resolve: (value: string) => void = () => assert.fail('No pending snapshot')
  let count = 0
  const watch = observe(
    () => 'active',
    async () =>
      ++count === 1
        ? new Promise<string>((done: (value: string | PromiseLike<string>) => void) => {
            resolve = done
          })
        : status,
  )
  const first = watch.refresh()
  void watch.refresh()
  void watch.refresh()
  resolve(status.replace('4', '3'))
  await first
  assert.equal(count, 2)
  assert.match(watch.text(), /4 unread/)
})

void test('no token means no request; overlapping refreshes coalesce and obsolete responses stay hidden', async () => {
  let token: string | undefined
  const replies: ((text: string) => void)[] = []
  const watch = observe(
    () => token,
    () => new Promise((resolve: (value: string | PromiseLike<string>) => void) => replies.push(resolve)),
  )
  await watch.refresh()
  assert.equal(replies.length, 0)
  assert.match(watch.text(), /connect/)
  token = 'first'
  const first = watch.refresh()
  void watch.refresh()
  assert.equal(replies.length, 1)
  token = 'second'
  required(replies[0])(status)
  await first
  assert.doesNotMatch(watch.text(), /kai/)
  const second = watch.refresh()
  required(replies[1])(status)
  await second
  assert.match(watch.text(), /kai/)
  token = undefined
  assert.doesNotMatch(watch.text(), /kai/)
})
