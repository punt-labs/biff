import assert from 'node:assert/strict'
import { required } from './required.ts'
import test from 'node:test'
import type { KeymapCommand, KeymapLayer } from '@opencode/plugin/tui/context'
import tui from '../src/tui.ts'
import { actions } from '../src/actions.ts'

async function terminal(connected: boolean = true): Promise<{
  run(verb: string, input?: string): ReturnType<KeymapCommand['run']>
  alerts: string[]
  calls: { action: object; token: string }[]
  locations: string[]
  panels: string[]
  state: {
    id: string
    switchOnReply: boolean
    fail: boolean
    visible: boolean
    receipts: number
    confirmed: boolean
  }
  entries: readonly KeymapCommand[]
  listeners: Set<string>
  reconnect(): void
  move(): void
  dispose(): Promise<void>
}> {
  const calls: { action: object; token: string }[] = []
  const locations: string[] = []
  const alerts: string[] = []
  const panels: string[] = []
  const state = {
    id: 'session1',
    switchOnReply: false,
    fail: false,
    visible: true,
    receipts: 0,
    confirmed: true,
  }
  let entries: readonly KeymapCommand[] = []
  const listeners = new Set<string>()
  let reconnect = (): void => assert.fail('No reconnect listener registered')
  let move = (): void => assert.fail('No move listener registered')
  let directory = '/conversation'
  const tokens = connected ? { session1: 'client-key' } : {}
  const context = {
    data: {
      session: {
        get: (): { location: { directory: string } } => ({ location: { directory } }),
        pending: {
          list: (): never[] => [],
          sync: async (): Promise<void> => {
            /* No queued items. */
          },
        },
        message: {
          get: (id: string, messageID: string): { id: string } | undefined =>
            state.visible && id === 'session1' && messageID === 'msg_read' ? { id: messageID } : undefined,
          sync: async (): Promise<void> => {
            /* Controlled by state.visible. */
          },
        },
      },
      on: (name: string, handler: (event: { data: { sessionID: string } }) => void): (() => void) => {
        const emit = (): void => handler({ data: { sessionID: state.id } })
        if (name === 'server.connected') reconnect = emit
        if (name === 'session.moved')
          move = (): void => {
            directory = '/moved'
            emit()
          }
        listeners.add(name)
        return (): void => {
          listeners.delete(name)
        }
      },
    },
    storage: {
      store: (key: string) =>
        key === 'sidebar'
          ? [
              { open: true },
              async (): Promise<void> => {
                /* Sidebar is always open in this fixture. */
              },
            ]
          : key === 'connection-profile'
            ? [{ id: crypto.randomUUID() }]
            : [
                tokens,
                async (write: (draft: object) => void): Promise<void> => {
                  write(tokens)
                },
              ],
    },
    location: { directory: '/repo' },
    renderer: { width: 120 },
    ui: {
      panel: { open: (name: string) => panels.push(name) },
      router: { current: () => ({ type: 'session', sessionID: state.id }) },
      toast: { show: ({ message }: { message: string }) => alerts.push(message) },
      dialog: {
        select: async () => 'status',
        confirm: () => assert.fail('confirmation'),
        alert: () => assert.fail('result dialog'),
      },
    },
    client: {
      rpc: () => ({
        canResume: async (): Promise<boolean> => false,
        displayed: async (input: { sessionID: string; token: string; receipt: string }): Promise<boolean> => {
          assert.deepEqual(input, { sessionID: 'session1', token: 'client-key', receipt: 'receipt' })
          state.receipts++
          return state.confirmed
        },
        run: async (
          input: (typeof calls)[number],
          options: { location: { directory: string } },
        ): Promise<{ text: string; display?: { messageID: string; receipt: string } }> => {
          locations.push(options.location.directory)
          calls.push(input)
          if (state.switchOnReply) state.id = 'session2'
          if (state.fail) throw Error('lost')
          if ('verb' in input.action && input.action.verb === 'read')
            return { text: 'stored', display: { messageID: 'msg_read', receipt: 'receipt' } }
          return { text: 'stored' }
        },
      }),
    },
    keymap: {
      layer: (factory: () => KeymapLayer): void => {
        entries = required(factory().commands)
      },
    },
  }
  const cleanup = await tui.setup(context as unknown as Parameters<typeof tui.setup>[0])
  const run = (verb: string, input?: string): ReturnType<KeymapCommand['run']> =>
    required(entries.find((e: KeymapCommand) => e.id === `biff.${verb}`)).run(input)
  return {
    run,
    alerts,
    calls,
    locations,
    panels,
    state,
    entries,
    listeners,
    reconnect,
    move,
    dispose: async (): Promise<void> => {
      if (typeof cleanup === 'function') await cleanup()
    },
  }
}

void test('a terminal opened in another checkout routes refresh and commands to the conversation', async (): Promise<void> => {
  const ui = await terminal()
  ui.reconnect()
  await new Promise<void>((resolve: () => void): void => {
    setImmediate(resolve)
  })
  await ui.run('who')
  ui.move()
  await new Promise<void>((resolve: () => void): void => {
    setImmediate(resolve)
  })
  await ui.dispose()
  assert.deepEqual(ui.locations, ['/conversation', '/conversation', '/moved'])
})

