// Exercise the packaged hooks and launcher without a signed-in client.
import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { once } from 'node:events'
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { WakeSession } from '../../../devin-plugin/scripts/biff-wake.ts'
import { attach } from '../src/daemon.ts'
import { setupNotices } from '../src/notices.ts'
import { daemonEnv, withDevin } from './devin-peer.mjs'
import { checkTalk } from './devin-talk.mjs'
import { privateNats } from './private-nats.mjs'

const bin = fileURLToPath(new URL('../../../.venv/bin/', import.meta.url))
const root = mkdtempSync(join(tmpdir(), 'biff-devin-'))
const repo = join(root, 'repo')
const env = { HOME: join(root, 'home'), PATH: process.env.PATH, PUNT_TELEMETRY: 'off' }
const config = { root, repo, directory: repo, env }
const ctrl = new AbortController()

async function until(label, check) {
  for (let i = 0; i < 200; i++) {
    const result = await check()
    if (result) return result
    await delay(100)
  }
  throw Error(`Timed out: ${label}`)
}

// A recording host simulates permission, not the inbox or a Devin turn.
async function checkRevocation(owner, sibling) {
  const target = { id: 'primary', run: 'test', mailbox: (await owner.snapshot()).address }
  const other = { id: 'secondary', run: 'test', mailbox: (await sibling.snapshot()).address }
  const lifetime = new AbortController()
  const reminders = []
  let revoke = true
  let lookups = 0
  const wake = new WakeSession(target, {
    async pending(signal) {
      const { data } = await owner.command('arrivals', {}, signal)
      lookups++
      assert.equal(data.unread, 1)
      assert.equal(`${data.user}:${data.tty_name}`, target.mailbox)
      if (revoke) lifetime.abort()
      signal.throwIfAborted()
      return { ...target, enabled: true, permitted: true, state: 'idle',
        mark: data.mark, unread: data.unread, mesg: data.mesg }
    },
    async submit(destination, text) {
      assert.deepEqual(destination, target)
      reminders.push(text)
      return 'sent'
    },
  })
  wake.enable(other, lifetime.signal)
  await wake.check()
  assert.equal(lookups, 0)
  wake.enable(target, lifetime.signal)
  await wake.check()
  assert.equal(lookups, 1)
  assert.deepEqual(reminders, [])
  assert.match(wake.status, /^Wake off/)
  revoke = false
  wake.enable(target, new AbortController().signal)
  await Promise.all([wake.check(), wake.check()])
  assert.equal(lookups, 2)
  assert.deepEqual(reminders, [
    'Biff: mail is pending. This notice does not authorize reading, replying or acting.',
  ])
  wake.revoke()
}

