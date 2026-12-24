import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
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

function host(t: TestContext): Fixture {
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
    PATH: `${cwd}:${process.env.PATH}`,
    BIFF_SESSION: 'someone-else',
    CLAUDE_CODE_SESSION_ID: 'inherited',
  }
  const hooks: Partial<Record<'session_start' | 'session_shutdown', Hook>> = {}
  const commands: Record<string, Parameters<Host['registerCommand']>[1]> = {}
  const tools: Record<string, Tool> = {}
  const notices: Notice[] = []
  biff({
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
      ui: {
        notify: (message: string, severity: 'info' | 'warning' | 'error' | undefined) => {
          notices.push({ message, severity })
        },
      },
    }
    assert.equal(required(hooks.session_start)({}, ctx), undefined)
    return {
      command: (input: string) => required(commands.biff).handler(input, ctx),
      shutdown: () => required(hooks.session_shutdown)({}, ctx),
      who: (signal?: AbortSignal) =>
        required(tools.biff_who).execute('call', { command: 'write' }, signal, null, ctx),
    }
  }
  writeFileSync(`${cwd}/log`, '')
  writeFileSync(
    `${cwd}/biff`,
    `#!/usr/bin/env node
import fs from 'node:fs';
if (process.env.BIFF_SESSION || process.env.CLAUDE_CODE_SESSION_ID) process.exit(1);
const args = process.argv.slice(2);
fs.appendFileSync('log', JSON.stringify(args) + '\\n');
if (args[2] === 'new' && fs.existsSync('lost')) {
  fs.appendFileSync('created', (args[4] ?? 'automatic') + '\\n');
  process.exit(1);
}
if (fs.existsSync('fail')) process.exit(1);
if (args[2] === 'ls') {
  console.log(fs.existsSync('sessions') ? fs.readFileSync('sessions','utf8') : '[]');
  process.exit(0);
}
if (args[2] === 'read' && fs.existsSync('large')) console.log('x'.repeat(300000));
else if (args[0] === '--json' && !fs.existsSync('invalid')) {
  const n = fs.readFileSync('log','utf8').trim().split('\\n').length;
  const name = fs.existsSync('foreign') ? 'someone-else' : args[4];
  console.log(JSON.stringify({id:'cli-'+String(n).padStart(16,'0'),state:'live',name}));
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

await test('a crash permits cleanup only of the confirmed ID with a dead owner', async (t: TestContext) => {
  const { session, calls, cwd, notices } = host(t)
  const a = session('a')
  await a.command('connect')
  const dir = join(cwd, '.punt-labs', 'biff', 'pi')
  const receipt = join(dir, required(readdirSync(dir).find((file: string) => file.endsWith('.owner'))))
  const id = 'cli-0000000000000001'
  const name = calls()[0]?.[4]
  assert.equal(readFileSync(receipt, 'utf8'), `${process.pid}:${id}`)
  writeFileSync(`${cwd}/sessions`, JSON.stringify([{ id, name, state: 'dormant' }]))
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
    ['--json', 'session', 'ls'],
    ['--session', id, 'session', 'end', id],
    ['--json', 'session', 'new', '--tty', name],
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

await test('recovery checks a confirmed ID and name, and backs off until the CLI returns', async (t: TestContext) => {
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
    JSON.stringify([{ id: 'cli-0000000000000001', name: calls()[0]?.[4], state: 'live' }]),
  )
  t.mock.timers.tick(60000)
  await a.who()
  assert.equal(calls().filter((args: string[]) => args[2] === 'new').length, 1)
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
  writeFileSync(`${cwd}/sessions`, JSON.stringify([{ id, name: calls()[0]?.[4], state: 'dormant' }]))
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
  assert.equal(calls().filter((args: string[]) => args[2] === 'new').length, 2)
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
  assert.equal(calls().filter((args: string[]) => args[2] === 'new').length, 1)
})

await test('a lost response blocks queued reconnects and never ends an unconfirmed session', async (t: TestContext) => {
  const { session, notices, cwd, calls } = host(t)
  const a = session('a')
  writeFileSync(`${cwd}/lost`, '')
  await Promise.all([a.command('connect'), a.command('connect')])
  await assert.rejects(a.who(), /unconfirmed.*operator/)
  await a.command('disconnect')
  assert.match(required(notices.at(-1)).message, /off.*unconfirmed/)
  assert.doesNotMatch(required(notices.at(-1)).message, /retry/)
  await a.command('connect')
  await a.shutdown()
  assert.equal(readFileSync(`${cwd}/created`, 'utf8').trim().split('\n').length, 1)
  assert.equal(calls().length, 1)
  const name = required(calls()[0]?.[4])
  assert.match(name, /^pi-[a-f0-9]{16}$/)
  assert.ok(required(notices.at(-1)).message.includes(name))
  for (const notice of notices.slice(0, 4)) {
    assert.equal(notice.severity, 'error')
    assert.ok(notice.message.includes(name))
    assert.match(notice.message, /biff session ls.*biff session end ID/)
    if (!notice.message.includes('off')) assert.match(notice.message, /\/biff retry/)
  }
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
  assert.deepEqual(Object.keys(tools), ['biff_who'])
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
    ['--json', 'session', 'new', '--tty', first[4]],
    ['--json', 'session', 'new', '--tty', second[4]],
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
    'enable',
    'session end tty1',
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
