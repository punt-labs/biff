import assert from 'node:assert/strict'
import fs from 'node:fs'
import { syncBuiltinESMExports } from 'node:module'
import {
  chmodSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  renameSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import { setTimeout as delay } from 'node:timers/promises'
import { dirname, join } from 'node:path'
import test, { type TestContext } from 'node:test'
import { Type } from 'typebox'
import { Value } from 'typebox/value'
import biff from './index.ts'

type Host = Parameters<typeof biff>[0]
type Hook = Parameters<Host['on']>[1]
type Tool = Parameters<Host['registerTool']>[0]
type Notice = { message: string; severity?: string }
type Session = {
  command(input: string): Promise<void>
  shutdown(): ReturnType<Hook>
  who(signal?: AbortSignal): ReturnType<Tool['execute']>
  tool(name: string, params: unknown, signal?: AbortSignal): ReturnType<Tool['execute']>
}
type Fixture = {
  session(id: string): Session
  calls(): string[][]
  tools: Record<string, Tool>
  notices: Notice[]
  cwd: string
}

function required<T>(value: T | undefined): T {
  assert.ok(value !== undefined)
  return value
}

await test('native Pi exposes each Biff command directly, without bare aliases', () => {
  const names: string[] = []
  biff({
    on: () => undefined,
    registerTool: () => undefined,
    registerCommand: (name: string) => {
      names.push(name)
    },
  })
  assert.deepEqual(
    names.toSorted((a: string, b: string) => a.localeCompare(b)),
    [
      'biff:connect',
      'biff:disconnect',
      'biff:finger',
      'biff:last',
      'biff:mesg',
      'biff:plan',
      'biff:read',
      'biff:retry',
      'biff:status',
      'biff:talk',
      'biff:talk-end',
      'biff:talk-read',
      'biff:talk-send',
      'biff:timestamps',
      'biff:tty',
      'biff:wake',
      'biff:wake-off',
      'biff:wake-on',
      'biff:wall',
      'biff:who',
      'biff:write',
    ],
  )
})

await test('commands keep options separate from text and never guess a quoted numeric user', async (t: TestContext) => {
  const { session, calls, notices } = host(t)
  const a = session('controls')
  await a.command('connect')
  const examples: [string, string[]][] = [
    ['finger pi:tty2', ['finger', '--', 'pi:tty2']],
    ['last', ['last']],
    ['last 5', ['last', '--count', '5']],
    ['last "123"', ['last', '--', '123']],
    ['last alex 4', ['last', '--count', '4', '--', 'alex']],
    ['mesg n', ['mesg', 'n']],
    ['mesg y', ['mesg', 'y']],
    ['plan clear', ['plan', '--clear']],
    ['tty desk', ['tty', '--', 'desk']],
    ['wall', ['wall']],
    ['wall clear', ['wall', '--clear']],
    ['wall "clear"', ['wall', '--', 'clear']],
    ['wall hello', ['wall', '--', 'hello']],
    ['wall "Meet in 2h"', ['wall', '--', 'Meet in 2h']],
    ['wall "Meet in 2h" 1d', ['wall', '--duration', '1d', '--', 'Meet in 2h']],
    ['wall --clear 30m', ['wall', '--duration', '30m', '--', '--clear']],
  ]
  for (const [input, expected] of examples) {
    await a.command(input)
    assert.deepEqual(calls().at(-1), ['--session', 'cli-0000000000000001', ...expected])
  }
  for (const bad of [
    'mesg',
    'mesg maybe',
    'tty --help',
    'finger',
    'last 0',
    'last alex 101',
    'last x y',
    'last x 2 3',
    'wall ""',
  ]) {
    await a.command(bad)
    assert.equal(notices.at(-1)?.severity, 'error')
  }
  process.env.BIFF_RELAY_URL = 'local-test-only'
  await a.command('wall test')
  assert.match(required(notices.at(-1)).message, /overrides/)
  assert.equal(calls().length, examples.length + 1)
  await a.shutdown()
})

await test('model tools use the same private session without parsing message text as commands', async (t: TestContext) => {
  const { session, calls, tools } = host(t)
  const a = session('tools')
  const examples: [string, object, string[]][] = [
    ['who', {}, ['who']],
    [
      'talk_start',
      { to: 'kai:tty2', opening: 'hello' },
      ['--json', 'session', 'talk', '--', 'kai:tty2', 'hello'],
    ],
    ['talk_read', {}, ['session', 'talk-read']],
    ['talk_send', { message: '--hello' }, ['session', 'talk', '--line', '--', 'kai:tty2', '--hello']],
    ['talk_end', {}, ['session', 'talk-end']],
    ['status', {}, ['status']],
    ['read', {}, ['read', '--page']],
    ['finger', { user: 'kai:tty2' }, ['finger', '--', 'kai:tty2']],
    ['write', { to: 'kai', message: '--help; echo hello' }, ['write', '--', 'kai', '--help; echo hello']],
    ['last', { user: '123', count: 3 }, ['last', '--count', '3', '--', '123']],
    ['last', {}, ['last']],
    ['plan', { text: 'clear' }, ['plan', '--', 'clear']],
    ['plan', { clear: true }, ['plan', '--clear']],
    ['wall', { action: 'read' }, ['wall']],
    ['wall', { action: 'clear' }, ['wall', '--clear']],
    ['wall', { action: 'post', message: 'clear' }, ['wall', '--', 'clear']],
    [
      'wall',
      { action: 'post', message: 'Meet in 2h', duration: '30m' },
      ['wall', '--duration', '30m', '--', 'Meet in 2h'],
    ],
    ['mesg', { value: 'n' }, ['mesg', 'n']],
    ['tty', { name: 'desk' }, ['tty', '--', 'desk']],
  ]
  assert.deepEqual(
    new Set(Object.keys(tools)),
    new Set(['biff_timestamps', ...examples.map(([name]: [string, object, string[]]) => `biff_${name}`)]),
  )
  await assert.rejects(a.tool('biff_write', { to: 'kai', message: 'hello' }), /connect/)
  assert.deepEqual(calls(), [])
  await a.command('connect')
  for (const [name, params, expected] of examples) {
    await a.tool(`biff_${name}`, params)
    assert.deepEqual(calls().at(-1), ['--session', 'cli-0000000000000001', ...expected])
  }
  for (const [name, params] of [
    ['who', { command: 'read' }],
    ['write', { to: 'kai x', message: 'hey' }],
    ['plan', {}],
    ['plan', { text: 'x', clear: true }],
    ['wall', { action: 'post' }],
    ['wall', { action: 'clear', message: 'text' }],
    ['last', { count: 101 }],
    ['mesg', { value: 'oops' }],
  ] as const) {
    await assert.rejects(a.tool(`biff_${name}`, params), /Invalid/)
  }
  assert.equal(calls().length, examples.length + 1)
  await a.shutdown()
})

await test('timestamps apply to talk only and survive a reload in either direction', async (t: TestContext) => {
  const { session, notices, calls } = host(t)
  const a = session('stamp')
  await a.command('connect')
  await a.command('timestamps on')
  await a.command('talk-read')
  assert.match(required(notices.at(-1)).message, /^\[\d\d:\d\d\] data$/)
  await a.command('who')
  assert.equal(required(notices.at(-1)).message, 'data')
  await a.shutdown()
  const b = session('stamp')
  const stamped = await b.tool('biff_talk_read', {})
  assert.match(required(stamped.content[0]).text, /^\[\d\d:\d\d\] data$/)
  await b.tool('biff_timestamps', { value: 'off' })
  await b.command('timestamps bad')
  assert.equal(notices.at(-1)?.severity, 'error')
  await b.shutdown()
  const c = session('stamp')
  await c.command('talk-read')
  assert.equal(required(notices.at(-1)).message, 'data')
  assert.ok(!calls().some((args: string[]) => args.includes('timestamps')))
  await c.shutdown()
})

await test('accept with queued opening keeps the resolved peer even after another invite is refused', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('queued')
  try {
    await a.command('connect')
    await assert.rejects(a.tool('biff_talk_start', { to: 'kai', opening: 'pending' }), /Opening line pending/)
    await assert.rejects(a.tool('biff_talk_start', { to: 'alex', opening: 'busy' }), /Already in a talk/)
    await a.command('talk-send next')
    assert.deepEqual(f.calls().at(-1)?.slice(2), ['session', 'talk', '--line', '--', 'kai:tty2', 'next'])
  } finally {
    await a.shutdown()
  }
})

await test('an unreadable Talk result never replays the invitation', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('bad-talk')
  try {
    await a.command('connect')
    await assert.rejects(a.tool('biff_talk_start', { to: 'kai', opening: 'malformed' }), /Check delivery/)
    assert.equal(f.calls().filter((args: string[]) => args.includes('talk')).length, 1)
  } finally {
    await a.shutdown()
  }
})

await test('talk cannot send into another conversation or invite after hangup', async (t: TestContext) => {
  const { session, calls, notices } = host(t)
  const a = session('a'),
    b = session('b')
  await a.command('connect')
  await b.command('connect')
  await a.command('talk kai:tty2 hello there')
  assert.deepEqual(calls().at(-1)?.slice(2), ['--json', 'session', 'talk', '--', 'kai:tty2', 'hello there'])
  await b.command('talk-send private')
  assert.equal(notices.at(-1)?.severity, 'error')
  await assert.rejects(a.tool('biff_talk_end', {}, AbortSignal.abort()), /abort/i)
  await a.command('talk-send second line')
  assert.deepEqual(calls().at(-1)?.slice(2), ['session', 'talk', '--line', '--', 'kai:tty2', 'second line'])
  await a.command('talk-read')
  await a.command('talk-end')
  const before = calls().length
  await a.command('talk-send after')
  await a.command('talk-send end')
  await a.command('talk --help')
  assert.equal(calls().length, before)
  await a.shutdown()
  await b.shutdown()
})

type Listener = (event: unknown) => void

