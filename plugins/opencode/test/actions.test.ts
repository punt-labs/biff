import assert from 'node:assert/strict'
import test from 'node:test'
import { prepare } from '../src/actions.ts'

function dialogs(answers: string[], allow = false) {
  return {
    prompt: async () => answers.shift(), confirm: async () => allow,
    alert: async () => {}, select: async () => undefined,
  }
}

test('inspection is distinct from read; changes and talk invitations require consent', async () => {
  assert.deepEqual(await prepare('inbox', dialogs([])), { verb: 'inbox' })
  assert.equal(await prepare('snapshot', dialogs([])), undefined)
  assert.equal(await prepare('talk_end', dialogs([])), undefined)
  for (const verb of ['read', 'detach', 'connect', 'talk', 'plan', 'write']) {
    assert.equal(await prepare(verb, dialogs(['kai:tty1', 'hello'])), undefined)
  }
  assert.deepEqual(await prepare('talk', dialogs(['kai:tty1', ''], true)), { verb: 'talk', to: 'kai:tty1' })
  assert.deepEqual(await prepare('talk', dialogs(['kai:tty1', 'hello'], true)),
    { verb: 'talk', to: 'kai:tty1', message: 'hello' })
  assert.equal(await prepare('talk', dialogs(['kai:tty1'], true)), undefined)
  assert.deepEqual(await prepare('talk_read', dialogs([], true)), { verb: 'talk_read' })
  assert.deepEqual(await prepare('talk_end', dialogs([], true)), { verb: 'talk_end' })
  assert.deepEqual(await prepare('finger', dialogs(['kai:tty1'])), { verb: 'finger', to: 'kai:tty1' })
  assert.deepEqual(await prepare('plan', dialogs(['repair'], true)), { verb: 'plan', message: 'repair' })
  assert.deepEqual(await prepare('write', dialogs(['kai:tty1', 'hello'], true)),
    { verb: 'write', to: 'kai:tty1', message: 'hello' })
  assert.equal(await prepare('write', dialogs(['bad', 'hello'], true)), undefined)
})

test('empty plan clears after confirmation; cancellation preserves the plan', async () => {
  assert.deepEqual(await prepare('plan', dialogs([''], true)), { verb: 'plan', message: '' })
  assert.equal(await prepare('plan', dialogs([''], false)), undefined)
  assert.equal(await prepare('plan', dialogs([], true)), undefined)
})

test('finger and talk accept bare users, but write requires a tty', async () => {
  assert.deepEqual(await prepare('finger', dialogs(['kai'])), { verb: 'finger', to: 'kai' })
  assert.deepEqual(await prepare('talk', dialogs(['kai', 'hi'], true)), { verb: 'talk', to: 'kai', message: 'hi' })
  assert.equal(await prepare('write', dialogs(['kai', 'hi'], true)), undefined)
  for (const to of ['kai:', 'kai user', 'kai:tty1:tty2', '-kai']) {
    assert.equal(await prepare('finger', dialogs([to])), undefined)
    assert.equal(await prepare('talk', dialogs([to, 'hi'], true)), undefined)
  }
})

test('connect explains which mailbox is joined and leaves CLI default alone', async () => {
  const ui = dialogs([])
  let warning = ''
  await prepare('connect', { ...ui, confirm: async ({ message }) => { warning = message; return false } })
  assert.match(warning, /agent.*mailbox/i)
  assert.match(warning, /CLI default.*unchanged/i)
})
