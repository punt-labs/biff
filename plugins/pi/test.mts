import assert from 'node:assert/strict'
import {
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
import { join } from 'node:path'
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
    ['talk_start', { to: 'kai:tty2', opening: 'hello' }, ['session', 'talk', '--', 'kai:tty2', 'hello']],
    ['talk_read', {}, ['session', 'talk-read']],
    ['talk_send', { message: '--hello' }, ['session', 'talk', '--line', '--', 'kai:tty2', '--hello']],
    ['talk_end', {}, ['session', 'talk-end']],
    ['status', {}, ['status']],
    ['read', {}, ['read']],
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

await test('talk cannot send into another conversation or invite after hangup', async (t: TestContext) => {
  const { session, calls, notices } = host(t)
  const a = session('a'),
    b = session('b')
  await a.command('connect')
  await b.command('connect')
  await a.command('talk kai:tty2 hello there')
  assert.deepEqual(calls().at(-1)?.slice(2), ['session', 'talk', '--', 'kai:tty2', 'hello there'])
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
  refresh({ session: 'alpha' })
  await session.command('disconnect')
  assert.deepEqual(facts.at(-1), { session: 'alpha', connected: false })
  await session.shutdown()
  assert.equal(listeners.size, 0)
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
  t.mock.timers.tick(15000)
  await a.command('connect')
  async function observe(n: number): Promise<void> {
    writeFileSync(join(f.cwd, 'count'), String(n))
    const before = counts.length
    if (n === 4) t.mock.timers.tick(15000)
    else required(listeners.get('punt-panel:biff:refresh'))({ session: 'alpha' })
    for (let i = 0; i < 120 && counts.length === before; i++) await delay(50)
    assert.ok(counts.length > before)
  }
  await observe(3)
  await observe(4)
  assert.deepEqual(sent, [])
  await a.command('wake-on')
  await observe(4)
  assert.equal(sent.length, 0)
  await observe(5)
  assert.equal(sent.length, 1)
  assert.doesNotMatch(JSON.stringify(sent), /private/)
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
  await a.shutdown()
  const b = f.session('beta')
  await b.command('wake-off')
  await b.shutdown()
  const resumed = f.session('alpha')
  await resumed.who()
  await observe(7)
  await observe(8)
  assert.equal(sent.length, 3)
  await resumed.command('wake-off')
  await resumed.shutdown()
})

await test('watch and status losing the CLI after allocation recheck the old ID before reconnecting', async (t: TestContext) => {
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
  writeFileSync(missing, '')
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const a = f.session('watch-error')
  try {
    await a.command('connect')
    required(available)({ session: 'watch-error' })
    for (let i = 0; i < 100 && !unavailable; i++) await delay(25)
    assert.ok(unavailable)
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
          sendMessage: (msg: unknown): void => {
            wake.sent.push(msg)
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
  if(fs.readFileSync('watch-mode','utf8')==='ready') console.log(JSON.stringify({kind:'unread',data:{count:3}}));
  else {console.log('malformed'); console.log('null');}
  setInterval(()=>{},1000);
  await new Promise(()=>{});
}
if (args[0] === '--json' && args[1] === '--session') {
  const report = {user:'pi',session_key:'pi:one',tty_name:'dev',unread:fs.existsSync('count') ? Number(fs.readFileSync('count','utf8')) : 3,wall:'private'};
  const roster = [{user:'alex',tty:'two',tty_name:'dev',biff_enabled:true,repo:'other'},
    {user:'pi',tty:'one',tty_name:'dev',repo:'demo',biff_enabled:false,plan:'private'}];
  const fault=fs.existsSync('fault') ? fs.readFileSync('fault','utf8') : '';
  if (fault==='foreign') report.session_key='alex:absent';
  console.log(JSON.stringify(args[3] === 'status' ? (fault==='status'?{}:report) : (fault==='roster'?{}:roster)));
  process.exit(0);
}
if (args[2] === 'allocate' && fs.existsSync('lost')) {
  fs.appendFileSync('created', (args[4] ?? 'automatic') + '\\n');
  process.exit(1);
}
if (args.includes('refused-line')) { console.error('Your line remains queued; do not send it again.'); process.exit(1) }
if (fs.existsSync('fail')) process.exit(1);
if (args[2] === 'ls') {
  console.log(fs.existsSync('sessions') ? fs.readFileSync('sessions','utf8') : '[]');
  process.exit(0);
}
if (args[2] === 'read' && fs.existsSync('large')) console.log('x'.repeat(300000));
else if (args[0] === '--json' && !fs.existsSync('invalid')) {
  const n = fs.readFileSync('log','utf8').trim().split('\\n').length;
  const user = fs.existsSync('foreign') ? 'someone-else' : 'pi';
  if(fs.existsSync('vanish'))fs.renameSync('biff','biff.hidden');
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

await test('a partial read cannot wake on its own backlog and a missing roster cannot hide arrivals', async (t: TestContext) => {
  const sent: unknown[] = []
  const f = host(t, undefined, { sent, idle: () => true })
  t.mock.timers.enable({ apis: ['setInterval'] })
  writeFileSync(join(f.cwd, 'watch-mode'), 'ready')
  const a = f.session('partial')
  try {
    await a.command('connect')
    await a.command('wake-on')
    async function sample(n: number): Promise<void> {
      const requests = (): number => f.calls().filter((args: string[]) => args[3] === 'who').length
      const before = requests()
      writeFileSync(join(f.cwd, 'count'), String(n))
      for (let i = 0; i < 100 && requests() === before; i++) {
        t.mock.timers.tick(15000)
        await delay(50)
      }
      assert.ok(requests() > before)
      await delay(100)
    }
    await sample(3)
    await sample(3)
    await a.command('read')
    await sample(2)
    assert.deepEqual(sent, [])
    writeFileSync(join(f.cwd, 'fault'), 'roster')
    await sample(3)
    assert.equal(sent.length, 1)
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
    ['--session', two, 'read'],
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
