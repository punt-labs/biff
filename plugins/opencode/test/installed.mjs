import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'
import { z } from 'zod'
import { jsonServer, port, required } from './fixture-http.mjs'
import { request } from '../src/mail.ts'
import { once } from 'node:events'
import { setTimeout as delay } from 'node:timers/promises'
import { isDeepStrictEqual } from 'node:util'
import { OpenCode } from '@opencode/client'
import { attach } from '../src/daemon.ts'
import { Biff } from '../src/rpc.ts'
import { withDevin } from './devin-peer.mjs'
import { privateNats } from './private-nats.mjs'
import { executable } from '../../../tools/plugin-quality/fixture-tools.mts'

const root = mkdtempSync(join(tmpdir(), 'biff-opencode-'))
const repo = join(root, 'repo')
const directory = join(repo, 'src')
const location = { directory }
/** @type {NodeJS.ProcessEnv & {HOME: string}} */
const env = {
  HOME: join(root, 'home'),
  PATH: process.env.PATH,
  BIFF_USER: 'kai',
  PUNT_TELEMETRY: 'off',
  OPENCODE_DISABLE_MODELS_FETCH: '1',
}
const completion = z.object({
  messages: z.array(z.looseObject({ role: z.string(), content: z.unknown().optional() })),
  tools: z.array(z.unknown()).optional(),
})
/** @typedef {{commands: string[], context?: z.infer<typeof completion>['messages'], results?: string[], notified?: boolean}} Task */
/** @typedef {import('node:child_process').ChildProcess} Service */
/** @type {Service[]} */
const services = []
/** @type {Map<string, Task>} */
const tasks = new Map()
/** @type {string[]} */
const wakes = []
/** @param {string} cwd @returns {void} */
function initCheckout(cwd) {
  const options = { cwd, env: { HOME: env.HOME, PATH: '/usr/bin:/bin', GIT_CONFIG_NOSYSTEM: '1' } }
  execFileSync('/usr/bin/git', ['init', '-q'], options)
  execFileSync('/usr/bin/git', ['config', 'user.name', 'manager'], options)
}
let modelRequests = 0
const readThenConfirm = /\bbiff\.read_messages\b[^\n]*\bbiff\.status\b/
/** @type {string[]} */
const requestKinds = []
const model = jsonServer((body, _req, res) => {
  modelRequests++
  const { messages, tools } = completion.parse(body)
  const at = messages.findLastIndex((m) => m.role === 'user')
  const key = messages[at]?.content
  const wake = typeof key === 'string' && key.startsWith('Biff:') && key.includes(' Call biff.')
  requestKinds.push(wake ? 'wake' : tools?.length ? 'agent' : 'no tools')
  if (wake && tools?.length && !messages.slice(at).some((m) => m.role === 'tool')) wakes.push(key)
  const task = tools?.length && typeof key === 'string' ? tasks.get(wake ? 'wake' : key) : undefined
  if (task) task.context = messages
  const results = messages.slice(at).filter((m) => m.role === 'tool')
  if (
    task &&
    messages.some(
      (m) => m.role === 'system' && typeof m.content === 'string' && readThenConfirm.test(m.content),
    )
  )
    task.notified = true
  const code = task?.commands[results.length]
  if (task && !code) task.results = results.map((r) => z.string().parse(r.content))
  const delta = code
    ? {
        role: 'assistant',
        tool_calls: [
          {
            index: 0,
            type: 'function',
            id: `call_${results.length}`,
            function: { name: 'execute', arguments: JSON.stringify({ code }) },
          },
        ],
      }
    : { role: 'assistant', content: 'done' }
  res.writeHead(200, { 'Content-Type': 'text/event-stream' })
  for (const choice of [
    { delta, finish_reason: null },
    { delta: {}, finish_reason: code ? 'tool_calls' : 'stop' },
  ]) {
    res.write(
      `data: ${JSON.stringify({
        id: 'local',
        object: 'chat.completion.chunk',
        created: 1,
        model: 'test',
        choices: [{ index: 0, ...choice }],
      })}\n\n`,
    )
  }
  res.end('data: [DONE]\n\n')
})
/** @param {string} command @param {string[]} args @returns {() => string} */
function start(command, args) {
  const child = spawn(command, args, { cwd: directory, env, stdio: ['ignore', 'pipe', 'pipe'] })
  services.push(child)
  let output = ''
  for (const stream of [child.stdout, child.stderr])
    stream.on('data', (chunk) => {
      output += chunk
    })
  return () => output
}
/** @template T @param {() => T | Promise<T>} probe @returns {Promise<Exclude<T, undefined | null | false | '' | 0>>} */
async function until(probe) {
  for (let i = 0; i < 200; i++) {
    const result = await probe()
    if (truthy(result)) return result
    await delay(100)
  }
  throw Error(`Timed out: ${probe}`)
}

/** @template T @param {T} value @returns {value is Exclude<T, undefined | null | false | '' | 0>} */
function truthy(value) {
  return Boolean(value)
}

/**
 * Start a private terminal over the same disposable database, with no prompt.
 * @param {string} sessionID
 * @param {string} historyID
 * @param {string} freshID
 * @param {string} detachedID
 * @param {Service} daemon
 * @returns {Promise<void>}
 */