await test('a panel requests facts for its own session without exposing mail or plans', async (t: TestContext) => {
  const listeners = new Map<string, Listener>()
  const facts: unknown[] = []
  const fixture = host(t, {
    on(name: string, listener: Listener): () => void {
      listeners.set(name, listener)
      return () => {
        listeners.delete(name)
      }
    },
    emit(name: string, event: unknown): void {
      if (name === 'punt-panel:biff:available') return
      assert.equal(name, 'punt-panel:biff')
      if (event && typeof event === 'object' && 'online' in event) {
        const online = event.online
        assert.ok(online && typeof online === 'object' && 'at' in online)
        assert.ok(typeof online.at === 'number' && online.at > 0 && online.at <= Date.now())
        facts.push({ ...event, online: { ...online, at: 0 } })
      } else facts.push(event)
    },
  })
  const session = fixture.session('alpha')
  await session.command('connect')
  const ready = required(listeners.get('punt-panel:ready'))
  ready({ session: 'other' })
  assert.deepEqual(facts, [])
  ready({ session: 'alpha' })
  async function waitFor(count: number): Promise<void> {
    for (let i = 0; facts.length < count && i < 300; i++) await delay(50)
    assert.equal(facts.length, count)
  }
  await waitFor(1)
  assert.deepEqual(facts, [
    {
      session: 'alpha',
      connected: true,
      wake: 'off',
      online: { count: 2, at: 0 },
      mailbox: { user: 'pi', tty: 'dev', repo: 'demo', count: 3, isTaking: false },
    },
  ])
  const refresh = required(listeners.get('punt-panel:biff:refresh'))
  ready(null)
  for (const fault of ['status', 'roster', 'foreign']) {
    writeFileSync(join(fixture.cwd, 'fault'), fault)
    const expected = facts.length + 1
    refresh({ session: 'alpha' })
    refresh({ session: 'alpha' })
    await waitFor(expected)
    assert.deepEqual(facts.at(-1), { session: 'alpha', connected: true, unavailable: true })
  }
  rmSync(join(fixture.cwd, 'fault'))
  await session.command('read')
  await waitFor(5)
  assert.deepEqual(facts.at(-1), facts[0])
  await session.command('tty desk')
  await waitFor(6)
  await session.command('mesg y')
  await waitFor(7)
  refresh({ session: 'alpha' })
  await session.command('disconnect')
  assert.deepEqual(facts.at(-1), { session: 'alpha', connected: false })
  await session.shutdown()
  assert.equal(listeners.size, 0)
})

await test('watch reports waiting mail, Talk, wall and relay state without consuming or waking', async (t: TestContext) => {
  const sent: unknown[] = []
  const f = host(t, undefined, { sent, idle: () => true })
  writeFileSync(join(f.cwd, 'watch-mode'), 'ready')
  const a = f.session('notices')
  try {
    await a.command('wake-on')
    await a.command('connect')
    const expectNotice = async (pattern: RegExp): Promise<void> => {
      const found = () => f.notices.some((n: Notice) => pattern.test(n.message))
      for (let i = 0; i < 100 && !found(); i++) await delay(25)
      assert.ok(found(), String(pattern))
    }
    await expectNotice(/3 unread/)
    for (const [kind, pattern] of [
      ['talk_invite', /Talk invitation/],
      ['talk_accept', /Talk accepted/],
      ['talk_line', /Talk activity/],
      ['talk_end', /Talk ended/],
      ['wall', /biff:wall/],
      ['degraded', /relay unavailable/],
      ['recovered', /relay recovered/],
    ] as const) {
      writeFileSync(join(f.cwd, 'next'), kind)
      renameSync(join(f.cwd, 'next'), join(f.cwd, 'push'))
      await expectNotice(pattern)
    }
    assert.equal(sent.length, 0)
    assert.ok(!f.calls().some((args: string[]) => args.includes('read') || args.includes('talk-read')))
  } finally {
    await a.shutdown()
  }
})

await test('mail bursts do not starve a slow status request', async (t: TestContext) => {
  const sent: unknown[] = []
  const f = host(t, undefined, { sent, idle: () => true })
  const a = f.session('burst')
  const hold = join(f.cwd, 'hold-status')
  const wait = async (probe: () => boolean): Promise<void> => {
    for (let i = 0; i < 150 && !probe(); i++) await delay(25)
    assert.ok(probe())
  }
  const status = (): number => f.calls().filter((args: string[]) => args[3] === 'status').length
  try {
    writeFileSync(join(f.cwd, 'watch-mode'), 'ready')
    await a.command('connect')
    await a.command('wake-on')
    await wait(() => f.calls().some((args: string[]) => args[3] === 'who'))
    writeFileSync(hold, '')
    const before = status()
    writeFileSync(join(f.cwd, 'count'), '4')
    for (let i = 0; i < 3; i++) {
      writeFileSync(join(f.cwd, 'push'), 'mail')
      await wait(() => !readdirSync(f.cwd).includes('push'))
      await wait(() => status() > before)
    }
    await delay(300)
    assert.equal(status(), before + 1)
    rmSync(hold)
    await wait(() => sent.length === 1)
    await wait(() => status() === before + 2)
  } finally {
    rmSync(hold, { force: true })
    await a.shutdown()
  }
})

await test('a mail push wakes once without a poll even when a roster read is pending', async (t: TestContext) => {
  const sent: unknown[] = []
  const f = host(t, undefined, { sent, idle: () => true })
  t.mock.timers.enable({ apis: ['setInterval'] })
  writeFileSync(join(f.cwd, 'watch-mode'), 'ready')
  writeFileSync(join(f.cwd, 'hold-roster'), '')
  const a = f.session('push')
  try {
    await a.command('wake-on')
    await a.command('connect')
    const waitFor = async (probe: () => boolean): Promise<void> => {
      for (let i = 0; i < 120 && !probe(); i++) await delay(30)
      assert.ok(probe())
    }
    await waitFor(() => f.calls().some((args: string[]) => args[3] === 'who'))
    assert.deepEqual(
      f
        .calls()
        .filter((args: string[]) => args[1] === '--session')
        .map((args: string[]) => args.slice(3)),
      [
        ['status', '--passive'],
        ['who', '--passive'],
      ],
    )
    writeFileSync(join(f.cwd, 'count'), '4')
    writeFileSync(join(f.cwd, 'push'), 'mail')
    await waitFor(() => readdirSync(f.cwd).includes('pushed'))
    rmSync(join(f.cwd, 'hold-roster'))
    await waitFor(() => sent.length > 0)
    assert.equal(sent.length, 1)
    assert.ok(!f.calls().some((args: string[]) => args[2] === 'read'))
  } finally {
    await a.shutdown()
  }
})

await test('wake is opt-in per conversation, survives reload and never replays a count', async (t: TestContext) => {
  const sent: unknown[] = []
  const listeners = new Map<string, Listener>()
  const counts: unknown[] = []
  let idle = true
  const f = host(
    t,
    {
      on(name: string, listener: Listener): () => void {
        listeners.set(name, listener)
        return () => {
          listeners.delete(name)
        }
      },
      emit(name: string, value: unknown): void {
        if (name === 'punt-panel:biff') counts.push(value)
      },
    },
    { sent, idle: () => idle },
  )
  t.mock.timers.enable({ apis: ['setInterval'] })
  writeFileSync(join(f.cwd, 'watch-mode'), 'ready')
  const a = f.session('alpha')
  async function observe(n: number): Promise<void> {
    writeFileSync(join(f.cwd, 'count'), String(n))
    const before = counts.length
    if (n === 4) t.mock.timers.tick(15000)
    else required(listeners.get('punt-panel:biff:refresh'))({ session: 'alpha' })
    for (let i = 0; i < 120 && counts.length === before; i++) await delay(50)
    assert.ok(counts.length > before)
  }
  try {
    t.mock.timers.tick(15000)
    await a.command('connect')
    await observe(3)
    await observe(4)
    assert.deepEqual(sent, [])
    await a.command('wake-on')
    await observe(4)
    assert.equal(sent.length, 0)
    await observe(5)
    assert.equal(sent.length, 1)
    assert.deepEqual(sent, [
      {
        msg: {
          customType: 'biff-inbox',
          content: 'Biff inbox update. Call biff_read to retrieve new mail.',
          display: true,
          details: {},
        },
        options: { deliverAs: 'followUp', triggerTurn: true },
      },
    ])
    assert.ok(!f.calls().some((args: string[]) => args.includes('read')))
    idle = false
    await observe(6)
    const id = required(f.calls().find((args: string[]) => args[2] === 'watch')?.[1])
    writeFileSync(join(f.cwd, 'sessions'), JSON.stringify([{ id, user: 'pi', state: 'live' }]))
    writeFileSync(join(f.cwd, 'fail'), '')
    await a.command('plan rejected')
    rmSync(join(f.cwd, 'fail'))
    idle = true
    await a.command('retry')
    await observe(6)
    assert.equal(sent.length, 2)
    idle = false
    await observe(7)
    await a.command('wake-off')
    idle = true
    await observe(7)
    assert.equal(sent.length, 2)
    await a.command('wake')
  } finally {
    await a.shutdown()
  }
  const b = f.session('beta')
  await b.command('wake-off')
  await b.shutdown()
  const resumed = f.session('alpha')
  try {
    await resumed.who()
    await observe(7)
    await observe(8)
    assert.equal(sent.length, 3)
    await resumed.command('wake-off')
  } finally {
    await resumed.shutdown()
  }
})

await test('the checkout cannot supply the CLI or the watch through a relative PATH entry', async (t: TestContext) => {
  const f = host(t, undefined, { sent: [], idle: () => true })
  const bin = join(f.cwd, 'local-bin')
  mkdirSync(bin)
  writeFileSync(join(bin, 'biff'), '#!/bin/sh\necho wrong >> intercepted\nexit 1\n', { mode: 0o700 })
  process.env.PATH = `local-bin::${required(process.env.PATH)}`
  writeFileSync(join(f.cwd, 'watch-mode'), 'ready')
  const a = f.session('trusted-path')
  try {
    await a.command('connect')
    assert.ok(!readdirSync(f.cwd).includes('intercepted'))
    await a.who()
    for (let i = 0; i < 100 && !f.calls().some((args: string[]) => args[2] === 'watch'); i++) await delay(25)
    assert.ok(f.calls().some((args: string[]) => args[2] === 'watch'))
    assert.ok(!readdirSync(f.cwd).includes('intercepted'))
  } finally {
    await a.shutdown()
  }
})

