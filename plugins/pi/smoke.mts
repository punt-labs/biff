import assert from 'node:assert/strict'
import { execFileSync, spawn, type ChildProcess, type ChildProcessByStdio } from 'node:child_process'
import type { Readable, Writable } from 'node:stream'
import { once } from 'node:events'
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { createInterface } from 'node:readline'
import test from 'node:test'
import { setTimeout as delay } from 'node:timers/promises'

import { Type, type TSchema, type Static } from 'typebox'
import { Value } from 'typebox/value'
import { executable } from '../../tools/plugin-quality/fixture-tools.mts'

function checked<T extends TSchema>(schema: T, value: unknown): Static<T> {
  assert.ok(Value.Check(schema, value), 'Unexpected CLI or Pi reply')
  return value
}

const session = Type.Object({ id: Type.String(), user: Type.String(), name: Type.String() })
const response = Type.Object({
  type: Type.Literal('response'),
  command: Type.String(),
  success: Type.Boolean(),
  data: Type.Optional(Type.Unknown()),
})
const notify = Type.Object({
  method: Type.Literal('notify'),
  notifyType: Type.String(),
  message: Type.String(),
})
const commands = Type.Object({ commands: Type.Array(Type.Object({ name: Type.String() })) })

await test(
  "install the tarball contents in Pi, exchange local mail and end only Pi's session",
  { timeout: 300000 },
  async (t: import('node:test').TestContext) => {
    const home = mkdtempSync(`${process.cwd()}/.smoke-`)
    const cwd = `${home}/pilot`
    const pkg = `${home}/package`
    mkdirSync(cwd)
    const env = {
      HOME: home,
      USER: 'tester',
      PATH: process.env.PATH,
      PI_SKIP_VERSION_CHECK: '1',
      GIT_CONFIG_COUNT: '1',
      GIT_CONFIG_KEY_0: 'user.name',
      GIT_CONFIG_VALUE_0: 'tester',
    }
    const cli = executable('biff')
    const piBin = executable('pi')
    const tools = { biff: cli, pi: piBin, git: '/usr/bin/git', tar: '/usr/bin/tar' }
    const call = (file: keyof typeof tools, ...args: string[]): string =>
      execFileSync(tools[file], args, { cwd, env, encoding: 'utf8', timeout: 20000 }).trim()
    const biff = (...args: string[]): unknown => JSON.parse(call('biff', '--no-telemetry', '--json', ...args))
    const list = (): Static<typeof session>[] => checked(Type.Array(session), biff('session', 'ls'))
    const children: ChildProcess[] = []
    t.after(async () => {
      for (const child of children.reverse()) {
        if (child.exitCode === null && child.signalCode === null) {
          child.kill('SIGKILL')
          await once(child, 'exit')
        }
      }
      rmSync(home, { recursive: true })
    })
    const npm = process.env.npm_execpath
    assert.ok(npm)
    const tar = execFileSync(process.execPath, [npm, 'pack', process.cwd(), '--silent', '--ignore-scripts'], {
      cwd,
      env,
      encoding: 'utf8',
      timeout: 20000,
    }).trim()
    const files = call('tar', 'tzf', tar).split('\n')
    assert.equal(files.length, 4)
    assert.deepEqual(
      new Set(files),
      new Set(['package/LICENSE', 'package/README.md', 'package/index.ts', 'package/package.json']),
    )
    call('tar', 'xzf', tar, '-C', home)
    call('git', 'init', '-q')
    t.diagnostic(`Pi ${call('pi', '--version')}, ${call('biff', '--version')}, ${tar}`)
    call('pi', 'install', pkg)
    assert.ok(call('pi', 'list').includes('package'))
    const daemon = spawn(cli, ['--no-telemetry', 'daemon', 'serve', '--port', '0'], {
      cwd,
      env,
      stdio: 'inherit',
    })
    children.push(daemon)
    const port = `${home}/.punt-labs/biff/run/serve.port`
    for (let i = 0; i < 100 && !existsSync(port); i++) await delay(100)
    assert.ok(existsSync(port))
    const peer = checked(session, biff('session', 'new'))
    // Drop one successful CLI response after the real daemon creates the session.
    const bin = `${home}/bin`
    mkdirSync(bin)
    writeFileSync(
      `${bin}/biff`,
      `#!/usr/bin/env node
const { spawnSync } = require('node:child_process');
const { unlinkSync } = require('node:fs');
const args = process.argv.slice(2);
if (args[2] !== 'new') process.exit(2);
unlinkSync(process.argv[1]);
const result = spawnSync('biff', args, { stdio: 'ignore' });
process.exit(result.status || 1);
`,
      { mode: 0o700 },
    )
    writeFileSync(`${bin}/package.json`, '{"type":"commonjs"}')
    const piEnv = { ...env, PATH: `${bin}:${env.PATH}` }
    const file = `${home}/session.jsonl`
    const header = { type: 'session', version: 3, id: 'pilot', cwd, timestamp: new Date().toISOString() }
    writeFileSync(file, JSON.stringify(header) + '\n')
    const launch = (): {
      pi: ChildProcessByStdio<Writable, Readable, null>
      lines: AsyncIterator<string>
    } => {
      const pi = spawn(piBin, ['--mode', 'rpc', '--session', file], {
        cwd,
        env: piEnv,
        stdio: ['pipe', 'pipe', 'inherit'],
      })
      children.push(pi)
      return { pi, lines: createInterface({ input: pi.stdout })[Symbol.asyncIterator]() }
    }
    let { pi, lines } = launch()
    async function request(type: string, message?: string, expectError: boolean = false): Promise<unknown> {
      if (type !== 'await_recovery') pi.stdin.write(JSON.stringify({ type, message }) + '\n')
      while (true) {
        const line = await lines.next()
        assert.ok(!line.done, 'Pi exited early')
        const event: unknown = JSON.parse(line.value)
        if (typeof event !== 'object' || !event) continue
        if ('type' in event && event.type === 'response') {
          assert.ok(Value.Check(response, event))
          assert.ok(event.success, JSON.stringify(event))
          if (event.command === type && type !== 'prompt') return event.data
        }
        if ('method' in event && event.method === 'notify') {
          assert.ok(Value.Check(notify, event))
          assert.equal(event.notifyType === 'error', expectError, event.message)
          return event.message
        }
      }
    }
    const command = async (args: string): Promise<string> =>
      checked(Type.String(), await request('prompt', `/biff ${args}`))
    assert.ok(
      checked(commands, await request('get_commands')).commands.some(
        (c: { name: string }) => c.name === 'biff',
      ),
    )
    const warning = checked(Type.String(), await request('prompt', '/biff connect', true))
    const created = list()
    assert.equal(created.length, 2)
    const orphan = created.find((s: Static<typeof session>) => s.id !== peer.id)
    assert.ok(orphan)
    assert.ok(warning.includes(orphan.name))
    assert.equal(await request('prompt', '/biff connect', true), warning)
    assert.equal(await request('prompt', '/biff retry', true), warning)
    assert.deepEqual(
      list()
        .map((s: Static<typeof session>) => s.id)
        .sort((a: string, b: string) => a.localeCompare(b)),
      [peer.id, orphan.id].sort((a: string, b: string) => a.localeCompare(b)),
    )
    biff('--session', peer.id, 'session', 'end', orphan.id)
    const connected = checked(Type.String(), await request('await_recovery'))
    assert.match(connected, /Connected: cli-/)
    const sessions = list()
    assert.equal(sessions.length, 2)
    const own = sessions.find((s: Static<typeof session>) => s.id !== peer.id)
    assert.ok(own)
    assert.equal(own.name, orphan.name)
    assert.notEqual(own.id, orphan.id)
    assert.ok(connected.includes(own.id))
    const status = await command('status')
    assert.ok(status.includes(own.name), status)
    assert.ok((await command('who')).includes(`${peer.user}:${peer.name}`))
    await command('plan pilot-plan')
    assert.match(
      JSON.stringify(biff('--session', peer.id, 'finger', `${own.user}:${own.name}`)),
      /pilot-plan/,
    )
    await command(`write ${peer.user}:${peer.name} --hello peer`)
    assert.match(JSON.stringify(biff('--session', peer.id, 'read')), /--hello peer/)
    biff('--session', peer.id, 'write', `${own.user}:${own.name}`, 'hello Pi')
    assert.match(await command('read'), /hello Pi/)
    pi.kill('SIGKILL')
    await once(pi, 'exit')
    ;({ pi, lines } = launch())
    assert.match(checked(Type.String(), await request('await_recovery')), /Connected: cli-/)
    const replacement = list().find((s: Static<typeof session>) => s.name === own.name)
    assert.ok(replacement && replacement.id !== own.id)
    assert.equal(await command('disconnect'), 'Disconnected')
    pi.stdin.end()
    assert.equal((await once(pi, 'exit'))[0], 0)
    ;({ pi, lines } = launch())
    assert.match(await command('status'), /Biff off/)
    assert.match(await command('connect'), /Connected: cli-/)
    await request('new_session')
    assert.deepEqual(
      list().map((s: Static<typeof session>) => s.id),
      [peer.id],
    )
    const fresh = await command('connect')
    assert.match(fresh, /Connected: cli-/)
    assert.ok(!fresh.includes(own.id))
    pi.stdin.end()
    assert.equal((await once(pi, 'exit'))[0], 0)
    assert.deepEqual(
      list().map((s: Static<typeof session>) => s.id),
      [peer.id],
    )
    daemon.kill()
    await once(daemon, 'exit')
  },
)