async function checkTerminal(sessionID, historyID, freshID, detachedID, daemon) {
  let socket = `biff-${randomUUID()}`
  /** @type {(...args: string[]) => string} */
  const tmux = (...args) =>
    execFileSync(executable('tmux'), ['-L', socket, ...args], {
      env: { ...env, TERM: 'xterm-256color' },
      cwd: directory,
      encoding: 'utf8',
    })
  const screen = () => tmux('capture-pane', '-p')
  /** @type {(value: string) => string} */
  const key = (value) => tmux('send-keys', value)
  for (const verbosity of ['low', 'medium', 'high']) {
    writeFileSync(join(env.HOME, '.config/opencode/cli.json'), JSON.stringify({ session: { verbosity } }))
    tmux('new-session', '-d', '-x', '120', '-y', '44', 'opencode', '--standalone', '--session', historyID)
    try {
      await until(
        () =>
          screen().includes('check team') && screen().includes('done') && screen().includes('/biff/connect'),
      )
      if (verbosity === 'high') await until(() => screen().includes('opencode:') && screen().includes('HOST'))
      if (verbosity === 'medium') await until(() => screen().includes('online'))
      assert.equal(screen().includes('Agent · Biff · who'), verbosity !== 'low')
      assert.equal(screen().includes('NAME'), verbosity === 'high')
      console.log(
        'Agent activity',
        verbosity,
        screen()
          .split('\n')
          .filter((l) => /Agent ·|NAME|✓|›|tools/.test(l)),
      )
    } catch (error) {
      console.error(screen())
      throw error
    } finally {
      tmux('kill-server')
      socket = `biff-${randomUUID()}`
    }
  }
  tmux('new-session', '-d', '-x', '120', '-y', '40', 'opencode', '--standalone', '--session', sessionID)
  try {
    await until(() => screen().includes('ctrl+p'))
    /** @param {string} verb @param {string} label @param {string} [args] @returns {Promise<void>} */
    async function command(verb, label, args) {
      key('/biff')
      await until(() => screen().includes('Open Biff'))
      key('/' + verb)
      await until(() => screen().includes(label) && screen().includes('/biff/' + verb))
      key('Enter')
      if (args) {
        await until(() => !screen().includes(label))
        key(args)
        await until(() => screen().includes(args))
        key('Enter')
      }
    }
    await command('who', 'People online')
    await until(() => screen().includes('Run /biff/connect first.'))
    key('/biff')
    await until(() => screen().includes('Open Biff'))
    key('Enter')
    await until(() => screen().includes('End this mailbox'))
    key('panel')
    await until(() => !screen().includes('End this mailbox'))
    key('Enter')
    await until(() => screen().includes('fullscreen'))
    key('c')
    await until(() => screen().includes('session: tty'))
    await until(() => screen().includes('0 unread'))
    const to = required(screen().match(/opencode:tty\d+/)?.[0])
    key('Escape')
    await until(() => screen().includes('Inspect inbox'))
    key('m')
    await until(() => screen().includes('Recipient'))
    key(to)
    key('Enter')
    await until(() => screen().includes('Message to'))
    key('panel greeting')
    key('Enter')
    await until(() => screen().includes('write ·') && screen().includes('1 unread'))
    key('Escape')
    await until(() => screen().includes('Inspect inbox'))
    key('i')
    await until(
      () =>
        screen().includes('inbox ·') && screen().includes('panel greeting') && screen().includes('1 unread'),
    )
    key('Escape')
    await until(() => screen().includes('Inspect inbox'))
    key('r')
    await until(
      () =>
        screen().includes('read ·') && screen().includes('0 unread') && screen().includes('panel greeting'),
    )
    key('Escape')
    await until(() => screen().includes('Inspect inbox'))
    key('Escape')
    await until(() => !screen().includes('Inspect inbox'))
    await command('who', 'People online')
    await until(() => screen().includes('Manager · /biff/who'))
    await until(() => /NAME .*REPO .*IDLE .*HOST/.test(screen()))
    assert.ok(
      screen()
        .split('\n')
        .some(
          (row) =>
            row.includes(to) &&
            row.includes('manager') &&
            row.includes('repo') &&
            row.includes('+') &&
            row.trim().split(/\s+/).length >= 8,
        ),
    )
    console.log(
      'Wide roster',
      screen()
        .split('\n')
        .filter((row) => row.includes('NAME') || row.includes(to)),
    )
    tmux('resize-window', '-x', '50')
    await until(() => screen().includes('ctrl+p') || screen().includes('Build · Test'))
    await command('who', 'People online')
    await until(() => screen().includes('Host:') && screen().includes('Manager: manager'))
    tmux('resize-window', '-x', '120')
    await command('write', 'Send a message', `${to} inline greeting`)
    await until(() => screen().includes('1 unread') && screen().includes('Manager · /biff/write'))
    await command('read', 'Read and acknowledge')
    await until(() => screen().includes('0 unread') && screen().includes('inline greeting'))
    await command('wake', 'Toggle automatic agent wake')
    await until(() => screen().includes('Automatic wake on.') && screen().includes('WAKE'))
    await command('wake', 'Toggle automatic agent wake')
    await until(() => screen().includes('Automatic wake off.') && !screen().includes('WAKE'))
    console.log('Inline commands, direct send and single-step wake toggle')
    const wall = 'Release freeze until 5pm. '.padEnd(510, '界') + '終止'
    assert.equal(wall.length, 512)
    execFileSync(executable('biff'), ['wall', wall], { cwd: directory, env: { ...env, BIFF_USER: 'kai' } })
    for (const width of [135, 100, 80, 60, 160]) {
      tmux('resize-window', '-x', String(width))
      const wide = width >= 135
      await until(() => {
        const view = screen()
        return (
          view.includes('• ' + to) &&
          view.includes('WALL') &&
          (wide
            ? view.includes('/biff/wall') && view.includes('Release freeze')
            : !view.includes('/biff/wall'))
        )
      })
      // The sidebar mounts before its first measured layout. Compare one settled frame.
      const rows = await until(() => {
        const frame = screen().split('\n')
        if (!wide) return frame
        const address = frame.find((row) => row.includes('• ' + to) && row.includes('unread'))
        const mcp = frame.find((row) => row.includes('• biff') && row.includes('Connected'))
        return (
          mcp &&
          address &&
          frame.filter((row) => row.includes('• ' + to)).length === 1 &&
          mcp.trimEnd().length === address.trimEnd().length &&
          frame
        )
      })
      const first = rows.findIndex((row) => row.includes('• ' + to))
      assert.equal(rows.filter((row) => row.includes('• ' + to)).length, 1)
      const addressRow = required(rows[first])
      assert.match(addressRow, /0 unread/)
      const painted = tmux('capture-pane', '-pe')
        .split('\n')
        .find((line) => line.includes(to) && line.includes('•'))
      assert.ok(painted)
      assert.match(painted, /\x1b\[[\d;]*m•/)
      if (wide) {
        assert.match(painted, /\x1b\[1m(?:\x1b\[38;[\d;]+m)*opencode:/)
        const mcp = rows.find((row) => row.includes('• biff') && row.includes('Connected'))
        assert.ok(mcp)
        assert.equal(addressRow.indexOf('•'), mcp.indexOf('•'))
        assert.equal(addressRow.trimEnd().length, mcp.trimEnd().length)
        const header = required(rows[first - 1])
        assert.match(header, /Biff/)
        assert.match(required(rows[first + 1]), /sessions? online\s*$/)
        const line = rows.findIndex((row) => row.includes('/biff/wall'))
        assert.ok(line > first)
        assert.match(required(rows[line + 1]), /Release freeze/)
        assert.match(required(rows[line + 2]), /…/)
        assert.ok(!screen().includes('終止'))
        const x = Array.from(header.slice(0, header.indexOf('▼ Biff'))).length + 4
        const click = () => tmux('send-keys', '-l', `\x1b[<0;${x};${first}M\x1b[<0;${x};${first}m`)
        click()
        await until(() => screen().includes('▶ Biff (0 unread)'))
        assert.ok(!screen().includes('Release freeze') && !screen().includes('• ' + to))
        click()
        await until(() => screen().includes('▼ Biff') && screen().includes('Release freeze'))
        console.log('Sidebar click collapsed and restored Biff', width)
      } else {
        assert.match(addressRow, /WALL/)
        assert.match(required(rows[first + 1]), /^\s*┃/)
        assert.ok(!screen().includes('Release freeze'))
      }
      const border = rows.findIndex((row) => row.includes('╹'))
      assert.ok(border > 0)
      // Narrow hosts shorten the directory and can hide the shortcut hint.
      const prompt = required(rows[border + 1])
      assert.match(prompt, /\S/)
      assert.doesNotMatch(prompt, /Biff|opencode:tty/)
      console.log(wide ? 'Sidebar' : 'Above prompt', width, addressRow.trim())
    }
    await command('wall', 'View wall')
    await until(() => screen().includes('終止'))
    key('/biff/plan typed in one line')
    await until(() => screen().includes('typed in one line'))
    key('Enter')
    await until(() => screen().includes('Manager · /biff/plan typed in one line'))
    console.log('Installed terminal: inspect preserved unread, read cleared it, full wall inline')
    /** @type {(id: string) => Promise<void>} */
    const reopen = async (id) => {
      tmux('kill-server')
      socket = `biff-${randomUUID()}`
      tmux('new-session', '-d', '-x', '145', '-y', '42', 'opencode', '--standalone', '--session', id)
      await until(() => screen().includes('ctrl+p'))
    }
    const address = () => screen().match(/• (opencode:tty\d+)\s+\d+ unread/)?.[1]
    await command('wake', 'Toggle automatic agent wake')
    const wakeIndicator = () => /Wake on\s+\/biff\/wake/.test(screen())
    await until(wakeIndicator)
    await reopen(sessionID)
    await until(() => address() === to && wakeIndicator())
    const edge = () =>
      required(
        screen()
          .split('\n')
          .find((line) => line.includes('• biff') && line.includes('Connected')),
      ).trimEnd().length
    const expectedEdge = edge()
    tmux('resize-window', '-x', '90')
    await until(() => !wakeIndicator() && screen().includes(to))
    tmux('resize-window', '-x', '145')
    await until(() => {
      const lines = screen()
        .split('\n')
        .filter((line) => /Wake on +\/biff\/wake$|• opencode:tty\d+ +\d+ unread$/.test(line.trimEnd()))
      for (const line of lines) assert.equal(line.trimEnd().length, expectedEdge)
      return lines.length === 2
    })
    console.log('Terminal restart restored the same mailbox and explicit automatic wake')
    await command('wake', 'Toggle automatic agent wake')
    await until(() => screen().includes('Automatic wake off.') && !wakeIndicator())
    await reopen(sessionID)
    await until(() => address() === to)
    assert.ok(!wakeIndicator())
    const stopped = once(daemon, 'exit')
    daemon.kill()
    await stopped
    await until(() => /Offline/.test(screen()))
    await reopen(freshID)
    await until(() => /Offline/.test(screen()))
    start('biffd', ['--port', '0'])
    const next = await until(address)
    assert.notEqual(next, to)
    await command('detach', 'End this mailbox')
    await until(() => screen().includes('Manager · /biff/detach'))
    await reopen(detachedID)
    await until(() => screen().includes('/biff/connect'))
    assert.equal(address(), undefined)
    console.log(
      'Terminal restart restored mailbox, offline fresh session recovered, detach stopped auto-connect',
    )
  } catch (error) {
    console.error(screen())
    throw error
  } finally {
    tmux('kill-server')
  }
}

try {
  const metadata = z.object({ name: z.string(), version: z.string() })
  const source = metadata.parse(JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8')))
  const npm = required(process.env.npm_execpath)
  const packed = execFileSync(
    process.execPath,
    [npm, 'pack', '--ignore-scripts', '--json', '--pack-destination', root],
    { encoding: 'utf8' },
  )
  const [pack] = z.tuple([metadata.extend({ filename: z.string() })]).parse(JSON.parse(packed))
  assert.equal(pack.name, source.name)
  assert.equal(pack.version, source.version)
  execFileSync(
    process.execPath,
    [
      npm,
      'install',
      '--ignore-scripts',
      '--no-audit',
      '--no-fund',
      '--prefix',
      root,
      join(root, pack.filename),
    ],
    { cwd: root },
  )
  const plugin = join(root, 'node_modules', pack.name)
  const manifest = metadata
    .extend({ exports: z.record(z.string(), z.string()) })
    .parse(JSON.parse(readFileSync(join(plugin, 'package.json'), 'utf8')))
  assert.equal(manifest.version, source.version)
  for (const part of ['.', './tui', './rpc']) readFileSync(join(plugin, required(manifest.exports[part])))
  readFileSync(join(plugin, 'LICENSE'))
  mkdirSync(env.HOME, { recursive: true, mode: 0o700 })
  // The CLI and Devin share this directory. Keep it private even under umask 0002.
  mkdirSync(join(env.HOME, '.punt-labs/biff/sessions'), { recursive: true, mode: 0o700 })
  mkdirSync(join(env.HOME, '.config/opencode'), { recursive: true })
  model.listen(0, '127.0.0.1')
  await once(model, 'listening')
  env.TEST_KEY = 'fixture'
  writeFileSync(
    join(env.HOME, '.config/opencode/opencode.json'),
    JSON.stringify({
      plugins: [plugin],
      model: 'fixture/test',
      providers: {
        fixture: {
          name: 'Local',
          package: '@opencode/ai/providers/openai-compatible',
          env: ['TEST_KEY'],
          settings: { baseURL: `http://127.0.0.1:${port(model.address())}/v1` },
          models: { test: { name: 'Test' } },
        },
      },
    }),
  )
  mkdirSync(directory, { recursive: true })
  initCheckout(repo)
  mkdirSync(join(repo, '.punt-labs/ethos/identities'), { recursive: true })
  writeFileSync(
    join(repo, '.punt-labs/ethos/identities/opencode.yaml'),
    'kind: agent\nname: OpenCode\nhandle: opencode\n',
  )
  writeFileSync(
    join(repo, '.punt-labs/ethos/identities/devin.yaml'),
    'kind: agent\nname: Devin\nhandle: devin\n',
  )
  writeFileSync(
    join(repo, '.punt-labs/ethos/identities/claude.yaml'),
    'kind: agent\nname: Claude\nhandle: claude\n',
  )
  writeFileSync(join(repo, '.punt-labs/ethos.yaml'), 'agent: claude\n')
  delete env.BIFF_USER
  if (process.env.BIFF_TEST_NATS) await privateNats({ root, repo, directory, env }, services)
  start('biffd', ['--port', '0'])
  const daemon = required(services.at(-1))
  await until(() => {
    try {
      return Number(readFileSync(join(env.HOME, '.punt-labs/biff/run/serve.port')))
    } catch {
      return false
    }
  })
  const logs = start('opencode', ['serve', '--hostname', '127.0.0.1', '--port', '0'])
  const baseUrl = await until(() => logs().match(/http:\/\/127\.0\.0\.1:\d+/)?.[0])
  const password = await until(() => logs().match(/server password (\S+)/)?.[1])
  const client = OpenCode.make({
    baseUrl,
    headers: {
      Authorization: `Basic ${Buffer.from(`opencode:${password}`).toString('base64')}`,
    },
  })
  const rpc = client.rpc(Biff)
  await until(async () =>
    (await client.plugin.list({ location })).data.some((p) => p.id === 'biff' && p.state.status === 'active'),
  )
  console.log('OpenCode loaded biff')
  /** @type {Map<string, string>} */
  const tokens = new Map()
  /** @type {(sessionID: string, verb: import('../src/mail.ts').Action['verb'], extra?: {to?: string, message?: string}, token?: string) => Promise<string>} */
  const run = async (sessionID, verb, extra = {}, token = required(tokens.get(sessionID))) =>
    (
      await rpc.run(
        { action: request.parse({ sessionID, verb, ...extra }), token },
        { location, signal: AbortSignal.timeout(75000) },
      )
    ).text
  /** @type {(sessionID: string) => Promise<Record<string, unknown>>} */
  const snapshot = async (sessionID) =>
    z.record(z.string(), z.unknown()).parse(JSON.parse(await run(sessionID, 'snapshot')))
  const create = async () =>
    (
      await client.session.create({
        location,
        permissions: [
          { action: 'biff', resource: '*', effect: 'allow' },
          { action: 'biff', resource: 'who', effect: 'ask' },
          { action: 'biff', resource: 'read', effect: 'deny' },
        ],
      })
    ).id
  const [a, b] = await Promise.all([create(), create()])
  tokens.set(a, randomUUID())
  tokens.set(b, randomUUID())
  assert.match(await run(a, 'connect'), /denied/)
  await assert.rejects(rpc.diagnostic({ sessionID: a }, { location }))
  console.log('Disabled checkout refused')
  mkdirSync(join(repo, '.punt-labs/local/biff'), { recursive: true })
  writeFileSync(join(repo, '.punt-labs/local/biff/enabled'), '')
  const unbound = await rpc.diagnostic({ sessionID: a }, { location })
  assert.equal(unbound.bound, false)
  assert.equal(unbound.fresh, false)
  assert.equal(unbound.wake, false)
  /** @type {(text: string) => string} */
  const tty = (text) => {
    assert.match(text, /user: opencode\b/)
    assert.match(text, /session: tty\d+/)
    return required(text.match(/session: (tty\d+)/)?.[1])
  }
  // Distinct profiles let one manager detach without disabling either sibling.
  /** @returns {Promise<{sessionID: string, address: string, act: (verb: 'connect' | 'detach' | 'wake', message?: 'on' | 'off') => Promise<string>, diagnostic: () => Promise<import('../src/rpc.ts').Diagnostic>}>} */
  async function connectedManager() {
    const sessionID = await create()
    const token = randomUUID()
    const profile = randomUUID()
    /** @param {'connect' | 'detach' | 'wake'} verb @param {'on' | 'off'} [message] */
    const act = async (verb, message) => {
      const action = request.parse({ sessionID, verb, ...(message && { message }) })
      return (await rpc.run({ action, token, profile }, { location })).text
    }
    const address = tty(await act('connect'))
    assert.match(await act('wake', 'on'), /Automatic wake on/)
    return { sessionID, address, act, diagnostic: () => rpc.diagnostic({ sessionID }, { location }) }
  }
  const awake = await connectedManager()
  const muted = await connectedManager()
  const ended = await connectedManager()
  assert.equal(await muted.act('wake', 'off'), 'Automatic wake off.')
  assert.match(await ended.act('detach'), /ended/)
  /** @param {Awaited<ReturnType<typeof connectedManager>>} manager @param {boolean} wake @returns {Promise<void>} */
  async function expectLive(manager, wake) {
    const expected = { bound: true, fresh: true, wake, delivery: 'push' }
    const deadline = Date.now() + 20000
    let state = await manager.diagnostic()
    while (Date.now() < deadline && !isDeepStrictEqual(state, expected)) {
      await delay(100)
      state = await manager.diagnostic()
    }
    assert.deepEqual(state, expected)
  }
  /** @returns {void} */
  function checkAddresses() {
    const roster = execFileSync(executable('biff'), ['who'], {
      cwd: directory,
      env: { ...env, BIFF_USER: 'kai', NO_COLOR: '1', COLUMNS: '160' },
      encoding: 'utf8',
    })
    for (const manager of [awake, muted])
      assert.match(roster, new RegExp(`opencode:${manager.address}\\s+\\[A\\]\\s+manager`))
    assert.doesNotMatch(roster, new RegExp(`opencode:${ended.address}\\b`))
  }
  await expectLive(awake, true)
  await expectLive(muted, false)
  checkAddresses()
  const detachedState = await ended.diagnostic()
  assert.equal(detachedState.bound, false)
  assert.equal(detachedState.wake, false)
  await client.location.reload({ signal: AbortSignal.timeout(30000) })
  await until(async () =>
    (await client.plugin.list({ location })).data.some((p) => p.id === 'biff' && p.state.status === 'active'),
  )
  // Only observe the rebuilt plugin. A terminal snapshot could reconnect it.
  await expectLive(awake, true)
  await expectLive(muted, false)
  assert.deepEqual(await ended.diagnostic(), detachedState)
  checkAddresses()
  for (const { sessionID } of [awake, muted, ended]) {
    assert.deepEqual((await client.message.list({ sessionID })).data, [])
    assert.equal((await client.session.get({ sessionID })).time.busy, undefined)
  }
  assert.equal(modelRequests, 0, 'Service reload contacted the model')
  console.log('Service reload restored both mailboxes, wake on/off and detach without a terminal or turn')
  for (const manager of [awake, muted]) assert.match(await manager.act('detach'), /ended/)
  const [first, second] = await Promise.all([run(a, 'connect'), run(b, 'connect')])
  await until(async () =>
    (await client.mcp.list({ location })).data.some(
      (s) => s.name === 'biff' && s.status.status === 'connected',
    ),
  )
  assert.notEqual(tty(first), tty(second))
  await until(async () => (await snapshot(a)).delivery === 'push')
  assert.deepEqual(await rpc.diagnostic({ sessionID: a }, { location }), {
    bound: true,
    fresh: true,
    wake: false,
    delivery: 'push',
  })
  console.log('Doctor: disabled checkout refused, unbound session unchanged, live snapshot fresh')
  assert.equal((await snapshot(a)).online, undefined)
  assert.equal((await client.permission.list({ sessionID: a })).length, 0)
  console.log('Distinct addresses', tty(first), tty(second))
  // A terminal profile can visit multiple enabled checkouts. Consent in this
  // one must not create a mailbox in another, even with blanket permission.
  const profile = randomUUID()
  const tokenA = required(tokens.get(a))
  await rpc.run({ action: { sessionID: a, verb: 'connect' }, token: tokenA, profile }, { location })
  const elsewhere = { directory: join(root, 'other') }
  mkdirSync(join(elsewhere.directory, '.punt-labs/local/biff'), { recursive: true })
  writeFileSync(join(elsewhere.directory, '.punt-labs/local/biff/enabled'), '')
  initCheckout(elsewhere.directory)
  await until(async () =>
    (await client.plugin.list({ location: elsewhere })).data.some(
      (p) => p.id === 'biff' && p.state.status === 'active',
    ),
  )
  const unrelated = await client.session.create({
    location: elsewhere,
    permissions: [{ action: 'biff', resource: '*', effect: 'allow' }],
  })
  const isolated = await rpc.run(
    { action: { sessionID: unrelated.id, verb: 'snapshot' }, token: randomUUID(), profile },
    { location: elsewhere },
  )
  assert.equal(isolated.text, 'Run /biff/connect first.')
  await client.session.update({
    sessionID: b,
    permissions: [
      { action: 'biff', resource: '*', effect: 'allow' },
      { action: 'biff', resource: 'read', effect: 'deny' },
      { action: 'biff', resource: 'snapshot', effect: 'ask' },
    ],
  })
  const passive = run(b, 'snapshot')
  const prompted = await Promise.race([passive.then(() => false), delay(1000).then(() => true)])
  assert.equal(prompted, false, 'passive footer request prompted for permission')
  assert.match(await passive, /denied/)
  assert.match(await run(b, 'inbox'), /denied/)
  for (const sessionID of [a, b])
    await client.session.update({
      sessionID,
      permissions: [
        { action: 'biff', resource: '*', effect: 'allow' },
        { action: 'biff', resource: 'who', effect: 'ask' },
        { action: 'biff', resource: 'write', effect: 'deny' },
        { action: 'biff', resource: 'write *', effect: 'deny' },
        {
          action: 'biff',
          resource: `write opencode:${sessionID === a ? tty(second) : tty(first)}`,
          effect: 'allow',
        },
      ],
    })
  /** @type {string | undefined} */
  let approvedRoster
  /** @type {('reject' | 'once')[]} */
  const decisions = ['reject', 'once']
  for (const decision of decisions) {
    const response = run(a, 'who')
    const prompt = await until(async () => (await client.permission.list({ sessionID: a }))[0])
    await client.permission.reply({ sessionID: a, requestID: prompt.id, decision })
    const result = await response
    console.log('Permission', decision)
    if (decision === 'reject') assert.match(result, /denied/)
    else {
      approvedRoster = result
      assert.ok(result.includes(tty(first)) && result.includes(tty(second)), result)
      assert.match(result, /opencode:tty\d+\s+\[A\]\s+manager/)
    }
  }
  const roster = required(approvedRoster)
  assert.match(
    await run(a, 'write', { to: `opencode:${tty(first)}`, message: 'forbidden self-send' }),
    /denied/i,
  )
  assert.equal((await snapshot(a)).unread, 0)
  /** @type {{sessionID: string}[]} */
  const received = []
  const stop = new AbortController()
  const events = (async () => {
    for await (const event of rpc.events.subscribe('changed', { signal: stop.signal }))
      received.push(event.data)
  })()
  try {
    assert.doesNotMatch(
      await run(a, 'write', { to: `opencode:${tty(second)}`, message: 'isolated greeting' }),
      /denied/,
    )
    await until(() => received.some((e) => e.sessionID === b))
  } finally {
    stop.abort()
    await events.catch(
      /** @param {unknown} error */ (error) => {
        if (!(error instanceof Error && error.name === 'AbortError')) throw error
      },
    )
  }
  assert.ok(received.every((e) => Object.keys(e).join(',') === 'sessionID'))
  assert.match(await run(b, 'inbox'), /isolated greeting/)
  assert.equal((await snapshot(b)).unread, 1)
  assert.match(await run(b, 'read', {}, tokenA), /denied/)
  assert.doesNotMatch(await run(a, 'read'), /isolated greeting/)
  const tokenB = required(tokens.get(b))
  const greeting = await rpc.run({ action: { sessionID: b, verb: 'read' }, token: tokenB }, { location })
  assert.match(greeting.text, /isolated greeting/)
  const { receipt, messageID } = required(greeting.display)
  assert.ok((await client.session.inbox.list({ sessionID: b })).some((entry) => entry.id === messageID))
  assert.equal((await snapshot(b)).unread, 1)
  assert.equal(await rpc.displayed({ sessionID: b, token: tokenA, receipt }, { location }), false)
  assert.equal((await snapshot(b)).unread, 1)
  await client.session.update({
    sessionID: b,
    permissions: [
      { action: 'biff', resource: '*', effect: 'allow' },
      { action: 'biff', resource: 'snapshot', effect: 'deny' },
      { action: 'biff', resource: 'status', effect: 'deny' },
    ],
  })
  assert.equal(await rpc.displayed({ sessionID: b, token: tokenB, receipt }, { location }), true)
  await client.session.update({
    sessionID: b,
    permissions: [{ action: 'biff', resource: '*', effect: 'allow' }],
  })
  assert.equal(await rpc.displayed({ sessionID: b, token: tokenB, receipt }, { location }), false)
  assert.equal((await snapshot(b)).unread, 0)
  await run(b, 'write', { to: `opencode:${tty(first)}`, message: 'private reply' })
  assert.doesNotMatch(await run(b, 'read'), /private reply/)
  const reply = await rpc.run({ action: { sessionID: a, verb: 'read' }, token: tokenA }, { location })
  assert.match(reply.text, /private reply/)
  assert.equal((await snapshot(a)).unread, 1)
  assert.equal(
    await rpc.displayed(
      { sessionID: a, token: tokenA, receipt: required(reply.display).receipt },
      { location },
    ),
    true,
  )
  assert.equal((await snapshot(a)).unread, 0)
  console.log('Terminal display receipt: unread until confirmed, foreign token and replay rejected')
  for (const sessionID of [a, b]) {
    assert.match(await run(sessionID, 'detach'), /ended/)
    const session = await client.session.get({ sessionID })
    assert.equal(session.time.busy, undefined)
    assert.deepEqual((await client.message.list({ sessionID })).data, [])
  }
  assert.equal(modelRequests, 0, 'Manager RPCs contacted the model')
  /**
   * @param {string} key
   * @param {string[]} commands
   * @param {string} [existing]
   * @returns {Promise<{id: string, results: string[], notified?: boolean, context: NonNullable<Task['context']>}>}
   */
  async function exercise(key, commands, existing) {
    const id =
      existing ??
      (
        await client.session.create({
          title: key,
          location,
          permissions: [{ action: '*', resource: '*', effect: 'allow' }],
        })
      ).id
    /** @type {Task} */
    const task = { commands }
    tasks.set(key, task)
    const signal = AbortSignal.timeout(45000)
    await client.session.prompt({ sessionID: id, text: key }, { signal })
    await client.experimental.session.wait({ sessionID: id }, { signal })
    assert.ok(task.results, `No model output for ${key}`)
    return { id, results: task.results, notified: task.notified, context: required(task.context) }
  }
  const pending = await client.session.inbox.list({ sessionID: a })
  const inboxText = z.object({ text: z.string() })
  assert.equal(pending.filter((m) => inboxText.parse(m.payload).text.includes(roster)).length, 1)
  assert.equal(pending.filter((m) => inboxText.parse(m.payload).text.includes('/biff/snapshot')).length, 0)
  assert.ok(!JSON.stringify(pending).includes(tokenA))
  const follow = await exercise('use the team roster', [], a)
  const context = follow.context.filter((m) => m.role === 'user').map((m) => z.string().parse(m.content))
  assert.equal(context.at(-1), 'use the team roster')
  assert.equal(context.filter((text) => text.includes(roster)).length, 1)
  assert.ok(context.some((text) => text.includes('/biff/read') && text.includes('private reply')))
  assert.ok(context.some((text) => text.includes('/biff/write') && text.includes('isolated greeting')))
  assert.ok(context.some((text) => text.includes('/biff/who') && text.includes('Access denied')))
  assert.ok(
    !(await client.session.inbox.list({ sessionID: b })).some((m) =>
      inboxText.parse(m.payload).text.includes(roster),
    ),
  )
  console.log('Manager commands and results reached their own agent before its next question')
  const peers = await Promise.all(
    ['alpha', 'beta'].map((key) =>
      exercise(key, [`return await tools.biff.tty({name: '${key}'})`, 'return await tools.biff.who({})']),
    ),
  )
  for (const [i, peer] of peers.entries()) {
    const name = required(['alpha', 'beta'][i])
    assert.match(required(peer.results[1]), new RegExp(`opencode:${name}\\s+\\[A\\]\\s+manager`))
    tokens.set(peer.id, randomUUID())
    const joinMailbox = run(peer.id, 'connect')
    const permission = await until(async () =>
      (await client.permission.list({ sessionID: peer.id })).find((p) => p.resources.includes('pair')),
    )
    await client.permission.reply({ sessionID: peer.id, requestID: permission.id, decision: 'once' })
    assert.match(await joinMailbox, new RegExp(`session: ${name} `))
  }
  const other = required(peers[0]).id
  const target = required(peers[1]).id
  const cliRoster = execFileSync(executable('biff'), ['who'], {
    cwd: directory,
    env: { ...env, BIFF_USER: 'kai', NO_COLOR: '1', COLUMNS: '160' },
    encoding: 'utf8',
  })
  for (const name of ['alpha', 'beta']) {
    assert.match(cliRoster, new RegExp(`opencode:${name}\\s+\\[A\\]\\s+manager`))
  }
  console.log('biff who lists both agents with their manager')
  if (process.env.BIFF_TEST_PEER) {
    // In-process attachments discover the daemon through the test runner's home.
    process.env.HOME = env.HOME
    await withDevin({ root, repo, directory, env }, async (peer, owner, prompt) => {
      await peer('tty', { name: 'peer' })
      await peer('set_poll_interval', { interval: '5m' })
      assert.equal(prompt(), '')
      assert.match(await peer('who'), /devin:peer\s+\[A\]\s+manager/)
      await peer('write', { to: 'opencode:alpha', message: 'peer greeting' })
      await until(async () => (await snapshot(other)).unread === 1)
      assert.equal((await snapshot(target)).unread, 0)
      assert.match(await run(other, 'inbox'), /peer greeting/)
      await delay(2000)
      const next = await exercise(
        'agent-mail',
        [
          'return await tools.biff.read_messages({})',
          `return await tools.biff.write({to: 'devin:peer', message: 'agent reply'})`,
        ],
        other,
      )
      assert.ok(next.notified, 'no content-free model notice')
      assert.match(required(next.results[0]), /peer greeting/)
      assert.equal((await owner.snapshot()).unread, 1)
      const notice = prompt()
      assert.match(notice, /1 unread biff message/)
      assert.doesNotMatch(notice, /agent reply/)
      const hook = z
        .object({ hookSpecificOutput: z.object({ hookEventName: z.string() }) })
        .parse(JSON.parse(notice))
      assert.equal(hook.hookSpecificOutput.hookEventName, 'UserPromptSubmit')
      assert.equal(prompt(), '', 'duplicate prompt notice')
      assert.equal((await owner.snapshot()).unread, 1)
      const ctrl = new AbortController()
      try {
        const claude = await attach({ id: randomUUID(), run: '', user: 'claude', cwd: repo }, ctrl.signal)
        assert.match((await claude.snapshot()).address, /^claude:/)
        const check = await claude.call('read_messages', {}, ctrl.signal)
        assert.ok(!check.isError)
        assert.doesNotMatch(required(check.content[0]).text, /agent reply/)
        await claude.command('end')
      } finally {
        ctrl.abort()
      }
      await withDevin({ root, repo, directory, env }, async (sibling) => {
        await sibling('tty', { name: 'other' })
        assert.match(await sibling('who'), /devin:other\s+\[A\]\s+manager/)
        assert.doesNotMatch(await sibling('read_messages'), /agent reply/)
        assert.equal((await owner.snapshot()).unread, 1)
        assert.match(await peer('read_messages'), /agent reply/)
        await until(async () => (await owner.snapshot()).unread === 0)
        assert.doesNotMatch(await peer('read_messages'), /agent reply/)
      })
      assert.equal((await snapshot(other)).unread, 0)
    })
    console.log('Devin stdio proxy → OpenCode next-turn notice, MCP read and reply → Devin inbox')
  }
  await until(async () => (await snapshot(target)).delivery === 'push')
  assert.equal(wakes.length, 0)
  assert.match(await run(target, 'wake'), /Automatic wake on.*model turns/)
  assert.equal((await rpc.diagnostic({ sessionID: target }, { location })).wake, true)
  /** @type {Task} */
  const task = {
    commands: ['return await tools.biff.read_messages({})', 'return await tools.biff.status({})'],
  }
  tasks.set('wake', task)
  const sibling = (await client.session.get({ sessionID: other })).time.busy
  const directed = { to: 'opencode:beta', message: 'private wake test' }
  const sender = process.env.BIFF_TEST_PEER ? 'devin:sender' : 'opencode:alpha'
  // A write also confirms a read. Prove the wake cleared it before allowing a reply.
  async function confirmThenReply() {
    const results = await until(() => task.results)
    assert.equal(results.length, 2)
    assert.match(required(results[0]), /private wake test/)
    assert.match(required(results[1]), /Biff checkout: enabled/)
    await client.experimental.session.wait({ sessionID: target }, { signal: AbortSignal.timeout(10000) })
    await until(async () => (await snapshot(target)).unread === 0)
    console.log('Wake read and status confirmed mail before any reply')
    const reply = await exercise(
      'reply after confirmation',
      [`return await tools.biff.write({to: '${sender}', message: 'idle agent reply'})`],
      target,
    )
    assert.match(required(reply.results[0]), /sent|delivered/i)
  }
  if (process.env.BIFF_TEST_PEER) {
    await withDevin({ root, repo, directory, env }, async (peer) => {
      await peer('tty', { name: 'sender' })
      assert.match(await peer('write', directed), /sent|delivered/i)
      await confirmThenReply()
      assert.match(await peer('read_messages'), /idle agent reply/)
      assert.equal((await snapshot(other)).unread, 0)
    })
  } else {
    assert.match(await run(other, 'write', directed), /sent|delivered/i)
    await confirmThenReply()
    assert.match(await run(other, 'inbox'), /idle agent reply/)
    assert.equal((await snapshot(other)).unread, 1)
  }
  assert.equal(wakes.length, 1)
  assert.match(required(wakes[0]), readThenConfirm)
  assert.doesNotMatch(required(wakes[0]), /private wake test|alpha/)
  assert.equal((await client.session.get({ sessionID: other })).time.busy, sibling)
  if (!process.env.BIFF_TEST_PEER) {
    const read = await exercise(
      'collect reply',
      ['return await tools.biff.read_messages({})', 'return await tools.biff.status({})'],
      other,
    )
    assert.match(required(read.results[0]), /idle agent reply/)
    await until(async () => (await snapshot(other)).unread === 0)
  }
  await client.experimental.session.wait({ sessionID: target }, { signal: AbortSignal.timeout(10000) })
  await until(async () => (await snapshot(target)).unread === 0)
  assert.doesNotMatch(await run(target, 'inbox'), /private wake test|idle agent reply/)
  console.log('Directed mail woke only the opted-in agent; the sender received its MCP reply')
  /** @param {string} tool @param {() => Promise<string> | Buffer} trigger @param {RegExp} expected @returns {Promise<void>} */
  async function expectWake(tool, trigger, expected) {
    /** @type {Task} */
    const next = { commands: [`return await tools.biff.${tool}({})`] }
    tasks.set('wake', next)
    const count = wakes.length
    await trigger()
    const output = await until(() => next.results)
    await client.experimental.session.wait({ sessionID: target }, { signal: AbortSignal.timeout(10000) })
    assert.match(required(output[0]), expected)
    assert.equal(wakes.length, count + 1)
    const last = required(wakes.at(-1))
    assert.ok(last.includes(tool))
    assert.doesNotMatch(last, /private|alpha/)
    console.log('Automatic turn:', wakes.at(-1))
  }
  if (process.env.BIFF_TEST_NATS) {
    await expectWake('talk_read', () => run(other, 'talk', { to: 'opencode:beta' }), /wants to talk/)
    assert.match(await run(target, 'talk', { to: 'opencode:alpha' }), /accepted/i)
    const token = required(tokens.get(other))
    const readTalk = () => rpc.run({ action: { sessionID: other, verb: 'talk_read' }, token }, { location })
    /** @param {string} receipt */
    const confirmTalk = (receipt) => rpc.displayed({ sessionID: other, token, receipt }, { location })
    await until(async () => {
      const accepted = await readTalk()
      if (accepted.display) assert.equal(await confirmTalk(accepted.display.receipt), true)
      return accepted.text.includes('accepted') || (await snapshot(other)).talk
    })
    await expectWake(
      'talk_read',
      () => run(other, 'talk', { to: 'opencode:beta', message: 'private line' }),
      /private line/,
    )
    assert.match(await run(target, 'talk', { to: 'opencode:alpha', message: 'hold this Talk line' }), /sent/i)
    const held = await until(async () => {
      const batch = await readTalk()
      if (batch.text.includes('hold this Talk line')) return required(batch.display)
      if (batch.display) assert.equal(await confirmTalk(batch.display.receipt), true)
      return undefined
    })
    const retry = await readTalk()
    assert.match(retry.text, /hold this Talk line/)
    const repeated = required(retry.display)
    assert.equal(repeated.messageID, held.messageID)
    assert.notEqual(held.receipt, repeated.receipt)
    assert.equal(
      await rpc.displayed(
        { sessionID: other, token: required(tokens.get(target)), receipt: repeated.receipt },
        { location },
      ),
      false,
    )
    assert.equal(await confirmTalk(repeated.receipt), true)
    assert.equal(await confirmTalk(held.receipt), false)
    assert.equal(await confirmTalk(repeated.receipt), false)
    assert.doesNotMatch((await readTalk()).text, /hold this Talk line/)
    console.log('Talk retry kept the same line until display; stale, foreign and repeated receipts rejected')
    await run(other, 'talk_end')
  }
  await expectWake(
    'wall',
    () =>
      execFileSync(executable('biff'), ['wall', 'private broadcast test'], {
        cwd: directory,
        env: { ...env, BIFF_USER: 'kai' },
      }),
    /private broadcast test/,
  )
  assert.equal(await run(target, 'wake'), 'Automatic wake off.')
  for (const peer of peers) assert.match(await run(peer.id, 'detach'), /ended/)
  console.log('Two agent turns used MCP with the same addresses as their terminal clients')
  if (process.env.BIFF_TEST_TUI) {
    const history = await exercise('check team', ['await tools.biff.who({}); return "script summary"'])
    assert.equal(history.results[0], 'script summary')
    const saved = (await client.message.list({ sessionID: history.id })).data
    const execution = saved
      .flatMap((m) => (m.type === 'assistant' ? m.content : []))
      .find((p) => 'name' in p && p.name === 'execute')
    assert.ok(execution && 'state' in execution)
    const state = z.object({ metadata: z.object({ biff: z.array(inboxText) }) }).parse(execution.state)
    assert.match(required(state.metadata.biff[0]).text, /NAME .*HOST/)
    const terminal = await client.session.create({
      location,
      permissions: [{ action: 'biff', resource: '*', effect: 'allow' }],
    })
    const fresh = await create()
    const detached = await create()
    const server = required(services.at(-1))
    const exited = once(server, 'exit')
    server.kill()
    await exited
    const before = modelRequests
    await checkTerminal(terminal.id, history.id, fresh, detached, daemon)
    assert.equal(
      modelRequests - before,
      0,
      `Terminal actions contacted the model: ${requestKinds.slice(before).join(', ')}`,
    )
    console.log('Terminal actions: zero model requests')
  }
  console.log(
    'Installed package: disabled checkout, two addresses, reject/allow once, private mail, detach, no execution passed',
  )
} finally {
  model.close()
  model.closeAllConnections()
  await Promise.all(
    services.map(async (child) => {
      if (child.exitCode !== null || child.signalCode) return
      const exited = once(child, 'exit')
      child.kill()
      setTimeout(() => child.kill('SIGKILL'), 3000).unref()
      await exited
    }),
  )
  rmSync(root, { recursive: true, force: true })
}