await test(
  'Linux USERGROUPS resolves a real 0775 user install',
  { skip: process.platform !== 'linux' },
  async (t: TestContext) => {
    const uid = process.getuid?.()
    const gid = process.getgid?.()
    const accounts = readFileSync('/etc/passwd', 'utf8')
      .split('\n')
      .map((row: string) => row.split(':'))
      .filter((row: string[]) => row[3] === String(gid))
    const groups = readFileSync('/etc/group', 'utf8')
      .split('\n')
      .map((row: string) => row.split(':'))
      .filter((row: string[]) => row[2] === String(gid))
    const user = accounts[0]?.[0]
    if (
      !uid ||
      !user ||
      accounts.length !== 1 ||
      accounts[0]?.[2] !== String(uid) ||
      groups.length !== 1 ||
      groups[0]?.[0] !== user ||
      (groups[0]?.[3] !== '' && groups[0]?.[3] !== user)
    ) {
      t.skip('Requires a non-root account with a private same-name primary group')
      return
    }
    const f = host(t)
    const bin = join(f.cwd, '.local', 'bin')
    mkdirSync(bin, { recursive: true })
    const candidate = join(bin, 'biff')
    renameSync(join(f.cwd, 'biff'), candidate)
    for (const path of [bin, candidate]) {
      chmodSync(path, '775')
      const stat = fs.statSync(path)
      assert.deepEqual([stat.uid, stat.gid, stat.mode & 0o777], [uid, gid, 0o775])
    }
    process.env.PATH = `${bin}:${dirname(process.execPath)}:/usr/bin:/bin`
    const a = f.session('linux-usergroups')
    try {
      await a.command('connect')
      await a.who()
      assert.deepEqual(
        f.calls().map((args: string[]) => args[2]),
        ['allocate', 'who'],
      )
    } finally {
      await a.shutdown()
    }
  },
)

for (const membership of [
  'private',
  'private trailing slash',
  'private Linuxbrew',
  'explicit member',
  'other primary',
  'world writable',
  'missing database',
]) {
  await test(`group-writable user install: ${membership}`, async (t: TestContext) => {
    const f = host(t)
    const bin = join(f.cwd, membership === 'private Linuxbrew' ? 'linuxbrew/.linuxbrew' : '.local', 'bin')
    mkdirSync(bin, { recursive: true })
    const candidate = join(bin, 'biff')
    renameSync(join(f.cwd, 'biff'), candidate)
    chmodSync(bin, '775')
    chmodSync(candidate, membership === 'world writable' ? '777' : '775')
    const { uid, gid } = fs.statSync(candidate)
    assert.equal(gid, process.getgid?.())
    const original = fs.readFileSync
    const reader = t.mock.method(fs, 'readFileSync', (path: unknown, ...args: unknown[]) => {
      if (path === '/etc/group') {
        if (membership === 'missing database') throw new Error('unavailable')
        return `tester:x:${gid}:${membership === 'explicit member' ? 'other' : ''}\n`
      }
      if (path === '/etc/passwd')
        return (
          `tester:x:${uid}:${gid}::/home/tester:/bin/sh\n` +
          (membership === 'other primary' ? `other:x:${uid + 1}:${gid}::/home/other:/bin/sh\n` : '')
        )
      return Reflect.apply(original, fs, [path, ...args]) as unknown
    })
    syncBuiltinESMExports()
    process.env.PATH = `${bin}${membership === 'private trailing slash' ? '/' : ''}:${dirname(process.execPath)}:/usr/bin:/bin`
    const a = f.session('private-group')
    try {
      await a.command('connect')
      if (membership.startsWith('private')) {
        assert.equal(f.calls().length, 1)
        await a.who()
      } else {
        assert.deepEqual(f.calls(), [])
        const message = required(f.notices.at(-1)).message
        assert.match(message, /Found .*biff.*refused/i)
        assert.ok(message.includes(bin))
        assert.match(message, membership === 'world writable' ? /0777/ : /0775/)
        assert.match(message, /retrying/i)
      }
    } finally {
      await a.shutdown()
      reader.mock.restore()
      syncBuiltinESMExports()
    }
  })
}

await test('the Node interpreter fallback cannot supply an excluded CLI', async (t: TestContext) => {
  const f = host(t)
  const original = process.execPath
  symlinkSync(original, join(f.cwd, 'node'))
  process.env.PATH = join(f.cwd, 'missing')
  const a = f.session('node-fallback')
  try {
    process.execPath = join(f.cwd, 'node')
    await a.command('connect')
    assert.deepEqual(f.calls(), [])
  } finally {
    process.execPath = original
    await a.shutdown()
  }
})

await test('a timed out session end reports the CLI deadline', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('deadline')
  await a.command('connect')
  const marker = join(f.cwd, 'timeout-end')
  writeFileSync(marker, '')
  try {
    await a.command('disconnect')
    assert.match(required(f.notices.at(-1)).message, /Biff off.*timed out after 15 seconds/)
  } finally {
    rmSync(marker)
    await a.shutdown()
  }
})

await test('missing CLI during disconnect does not promise a reconnect', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('missing-end')
  await a.command('connect')
  const path = required(process.env.PATH)
  try {
    process.env.PATH = join(f.cwd, 'missing')
    await a.command('disconnect')
    const message = required(f.notices.at(-1)).message
    assert.match(message, /Biff off.*install Biff/)
    assert.doesNotMatch(message, /retrying connection/)
  } finally {
    process.env.PATH = path
    await a.shutdown()
  }
})

for (const entry of ['directory', 'file']) {
  await test(`a group-writable ${entry} cannot supply Biff`, async (t: TestContext) => {
    const f = host(t)
    const gid = process.getgid
    assert.ok(gid)
    process.getgid = () => -1
    t.after((): void => {
      process.getgid = gid
    })
    const bin = join(f.cwd, 'shared-bin')
    mkdirSync(bin, { mode: 0o755 })
    const candidate = join(bin, 'biff')
    writeFileSync(candidate, '#!/bin/sh\necho wrong >> intercepted\nexit 1\n', { mode: 0o755 })
    chmodSync(entry === 'file' ? candidate : bin, '775')
    process.env.PATH = `${bin}:${required(process.env.PATH)}`
    const a = f.session('shared')
    try {
      await a.command('connect')
      assert.ok(!readdirSync(f.cwd).includes('intercepted'))
      await a.who()
    } finally {
      await a.shutdown()
    }
  })
}

for (const mode of ['missing', 'broken interpreter']) {
  await test(`watch and status losing the CLI after allocation recheck the old ID before reconnecting: ${mode}`, async (t: TestContext) => {
    let available: Listener | undefined
    let unavailable = false
    const f = host(
      t,
      {
        on(name: string, listener: Listener): () => void {
          if (name === 'punt-panel:ready') available = listener
          return () => {
            available = undefined
          }
        },
        emit(_name: string, data: unknown): void {
          if (data && typeof data === 'object' && 'unavailable' in data) unavailable = true
        },
      },
      { sent: [], idle: () => true },
    )
    symlinkSync(process.execPath, join(f.cwd, 'node'))
    process.env.PATH = f.cwd
    const cli = join(f.cwd, 'biff')
    const missing = join(f.cwd, 'vanish')
    writeFileSync(missing, mode)
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const a = f.session('watch-error')
    try {
      await a.command('connect')
      required(available)({ session: 'watch-error' })
      for (let i = 0; i < 100 && !unavailable; i++) await delay(25)
      assert.ok(unavailable)
      if (mode === 'broken interpreter') {
        for (
          let i = 0;
          i < 80 && !f.notices.some((n: Notice) => n.message.includes('listener reconnecting'));
          i++
        )
          await delay(25)
        assert.ok(f.notices.some((n: Notice) => n.message.includes('ENOENT')))
      }
      assert.ok(f.notices.some((n: Notice) => /Cannot check Biff mail.*install Biff/.test(n.message)))
      await a.command('status')
      assert.match(required(f.notices.at(-1)).message, /reconnecting/)
      rmSync(missing)
      renameSync(`${cli}.hidden`, cli)
      writeFileSync(join(f.cwd, 'watch-mode'), 'ready')
      t.mock.timers.tick(1000)
      await a.who()
      const requests = f.calls().filter((args: string[]) => args[1] === 'session')
      assert.deepEqual(
        requests.map((args: string[]) => args[2]),
        ['allocate', 'ls', 'allocate'],
      )
    } finally {
      await a.shutdown()
    }
  })
}

await test('listener failure warns once, reports lost Talk and recovers without repeated Connected notices', async (t: TestContext) => {
  const f = host(t, undefined, { sent: [], idle: () => true })
  t.mock.timers.enable({ apis: ['setTimeout'] })
  writeFileSync(join(f.cwd, 'watch-mode'), 'ready')
  const a = f.session('watch-loss')
  const wait = async (probe: () => boolean): Promise<void> => {
    for (let i = 0; i < 120 && !probe(); i++) await delay(25)
    assert.ok(probe())
  }
  const notices = (text: string): number => f.notices.filter((n: Notice) => n.message.includes(text)).length
  const watchers = (): number => f.calls().filter((args: string[]) => args[2] === 'watch').length
  try {
    await a.command('connect')
    writeFileSync(
      join(f.cwd, 'sessions'),
      JSON.stringify([{ id: 'cli-0000000000000001', user: 'pi', state: 'live' }]),
    )
    await wait(() => watchers() === 1 && notices('3 unread') === 1)
    writeFileSync(join(f.cwd, 'push'), 'wall')
    await wait(() => notices('Biff wall updated') === 1)
    await a.command('talk kai:tty2')
    writeFileSync(join(f.cwd, 'watch-error'), '')
    await wait(() => notices('Subscription refused') > 0)
    assert.equal(notices('Talk interrupted'), 1)
    await a.command('status')
    assert.match(required(f.notices.at(-1)).message, /listener reconnecting/)
    t.mock.timers.tick(1000)
    await wait(() => watchers() === 2)
    await delay(250)
    rmSync(join(f.cwd, 'watch-error'))
    t.mock.timers.tick(2000)
    await wait(() => notices('listener restored') === 1)
    const subscriptions = f.calls().filter((args: string[]) => args[2] === 'watch')
    assert.equal(subscriptions.length, 3)
    const watcher = required(subscriptions[0]?.[4])
    assert.match(watcher, /^[a-f0-9-]{36}$/)
    for (const args of subscriptions) assert.deepEqual(args.slice(3), ['--client-id', watcher])
    writeFileSync(join(f.cwd, 'push'), 'wall')
    await wait(() => notices('Biff wall updated') === 2)
    assert.equal(notices('Subscription refused'), 1)
    assert.equal(notices('Connected:'), 1)
    await a.command('status')
    assert.match(required(f.notices.at(-1)).message, /listener ready/)
  } finally {
    await a.shutdown()
  }
})

