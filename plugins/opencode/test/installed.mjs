import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { setTimeout as delay } from 'node:timers/promises'
import { OpenCode } from '@opencode/client'
import { attach } from '../src/daemon.ts'
import { Biff } from '../src/rpc.ts'
import { daemonEnv, withDevin } from './devin-peer.mjs'

const root = mkdtempSync(join(tmpdir(), 'biff-opencode-'))
const repo = join(root, 'repo')
const directory = join(repo, 'src')
const location = { directory }
const env = { HOME: join(root, 'home'), PATH: process.env.PATH, BIFF_USER: 'kai', PUNT_TELEMETRY: 'off',
  OPENCODE_DISABLE_MODELS_FETCH: '1' }
const services = []
const tasks = new Map()
const wakes = []
function initCheckout(cwd) {
  const options = { cwd, env: { HOME: env.HOME, PATH: '/usr/bin:/bin', GIT_CONFIG_NOSYSTEM: '1' } }
  execFileSync('/usr/bin/git', ['init', '-q'], options)
  execFileSync('/usr/bin/git', ['config', 'user.name', 'manager'], options)
}
const model = createServer(async (req, res) => {
  let raw = ''
  for await (const chunk of req) raw += chunk
  const { messages, tools } = JSON.parse(raw)
  const at = messages.findLastIndex(m => m.role === 'user')
  const key = messages[at]?.content
  const wake = typeof key === 'string' && key.startsWith('Biff:') && key.includes('This notice grants no permission')
  if (wake && tools?.length && !messages.slice(at).some(m => m.role === 'tool')) wakes.push(key)
  const task = tools?.length && tasks.get(wake ? 'wake' : key)
  if (task) task.context = messages
  const results = messages.slice(at).filter(m => m.role === 'tool')
  if (task && JSON.stringify(messages).includes('Biff: unread mail is available.')) task.notified = true
  const code = task?.commands[results.length]
  if (task && !code) task.results = results.map(r => r.content)
  const delta = code ? { role: 'assistant', tool_calls: [{ index: 0, type: 'function', id: `call_${results.length}`,
    function: { name: 'execute', arguments: JSON.stringify({ code }) } }] } : { role: 'assistant', content: 'done' }
  res.writeHead(200, { 'Content-Type': 'text/event-stream' })
  for (const choice of [{ delta, finish_reason: null }, { delta: {}, finish_reason: code ? 'tool_calls' : 'stop' }]) {
    res.write(`data: ${JSON.stringify({ id: 'local', object: 'chat.completion.chunk', created: 1,
      model: 'test', choices: [{ index: 0, ...choice }] })}\n\n`)
  }
  res.end('data: [DONE]\n\n')
})
function start(command, args) {
  const child = spawn(command, args, { cwd: directory, env: command === 'biffd' ? daemonEnv(env) : env,
    stdio: ['ignore', 'pipe', 'pipe'] })
  services.push(child)
  let output = ''
  for (const stream of [child.stdout, child.stderr]) stream.on('data', chunk => { output += chunk })
  return () => output
}
async function until(probe) {
  for (let i = 0; i < 200; i++) {
    const result = await probe()
    if (result) return result
    await delay(100)
  }
  throw Error(`Timed out: ${probe}`)
}

