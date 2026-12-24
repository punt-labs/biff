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
import { z } from 'zod'
import { Location } from '@opencode/plugin'
import { required } from './fixture-http.mjs'
import { WakeSession } from '../../devin/scripts/biff-wake.ts'
import { attach } from '../src/daemon.ts'
import { setupNotices } from '../src/notices.ts'
import { withDevin } from './devin-peer.mjs'
import { checkTalk } from './devin-talk.mjs'
import { privateNats } from './private-nats.mjs'

const bin = fileURLToPath(new URL('../../../.venv/bin/', import.meta.url))
const root = mkdtempSync(join(tmpdir(), 'biff-devin-'))
const repo = join(root, 'repo')
const env = { HOME: join(root, 'home'), PATH: process.env.PATH, PUNT_TELEMETRY: 'off' }
const config = { root, repo, directory: repo, env }
const ctrl = new AbortController()

/** @param {string} label @param {() => boolean | Promise<boolean>} check @returns {Promise<void>} */
async function until(label, check) {
  for (let i = 0; i < 200; i++) {
    if (await check()) return
    await delay(100)
  }
  throw Error(`Timed out: ${label}`)
}

// A recording host simulates permission, not the inbox or a Devin turn.
/** @typedef {import('../src/daemon.ts').Attachment} Attachment */
/** @param {Attachment} owner @param {Attachment} sibling @returns {Promise<void>} */
async function checkRevocation(owner, sibling) {
  const target = { id: 'primary', run: 'test', mailbox: (await owner.snapshot()).address }
  const other = { id: 'secondary', run: 'test', mailbox: (await sibling.snapshot()).address }
  const lifetime = new AbortController()
  /** @type {string[]} */
  const reminders = []
  let revoke = true
  let lookups = 0
  const wake = new WakeSession(target, {
    async pending(signal) {
      const result = await owner.command('arrivals', {}, signal)
      const data = z
        .object({
          user: z.string(),
          tty_name: z.string(),
          mark: z.number(),
          unread: z.number(),
          mesg: z.boolean(),
        })
        .parse(result.data)
      lookups++
      assert.equal(data.unread, 1)
      assert.equal(`${data.user}:${data.tty_name}`, target.mailbox)
      if (revoke) lifetime.abort()
      signal.throwIfAborted()
      return {
        ...target,
        enabled: true,
        permitted: true,
        state: 'idle',
        mark: data.mark,
        unread: data.unread,
        mesg: data.mesg,
      }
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

/**
 * The read-only observer has no permission to use host services. Fail on access.
 * @returns {import('@opencode/plugin').Plugin.Context}
 */
function observerContext() {
  const directory = Location.Info.fields.directory.make(repo)
  const id = Location.Info.fields.project.fields.id.global
  const location = Location.Info.make({ directory, project: { directory, canonical: directory, id } })
  /** @returns {never} */
  function unavailable() {
    assert.fail('Read-only observer accessed an OpenCode service')
  }
  return {
    location,
    options: {},
    get app() {
      return unavailable()
    },
    get agent() {
      return unavailable()
    },
    get aisdk() {
      return unavailable()
    },
    get command() {
      return unavailable()
    },
    get credential() {
      return unavailable()
    },
    get event() {
      return unavailable()
    },
    get experimental() {
      return unavailable()
    },
    get integration() {
      return unavailable()
    },
    get mcp() {
      return unavailable()
    },
    get model() {
      return unavailable()
    },
    get generate() {
      return unavailable()
    },
    get permission() {
      return unavailable()
    },
    get plugin() {
      return unavailable()
    },
    get provider() {
      return unavailable()
    },
    get reference() {
      return unavailable()
    },
    get rpc() {
      return unavailable()
    },
    get session() {
      return unavailable()
    },
    get shell() {
      return unavailable()
    },
    get skill() {
      return unavailable()
    },
    get storage() {
      return unavailable()
    },
    get tool() {
      return unavailable()
    },
    get vcs() {
      return unavailable()
    },
    get websearch() {
      return unavailable()
    },
    get worktree() {
      return unavailable()
    },
  }
}

/** @type {import('./devin-peer.mjs').Exercise} */
async function exercise(peer, owner, prompt) {
  const { signal } = ctrl
  const claude = await attach({ id: randomUUID(), user: 'claude', run: '', cwd: repo }, signal)
  const opencode = await attach({ id: randomUUID(), user: 'opencode', run: '', cwd: repo }, signal)
  /** @type {(...args: string[]) => string} */
  const human = (...args) =>
    execFileSync(join(bin, 'biff'), ['--user', 'kai', ...args], {
      cwd: repo,
      env,
      encoding: 'utf8',
      timeout: 15000,
    })
  /** @type {(to: string, message: string) => Promise<void>} */
  const send = async (to, message) => {
    const result = await claude.call('write', { to, message }, signal)
    assert.ok(!result.isError && /sent|delivered/i.test(required(result.content[0]).text))
  }
  const checkOtherAccounts = async () => {
    assert.match(human('read'), /No new messages/)
    for (const account of [claude, opencode]) {
      const result = await account.call('read_messages', {}, signal)
      assert.ok(!result.isError)
      assert.match(required(result.content[0]).text, /No new messages/)
    }
  }
  human('who')
  const initial = await peer('who')
  for (const agent of ['claude', 'opencode', 'devin']) {
    assert.match(initial, new RegExp(`${agent}:tty\\d+\\s+\\[A\\]\\s+manager\\s+repo`))
  }
  assert.match(initial, /kai:tty\d+/)
  console.log(initial)
  await peer('tty', { name: 'primary' })
  await peer('set_poll_interval', { interval: '5m' })
  // The prompt hook must also work when the observer is disconnected.
  const observer = setupNotices(
    observerContext(),
    {
      connect: async () => ({ port: Number(owner.host.split(':')[1]), binding: owner.binding }),
      changed: async () => {
        /* The observer only reads status. */
      },
    },
    signal,
  )
  /** @type {(generation: string) => Promise<void>} */
  const watch = async (generation) => {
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
    const plan = 'review "blue" build \u2603'
    assert.match(await peer('plan', { source: 'manual', message: plan }), /review/)
    // Finger quotes untrusted plan text and normalizes embedded double quotes.
    const displayed = /review 'blue' build \u2603/
    assert.match(await second('finger', { user: 'devin:primary' }), displayed)
    assert.doesNotMatch(await peer('finger', { user: 'devin:secondary' }), displayed)
    await peer('plan', { source: 'manual', message: '' })
    assert.match(await second('finger', { user: 'devin:primary' }), /No Plan/)
    const history = await second('last', { user: 'devin', count: 5 })
    assert.match(history, talk ? /devin/ : /No session history/)
    assert.match((await opencode.snapshot()).address, /^opencode:/)
    assert.match((await claude.snapshot()).address, /^claude:/)
    await checkOtherAccounts()
    for (const to of ['claude', 'opencode', 'kai']) {
      assert.match(await peer('write', { to, message: `private-for-${to}` }), /sent|delivered/i)
    }
    assert.match(await peer('read_messages'), /No new messages/)
    assert.match(await second('read_messages'), /No new messages/)
    assert.equal(prompt(), '')
    assert.equal(otherPrompt(), '')
    assert.match(human('read'), /private-for-kai/)
    for (const [name, account] of Object.entries({ claude, opencode })) {
      const reply = await account.call('read_messages', {}, signal)
      assert.ok(!reply.isError)
      assert.match(required(reply.content[0]).text, new RegExp(`private-for-${name}`))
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
    await peer('mesg', { enabled: false })
    assert.match(await second('finger', { user: 'devin:primary' }), /Messages: off/)
    assert.equal(prompt(), '')
    assert.equal((await owner.snapshot()).unread, 1)
    await peer('mesg', { enabled: true })
    assert.match(prompt(), /1 unread biff message/)
    assert.equal((await owner.snapshot()).unread, 1)
    assert.match(await peer('read_messages'), /directed-two/)
    await peer('who') // Confirm this MCP read before measuring the next inbox.
    await watch('reconnect')
    await send('devin', 'shared-three')
    await until('shared delivery', async () => (await sibling.snapshot()).unread === 1)
    await until('shared visibility', async () => (await owner.snapshot()).unread === 1)
    for (const check of [prompt, otherPrompt]) {
      const notice = check()
      assert.match(notice, /1 unread biff message/)
      assert.doesNotMatch(notice, /shared-three/)
      assert.equal(check(), '')
    }
    await checkOtherAccounts()
    // A concurrent pull on a consuming NATS inbox can refuse one reader.
    // Never count a refusal as an empty inbox or retry an uncertain read.
    const reads = await Promise.allSettled([second('read_messages'), peer('read_messages')])
    let delivered = 0
    for (const read of reads) {
      if (read.status === 'fulfilled') {
        if (read.value.includes('shared-three')) delivered++
        else assert.match(read.value, /No new messages/)
      } else {
        assert.ok(talk && read.reason instanceof Error)
        assert.match(
          read.reason.message,
          /^Devin MCP read_messages: read failed: nats: ServiceUnavailableError:/,
        )
        console.warn('NATS refused the concurrent reader; checking the confirmed inbox separately')
      }
    }
    assert.equal(delivered, 1)
    // The local relay counts reserved mail until confirmation. NATS consumes on fetch.
    if (!talk) assert.equal((await owner.snapshot()).unread, 1)
    await Promise.all([second('who'), peer('who')])
    await until('confirmed shared read', async () => (await owner.snapshot()).unread === 0)
    assert.match(await peer('read_messages'), /No new messages/)
    assert.match(await second('read_messages'), /No new messages/)
    await send('devin:secondary', 'returned-four')
    await until('directed delivery before exit', async () => (await sibling.snapshot()).unread === 1)
    // Stop before a second call can acknowledge the read on this connection.
    assert.match(await second('read_messages'), /returned-four/)
    await send('devin:secondary', 'unopened-five')
    await until('pending and unopened', async () => (await sibling.snapshot()).unread === 2)
    assert.equal((await owner.snapshot()).unread, 0)
  })
  await until('mail returned after exit', async () => (await owner.snapshot()).unread === 2)
  await checkOtherAccounts()
  assert.match(prompt(), /2 unread biff messages/)
  const returned = await peer('read_messages')
  for (const item of ['returned-four', 'unopened-five']) {
    assert.equal(returned.split(item).length, 2, returned)
  }
  assert.match(await peer('read_messages'), /No new messages/)
  observer.unwatch('observer')
  await claude.command('end')
  await opencode.command('end')
}

/** @type {import('node:child_process').ChildProcess[]} */
const services = []
const talk = process.argv.includes('--talk')
try {
  process.env.HOME = env.HOME
  mkdirSync(env.HOME, { mode: 0o700 })
  mkdirSync(join(repo, '.punt-labs/ethos/identities'), { recursive: true })
  mkdirSync(join(repo, '.punt-labs/biff'))
  writeFileSync(join(repo, '.punt-labs/biff/enabled'), '')
  for (const user of ['claude', 'devin', 'opencode']) {
    writeFileSync(
      join(repo, `.punt-labs/ethos/identities/${user}.yaml`),
      `kind: agent\nname: ${user}\nhandle: ${user}\n`,
    )
  }
  writeFileSync(join(repo, '.punt-labs/ethos.yaml'), 'agent: claude\n')
  const options = { cwd: repo, env }
  execFileSync('/usr/bin/git', ['init', '-q'], options)
  execFileSync('/usr/bin/git', ['config', 'user.name', 'manager'], options)
  if (talk) await privateNats(config, services)
  const daemon = spawn(join(bin, 'biffd'), ['--port', '0'], { ...options, stdio: 'ignore' })
  await once(daemon, 'spawn')
  services.push(daemon)
  await until('private daemon', () => existsSync(join(env.HOME, '.punt-labs/biff/run/serve.port')))
  await withDevin(config, exercise)
  console.log('Two plugin-created Devin sessions: directed, shared and returned mail passed')
  if (talk) await checkTalk(config, until)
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
