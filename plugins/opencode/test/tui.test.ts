import assert from 'node:assert/strict'
import test from 'node:test'
import type { KeymapCommand, KeymapLayer } from '@opencode/plugin/tui/context'
import tui from '../src/tui.ts'
import { actions } from '../src/actions.ts'

function terminal(connected = true): {
  run(verb: string, input?: string): ReturnType<KeymapCommand['run']>
  alerts: string[]
  calls: { action: object, token: string }[]
  panels: string[]
  state: { id: string, switchOnReply: boolean, fail: boolean }
  entries: readonly KeymapCommand[]
  listeners: Set<string>
  reconnect(): void
  dispose(): void
} {
  const calls: { action: object, token: string }[] = []
  const alerts: string[] = []
  const panels: string[] = []
  const state = { id: 'session1', switchOnReply: false, fail: false }
  let entries: readonly KeymapCommand[] = []
  const listeners = new Set<string>()
  let reconnect = (): void => {}
  const tokens = connected ? { session1: 'client-key' } : {}
  const context = {
    data: { on: (name: string, handler: () => void): (() => void) => {
      if (name === 'server.connected') reconnect = handler
      listeners.add(name); return (): void => { listeners.delete(name) }
    } },
    storage: { store: (key: string) => key === 'sidebar' ? [{ open: true }, async () => {}]
      : key === 'connection-profile' ? [{ id: crypto.randomUUID() }]
      : [tokens, async (write: (draft: object) => void): Promise<void> => { write(tokens) }] },
    location: { directory: '/repo' }, renderer: { width: 120 },
    ui: { panel: { open: (name: string) => panels.push(name) },
      router: { current: () => ({ type: 'session', sessionID: state.id }) },
      toast: { show: ({message}: {message:string}) => alerts.push(message) },
      dialog: { select: async () => 'status', confirm: () => assert.fail('confirmation'), alert: () => assert.fail('result dialog') } },
    client: { rpc: () => ({ canResume: async (): Promise<boolean> => false, run: async (input: typeof calls[number]): Promise<{ text: string }> => {
      calls.push(input)
      if (state.switchOnReply) state.id = 'session2'
      if (state.fail) throw Error('lost')
      return { text: 'stored' }
    } }) },
    keymap: { layer: (factory: () => KeymapLayer) => { entries = factory().commands! } },
  }
  const cleanup = tui.setup(context as unknown as Parameters<typeof tui.setup>[0])
  const run = (verb: string, input?: string) => entries.find(e => e.id === `biff.${verb}`)!.run(input)
  return { run, alerts, calls, panels, state, entries: entries as readonly KeymapCommand[], listeners, reconnect,
    dispose: (): void => { if (typeof cleanup === 'function') cleanup() } }
}

test('viewing a fresh session without checkout consent keeps the connect-first guard', async (): Promise<void> => {
  const ui = terminal(false)
  ui.reconnect()
  await new Promise<void>((resolve: () => void): void => { setImmediate(resolve) })
  await ui.run('who')
  assert.match(ui.alerts[0], /connect first/)
  assert.equal(ui.calls.length, 0)
  ui.dispose()
})

test('disposing a terminal without slots removes the reconnect listener', (): void => {
  const ui = terminal()
  assert.ok(ui.listeners.has('server.connected'))
  ui.dispose()
  assert.equal(ui.listeners.size, 0)
})

test('a fresh terminal can turn off checkout auto-connect before its first preview', async (): Promise<void> => {
  const ui = terminal(false)
  await ui.run('detach')
  assert.deepEqual(ui.calls.map((call: { action: object }): object => call.action), [{ sessionID: 'session1', verb: 'detach' }])
  ui.dispose()
})

test('slash-only registration and immediate actions including write and read', async () => {
  const { entries, calls, run, alerts } = terminal()
  const expected = ['biff', 'biff/panel', 'biff/toggle', ...actions.map(([, verb]) => `biff/${verb}`)]
  assert.deepEqual(entries.map(entry => entry.slash?.name).sort(), expected.sort())
  assert.equal(new Set(entries.map(entry => entry.id)).size, expected.length)
  assert.ok(entries.every(entry => entry.palette && !entry.bind && !entry.slash?.aliases))
  assert.deepEqual(entries.filter(entry => entry.slash?.arguments).map(entry => entry.id).sort(),
    ['biff.finger', 'biff.mesg', 'biff.plan', 'biff.talk', 'biff.write'])
  await run('read'); await run('who'); await run('write', 'devin:tty3 Ready for review?')
  assert.deepEqual(calls, ['read','who','write'].map(verb => ({action:{sessionID:'session1',verb,
    ...(verb === 'write' ? {to:'devin:tty3',message:'Ready for review?'} : {})},token:'client-key',columns:108})))
  assert.deepEqual(alerts, [])
})

test('picker, panel, invalid input and active-session guards', async () => {
  const { run, calls, panels, alerts, state } = terminal()
  await run('open'); await run('panel'); await run('write', 'ambiguous hello')
  assert.deepEqual(panels, ['biff.mail'])
  assert.match(alerts[0], /Usage/)
  state.id = ''
  await run('toggle'); await run('panel')
  assert.deepEqual(alerts.slice(-2), ['Open an existing session first.', 'Open an existing session first.'])
  assert.equal(calls.length, 1)
  assert.deepEqual(calls[0].action, { sessionID: 'session1', verb: 'status' })
  const fresh = terminal(false)
  await fresh.run('who')
  assert.match(fresh.alerts[0], /\/biff\/connect/)
  assert.deepEqual(fresh.calls, [])
})

test('never resubmit a failed write or show a late error in another session', async () => {
  const { run, calls, alerts, state } = terminal()
  state.fail = true
  await run('write','kai:tty1 hello')
  assert.match(alerts[0], /Delivery unknown/)
  state.switchOnReply = true
  await run('read')
  assert.equal(alerts.length, 1)
  assert.equal(calls.length, 2)
})