// Start a private terminal over the same disposable database, with no prompt.
async function checkTerminal(sessionID, historyID, freshID, detachedID, daemon) {
  let socket = `biff-${randomUUID()}`
  const tmux = (...args) => execFileSync('tmux', ['-L', socket, ...args], {
    env: { ...env, TERM: 'xterm-256color' }, cwd: directory, encoding: 'utf8',
  })
  const screen = () => tmux('capture-pane', '-p')
  const key = value => tmux('send-keys', value)
  for (const verbosity of ['low', 'medium', 'high']) {
    writeFileSync(join(env.HOME, '.config/opencode/cli.json'), JSON.stringify({ session: { verbosity } }))
    tmux('new-session', '-d', '-x', '120', '-y', '44', 'opencode', '--standalone', '--session', historyID)
    try {
      await until(() => screen().includes('check team') && screen().includes('done') && screen().includes('/biff/connect'))
      if (verbosity === 'high') await until(() => screen().includes('opencode:') && screen().includes('HOST'))
      if (verbosity === 'medium') await until(() => screen().includes('online'))
      assert.equal(screen().includes('Agent · Biff · who'), verbosity !== 'low')
      assert.equal(screen().includes('NAME'), verbosity === 'high')
      console.log('Agent activity', verbosity, screen().split('\n').filter(l => /Agent ·|NAME|✓|›|tools/.test(l)))
    } catch (error) { console.error(screen()); throw error }
    finally { tmux('kill-server'); socket = `biff-${randomUUID()}` }
  }
  tmux('new-session', '-d', '-x', '120', '-y', '40', 'opencode', '--standalone', '--session', sessionID)
  try {
    await until(() => screen().includes('ctrl+p'))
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
    const to = screen().match(/opencode:tty\d+/)[0]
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
    await until(() => screen().includes('inbox ·') && screen().includes('panel greeting') && screen().includes('1 unread'))
    key('Escape')
    await until(() => screen().includes('Inspect inbox'))
    key('r')
    await until(() => screen().includes('read ·') && screen().includes('0 unread') && screen().includes('panel greeting'))
    key('Escape')
    await until(() => screen().includes('Inspect inbox'))
    key('Escape')
    await until(() => !screen().includes('Inspect inbox'))
    await command('who', 'People online')
    await until(() => screen().includes('Manager · /biff/who'))
    await until(() => /NAME .*REPO .*IDLE .*HOST/.test(screen()))
    assert.ok(screen().split('\n').some(row => row.includes(to) && row.includes('manager') && row.includes('repo') && row.includes('+') && row.trim().split(/\s+/).length >= 8))
    console.log('Wide roster', screen().split('\n').filter(row => row.includes('NAME') || row.includes(to)))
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
    execFileSync('biff', ['wall', wall], { cwd: directory, env: { ...env, BIFF_USER: 'kai' } })
    for (const width of [135, 80, 60, 160]) {
      tmux('resize-window', '-x', String(width))
      const wide = width >= 135
      await until(() => {
        const view = screen()
        return view.includes('• ' + to) && view.includes('WALL') && (wide ? view.includes('/biff/wall') : !view.includes('/biff/wall'))
      })
      // The sidebar mounts before its first measured layout. Compare one settled frame.
      const rows = await until(() => {
        const frame = screen().split('\n')
        if (!wide) return frame
        const address = frame.find(row => row.includes('• ' + to) && row.includes('unread'))
        const mcp = frame.find(row => row.includes('• biff') && row.includes('Connected'))
        return mcp && address && frame.filter(row => row.includes('• ' + to)).length === 1 && mcp.trimEnd().length === address.trimEnd().length && frame
      })
      const first = rows.findIndex(row => row.includes('• ' + to))
      assert.equal(rows.filter(row => row.includes('• ' + to)).length, 1)
      assert.match(rows[first], /0 unread/)
      const painted = tmux('capture-pane', '-pe').split('\n').find(line => line.includes(to) && line.includes('•'))
      assert.match(painted, /\x1b\[[\d;]*m•/)
      if (wide) {
        assert.match(painted, /\x1b\[1m(?:\x1b\[38;[\d;]+m)*opencode:/)
        const mcp = rows.find(row => row.includes('• biff') && row.includes('Connected'))
        assert.equal(rows[first].indexOf('•'), mcp.indexOf('•'))
        assert.equal(rows[first].trimEnd().length, mcp.trimEnd().length)
        assert.match(rows[first - 1], /Biff/)
        assert.match(rows[first + 1], /sessions? online/)
        const line = rows.findIndex(row => row.includes('/biff/wall'))
        assert.ok(line > first)
        assert.match(rows[line + 1], /Release freeze/)
        assert.match(rows[line + 2], /…/)
        assert.ok(!screen().includes('終止'))
        const header = rows[first - 1]
        const x = Array.from(header.slice(0, header.indexOf('▼ Biff'))).length + 4
        const click = () => tmux('send-keys', '-l', `\x1b[<0;${x};${first}M\x1b[<0;${x};${first}m`)
        click()
        await until(() => screen().includes('▶ Biff (0 unread)'))
        assert.ok(!screen().includes('Release freeze') && !screen().includes('• ' + to))
        click()
        await until(() => screen().includes('▼ Biff') && screen().includes('Release freeze'))
        console.log('Sidebar click collapsed and restored Biff', width)
      } else {
        assert.match(rows[first], /WALL/)
        assert.match(rows[first + 1], /^\s*┃/)
        assert.ok(!screen().includes('Release freeze'))
      }
      const border = rows.findIndex(row => row.includes('╹'))
      assert.ok(border > 0)
      // Narrow hosts shorten the directory and can hide the shortcut hint.
      assert.match(rows[border + 1], /\S/)
      assert.doesNotMatch(rows[border + 1], /Biff|opencode:tty/)
      console.log(wide ? 'Sidebar' : 'Above prompt', width, rows[first].trim())
    }
    await command('wall', 'View wall')
    await until(() => screen().includes('終止'))
    key('/biff/plan typed in one line')
    await until(() => screen().includes('typed in one line'))
    key('Enter')
    await until(() => screen().includes('Manager · /biff/plan typed in one line'))
    console.log('Installed terminal: inspect preserved unread, read cleared it, full wall inline')
    const reopen = async id => {
      tmux('kill-server')
      socket = `biff-${randomUUID()}`
      tmux('new-session', '-d', '-x', '145', '-y', '42', 'opencode', '--standalone', '--session', id)
      await until(() => screen().includes('ctrl+p'))
    }
    const address = () => screen().match(/• (opencode:tty\d+)\s+\d+ unread/)?.[1]
    await reopen(sessionID)
    await until(() => address() === to)
    const stopped = once(daemon, 'exit')
    daemon.kill()
    await stopped
    await until(() => screen().includes('reconnecting') || screen().includes('unavailable'))
    await reopen(freshID)
    await until(() => screen().includes('reconnecting'))
    start('biffd', ['--port', '0'])
    const next = await until(address)
    assert.notEqual(next, to)
    await command('detach', 'End this mailbox')
    await until(() => screen().includes('Manager · /biff/detach'))
    await reopen(detachedID)
    await until(() => screen().includes('/biff/connect'))
    assert.equal(address(), undefined)
    console.log('Terminal restart restored mailbox, offline fresh session recovered, detach stopped auto-connect')
  } catch (error) {
    console.error(screen())
    throw error
  } finally {
    tmux('kill-server')
  }
}

try {
  const source = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8'))
  const [pack] = JSON.parse(execFileSync('npm', ['pack', '--json', '--pack-destination', root]))
  assert.equal(pack.name, source.name)
  assert.equal(pack.version, source.version)
  execFileSync('npm', ['install', '--ignore-scripts', '--no-audit', '--no-fund', '--prefix', root,
    join(root, pack.filename)], { cwd: root })
  const plugin = join(root, 'node_modules', pack.name)
  const manifest = JSON.parse(readFileSync(join(plugin, 'package.json')))
  assert.equal(manifest.version, source.version)
  for (const part of ['.', './tui', './rpc']) readFileSync(join(plugin, manifest.exports[part]))
  readFileSync(join(plugin, 'LICENSE'))
  mkdirSync(env.HOME, { recursive: true, mode: 0o700 })
  mkdirSync(join(env.HOME, '.config/opencode'), { recursive: true })
  model.listen(0, '127.0.0.1')
  await once(model, 'listening')
  env.TEST_KEY = 'fixture'
  writeFileSync(join(env.HOME, '.config/opencode/opencode.json'), JSON.stringify({ plugins: [plugin],
    model: 'fixture/test', providers: { fixture: { name: 'Local', package: '@opencode/ai/providers/openai-compatible',
      env: ['TEST_KEY'], settings: { baseURL: `http://127.0.0.1:${model.address().port}/v1` }, models: { test: { name: 'Test' } } } } }))
  mkdirSync(directory, { recursive: true })
  initCheckout(repo)
  mkdirSync(join(repo, '.punt-labs/ethos/identities'), { recursive: true })
  writeFileSync(join(repo, '.punt-labs/ethos/identities/opencode.yaml'), 'kind: agent\nname: OpenCode\nhandle: opencode\n')
  writeFileSync(join(repo, '.punt-labs/ethos/identities/devin.yaml'), 'kind: agent\nname: Devin\nhandle: devin\n')
  writeFileSync(join(repo, '.punt-labs/ethos/identities/claude.yaml'), 'kind: agent\nname: Claude\nhandle: claude\n')
  writeFileSync(join(repo, '.punt-labs/ethos.yaml'), 'agent: claude\n')
  delete env.BIFF_USER
  if (process.env.BIFF_TEST_NATS) {
    const secret = randomUUID()
    const config = join(root, 'nats.conf')
    writeFileSync(config, `listen: "127.0.0.1:-1"\nauthorization { token: "${secret}" }\njetstream { store_dir: ${JSON.stringify(join(root, 'store'))} }\n`, { mode: 0o600 })
    const relay = start('nats-server', ['-c', config])
    const port = await until(() => relay().match(/Listening for client connections on 127\.0\.0\.1:(\d+)/)?.[1])
    mkdirSync(join(repo, '.punt-labs/biff'), { recursive: true })
    writeFileSync(join(repo, '.punt-labs/biff/config.local.yaml'), `relay:\n  type: nats\n  url: nats://127.0.0.1:${port}\n  auth:\n    token: "${secret}"\n`, { mode: 0o600 })
  }
  start('biffd', ['--port', '0'])
  const daemon = services.at(-1)
  await until(() => {
    try { return Number(readFileSync(join(env.HOME, '.punt-labs/biff/run/serve.port'))) }
    catch { return false }
  })
  const logs = start('opencode', ['serve', '--hostname', '127.0.0.1', '--port', '0'])
  const baseUrl = await until(() => logs().match(/http:\/\/127\.0\.0\.1:\d+/)?.[0])
  const password = await until(() => logs().match(/server password (\S+)/)?.[1])
  const client = OpenCode.make({ baseUrl, headers: {
    Authorization: `Basic ${Buffer.from(`opencode:${password}`).toString('base64')}`,
  } })
  const rpc = client.rpc(Biff)
  await until(async () => (await client.plugin.list({ location })).data.some(p => p.id === 'biff' && p.state.status === 'active'))
  console.log('OpenCode loaded biff')
  const tokens = new Map()
  const run = async (sessionID, verb, extra = {}, token = tokens.get(sessionID)) => (await rpc.run({ action: { sessionID, verb, ...extra }, token },
    { location, signal: AbortSignal.timeout(75000) })).text
  const create = async () => (await client.session.create({ location, permissions: [
    { action: 'biff', resource: '*', effect: 'allow' },
    { action: 'biff', resource: 'who', effect: 'ask' },
    { action: 'biff', resource: 'read', effect: 'deny' },
  ] })).id
  const [a, b] = await Promise.all([create(), create()])
  tokens.set(a, randomUUID())
  tokens.set(b, randomUUID())
  assert.match(await run(a, 'connect'), /denied/)
  console.log('Disabled checkout refused')
  mkdirSync(join(repo, '.punt-labs/local/biff'), { recursive: true })
  writeFileSync(join(repo, '.punt-labs/local/biff/enabled'), '')
  const [first, second] = await Promise.all([run(a, 'connect'), run(b, 'connect')])
  await until(async () => (await client.mcp.list({ location })).data.some(s => s.name === 'biff' && s.status.status === 'connected'))
  const tty = text => {
    assert.match(text, /user: opencode\b/)
    assert.match(text, /session: tty\d+/)
    return text.match(/session: (tty\d+)/)[1]
  }
  assert.notEqual(tty(first), tty(second))
  await until(async () => JSON.parse(await run(a, 'snapshot')).delivery === 'push')
  assert.equal(JSON.parse(await run(a, 'snapshot')).online, undefined)
  assert.equal((await client.permission.list({ sessionID: a })).length, 0)
  console.log('Distinct addresses', tty(first), tty(second))
  // A terminal profile can visit multiple enabled checkouts. Consent in this
  // one must not create a mailbox in another, even with blanket permission.
  const profile = randomUUID()
  await rpc.run({ action: { sessionID: a, verb: 'connect' }, token: tokens.get(a), profile }, { location })
  const elsewhere = { directory: join(root, 'other') }
  mkdirSync(join(elsewhere.directory, '.punt-labs/local/biff'), { recursive: true })
  writeFileSync(join(elsewhere.directory, '.punt-labs/local/biff/enabled'), '')
  initCheckout(elsewhere.directory)
  await until(async () => (await client.plugin.list({ location: elsewhere })).data.some(
    p => p.id === 'biff' && p.state.status === 'active'))
  const unrelated = await client.session.create({ location: elsewhere,
    permissions: [{ action: 'biff', resource: '*', effect: 'allow' }] })
  const isolated = await rpc.run({ action: { sessionID: unrelated.id, verb: 'snapshot' },
    token: randomUUID(), profile }, { location: elsewhere })
  assert.equal(isolated.text, 'Run /biff/connect first.')
  await client.session.update({ sessionID: b, permissions: [
    { action: 'biff', resource: '*', effect: 'allow' },
    { action: 'biff', resource: 'read', effect: 'deny' },
    { action: 'biff', resource: 'snapshot', effect: 'ask' },
  ] })
  const passive = run(b, 'snapshot')
  const prompted = await Promise.race([passive.then(() => false), delay(1000).then(() => true)])
  assert.equal(prompted, false, 'passive footer request prompted for permission')
  assert.match(await passive, /denied/)
  assert.match(await run(b, 'inbox'), /denied/)
  for (const sessionID of [a,b]) await client.session.update({ sessionID, permissions: [
    { action: 'biff', resource: '*', effect: 'allow' }, { action: 'biff', resource: 'who', effect: 'ask' },
    { action: 'biff', resource: 'write', effect: 'deny' },
    { action: 'biff', resource: `write opencode:${sessionID === a ? tty(second) : tty(first)}`, effect: 'allow' },
  ] })
  let roster
  for (const decision of ['reject', 'once']) {
    const response = run(a, 'who')
    const prompt = await until(async () => (await client.permission.list({ sessionID: a }))[0])
    await client.permission.reply({ sessionID: a, requestID: prompt.id, decision })
    const result = await response
    console.log('Permission', decision)
    if (decision === 'reject') assert.match(result, /denied/)
    else {
      roster = result
      assert.ok(result.includes(tty(first)) && result.includes(tty(second)), result)
      assert.match(result, /opencode:tty\d+\s+\[A\]\s+manager/)
    }
  }
  const received = []
  const stop = new AbortController()
  const events = (async () => {
    for await (const event of rpc.events.subscribe('changed', { signal: stop.signal })) received.push(event.data)
  })()
  try {
    assert.doesNotMatch(await run(a, 'write', { to: `opencode:${tty(second)}`, message: 'isolated greeting' }), /denied/)
    await until(() => received.some(e => e.sessionID === b))
  } finally {
    stop.abort()
    await events.catch(error => { if (error.name !== 'AbortError') throw error })
  }
  assert.ok(received.every(e => Object.keys(e).join(',') === 'sessionID'))
  assert.match(await run(b, 'inbox'), /isolated greeting/)
  assert.equal(JSON.parse(await run(b, 'snapshot')).unread, 1)
  assert.match(await run(b, 'read', {}, tokens.get(a)), /denied/)
  assert.doesNotMatch(await run(a, 'read'), /isolated greeting/)
  assert.match(await run(b, 'read'), /isolated greeting/)
  await run(b, 'write', { to: `opencode:${tty(first)}`, message: 'private reply' })
  assert.doesNotMatch(await run(b, 'read'), /private reply/)
  assert.match(await run(a, 'read'), /private reply/)
  for (const sessionID of [a, b]) {
    assert.match(await run(sessionID, 'detach'), /ended/)
    const session = await client.session.get({ sessionID })
    assert.equal(session.time.busy, undefined)
    assert.deepEqual((await client.message.list({ sessionID })).data, [])
  }
  async function exercise(key, commands, existing) {
    const id = existing ?? (await client.session.create({ title: key, location, permissions: [{ action: '*', resource: '*', effect: 'allow' }] })).id
    const task = { commands }
    tasks.set(key, task)
    const signal = AbortSignal.timeout(45000)
    await client.session.prompt({ sessionID: id, text: key }, { signal })
    await client.experimental.session.wait({ sessionID: id }, { signal })
    assert.ok(task.results, `No model output for ${key}`)
    return { id, results: task.results, notified: task.notified, context: task.context }
  }
  const pending = await client.session.inbox.list({ sessionID: a })
  assert.equal(pending.filter(m => m.payload.text.includes(roster)).length, 1)
  assert.equal(pending.filter(m => m.payload.text.includes('/biff/snapshot')).length, 0)
  assert.ok(!JSON.stringify(pending).includes(tokens.get(a)))
  const follow = await exercise('use the team roster', [], a)
  const context = follow.context.filter(m => m.role === 'user').map(m => m.content)
  assert.equal(context.at(-1), 'use the team roster')
  assert.equal(context.filter(text => text.includes(roster)).length, 1)
  assert.ok(context.some(text => text.includes('/biff/read') && text.includes('private reply')))
  assert.ok(context.some(text => text.includes('/biff/write') && text.includes('isolated greeting')))
  assert.ok(context.some(text => text.includes('/biff/who') && text.includes('Access denied')))
  assert.ok(!(await client.session.inbox.list({sessionID:b})).some(m => m.payload.text.includes(roster)))
  console.log('Manager commands and results reached their own agent before its next question')
  const peers = await Promise.all(['alpha', 'beta'].map(key => exercise(key, [
    `return await tools.biff.tty({name: '${key}'})`, 'return await tools.biff.who({})',
  ])))
  for (const [i, peer] of peers.entries()) {
    const name = ['alpha', 'beta'][i]
    assert.match(peer.results[1], new RegExp(`opencode:${name}\\s+\\[A\\]\\s+manager`))
    tokens.set(peer.id, randomUUID())
    const joinMailbox = run(peer.id, 'connect')
    const permission = await until(async () => (await client.permission.list({ sessionID: peer.id })).find(p => p.resources.includes('pair')))
    await client.permission.reply({ sessionID: peer.id, requestID: permission.id, decision: 'once' })
    assert.match(await joinMailbox, new RegExp(`session: ${name} `))
  }
  if (process.env.BIFF_TEST_PEER) {
    // In-process attachments discover the daemon through the test runner's home.
    process.env.HOME = env.HOME
    await withDevin({ root, repo, directory, env }, async (peer, owner, prompt) => {
      await peer('tty', { name: 'peer' })
      await peer('set_poll_interval', { interval: '5m' })
      assert.equal(prompt(), '')
      assert.match(await peer('who'), /devin:peer\s+\[A\]\s+manager/)
      await peer('write', { to: 'opencode:alpha', message: 'peer greeting' })
      await until(async () => JSON.parse(await run(peers[0].id, 'snapshot')).unread === 1)
      assert.equal(JSON.parse(await run(peers[1].id, 'snapshot')).unread, 0)
      assert.match(await run(peers[0].id, 'inbox'), /peer greeting/)
      await delay(2000)
      const next = await exercise('agent-mail', ['return await tools.biff.read_messages({})',
        `return await tools.biff.write({to: 'devin:peer', message: 'agent reply'})`], peers[0].id)
      assert.ok(next.notified, 'no content-free model notice')
      assert.match(next.results[0], /peer greeting/)
      assert.equal((await owner.snapshot()).unread, 1)
      const notice = prompt()
      assert.match(notice, /1 unread biff message/)
      assert.doesNotMatch(notice, /agent reply/)
      assert.equal(JSON.parse(notice).hookSpecificOutput.hookEventName, 'UserPromptSubmit')
      assert.equal(prompt(), '', 'duplicate prompt notice')
      assert.equal((await owner.snapshot()).unread, 1)
      const ctrl = new AbortController()
      try {
        const claude = await attach({ id: randomUUID(), run: '', user: 'claude', cwd: repo }, ctrl.signal)
        assert.match((await claude.snapshot()).address, /^claude:/)
        const check = await claude.call('read_messages', {}, ctrl.signal)
        assert.ok(!check.isError)
        assert.doesNotMatch(check.content[0].text, /agent reply/)
        await claude.command('end')
      } finally {
        ctrl.abort()
      }
      await withDevin({ root, repo, directory, env }, async sibling => {
        await sibling('tty', { name: 'other' })
        assert.match(await sibling('who'), /devin:other\s+\[A\]\s+manager/)
        assert.doesNotMatch(await sibling('read_messages'), /agent reply/)
        assert.equal((await owner.snapshot()).unread, 1)
        assert.match(await peer('read_messages'), /agent reply/)
        await until(async () => (await owner.snapshot()).unread === 0)
        assert.doesNotMatch(await peer('read_messages'), /agent reply/)
      })
      assert.equal(JSON.parse(await run(peers[0].id, 'snapshot')).unread, 0)
    })
    console.log('Devin stdio proxy → OpenCode next-turn notice, MCP read and reply → Devin inbox')
  }
  const target = peers[1].id
  await until(async () => JSON.parse(await run(target, 'snapshot')).delivery === 'push')
  assert.equal(wakes.length, 0)
  assert.match(await run(target, 'wake'), /Automatic wake on.*model turns/)
  const task = { commands: ['return await tools.biff.read_messages({})', 'return await tools.biff.status({})'] }
  tasks.set('wake', task)
  const sibling = (await client.session.get({ sessionID: peers[0].id })).time.busy
  const directed = { to: 'opencode:beta', message: 'private wake test' }
  if (process.env.BIFF_TEST_PEER) {
    await withDevin({ root, repo, directory, env }, async peer => {
      assert.match(await peer('write', directed), /sent|delivered/i)
    })
  } else {
    assert.match(await run(peers[0].id, 'write', directed), /sent|delivered/i)
  }
  await until(() => task.results)
  assert.match(task.results[0], /private wake test/)
  assert.equal(wakes.length, 1)
  assert.doesNotMatch(wakes[0], /private wake test|alpha/)
  assert.equal((await client.session.get({ sessionID: peers[0].id })).time.busy, sibling)
  await client.experimental.session.wait({ sessionID: target }, { signal: AbortSignal.timeout(10000) })
  await until(async () => JSON.parse(await run(target, 'snapshot')).unread === 0)
  console.log('Directed mail woke only the opted-in agent; the next MCP call confirmed its read')
  async function expectWake(tool, trigger, expected) {
    const next = { commands: [`return await tools.biff.${tool}({})`] }
    tasks.set('wake', next)
    const count = wakes.length
    await trigger()
    await until(() => next.results)
    await client.experimental.session.wait({ sessionID: target }, { signal: AbortSignal.timeout(10000) })
    assert.match(next.results[0], expected)
    assert.equal(wakes.length, count + 1)
    assert.ok(wakes.at(-1).includes(tool))
    assert.doesNotMatch(wakes.at(-1), /private|alpha/)
    console.log('Automatic turn:', wakes.at(-1))
  }
  if (process.env.BIFF_TEST_NATS) {
    const other = peers[0].id
    await expectWake('talk_read', () => run(other, 'talk', { to: 'opencode:beta' }), /wants to talk/)
    assert.match(await run(target, 'talk', { to: 'opencode:alpha' }), /accepted/i)
    await until(async () => (await run(other, 'talk_read')).includes('accepted') || JSON.parse(await run(other, 'snapshot')).talk)
    await expectWake('talk_read', () => run(other, 'talk', { to: 'opencode:beta', message: 'private line' }), /private line/)
    await run(other, 'talk_end')
  }
  await expectWake('wall', () => execFileSync('biff', ['wall', 'private broadcast test'], { cwd: directory, env: { ...env, BIFF_USER: 'kai' } }), /private broadcast test/)
  assert.equal(await run(target, 'wake'), 'Automatic wake off.')
  for (const peer of peers) assert.match(await run(peer.id, 'detach'), /ended/)
  console.log('Two agent turns used MCP with the same addresses as their terminal clients')
  if (process.env.BIFF_TEST_TUI) {
    const history = await exercise('check team', ['await tools.biff.who({}); return "script summary"'])
    assert.equal(history.results[0], 'script summary')
    const saved = (await client.message.list({ sessionID: history.id })).data
    const execution = saved.flatMap(m => m.type === 'assistant' ? m.content : []).find(p => p.name === 'execute')
    assert.match(execution.state.metadata.biff[0].text, /NAME .*HOST/)
    const terminal = await client.session.create({ location, permissions: [{ action: 'biff', resource: '*', effect: 'allow' }] })
    const fresh = await create()
    const detached = await create()
    const server = services.at(-1)
    await new Promise(resolve => { server.once('exit', resolve); server.kill() })
    await checkTerminal(terminal.id, history.id, fresh, detached, daemon)
  }
  console.log('Installed package: disabled checkout, two addresses, reject/allow once, private mail, detach, no execution passed')
} finally {
  model.close()
  model.closeAllConnections()
  await Promise.all(services.map(child => new Promise(resolve => {
    if (child.exitCode !== null || child.signalCode) return resolve()
    child.once('exit', resolve)
    child.kill()
    setTimeout(() => child.kill('SIGKILL'), 3000).unref()
  })))
  rmSync(root, { recursive: true, force: true })
}
