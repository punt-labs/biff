import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { chmodSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { WakeSession, readWakeGrant } from '../../plugins/devin/scripts/biff-wake.ts'

/** @import { Host, Snapshot } from "../../plugins/devin/scripts/biff-wake.ts" */

const executable = process.argv[2]
assert.ok(executable, 'expected the Devin stub executable path')
const owner = Object.freeze({ id: 'one', run: 'r1', mailbox: 'devin:tty1' })
const sibling = { ...owner, id: 'two', mailbox: 'devin:tty2' }
/** @type {Snapshot & { body: string }} */
const mail = {
  ...owner,
  mark: 1,
  unread: 1,
  mesg: true,
  permitted: true,
  enabled: true,
  state: 'idle',
  body: 'sender-controlled',
}
let now = 0
Date.now = () => now
let attempts = 0
/** @type {Awaited<ReturnType<Host["submit"]>>} */
let result = 'locked'
/** @type {Host} */
const host = {
  async pending() {
    return mail
  },
  async submit(target, reminder) {
    assert.deepEqual(target, owner)
    execFileSync(executable, [target.id, reminder])
    attempts++
    return result
  },
}
const session = new WakeSession(owner, host)
const other = new WakeSession(sibling, host)
const lifetime = new AbortController()
session.enable(sibling, lifetime.signal)
session.enable({ ...owner }, lifetime.signal)
assert.match(session.status, /^Wake off/, 'copied names do not grant consent')
other.enable(owner, lifetime.signal)
assert.match(other.status, /^Wake off/)
await session.check()
session.enable(owner, lifetime.signal)
assert.match(session.status, /Spends turns/)
const checking = session.check()
session.revoke()
session.enable(owner, lifetime.signal)
await checking
assert.equal(attempts, 0, 'revocation invalidates an in-flight lookup')

const cancelled = new WakeSession(owner, {
  ...host,
  pending(signal) {
    return new Promise((_, reject) => {
      signal.addEventListener('abort', () => reject(signal.reason), {
        once: true,
      })
    })
  },
})
cancelled.enable(owner, lifetime.signal)
const lookup = cancelled.check()
cancelled.revoke()
await lookup
assert.equal(attempts, 0, 'a cancelled lookup cannot submit a reminder')

const failed = new WakeSession(owner, {
  ...host,
  async pending() {
    throw Error('lookup failed')
  },
})
failed.enable(owner, lifetime.signal)
await assert.rejects(failed.check(), /lookup failed/)

await session.check()
assert.equal(attempts, 1)
now += 60_000
const retry = session.check()
lifetime.abort()
await retry
await session.check()
assert.equal(attempts, 1, 'revoked during retry')
assert.match(session.status, /^Wake off/)

/** @type {Partial<Snapshot>[]} */
const changes = [
  { enabled: false },
  { permitted: false },
  { run: 'replaced' },
  sibling,
  { mailbox: 'claude:tty1' },
  { state: 'ended' },
  { state: 'approval' },
  { state: 'busy' },
  { mesg: false },
  { permitted: undefined },
  { unread: 0 },
]
for (const change of changes) {
  const guarded = new WakeSession(owner, {
    ...host,
    async pending() {
      return { ...mail, ...change }
    },
  })
  guarded.enable(owner, new AbortController().signal)
  await guarded.check()
  if ('permitted' in change) {
    assert.match(guarded.status, /^Wake off/, 'denied or unknown permission revokes wake')
  }
}
assert.equal(attempts, 1)

session.enable(owner, new AbortController().signal)
mail.mark++
await Promise.all([session.check(), session.check()])
await session.check()
assert.equal(attempts, 2, 'single flight and cooldown')
now += 60_000
await session.check()
now += 60_000
await session.check()
assert.equal(attempts, 3, 'at most one retry on a definite lock')
result = 'sent'
mail.mark++
await session.check()
now += 60_000
await session.check()
assert.equal(attempts, 4, 'same count, new delivery, no duplicates')
mail.unread = 0
await session.check()
mail.unread = 1
mail.mark++
result = 'unknown'
await session.check()
now += 60_000
await session.check()
assert.equal(attempts, 5, 'no retry on ambiguous submission')

// File-backed consent verification and fail-closed revocation checks.
const dir = mkdtempSync(join(tmpdir(), 'biff-wake-grant-'))
try {
  const grantFile = join(dir, 'r1.wake')
  const binding = { ...owner, root: dir, confirmation: 'one:1:2' }
  const validPayload = {
    version: 1,
    granted: true,
    session_id: owner.id,
    run: owner.run,
    mailbox: owner.mailbox,
    root: dir,
    confirmation: 'one:1:2',
    expires_at: Math.floor(Date.now() / 1000) + 3600,
  }
  assert.equal(readWakeGrant(grantFile, binding), false, 'missing file fails closed')
  writeFileSync(grantFile, JSON.stringify(validPayload), { mode: 0o600 })
  assert.equal(readWakeGrant(grantFile, binding), true, 'valid 0600 grant accepted')
  assert.equal(readWakeGrant(grantFile, { ...binding, uid: -1 }), false, 'wrong owner rejected')
  assert.equal(
    readWakeGrant(grantFile, { ...binding, now: validPayload.expires_at + 1 }),
    false,
    'expired grant rejected',
  )
  assert.equal(
    readWakeGrant(grantFile, { ...owner, root: dir }),
    true,
    'valid grant without confirmation accepted',
  )
  chmodSync(grantFile, 0o644)
  assert.equal(readWakeGrant(grantFile, binding), false, 'group/world readable rejected')
  chmodSync(grantFile, 0o600)
  const link = join(dir, 'link.wake')
  symlinkSync(grantFile, link)
  assert.equal(readWakeGrant(link, binding), false, 'symlink rejected')
  assert.equal(readWakeGrant(dir, binding), false, 'directory rejected')
  writeFileSync(grantFile, '[]', { mode: 0o600 })
  assert.equal(readWakeGrant(grantFile, binding), false, 'array JSON rejected')
  writeFileSync(grantFile, 'not-json', { mode: 0o600 })
  assert.equal(readWakeGrant(grantFile, binding), false, 'corrupt JSON rejected')
  writeFileSync(grantFile, JSON.stringify({ ...validPayload, confirmation: 'wrong' }), { mode: 0o600 })
  assert.equal(readWakeGrant(grantFile, binding), false, 'wrong confirmation rejected')
  writeFileSync(grantFile, JSON.stringify(validPayload), { mode: 0o600 })

  // Consent checked before lookup, during lookup, and fail-closed on exception.
  let live = false
  const preRevoked = new WakeSession(owner, { ...host, consent: () => live })
  preRevoked.enable(owner, new AbortController().signal)
  await preRevoked.check()
  assert.match(preRevoked.status, /^Wake off/)

  live = true
  const midRevoked = new WakeSession(owner, {
    ...host,
    consent: () => live,
    async pending() {
      live = false
      return { ...mail, mark: mail.mark + 1 }
    },
  })
  midRevoked.enable(owner, new AbortController().signal)
  await midRevoked.check()
  assert.match(midRevoked.status, /^Wake off/)

  const throwing = new WakeSession(owner, {
    ...host,
    consent() {
      throw Error('consent read failed')
    },
  })
  throwing.enable(owner, new AbortController().signal)
  await throwing.check()
  assert.match(throwing.status, /^Wake off/)
  assert.equal(attempts, 5, 'revoked/failed consent produces zero new attempts')
} finally {
  rmSync(dir, { recursive: true, force: true })
}
