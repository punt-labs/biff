import assert from 'node:assert/strict'
import test from 'node:test'
import tui from '../src/tui.ts'

function terminal(): {
  run: (input?: string) => Promise<void>
  alerts: string[]
  calls: unknown[][]
  state: { id: string, allow: boolean, switchOnReply: boolean }
} {
  const calls: unknown[][] = []
  const alerts: string[] = []
  let run!: (input?: string) => Promise<void>
  const state = { id: 'session1', allow: false, switchOnReply: false }
  const context = {
    storage: { store: () => [{ session1: 'client-key' }] },
    location: { directory: '/repo' },
    ui: {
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
    keymap: { layer: (factory: () => { commands: { run: typeof run }[] }) => {
      run = factory().commands[0].run
    } },
  }
  tui.setup(context as unknown as Parameters<typeof tui.setup>[0])
  return { run, alerts, calls, state }
}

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