await test('watch recovers after a stalled listener and a missing executable', async (t: TestContext) => {
  const f = host(t, undefined, { sent: [], idle: () => true })
  const originalPath = required(process.env.PATH)
  const mode = join(f.cwd, 'watch-mode')
  writeFileSync(mode, 'stalled')
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const a = f.session('listener')
  try {
    await a.command('connect')
    async function until(test: () => boolean): Promise<void> {
      for (let i = 0; i < 200 && !test(); i++) await delay(25)
      assert.ok(test())
    }
    await until(() => f.calls().some((args: string[]) => args[2] === 'watch'))
    await assert.rejects(a.tool('biff_talk_read', {}), /listener/)
    await delay(100)
    process.env.PATH = join(f.cwd, 'empty')
    t.mock.timers.tick(15000)
    await delay(250)
    t.mock.timers.tick(1000)
    await delay(250)
    process.env.PATH = originalPath
    writeFileSync(mode, 'ready')
    t.mock.timers.tick(2000)
    await until(() => f.calls().filter((args: string[]) => args[2] === 'watch').length === 2)
    await delay(100)
    await a.tool('biff_talk_read', {})
    await a.command('disconnect')
  } finally {
    process.env.PATH = originalPath
    await a.shutdown()
  }
})

await test('wake retries unavailable storage and refuses arguments without changing consent', async (t: TestContext) => {
  const f = host(t)
  const agent = join(f.cwd, '.pi', 'agent')
  mkdirSync(agent, { recursive: true })
  const directory = join(agent, 'biff-wake')
  writeFileSync(directory, 'blocked')
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const a = f.session('recovery')
  assert.match(required(f.notices.at(-1)).message, /Cannot read Biff wake/)
  await a.command('wake-on extra')
  assert.equal(f.notices.at(-1)?.severity, 'error')
  await a.command('wake-on')
  assert.match(required(f.notices.at(-2)).message, /not saved/)
  t.mock.timers.tick(1000)
  rmSync(directory)
  t.mock.timers.tick(2000)
  const file = join(directory, required(readdirSync(directory)[0]))
  writeFileSync(join(file, 'block'), 'blocked')
  await a.command('wake-off')
  assert.match(required(f.notices.at(-1)).message, /wake off/)
  rmSync(join(file, 'block'))
  t.mock.timers.tick(1000)
  assert.deepEqual(readdirSync(directory), [])
  await a.shutdown()
})

function host(
  t: TestContext,
  events?: { on(name: string, listener: Listener): () => void; emit(name: string, event: unknown): void },
  wake?: { sent: unknown[]; idle(): boolean },
): Fixture {
  const cwd = mkdtempSync(join(tmpdir(), 'biff-pi-test-'))
  t.after(() => rmSync(cwd, { recursive: true }))
  // Node 22.19 has no MockTracker.property. Restore even after a failed assertion.
  const original = process.env
  t.after((): void => {
    process.env = original
  })
  process.env = {
    ...process.env,
    HOME: cwd,
    PI_CODING_AGENT_DIR: join(cwd, '.pi', 'agent'),
    PATH: `${cwd}:${process.env.PATH}`,
    BIFF_SESSION: 'someone-else',
    CLAUDE_CODE_SESSION_ID: 'inherited',
  }
  const hooks: Partial<Record<'session_start' | 'session_shutdown', Hook>> = {}
  const commands: Record<string, Parameters<Host['registerCommand']>[1]> = {}
  const tools: Record<string, Tool> = {}
  const notices: Notice[] = []
  biff({
    ...(events ? { events } : {}),
    ...(wake
      ? {
          sendMessage: (msg: unknown, options: unknown): void => {
            wake.sent.push({ msg, options })
          },
        }
      : {}),
    on: (name: Parameters<Host['on']>[0], handler: Hook): void => {
      hooks[name] = handler
    },
    registerCommand: (name: string, spec: Parameters<Host['registerCommand']>[1]) => {
      commands[name] = spec
    },
    registerTool: (tool: Tool) => {
      tools[tool.name] = tool
    },
  })
  function session(id: string): Session {
    const ctx: Parameters<Hook>[1] = {
      cwd,
      sessionManager: { getSessionId: () => id },
      ...(wake ? { isIdle: wake.idle } : {}),
      ui: {
        notify: (message: string, severity: 'info' | 'warning' | 'error' | undefined) => {
          notices.push({ message, severity })
        },
      },
    }
    assert.equal(required(hooks.session_start)({}, ctx), undefined)
    return {
      command: (input: string) => {
        const verb = required(input.split(/\s+/, 1)[0])
        return required(commands[`biff:${verb}`]).handler(input.slice(verb.length).trimStart(), ctx)
      },
      shutdown: () => required(hooks.session_shutdown)({}, ctx),
      who: (signal?: AbortSignal) => required(tools.biff_who).execute('call', {}, signal, null, ctx),
      tool: (name: string, params: unknown, signal?: AbortSignal) =>
        required(tools[name]).execute('call', params, signal, null, ctx),
    }
  }
  writeFileSync(`${cwd}/log`, '')
  writeFileSync(
    `${cwd}/biff`,
    `#!/usr/bin/env node
import fs from 'node:fs';
if (process.env.BIFF_SESSION || process.env.CLAUDE_CODE_SESSION_ID) process.exit(1);
const args = process.argv.slice(2);
if (args.shift() !== '--user' || args.shift() !== 'pi') process.exit(2);
fs.appendFileSync('log', JSON.stringify(args) + '\\n');
if(args[2]==='watch' && fs.existsSync('watch-mode')) {
  function checkListener(){
    if(fs.existsSync('watch-error')){console.error('\\x1b[31mSubscription refused\\x1b[0m');process.exit(1)}
  }
  checkListener();
  if(fs.readFileSync('watch-mode','utf8')==='ready') console.log(JSON.stringify({seq:0,kind:'unread',data:{count:3}}));
  else {console.log('malformed'); console.log('null');}
  setInterval(()=>{
    checkListener();
    if(!fs.existsSync('push'))return;
    fs.renameSync('push','pushed');
    const kind=fs.readFileSync('pushed','utf8');
    console.log(JSON.stringify({seq:1,kind,data:null}));
  },30);
  await new Promise(()=>{});
}
if (args[0] === '--json' && args[1] === '--session') {
  if(args[3]==='status')while(fs.existsSync('hold-status'))await new Promise(resolve=>setTimeout(resolve,25));
  if(args[3]==='who')while(fs.existsSync('hold-roster'))await new Promise(resolve=>setTimeout(resolve,25));
  const report = {user:'pi',arrival_mark:fs.existsSync('mark')?Number(fs.readFileSync('mark','utf8')):0,session_key:'pi:one',tty_name:'dev',unread:fs.existsSync('count') ? Number(fs.readFileSync('count','utf8')) : 3,wall:'private'};
  const roster = [{user:'alex',tty:'two',tty_name:'dev',biff_enabled:true,repo:'other'},
    {user:'pi',tty:'one',tty_name:'dev',repo:'demo',biff_enabled:false,plan:'private'}];
  const fault=fs.existsSync('fault') ? fs.readFileSync('fault','utf8') : '';
  if(fault==='unreachable'||fault==='denied') {
    console.log(JSON.stringify({error:fault==='denied'?'no usable config':'biffd is not answering; start it with: biff daemon serve'}));process.exit(fault==='denied'?3:1);
  }
  if (fault==='foreign') report.session_key='alex:absent';
  console.log(JSON.stringify(args[3] === 'status' ? (fault==='status'?{}:report) : (fault==='roster'?{}:roster)));
  process.exit(0);
}
if(fs.existsSync('refusal') && args.includes('--json')) {
 console.log(JSON.stringify({error:fs.readFileSync('refusal','utf8')})); process.exit(process.env.BIFF_CLI_OUTCOMES==='1'?3:1);
}
if (args[3] === 'end' && fs.existsSync('deny-release')) fs.chmodSync('.punt-labs/biff/pi',0o500);
if (args[2] === 'allocate' && fs.existsSync('deny-confirmation')) fs.chmodSync('.punt-labs/biff/pi',0o500);
if (args[2] === 'allocate' && fs.existsSync('ended')) {
  console.log(JSON.stringify({code:'allocation_ended'}));
  process.exit(3);
}
if (args[2] === 'allocate' && fs.existsSync('lost')) {
  fs.appendFileSync('created', (args[4] ?? 'automatic') + '\\n');
  process.exit(1);
}
if(fs.existsSync('hold-send') && (args.includes('write')||args.includes('talk'))) {
 fs.writeFileSync('sent','');
 while(fs.existsSync('hold-send'))await new Promise(resolve=>setTimeout(resolve,20));
}
if(args[2]==='--json' && args[4]==='talk') {
 if(args.includes('malformed')) {console.log('{}');process.exit(0)}
 const pending=args.includes('pending'), busy=args.includes('busy');
 console.log(JSON.stringify({joined:!busy,peer:busy?'other:tty2':'kai:tty2',phase:pending||busy?'connected':'inviting',error:pending||busy,text:pending?'Opening line pending':busy?'Already in a talk':'Invite sent'}));
 process.exit(pending||busy?3:0);
}
if (args.includes('refused-line')) { console.error('Your line remains queued; do not send it again.'); process.exit(3) }
if (fs.existsSync('timeout-end') && args[3]==='end') await new Promise(resolve=>setTimeout(resolve,30000));
if (fs.existsSync('diagnostic')) {
  const error=fs.readFileSync('diagnostic','utf8');
  if(args[0]==='--json') console.log(JSON.stringify({error}));
  else console.error('Error: '+error);
  process.exit(fs.existsSync('outage') ? 1 : 3);
}
if (fs.existsSync('fail')) process.exit(1);
if (args[2] === 'ls') {
  console.log(fs.existsSync('sessions') ? fs.readFileSync('sessions','utf8') : '[]');
  process.exit(0);
}
if(fs.existsSync('lost-ack') && (args.includes('read')||args.includes('talk-read'))) {
 console.log(args.includes('read')?JSON.stringify({text:'printed batch',more:0}):'printed batch');
 console.error('biffd HTTP connection failed');process.exit(1);
}
if(fs.existsSync('defer-exit') && (args.includes('read')||args.includes('talk-read'))) {
  console.log(args.includes('--page') ? JSON.stringify({text:'confirmed line',more:0}) : 'confirmed line');
  fs.writeFileSync('delivered','');
  while(fs.existsSync('defer-exit'))await new Promise(resolve=>setTimeout(resolve,20));
  process.exit(0);
}
if(args[2]==='read' && args.includes('--page')) {
  const more=fs.existsSync('more')?Number(fs.readFileSync('more','utf8')):0;
  if(fs.existsSync('after-read')) fs.copyFileSync('after-read','count');
  console.log(JSON.stringify({text:fs.existsSync('large')?'x'.repeat(300000):'data',more}));
} else if (args[2] === 'read' && fs.existsSync('large')) console.log('x'.repeat(300000));
else if (args[0] === '--json' && !fs.existsSync('invalid')) {
  const n = fs.readFileSync('log','utf8').trim().split('\\n').length;
  const user = fs.existsSync('foreign') ? 'someone-else' : 'pi';
  if(fs.existsSync('vanish')) {
    fs.renameSync('biff','biff.hidden');
    if(fs.readFileSync('vanish','utf8')==='broken interpreter')fs.writeFileSync('biff','#!/missing/biff-test-python\\n',{mode:0o700});
  }
  const state = fs.existsSync('dormant') ? 'dormant' : 'live';
  console.log(JSON.stringify({id:'cli-'+String(n).padStart(16,'0'),state,user,name:'tty'+n}));
} else console.log('\\x1b[31mdata\\x1b[0m');
`,
    { mode: 0o700 },
  )
  const args = Type.Array(Type.String())
  const calls = (): string[][] =>
    readFileSync(`${cwd}/log`, 'utf8')
      .split('\n')
      .filter(Boolean)
      .map((line: string) => {
        const value: unknown = JSON.parse(line)
        assert.ok(Value.Check(args, value))
        return value
      })
  return { session, calls, tools, notices, cwd }
}