void test('only the originating terminal confirms visible mail and warns on failed confirmation', async (): Promise<void> => {
  const ui = await terminal()
  ui.state.visible = false
  await ui.run('read')
  assert.equal(ui.state.receipts, 0)
  assert.match(required(ui.alerts.pop()), /unconfirmed/i)
  ui.state.visible = true
  ui.state.confirmed = false
  await ui.run('read')
  assert.equal(ui.state.receipts, 1)
  assert.match(required(ui.alerts.pop()), /unconfirmed/i)
  ui.state.switchOnReply = true
  await ui.run('read')
  assert.equal(ui.state.receipts, 1)
  assert.deepEqual(ui.alerts, [])
  await ui.dispose()
})

void test('viewing a fresh session without checkout consent keeps the connect-first guard', async (): Promise<void> => {
  const ui = await terminal(false)
  ui.reconnect()
  await new Promise<void>((resolve: () => void): void => {
    setImmediate(resolve)
  })
  await ui.run('who')
  assert.match(required(ui.alerts[0]), /connect first/)
  assert.equal(ui.calls.length, 0)
  await ui.dispose()
})

void test('disposing a terminal without slots removes the reconnect listener', async (): Promise<void> => {
  const ui = await terminal()
  assert.ok(ui.listeners.has('server.connected'))
  await ui.dispose()
  assert.equal(ui.listeners.size, 0)
})

void test('a fresh terminal can turn off checkout auto-connect before its first preview', async (): Promise<void> => {
  const ui = await terminal(false)
  await ui.run('detach')
  assert.deepEqual(
    ui.calls.map((call: { action: object }): object => call.action),
    [{ sessionID: 'session1', verb: 'detach' }],
  )
  await ui.dispose()
})

void test('explicit controls select the requested state without toggling it', async (): Promise<void> => {
  const ui = await terminal()
  for (const verb of ['wake-on', 'wake-on', 'wake-off', 'disconnect']) await ui.run(verb)
  assert.deepEqual(
    ui.calls.map((item: { action: object }) => item.action),
    [
      { sessionID: 'session1', verb: 'wake', message: 'on' },
      { sessionID: 'session1', verb: 'wake', message: 'on' },
      { sessionID: 'session1', verb: 'wake', message: 'off' },
      { sessionID: 'session1', verb: 'detach' },
    ],
  )
  await ui.dispose()
})

void test('slash-only registration and immediate actions including write and read', async () => {
  const { entries, calls, run, alerts } = await terminal()
  const expected = [
    'biff',
    'biff/panel',
    'biff/toggle',
    'biff/wake-on',
    'biff/wake-off',
    'biff/disconnect',
    ...actions.map(([, verb]: (typeof actions)[number]) => `biff/${verb}`),
  ]
  assert.deepEqual(entries.map((entry: KeymapCommand) => entry.slash?.name).sort(), expected.sort())
  assert.equal(new Set(entries.map((entry: KeymapCommand) => entry.id)).size, expected.length)
  assert.ok(entries.every((entry: KeymapCommand) => entry.palette && !entry.bind && !entry.slash?.aliases))
  assert.deepEqual(
    entries
      .filter((entry: KeymapCommand) => entry.slash?.arguments)
      .map((entry: KeymapCommand) => entry.id)
      .sort(),
    ['biff.finger', 'biff.mesg', 'biff.plan', 'biff.talk', 'biff.write'],
  )
  await run('read')
  await run('who')
  await run('write', 'devin:tty3 Ready for review?')
  assert.deepEqual(
    calls,
    ['read', 'who', 'write'].map((verb: string) => ({
      action: {
        sessionID: 'session1',
        verb,
        ...(verb === 'write' ? { to: 'devin:tty3', message: 'Ready for review?' } : {}),
      },
      token: 'client-key',
      columns: 108,
    })),
  )
  assert.deepEqual(alerts, [])
})

void test('picker, panel, invalid input and active-session guards', async () => {
  const { run, calls, panels, alerts, state } = await terminal()
  await run('open')
  await run('panel')
  await run('write', 'ambiguous hello')
  assert.deepEqual(panels, ['biff.mail'])
  assert.match(required(alerts[0]), /Usage/)
  state.id = ''
  await run('toggle')
  await run('panel')
  assert.deepEqual(alerts.slice(-2), ['Open an existing session first.', 'Open an existing session first.'])
  assert.equal(calls.length, 1)
  assert.deepEqual(required(calls[0]).action, { sessionID: 'session1', verb: 'status' })
  const fresh = await terminal(false)
  await fresh.run('who')
  assert.match(required(fresh.alerts[0]), /\/biff\/connect/)
  assert.deepEqual(fresh.calls, [])
})

void test('never resubmit a failed write or show a late error in another session', async () => {
  const { run, calls, alerts, state } = await terminal()
  state.fail = true
  await run('write', 'kai:tty1 hello')
  assert.match(required(alerts[0]), /Delivery unknown/)
  state.switchOnReply = true
  await run('read')
  assert.equal(alerts.length, 1)
  assert.equal(calls.length, 2)
})
