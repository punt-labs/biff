import assert from 'node:assert/strict'
import test from 'node:test'
import tui from '../src/tui.ts'

function terminal(connected = true): {
  run: (input?: string) => Promise<void>
  alerts: string[]
  calls: unknown[][]
  panels: string[]
  shortcut: () => void
  state: { id: string, allow: boolean, switchOnReply: boolean }
} {
  const calls: unknown[][] = []
  const alerts: string[] = []
  const panels: string[] = []
  let shortcut!: () => void
  let run!: (input?: string) => Promise<void>
  const state = { id: 'session1', allow: false, switchOnReply: false }
  const context = {
    storage: { store: () => [connected ? { session1: 'client-key' } : {}] },
    location: { directory: '/repo' },
    ui: {
      panel: { open: (name: string) => panels.push(name) },
      router: { current: () => ({ type: 'session', sessionID: state.id }) },
      dialog: {
        alert: ({ message }: { message: string }) => alerts.push(message),
        confirm: async () => state.allow,
        select: async () => 'status',
      },
    },
    client: { rpc: () => ({ run: async (...args: unknown[]) => {
      calls.push(args)
      if (state.switchOnReply) state.id = 'session2'
      return { text: 'private' }
    } }) },
    keymap: { layer: (factory: () => { commands: { bind?: string, run: typeof run }[] }) => {
      const commands = factory().commands
      run = commands[0].run
      shortcut = () => commands.find(c => c.bind === 'ctrl+shift+b')!.run()
    } },
  }
  tui.setup(context as unknown as Parameters<typeof tui.setup>[0])
  return { run, alerts, calls, state, panels, shortcut }
}

test('inspection without a saved token requires explicit connection', async () => {
  const { alerts, calls, run } = terminal(false)
  await run('who')
  assert.match(alerts[0], /\/biff connect/)
  assert.deepEqual(calls, [])
})

test('keyboard shortcut and /biff panel open the same panel without connecting or reading', async () => {
  const { run, shortcut, panels, calls, state } = terminal()
  await run('panel')
  assert.deepEqual(panels, ['biff.mail'])
  shortcut()
  state.id = ''
  shortcut()
  assert.deepEqual(panels, ['biff.mail', 'biff.mail'])
  assert.deepEqual(calls, [])
})

test('palette sends the active location and session to RPC with no model client', async () => {
  const { run, alerts, calls } = terminal()
  await run()
  assert.deepEqual(calls, [[{ action: { sessionID: 'session1', verb: 'status' }, token: 'client-key' },
    { location: { directory: '/repo' } }]])
  assert.deepEqual(alerts, ['private'])
})

test('cancelled read makes no request; a late reply stays out of the next session', async () => {
  const { run, alerts, calls, state } = terminal()
  await run('read')
  assert.deepEqual(calls, [])
  state.allow = true
  state.switchOnReply = true
  await run('read')
  assert.equal(calls.length, 1)
  assert.deepEqual(alerts, [])
})