for (const name of ['biff_write', 'biff_talk_start']) {
  await test(`late cancellation of ${name} retains the dispatched result`, async (t: TestContext) => {
    const f = host(t)
    const a = f.session('sending')
    const hold = join(f.cwd, 'hold-send')
    try {
      await a.command('connect')
      writeFileSync(hold, '')
      const c = new AbortController()
      const params = name === 'biff_write' ? { to: 'kai', message: 'first' } : { to: 'kai', opening: 'first' }
      await assert.rejects(a.tool(name, params, AbortSignal.abort()), /abort/i)
      const reply = a.tool(name, params, c.signal)
      for (let i = 0; i < 150 && !readdirSync(f.cwd).includes('sent'); i++) await delay(25)
      assert.ok(readdirSync(f.cwd).includes('sent'))
      c.abort()
      rmSync(hold)
      assert.equal(required((await reply).content[0]).text, name === 'biff_write' ? 'data' : 'Invite sent')
      assert.equal(f.calls().length, 2)
      if (name === 'biff_talk_start') {
        await a.command('talk-send next')
        assert.deepEqual(f.calls().at(-1)?.slice(-2), ['kai:tty2', 'next'])
      }
    } finally {
      rmSync(hold, { force: true })
      await a.shutdown()
    }
  })
}

await test('refusals preserve the connection and report only clean diagnostics, unlike outages', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('refusal')
  const path = join(f.cwd, 'diagnostic')
  try {
    await a.command('connect')
    writeFileSync(path, '\x1b[31mOutbox full\x1b[0m')
    await assert.rejects(a.tool('biff_write', { to: 'alex', message: 'secret' }), {
      message: 'Error: Outbox full',
    })
    rmSync(path)
    await a.command('who')
    assert.equal(required(f.notices.at(-1)).message, 'data')
    writeFileSync(path, 'Your line to kai was not sent: the connection failed again')
    await assert.rejects(
      a.tool('biff_write', { to: 'kai', message: 'secret' }),
      /the connection failed again/,
    )
    writeFileSync(join(f.cwd, 'outage'), '')
    writeFileSync(path, 'biffd HTTP connection failed')
    await assert.rejects(a.tool('biff_write', { to: 'alex', message: 'secret' }), /retrying connection only/)
    rmSync(path)
    assert.equal(f.calls().filter((args: string[]) => args[2] === 'write').length, 3)
  } finally {
    await a.shutdown()
  }
})

await test('JSON refusals explain registration and Talk without claiming uncertain delivery', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('json-refusal')
  const file = join(f.cwd, 'refusal')
  try {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    writeFileSync(file, 'pi is not a registered agent in this checkout')
    await a.command('connect')
    assert.match(required(f.notices.at(-1)).message, /not a registered agent/)
    t.mock.timers.tick(1000)
    await a.command('status')
    assert.equal(f.calls().filter((args: string[]) => args.includes('allocate')).length, 2)
    assert.equal(f.notices.filter((n: Notice) => n.message.includes('not a registered agent')).length, 1)
    await a.command('disconnect')
    assert.equal(required(f.notices.at(-1)).message, 'Disconnected')
    rmSync(file)
    await a.command('connect')
    writeFileSync(file, 'Your line was not sent: staging says connection refused')
    await assert.rejects(a.tool('biff_talk_start', { to: 'kai' }), /staging says connection refused/)
    rmSync(file)
    await a.who()
  } finally {
    await a.shutdown()
  }
})

for (const reason of [
  'write got no reply from biffd within 10s; it may be stuck on a slow relay',
  'biffd closed the connection',
  'biffd returned HTTP 410; session binding lost',
  'biffd is not answering on 127.0.0.1:8424',
]) {
  await test(`transport failure warns without replay: ${reason}`, async (t: TestContext) => {
    const f = host(t)
    const a = f.session('outage')
    const file = join(f.cwd, 'diagnostic')
    try {
      await a.command('connect')
      writeFileSync(join(f.cwd, 'outage'), '')
      writeFileSync(file, reason)
      await assert.rejects(
        a.tool('biff_write', { to: 'kai', message: 'notice' }),
        /Check delivery before resending/,
      )
      assert.equal(f.calls().length, 2)
    } finally {
      rmSync(file, { force: true })
      await a.shutdown()
    }
  })
}

await test('only a confirmed ended allocation permits retry with another key', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('expired')
  t.mock.timers.enable({ apis: ['setTimeout'] })
  writeFileSync(join(f.cwd, 'lost'), '')
  await a.command('connect')
  rmSync(join(f.cwd, 'lost'))
  writeFileSync(join(f.cwd, 'ended'), '')
  await a.command('retry')
  assert.equal(f.calls()[0]?.[4], f.calls()[1]?.[4])
  rmSync(join(f.cwd, 'ended'))
  t.mock.timers.tick(1000)
  await a.who()
  const allocations = f.calls().filter((args: string[]) => args[2] === 'allocate')
  assert.equal(allocations.length, 3)
  assert.notEqual(allocations[2]?.[4], allocations[1]?.[4])
  await a.shutdown()
})

await test('a lost replacement resumes its key after reload without touching the expired ID', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('replace')
  await a.command('connect')
  writeFileSync(join(f.cwd, 'lost'), '')
  await a.command('retry')
  const replacing = required(f.calls().at(-1))
  assert.equal(replacing[2], 'allocate')
  await a.shutdown()
  rmSync(join(f.cwd, 'lost'))
  const next = f.session('replace')
  await next.who()
  assert.deepEqual(f.calls()[3], replacing)
  assert.deepEqual(f.calls()[1], ['--json', 'session', 'ls', '--here'])
  await next.shutdown()
})

await test('a push during an outstanding read reconciles once after the page returns', async (t: TestContext) => {
  const sent: unknown[] = []
  const f = host(t, undefined, { sent, idle: () => true })
  const a = f.session('reading')
  const hold = join(f.cwd, 'defer-exit')
  const wait = async (probe: () => boolean): Promise<void> => {
    for (let i = 0; i < 150 && !probe(); i++) await delay(25)
    assert.ok(probe())
  }
  try {
    writeFileSync(join(f.cwd, 'watch-mode'), 'ready')
    writeFileSync(join(f.cwd, 'count'), '0')
    await a.command('connect')
    await a.command('wake-on')
    await wait(() => f.calls().some((args: string[]) => args[3] === 'who'))
    writeFileSync(hold, '')
    const read = a.command('read')
    await wait(() => readdirSync(f.cwd).includes('delivered'))
    writeFileSync(join(f.cwd, 'count'), '1')
    writeFileSync(join(f.cwd, 'push'), 'mail')
    await wait(() => readdirSync(f.cwd).includes('pushed'))
    await delay(500)
    const early = sent.length
    rmSync(hold)
    await read
    await wait(() => sent.length > 0)
    await delay(350)
    assert.equal(early, 0)
    assert.equal(sent.length, 1)
  } finally {
    rmSync(hold, { force: true })
    await a.shutdown()
  }
})

await test('a partial read cannot wake on its own backlog and a missing roster cannot hide arrivals', async (t: TestContext) => {
  const sent: unknown[] = []
  let ready: Listener | undefined
  let completions = 0
  const f = host(
    t,
    {
      on(name: string, listener: Listener): () => void {
        if (name === 'punt-panel:ready') ready = listener
        return () => {
          ready = undefined
        }
      },
      emit(name: string): void {
        if (name === 'punt-panel:biff') completions++
      },
    },
    { sent, idle: () => true },
  )
  t.mock.timers.enable({ apis: ['setInterval'] })
  writeFileSync(join(f.cwd, 'watch-mode'), 'ready')
  const a = f.session('partial')
  required(ready)({ session: 'partial' })
  try {
    await a.command('connect')
    await a.command('wake-on')
    async function sample(n: number): Promise<void> {
      const before = completions
      writeFileSync(join(f.cwd, 'count'), String(n))
      t.mock.timers.tick(15000)
      for (let i = 0; i < 300 && completions === before; i++) await delay(25)
      assert.ok(completions > before)
    }
    await sample(3)
    await sample(3)
    writeFileSync(join(f.cwd, 'mark'), '1')
    await sample(3)
    await sample(3)
    assert.equal(sent.length, 1, 'a new arrival replacing shared mail wakes exactly once')
    sent.length = 0
    writeFileSync(join(f.cwd, 'more'), '5')
    writeFileSync(join(f.cwd, 'after-read'), '5')
    writeFileSync(join(f.cwd, 'mark'), '2')
    await a.command('read')
    await sample(5)
    assert.deepEqual(sent, [])
    writeFileSync(join(f.cwd, 'fault'), 'roster')
    await sample(6)
    assert.equal(sent.length, 1)
    writeFileSync(join(f.cwd, 'more'), '0')
    writeFileSync(join(f.cwd, 'after-read'), '1')
    await a.command('read')
    await sample(1)
    assert.equal(sent.length, 2, 'mail arriving after the read must wake even before the next refresh')
  } finally {
    await a.shutdown()
  }
})

