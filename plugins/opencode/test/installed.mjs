import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'
import { setTimeout as delay } from 'node:timers/promises'
import { OpenCode } from '@opencode/client'
import { Biff } from '../src/rpc.ts'

const root = mkdtempSync(join(tmpdir(), 'biff-opencode-'))
const repo = join(root, 'repo')
const directory = join(repo, 'src')
const location = { directory }
const env = { HOME: join(root, 'home'), PATH: process.env.PATH, BIFF_USER: 'kai', PUNT_TELEMETRY: 'off',
  OPENCODE_DISABLE_MODELS_FETCH: '1' }
const services = []
function start(command, args) {
  const child = spawn(command, args, { cwd: directory, env, stdio: ['ignore', 'pipe', 'pipe'] })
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
async function checkTerminal(sessionID) {
  const socket = `biff-${randomUUID()}`
  const tmux = (...args) => execFileSync('tmux', ['-L', socket, ...args], {
    env: { ...env, TERM: 'xterm-256color' }, cwd: directory, encoding: 'utf8',
  })
  const screen = () => tmux('capture-pane', '-p')
  const key = value => tmux('send-keys', value)
  tmux('new-session', '-d', '-x', '120', '-y', '40', 'opencode', '--standalone', '--session', sessionID)
  try {
    await until(() => screen().includes('ctrl+p'))
    key('/biff')
    await until(() => screen().includes('Open Biff'))
    key('Enter')
    await until(() => !screen().includes('Open Biff'))
    key('Enter')
    await until(() => screen().includes('detach'))
    key('connect')
    await until(() => !screen().includes('detach'))
    key('Enter')
    await until(() => screen().includes('Create or reuse'))
    key('Enter')
    await until(() => screen().includes('session: tty'))
    console.log('Standalone terminal /biff connect opened a new mailbox')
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
  mkdirSync(join(env.HOME, '.config/opencode'), { recursive: true })
  writeFileSync(join(env.HOME, '.config/opencode/opencode.json'), JSON.stringify({ plugins: [plugin] }))
  mkdirSync(directory, { recursive: true })
  execFileSync('git', ['init', '-q'], { cwd: repo, env })
  execFileSync('git', ['config', 'user.name', 'manager'], { cwd: repo, env })
  mkdirSync(join(repo, '.punt-labs/ethos/identities'), { recursive: true })
  writeFileSync(join(repo, '.punt-labs/ethos/identities/opencode.yaml'), 'kind: agent\nname: OpenCode\nhandle: opencode\n')
  start('biffd', ['--port', '0'])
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
  ] })).id
  const [a, b] = await Promise.all([create(), create()])
  tokens.set(a, randomUUID())
  tokens.set(b, randomUUID())
  assert.match(await run(a, 'connect'), /denied/)
  console.log('Disabled checkout refused')
  mkdirSync(join(repo, '.punt-labs/local/biff'), { recursive: true })
  writeFileSync(join(repo, '.punt-labs/local/biff/enabled'), '')
  const [first, second] = await Promise.all([run(a, 'connect'), run(b, 'connect')])
  const tty = text => {
    assert.match(text, /user: opencode\b/)
    assert.match(text, /session: tty\d+/)
    return text.match(/session: (tty\d+)/)[1]
  }
  assert.notEqual(tty(first), tty(second))
  console.log('Distinct addresses', tty(first), tty(second))
  for (const decision of ['reject', 'once']) {
    const response = run(a, 'who')
    const prompt = await until(async () => (await client.permission.list({ sessionID: a }))[0])
    await client.permission.reply({ sessionID: a, requestID: prompt.id, decision })
    const result = await response
    console.log('Permission', decision)
    if (decision === 'reject') assert.match(result, /denied/)
    else {
      assert.ok(result.includes(tty(first)) && result.includes(tty(second)), result)
      assert.match(result, /opencode:tty\d+\s+\[A\]\s+manager/)
    }
  }
  await run(a, 'write', { to: `opencode:${tty(second)}`, message: 'isolated greeting' })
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
  if (process.env.BIFF_TEST_TUI) {
    const server = services[1]
    await new Promise(resolve => { server.once('exit', resolve); server.kill() })
    await checkTerminal(a)
  }
  console.log('Installed package: disabled checkout, two addresses, reject/allow once, private mail, detach, no execution passed')
} finally {
  await Promise.all(services.map(child => new Promise(resolve => {
    if (child.exitCode !== null || child.signalCode) return resolve()
    child.once('exit', resolve)
    child.kill()
    setTimeout(() => child.kill('SIGKILL'), 3000).unref()
  })))
  rmSync(root, { recursive: true, force: true })
}