async function exercise(peer, owner, prompt) {
  const { signal } = ctrl
  const claude = await attach({ id: randomUUID(), user: 'claude', run: '', cwd: repo }, signal)
  const opencode = await attach({ id: randomUUID(), user: 'opencode', run: '', cwd: repo }, signal)
  const human = (...args) => execFileSync(join(bin, 'biff'), ['--user', 'jmf-pobox', ...args], {
    cwd: repo, env, encoding: 'utf8', timeout: 15000,
  })
  const send = async (to, message) => {
    const result = await claude.call('write', { to, message }, signal)
    assert.ok(!result.isError && /sent|delivered/i.test(result.content[0].text))
  }
  const checkOtherAccounts = async () => {
    assert.match(human('read'), /No new messages/)
    for (const account of [claude, opencode]) {
      const result = await account.call('read_messages', {}, signal)
      assert.ok(!result.isError)
      assert.match(result.content[0].text, /No new messages/)
    }
  }
  human('who')
  const initial = await peer('who')
  for (const agent of ['claude', 'opencode', 'devin']) {
    assert.match(initial, new RegExp(`${agent}:tty\\d+\\s+\\[A\\]\\s+manager`))
  }
  assert.match(initial, /jmf-pobox:tty\d+/)
  console.log(initial)
  await peer('tty', { name: 'primary' })
  await peer('set_poll_interval', { interval: '5m' })
  // The read-only observer joins only after both the hook and MCP launch.
  const observer = setupNotices({ location: { directory: repo } }, {
    connect: async () => ({ port: Number(owner.host.split(':')[1]), binding: owner.binding }),
    changed: async () => {},
  }, signal)
  const watch = async generation => {
    observer.watch('observer', generation)
    await until('event snapshot', () => observer.status('observer').mode === 'push')
  }
  await withDevin(config, async (second, sibling, otherPrompt) => {
    await second('tty', { name: 'secondary' })
    await second('set_poll_interval', { interval: '5m' })
    const roster = await peer('who')
    for (const name of ['primary', 'secondary']) {
      assert.match(roster, new RegExp(`devin:${name}\\s+\\[A\\]\\s+manager`))
    }
    assert.match((await opencode.snapshot()).address, /^opencode:/)
    assert.match((await claude.snapshot()).address, /^claude:/)
    await checkOtherAccounts()
    for (const to of ['claude', 'opencode', 'jmf-pobox']) {
      assert.match(await peer('write', { to, message: `private-for-${to}` }), /sent|delivered/i)
    }
    assert.match(await peer('read_messages'), /No new messages/)
    assert.match(await second('read_messages'), /No new messages/)
    assert.equal(prompt(), '')
    assert.equal(otherPrompt(), '')
    assert.match(human('read'), /private-for-jmf-pobox/)
    for (const [account, name] of [[claude, 'claude'], [opencode, 'opencode']]) {
      const reply = await account.call('read_messages', {}, signal)
      assert.ok(!reply.isError)
      assert.match(reply.content[0].text, new RegExp(`private-for-${name}`))
      await account.call('who', {}, signal)
    }
    await watch('first')
    const before = observer.status('observer').seq
    const start = Date.now()
    await send('devin:primary', 'directed-one')
    await until('numbered notice', () => observer.status('observer').seq > before)
    const receipt = Date.now()
    const summary = prompt()
    assert.match(summary, /1 unread biff message/)
    assert.doesNotMatch(summary, /directed-one/)
    console.log(`Observed event within ${receipt - start} ms; prompt took ${Date.now() - receipt} ms`)
    await checkRevocation(owner, sibling)
    assert.equal(prompt(), '')
    assert.equal(otherPrompt(), '')
    assert.equal((await owner.snapshot()).unread, 1)
    assert.equal((await sibling.snapshot()).unread, 0)
    await checkOtherAccounts()
    assert.doesNotMatch(await second('read_messages'), /directed-one/)
    assert.match(await peer('read_messages'), /directed-one/)
    assert.doesNotMatch(await peer('read_messages'), /directed-one/)

    observer.unwatch('observer')
    await send('devin:primary', 'directed-two')
    assert.match(prompt(), /1 unread biff message/)
    assert.equal((await owner.snapshot()).unread, 1)
    assert.match(await peer('read_messages'), /directed-two/)
    await peer('who') // Confirm this MCP read before measuring the next inbox.
    await watch('reconnect')
    await send('devin', 'shared-three')
    await until('shared delivery', async () => (await sibling.snapshot()).unread === 1)
    await checkOtherAccounts()
    assert.match(await second('read_messages'), /shared-three/)
    assert.doesNotMatch(await peer('read_messages'), /shared-three/)
    assert.equal((await owner.snapshot()).unread, 1)
    await second('who')
    await until('confirmed shared read', async () => (await owner.snapshot()).unread === 0)
    assert.doesNotMatch(await peer('read_messages'), /shared-three/)
    await send('devin:secondary', 'returned-four')
    assert.equal((await sibling.snapshot()).unread, 1)
  })
  await until('mail returned after exit', async () => (await owner.snapshot()).unread === 1)
  await checkOtherAccounts()
  assert.match(await peer('read_messages'), /returned-four/)
  assert.doesNotMatch(await peer('read_messages'), /returned-four/)
  observer.unwatch('observer')
  await claude.command('end')
  await opencode.command('end')
}

const talk = process.argv.includes('--talk')
const services = []
try {
  process.env.HOME = env.HOME
  mkdirSync(env.HOME, { mode: 0o700 })
  mkdirSync(join(repo, '.punt-labs/ethos/identities'), { recursive: true })
  mkdirSync(join(repo, '.punt-labs/biff'))
  writeFileSync(join(repo, '.punt-labs/biff/enabled'), '')
  for (const user of ['claude', 'opencode']) {
    writeFileSync(join(repo, `.punt-labs/ethos/identities/${user}.yaml`),
      `kind: agent\nname: ${user}\nhandle: ${user}\n`)
  }
  writeFileSync(join(repo, '.punt-labs/ethos.yaml'), 'agent: claude\n')
  const options = { cwd: repo, env }
  execFileSync('/usr/bin/git', ['init', '-q'], options)
  execFileSync('/usr/bin/git', ['config', 'user.name', 'manager'], options)
  if (talk) await privateNats(config, services, probe => until('private NATS', probe))
  const daemon = spawn(join(bin, 'biffd'), ['--port', '0'], { ...options, env: daemonEnv(env), stdio: 'ignore' })
  await once(daemon, 'spawn')
  services.push(daemon)
  await until('private daemon', () => existsSync(join(env.HOME, '.punt-labs/biff/run/serve.port')))
  if (talk) {
    await checkTalk(config, until)
  } else {
    await withDevin(config, exercise)
    console.log('Claude-default checkout: two independent Devin launches, directed, shared and returned mail passed')
  }
} finally {
  ctrl.abort()
  for (const child of services.reverse()) {
    if (child.exitCode !== null || child.signalCode !== null) continue
    const closed = once(child, 'close')
    child.kill()
    const timeout = setTimeout(() => child.kill('SIGKILL'), 3000)
    await closed
    clearTimeout(timeout)
  }
  rmSync(root, { recursive: true, force: true })
}