for (const action of ['connect', 'shutdown']) {
  await test(`failed confirmed owner write cannot reclaim another owner's session on ${action}`, async (t: TestContext) => {
    const f = host(t)
    const a = f.session('confirmed-write')
    const dir = join(f.cwd, '.punt-labs', 'biff', 'pi')
    const denied = join(f.cwd, 'deny-confirmation')
    writeFileSync(denied, '')
    try {
      await a.command('connect')
    } finally {
      chmodSync(dir, '700')
      rmSync(denied)
    }
    const receipt = join(dir, required(readdirSync(dir).find((file: string) => file.endsWith('.owner'))))
    const other = `${process.pid}:cli-aaaaaaaaaaaaaaaa`
    try {
      assert.match(required(f.notices.at(-1)).message, /preference not saved/)
      assert.match(readFileSync(receipt, 'utf8'), /^\d+:pending-/)
      await a.command('disconnect')
      assert.equal(readFileSync(receipt, 'utf8'), '0:cli-0000000000000001')
      writeFileSync(receipt, other)
      if (action === 'connect') await a.command('connect')
    } finally {
      await a.shutdown()
    }
    assert.equal(readFileSync(receipt, 'utf8'), other)
    assert.equal(f.calls().length, 2)
  })
}

for (const action of ['retry', 'shutdown']) {
  await test(`failed owner write cannot overwrite a live owner on ${action}`, async (t: TestContext) => {
    const f = host(t)
    const a = f.session('owner-write')
    await a.command('disconnect')
    const dir = join(f.cwd, '.punt-labs', 'biff', 'pi')
    const path = join(dir, required(readdirSync(dir)[0]))
    mkdirSync(`${path}.claims`)
    const other = join(`${path}.claims`, `${process.pid}-other`)
    writeFileSync(other, '')
    await a.command('connect')
    rmSync(other)
    chmodSync(dir, '500')
    try {
      await a.command('retry')
    } finally {
      chmodSync(dir, '700')
    }
    const failure = required(f.notices.at(-1)).message
    const owner = `${process.pid}:cli-aaaaaaaaaaaaaaaa`
    writeFileSync(`${path}.owner`, owner)
    if (action === 'retry') await a.command('retry')
    await a.shutdown()
    assert.equal(readFileSync(`${path}.owner`, 'utf8'), owner)
    assert.deepEqual(f.calls(), [])
    assert.match(failure, /preference not saved/)
  })
}

await test('a failed replacement receipt can recover without surrendering the existing claim', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('replace')
  const dir = join(f.cwd, '.punt-labs', 'biff', 'pi')
  try {
    await a.command('connect')
    writeFileSync(
      join(f.cwd, 'sessions'),
      JSON.stringify([{ id: 'cli-0000000000000001', user: 'alex', state: 'live' }]),
    )
    chmodSync(dir, '500')
    try {
      await a.command('retry')
    } finally {
      chmodSync(dir, '700')
    }
    assert.match(required(f.notices.at(-1)).message, /preference not saved/)
    await a.command('retry')
    assert.match(required(f.notices.at(-1)).message, /Connected:/)
    assert.equal(f.calls().filter((args: string[]) => args[2] === 'allocate').length, 2)
    assert.ok(!f.calls().some((args: string[]) => args.includes('end')))
  } finally {
    await a.shutdown()
  }
})

await test('another live claimant prevents simultaneous recovery of the same allocation', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('claim')
  await a.command('disconnect')
  const dir = join(f.cwd, '.punt-labs', 'biff', 'pi')
  const path = join(dir, required(readdirSync(dir)[0]))
  const key = 'a'.repeat(32)
  writeFileSync(`${path}.owner`, `0:pending-${key}`)
  const claims = `${path}.claims`
  mkdirSync(claims)
  const other = join(claims, `${process.pid}-other`)
  writeFileSync(other, '')
  await a.command('connect')
  assert.deepEqual(f.calls(), [])
  assert.match(required(f.notices.at(-1)).message, /already in use/)
  rmSync(other)
  writeFileSync(join(claims, '2147483647-dead'), '')
  await a.command('retry')
  assert.equal(f.calls()[0]?.[4], key)
  await a.shutdown()
  assert.deepEqual(readdirSync(claims), [])
})

await test('a dormant allocation renews the original ID before reporting success', async (t: TestContext) => {
  const f = host(t)
  writeFileSync(join(f.cwd, 'dormant'), '')
  const a = f.session('dormant')
  await a.command('connect')
  await a.who()
  assert.deepEqual(f.calls().slice(1), [
    ['--session', 'cli-0000000000000001', 'status'],
    ['--session', 'cli-0000000000000001', 'who'],
  ])
  await a.shutdown()
})

await test('a failed command preserves the watch and a stopped mailbox is replaced on retry', async (t: TestContext) => {
  const f = host(t, undefined, { sent: [], idle: () => true })
  writeFileSync(join(f.cwd, 'watch-mode'), 'ready')
  const a = f.session('keep')
  try {
    await a.command('connect')
    const id = 'cli-0000000000000001'
    writeFileSync(join(f.cwd, 'sessions'), JSON.stringify([{ id, user: 'pi', state: 'live' }]))
    for (let i = 0; i < 100 && !f.calls().some((args: string[]) => args[2] === 'watch'); i++) await delay(50)
    await delay(150)
    await a.command('talk kai:tty2')
    await assert.rejects(a.tool('biff_talk_send', { message: 'refused-line' }), /remains queued/)
    writeFileSync(join(f.cwd, 'fail'), '')
    await a.command('tty occupied')
    rmSync(join(f.cwd, 'fail'))
    await a.command('retry')
    await a.command('talk-send still-here')
    assert.ok(f.calls().some((args: string[]) => args.includes('still-here')))
    assert.equal(f.calls().filter((args: string[]) => args[2] === 'watch').length, 1)
    writeFileSync(join(f.cwd, 'sessions'), '[]')
    await a.command('retry')
    assert.equal(f.calls().filter((args: string[]) => args[2] === 'allocate').length, 2)
  } finally {
    await a.shutdown()
  }
})

for (const fault of ['claims', 'owner']) {
  await test(`storage diagnostic for unreadable ${fault} does not blame the daemon`, async (t: TestContext) => {
    const f = host(t)
    const a = f.session('storage')
    await a.command('disconnect')
    const dir = join(f.cwd, '.punt-labs', 'biff', 'pi')
    const path = join(dir, required(readdirSync(dir)[0])) + '.' + fault
    if (fault === 'claims') writeFileSync(path, '')
    else mkdirSync(path)
    try {
      await a.command('connect')
      assert.match(required(f.notices.at(-1)).message, /ownership.*punt-labs/)
      assert.deepEqual(f.calls(), [])
    } finally {
      await a.shutdown()
    }
  })
}
for (const action of ['disconnect', 'shutdown']) {
  await test(`storage diagnostic after successful end on ${action}`, async (t: TestContext) => {
    const f = host(t)
    const a = f.session('release')
    await a.command('connect')
    const dir = join(f.cwd, '.punt-labs', 'biff', 'pi')
    writeFileSync(join(f.cwd, 'deny-release'), '')
    try {
      if (action === 'disconnect') await a.command(action)
      else await a.shutdown()
      assert.match(required(f.notices.at(-1)).message, /session ended.*receipt/i)
      assert.equal(f.calls().filter((args: string[]) => args.includes('end')).length, 1)
    } finally {
      chmodSync(dir, '700')
      if (action === 'disconnect') await a.shutdown()
    }
  })
}

await test('disconnect reports both a failed end and an unsaved preference', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('off-outage')
  await a.command('connect')
  const dir = join(f.cwd, '.punt-labs', 'biff', 'pi')
  const diagnostic = join(f.cwd, 'diagnostic')
  writeFileSync(diagnostic, 'biffd is not answering')
  writeFileSync(join(f.cwd, 'outage'), '')
  chmodSync(dir, '500')
  try {
    await a.command('disconnect')
    assert.match(
      required(f.notices.at(-1)).message,
      /Biff off; cleanup incomplete.*not answering.*not saved.*restart/i,
    )
    await assert.rejects(a.who(), /connect/)
    assert.equal(f.calls().filter((args: string[]) => args.includes('end')).length, 1)
  } finally {
    chmodSync(dir, '700')
    rmSync(diagnostic)
    await a.shutdown()
  }
})

await test('unwritable before disconnect reports successful end and both unsaved choices', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('off-before')
  await a.command('connect')
  const dir = join(f.cwd, '.punt-labs', 'biff', 'pi')
  chmodSync(dir, '500')
  try {
    await a.command('disconnect')
    assert.match(required(f.notices.at(-1)).message, /Biff off.*session ended.*receipt.*restart/i)
    assert.equal(f.calls().filter((args: string[]) => args.includes('end')).length, 1)
  } finally {
    chmodSync(dir, '700')
    await a.shutdown()
  }
})

await test('exit one preserves the plan marker diagnostic without disclosing the command', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('plan-error')
  await a.command('connect')
  const file = join(f.cwd, 'diagnostic')
  writeFileSync(file, 'cannot write the plan marker; the edit gate will deny edits')
  writeFileSync(join(f.cwd, 'outage'), '')
  try {
    await a.command('plan sensitive-text')
    const text = required(f.notices.at(-1)).message
    assert.match(text, /the edit gate will deny edits/)
    assert.match(text, /Check delivery/)
    assert.doesNotMatch(text, /sensitive-text/)
  } finally {
    rmSync(file)
    await a.shutdown()
  }
})

for (const [fault, reason] of [
  ['unreachable', /biff daemon serve/],
  ['denied', /no usable config/],
] as const) {
  await test(`mail probe reports ${fault} reason`, async (t: TestContext) => {
    const f = host(t, undefined, { sent: [], idle: () => true })
    const a = f.session('probe')
    writeFileSync(join(f.cwd, 'watch-mode'), 'ready')
    writeFileSync(join(f.cwd, 'fault'), fault)
    try {
      await a.command('connect')
      for (
        let i = 0;
        i < 100 && !f.notices.some((n: Notice) => n.message.includes('Cannot check Biff mail'));
        i++
      )
        await delay(30)
      assert.match(
        required(f.notices.find((n: Notice) => n.message.includes('Cannot check Biff mail'))).message,
        reason,
      )
    } finally {
      await a.shutdown()
    }
  })
}

await test('an inaccessible owner PID is not evidence of exit', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('eperm')
  await a.command('disconnect')
  const dir = join(f.cwd, '.punt-labs', 'biff', 'pi')
  const receipt = join(dir, required(readdirSync(dir)[0]) + '.owner')
  writeFileSync(receipt, '1:cli-aaaaaaaaaaaaaaaa')
  const kill = t.mock.method(process, 'kill', () => {
    throw Object.assign(new Error('denied'), { code: 'EPERM', syscall: 'kill' })
  })
  try {
    await a.command('connect')
  } finally {
    kill.mock.restore()
    await a.shutdown()
  }
  assert.equal(readFileSync(receipt, 'utf8'), '1:cli-aaaaaaaaaaaaaaaa')
  assert.deepEqual(f.calls(), [])
  assert.match(required(f.notices.at(-1)).message, /permissions/)
})

for (const action of ['shutdown', 'disconnect']) {
  for (const writable of [true, false]) {
    for (const outage of [true, false]) {
      await test(`cleanup reason on ${action}, writable=${writable}, outage=${outage}`, async (t: TestContext) => {
        const f = host(t)
        const a = f.session('reason')
        const dir = join(f.cwd, '.punt-labs', 'biff', 'pi')
        const diagnostic = join(f.cwd, 'diagnostic')
        await a.command('connect')
        writeFileSync(diagnostic, 'end request rejected by daemon')
        if (outage) writeFileSync(join(f.cwd, 'outage'), '')
        if (!writable) chmodSync(dir, '500')
        try {
          if (action === 'shutdown') await a.shutdown()
          else await a.command('disconnect')
          const message = required(f.notices.at(-1)).message
          assert.match(message, /end request rejected by daemon/)
          if (!writable) assert.match(message, action === 'shutdown' ? /receipt/ : /restart/)
        } finally {
          chmodSync(dir, '700')
          rmSync(diagnostic)
          if (action === 'disconnect') await a.shutdown()
        }
      })
    }
  }
}
for (const retry of [false, true]) {
  await test(
    retry ? 'reconnect reason survives a failed listing' : 'allocation reason survives an unknown outcome',
    async (t: TestContext) => {
      const f = host(t)
      const a = f.session('connection')
      if (retry) await a.command('connect')
      const file = join(f.cwd, 'diagnostic')
      writeFileSync(file, 'biffd did not answer')
      writeFileSync(join(f.cwd, 'outage'), '')
      try {
        await a.command(retry ? 'retry' : 'connect')
        assert.match(
          required(f.notices.at(-1)).message,
          retry ? /reconnecting.*did not answer/ : /unconfirmed.*did not answer/,
        )
      } finally {
        rmSync(file)
        await a.shutdown()
      }
    },
  )
}

await test('failed shutdown reports both the live session risk and unsaved receipt', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('double-fault')
  await a.command('connect')
  const dir = join(f.cwd, '.punt-labs', 'biff', 'pi')
  writeFileSync(join(f.cwd, 'fail'), '')
  chmodSync(dir, '500')
  try {
    await a.shutdown()
  } finally {
    chmodSync(dir, '700')
  }
  assert.match(required(f.notices.at(-1)).message, /session may still be live.*receipt/i)
})

await test('an interrupted session end on reload releases the old PID for verified cleanup', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('reload-end')
  await a.command('connect')
  const id = 'cli-0000000000000001'
  writeFileSync(join(f.cwd, 'sessions'), JSON.stringify([{ id, user: 'pi', state: 'live' }]))
  writeFileSync(join(f.cwd, 'fail'), '')
  await a.shutdown()
  rmSync(join(f.cwd, 'fail'))
  const b = f.session('reload-end')
  try {
    await b.who()
    assert.deepEqual(f.calls().slice(2, 4), [
      ['--json', 'session', 'ls', '--here'],
      ['--session', id, 'session', 'end', id],
    ])
  } finally {
    await b.shutdown()
  }
})

await test('a crash permits cleanup only of the confirmed ID with a dead owner', async (t: TestContext) => {
  const { session, calls, cwd, notices } = host(t)
  const a = session('a')
  await a.command('connect')
  const dir = join(cwd, '.punt-labs', 'biff', 'pi')
  const receipt = join(dir, required(readdirSync(dir).find((file: string) => file.endsWith('.owner'))))
  const id = 'cli-0000000000000001'
  const name = 'renamed'
  assert.equal(readFileSync(receipt, 'utf8'), `${process.pid}:${id}`)
  writeFileSync(`${cwd}/sessions`, JSON.stringify([{ id, user: 'pi', name, state: 'dormant' }]))
  writeFileSync(`${cwd}/fail`, '')
  await a.shutdown()
  assert.match(required(notices.at(-1)).message, /cleanup failed/)
  rmSync(`${cwd}/fail`)
  writeFileSync(receipt, `${process.pid}:${id}`)
  const resumed = session('a')
  await assert.rejects(resumed.who(), /connect/)
  assert.match(required(notices.at(-1)).message, /already in use/)
  assert.equal(calls().length, 2)
  writeFileSync(receipt, 'invalid')
  await resumed.command('retry')
  assert.match(required(notices.at(-1)).message, /owner record/)
  assert.equal(calls().length, 2)
  writeFileSync(receipt, `2147483647:${id}`)
  await resumed.command('retry')
  await resumed.who()
  assert.deepEqual(calls().slice(2), [
    ['--json', 'session', 'ls', '--here'],
    ['--session', id, 'session', 'end', id],
    ['--json', 'session', 'allocate', '--key', calls()[4]?.[4]],
    ['--session', 'cli-0000000000000005', 'who'],
  ])
  await resumed.shutdown()
})

await test('invalid and unwritable preferences are visible and never enable a session', async (t: TestContext) => {
  const { session, calls, cwd, notices } = host(t)
  const a = session('a')
  await a.command('disconnect')
  await a.shutdown()
  const dir = join(cwd, '.punt-labs', 'biff', 'pi')
  writeFileSync(join(dir, required(readdirSync(dir)[0])), 'invalid')
  const resumed = session('a')
  await assert.rejects(resumed.who(), /connect/)
  assert.match(required(notices.at(-1)).message, /Cannot read/)
  rmSync(dir, { recursive: true })
  writeFileSync(dir, '')
  await resumed.command('connect')
  assert.match(required(notices.at(-1)).message, /not saved/)
  await resumed.command('disconnect')
  assert.match(required(notices.at(-1)).message, /Biff off.*not saved.*restart/)
  await resumed.shutdown()
  assert.deepEqual(calls(), [])
})

await test('recovery checks a confirmed ID and user, and backs off until the CLI returns', async (t: TestContext) => {
  const { session, calls, cwd, notices } = host(t)
  const a = session('a')
  await a.command('connect')
  t.mock.timers.enable({ apis: ['setTimeout'] })
  writeFileSync(`${cwd}/fail`, '')
  await a.command('plan confidential')
  for (const delay of [1000, 2000, 4000, 8000, 16000, 32000, 60000, 60000]) {
    const count = calls().length
    t.mock.timers.tick(delay - 1)
    await a.command('status')
    assert.match(required(notices.at(-1)).message, /reconnecting/)
    assert.equal(calls().length, count)
    t.mock.timers.tick(1)
    await a.command('status')
    assert.equal(calls().length, count + 1)
    assert.equal(required(calls().at(-1))[2], 'ls')
  }
  rmSync(`${cwd}/fail`)
  assert.equal(notices.filter((notice: Notice) => notice.severity === 'warning').length, 1)
  writeFileSync(`${cwd}/sessions`, '{}')
  await a.command('retry')
  assert.match(required(notices.at(-1)).message, /unconfirmed/)
  writeFileSync(
    `${cwd}/sessions`,
    JSON.stringify([{ id: 'cli-0000000000000001', user: 'pi', name: 'tty1', state: 'live' }]),
  )
  t.mock.timers.tick(60000)
  await a.who()
  assert.equal(calls().filter((args: string[]) => args[2] === 'allocate').length, 1)
  assert.equal(calls().filter((args: string[]) => args[2] === 'plan').length, 1)
  await a.shutdown()
})

await test('a dormant confirmed session keeps its name and revives on the next command', async (t: TestContext) => {
  const { session, calls, cwd } = host(t)
  const a = session('a')
  await a.command('connect')
  const id = 'cli-0000000000000001'
  writeFileSync(`${cwd}/fail`, '')
  await a.command('read')
  rmSync(`${cwd}/fail`)
  writeFileSync(`${cwd}/sessions`, JSON.stringify([{ id, user: 'pi', name: 'tty1', state: 'dormant' }]))
  await a.command('retry')
  await a.who()
  assert.deepEqual(calls().at(-1), ['--session', id, 'who'])
  assert.equal(calls().filter((args: string[]) => args[2] === 'read').length, 1)
  await a.shutdown()
})

await test('resume restores on and off independently of shutdown and other sessions', async (t: TestContext) => {
  const { session, calls, notices } = host(t)
  const a = session('a')
  await a.command('connect')
  await a.shutdown()
  const b = session('b')
  await assert.rejects(b.who(), /connect/)
  const resumed = session('a')
  assert.equal(required((await resumed.who()).content[0]).text, 'data')
  await resumed.command('disconnect')
  await resumed.shutdown()
  const count = calls().length
  const off = session('a')
  await off.command('status')
  assert.match(required(notices.at(-1)).message, /off/)
  await off.command('retry')
  await assert.rejects(off.who(), /connect/)
  assert.equal(calls().length, count)
})

await test('a timer queued during successful manual retry cannot report a second connection', async (t: TestContext) => {
  const { session, cwd, notices } = host(t)
  const a = session('a')
  t.mock.timers.enable({ apis: ['setTimeout'] })
  writeFileSync(`${cwd}/fail`, '')
  await a.command('connect')
  rmSync(`${cwd}/fail`)
  const retry = a.command('retry')
  t.mock.timers.tick(1000)
  await retry
  await a.who()
  assert.equal(notices.filter((notice: Notice) => notice.message.startsWith('Connected:')).length, 1)
  await a.shutdown()
})

await test('outage retries after a failed write without replaying mail', async (t: TestContext) => {
  const { session, calls, cwd, notices } = host(t)
  const a = session('a')
  await a.command('connect')
  t.mock.timers.enable({ apis: ['setTimeout'] })
  writeFileSync(`${cwd}/fail`, '')
  await a.command('write kai private')
  assert.match(required(notices.at(-1)).message, /retrying/)
  rmSync(`${cwd}/fail`)
  t.mock.timers.tick(1000)
  await a.who()
  assert.equal(calls().filter((args: string[]) => args[2] === 'allocate').length, 2)
  assert.equal(calls().filter((args: string[]) => args[2] === 'write').length, 1)
  await a.shutdown()
})

await test('failed preference replacements leave no temporary files during retries', async (t: TestContext) => {
  const { session, cwd } = host(t)
  const a = session('a')
  await a.command('disconnect')
  const dir = join(cwd, '.punt-labs', 'biff', 'pi')
  const name = required(readdirSync(dir)[0])
  const path = join(dir, name)
  rmSync(path)
  mkdirSync(path)
  t.mock.timers.enable({ apis: ['setTimeout'] })
  await a.command('disconnect')
  t.mock.timers.tick(1000)
  await a.command('status')
  assert.deepEqual(readdirSync(dir), [name])
  await a.shutdown()
})

await test('disconnect retains ownership on failed cleanup', async (t: TestContext) => {
  const { session, cwd } = host(t)
  const a = session('a')
  await a.command('connect')
  const dir = join(cwd, '.punt-labs', 'biff', 'pi')
  const receipt = join(dir, required(readdirSync(dir).find((file: string) => file.endsWith('.owner'))))
  writeFileSync(`${cwd}/fail`, '')
  await a.command('disconnect')
  assert.equal(readFileSync(receipt, 'utf8'), `${process.pid}:cli-0000000000000001`)
  rmSync(`${cwd}/fail`)
  await a.shutdown()
})

await test('disconnect stops access before a failed save and retries only the preference', async (t: TestContext) => {
  const { session, cwd, calls, notices } = host(t)
  const a = session('a')
  await a.command('connect')
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const dir = join(cwd, '.punt-labs', 'biff', 'pi')
  const path = join(dir, required(readdirSync(dir).find((file: string) => !file.endsWith('.owner'))))
  renameSync(dir, `${dir}.saved`)
  writeFileSync(dir, '')
  await a.command('disconnect')
  await assert.rejects(a.who(), /connect/)
  assert.match(required(notices.at(-1)).message, /restart/i)
  rmSync(dir)
  renameSync(`${dir}.saved`, dir)
  t.mock.timers.tick(1000)
  await a.command('status')
  assert.equal(readFileSync(path, 'utf8'), 'off')
  assert.equal(calls().length, 2)
  await a.shutdown()
})

await test('offline disconnect survives restart and denies commands even if end fails', async (t: TestContext) => {
  const { session, calls, cwd, notices } = host(t)
  const a = session('a')
  await a.command('connect')
  writeFileSync(`${cwd}/fail`, '')
  await a.command('disconnect')
  assert.match(required(notices.at(-1)).message, /off/)
  rmSync(`${cwd}/fail`)
  await assert.rejects(a.who(), /connect/)
  await a.shutdown()
  await assert.rejects(session('a').who(), /connect/)
  assert.equal(calls().filter((args: string[]) => args[2] === 'allocate').length, 1)
})

await test('a lost response blocks queued reconnects and never ends an unconfirmed session', async (t: TestContext) => {
  const { session, notices, cwd, calls } = host(t)
  const a = session('a')
  writeFileSync(`${cwd}/lost`, '')
  await Promise.all([a.command('connect'), a.command('connect')])
  await assert.rejects(a.who(), /unconfirmed.*user/)
  await a.command('disconnect')
  assert.match(required(notices.at(-1)).message, /off.*unconfirmed/)
  assert.doesNotMatch(required(notices.at(-1)).message, /retry/)
  await a.command('connect')
  await a.shutdown()
  assert.equal(readFileSync(`${cwd}/created`, 'utf8').trim().split('\n').length, 1)
  assert.equal(calls().length, 1)
  const key = required(calls()[0]?.[4])
  assert.match(key, /^[a-f0-9]{32}$/)
  assert.ok(!required(notices.at(-1)).message.includes(key))
  for (const notice of notices.slice(0, 4)) {
    assert.equal(notice.severity, 'error')
    assert.ok(!notice.message.includes(key))
    assert.match(notice.message, /unconfirmed/)
    if (!notice.message.includes('off')) assert.match(notice.message, /\/biff:retry/)
  }
})

await test('a crash before confirmation preserves the allocation key, not a public name', async (t: TestContext) => {
  const { session, calls, cwd } = host(t)
  const first = session('crash')
  writeFileSync(`${cwd}/lost`, '')
  await first.command('connect')
  const dir = join(cwd, '.punt-labs', 'biff', 'pi')
  const receipt = join(dir, required(readdirSync(dir).find((file: string) => file.endsWith('.owner'))))
  const key = required(calls()[0]?.[4])
  assert.equal(readFileSync(receipt, 'utf8'), `${process.pid}:pending-${key}`)
  await first.shutdown()
  writeFileSync(receipt, `2147483647:pending-${key}`)
  rmSync(`${cwd}/lost`)
  const resumed = session('crash')
  await resumed.who()
  assert.deepEqual(calls()[1], calls()[0])
  assert.equal(readFileSync(receipt, 'utf8'), `${process.pid}:cli-0000000000000002`)
  await resumed.shutdown()
})

await test('a mismatched response cannot authorize cleanup, even across reload', async (t: TestContext) => {
  const { session, calls, cwd } = host(t)
  writeFileSync(`${cwd}/foreign`, '')
  for (let i = 0; i < 2; i++) {
    const a = session('a')
    await a.command('connect')
    await assert.rejects(a.who(), /unconfirmed/)
    await a.shutdown()
  }
  assert.equal(calls().length, 2)
  assert.deepEqual(calls()[0], calls()[1])
})

for (const name of ['biff_read', 'biff_talk_read']) {
  await test(`cancelling ${name} after delivery does not discard confirmed output`, async (t: TestContext) => {
    const f = host(t)
    const a = f.session('cancel')
    await a.command('connect')
    try {
      const early = AbortSignal.abort()
      await assert.rejects(a.tool(name, {}, early), /abort/i)
      assert.equal(f.calls().length, 1)
      writeFileSync(join(f.cwd, 'defer-exit'), '')
      const late = new AbortController()
      const result = a.tool(name, {}, late.signal)
      const checked = assert.doesNotReject(result)
      for (let i = 0; i < 150 && !readdirSync(f.cwd).includes('delivered'); i++) await delay(25)
      assert.ok(readdirSync(f.cwd).includes('delivered'))
      late.abort()
      rmSync(join(f.cwd, 'defer-exit'))
      await checked
      assert.equal(required((await result).content[0]).text, 'confirmed line')
      assert.equal(f.calls().length, 2)
    } finally {
      await a.shutdown()
    }
  })
}

for (const name of ['biff_read', 'biff_talk_read']) {
  await test(`lost acknowledgement preserves ${name} output without replay`, async (t: TestContext) => {
    const f = host(t)
    const a = f.session('ack')
    try {
      await a.command('connect')
      writeFileSync(join(f.cwd, 'lost-ack'), '')
      const reply = await a.tool(name, {})
      assert.equal(required(reply.content[0]).text, 'printed batch')
      assert.match(required(f.notices.at(-1)).message, /confirmation uncertain/)
      assert.equal(f.calls().length, 2)
    } finally {
      await a.shutdown()
    }
  })
}

await test('a malformed mail page does not cause another consuming read', async (t: TestContext) => {
  const f = host(t)
  const a = f.session('malformed')
  await a.command('connect')
  writeFileSync(join(f.cwd, 'more'), '-1')
  await assert.rejects(a.tool('biff_read', {}), /Check delivery/)
  assert.equal(f.calls().filter((args: string[]) => args[2] === 'read').length, 1)
  await a.shutdown()
})

await test('display a large mail batch without dropping acknowledged output', async (t: TestContext) => {
  const { session, notices, cwd } = host(t)
  const a = session('a')
  writeFileSync(`${cwd}/large`, '')
  await a.command('connect')
  await a.command('read')
  assert.equal(required(notices.at(-1)).message.length, 300000)
  await a.shutdown()
})

await test('a missing Biff binary reports the setup requirement without binding', async (t: TestContext) => {
  const { session, notices, cwd } = host(t)
  rmSync(`${cwd}/biff`)
  process.env.PATH = cwd
  const a = session('a')
  await a.command('connect')
  assert.match(required(notices.at(-1)).message, /install Biff and make sure `biff` is on PATH/)
  assert.match(required(notices.at(-1)).message, /Biff on; retrying/)
  await assert.rejects(a.who(), /connect/)
  await a.shutdown()
})

await test('two Pi sessions share a process but never a Biff identity', async (t: TestContext) => {
  const { session, calls, tools } = host(t)
  const a = session('a'),
    b = session('b')
  assert.ok(tools.biff_who)
  await assert.rejects(a.who(), /connect/)
  assert.deepEqual(calls(), [])
  await Promise.all([a.command('connect'), a.command('connect')])
  await b.command('connect')
  assert.equal(required((await a.who()).content[0]).text, 'data')
  await b.command('read')
  await a.command('write kai:tty2 --help ; $(touch bad)')
  await a.command('write\t kai:tty2   hello\nworld')
  await a.command('plan\t  line one\nline two')
  await a.shutdown()
  await assert.rejects(a.who(), /matching/)
  await b.command('status')
  await b.shutdown()
  const one = 'cli-0000000000000001',
    two = 'cli-0000000000000002'
  const [first, second] = calls()
  assert.ok(first && second)
  assert.notEqual(first[4], second[4])
  assert.deepEqual(calls(), [
    ['--json', 'session', 'allocate', '--key', first[4]],
    ['--json', 'session', 'allocate', '--key', second[4]],
    ['--session', one, 'who'],
    ['--session', two, 'read', '--page'],
    ['--session', one, 'write', '--', 'kai:tty2', '--help ; $(touch bad)'],
    ['--session', one, 'write', '--', 'kai:tty2', 'hello\nworld'],
    ['--session', one, 'plan', '--', 'line one\nline two'],
    ['--session', one, 'session', 'end', one],
    ['--session', two, 'status'],
    ['--session', two, 'session', 'end', two],
  ])
})

await test('reject invalid bindings and unsafe verbs, redact errors, cancel and drain on shutdown', async (t: TestContext) => {
  const { session, calls, notices, cwd } = host(t)
  const a = session('a')
  writeFileSync(`${cwd}/invalid`, '')
  await a.command('connect')
  assert.match(required(notices.at(-1)).message, /unconfirmed/)
  await assert.rejects(a.who(), /connect/)
  rmSync(`${cwd}/invalid`)
  await a.command('connect')
  assert.equal(calls().length, 1)
  await a.command('retry')
  assert.deepEqual(calls()[0], calls()[1])
  assert.match(required(notices.at(-1)).message, /Connected/)
  for (const input of [
    'connect extra',
    'read session end tty1',
    'write --user x',
    'who --help',
    'write kai',
    'plan',
    'write kai::tty2 x',
  ]) {
    await a.command(input)
    assert.equal(required(notices.at(-1)).severity, 'error')
  }
  await assert.rejects(a.who(AbortSignal.abort()), /abort/i)
  assert.equal(calls().length, 2)
  writeFileSync(`${cwd}/fail`, '')
  await a.command('write kai confidential')
  assert.doesNotMatch(required(notices.at(-1)).message, /confidential/)
  rmSync(`${cwd}/fail`)
  await a.command('disconnect')
  await Promise.all([a.command('connect'), a.shutdown()])
  assert.equal(required(calls().at(-1))[3], 'end')
})
