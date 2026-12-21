import assert from 'node:assert/strict'
import test from 'node:test'
import tui from '../src/tui.ts'
import { actions } from '../src/actions.ts'

type Entry = { id: string, palette: boolean, bind?: string, slash?: { name: string, arguments?: boolean }, run(input?: string): Promise<void> }

function terminal(connected = true): {
  run: (input?: string) => Promise<void>
  alerts: string[]
  calls: unknown[][]
  panels: string[]
  entries: Entry[]
  palette: () => void
  remove: () => void
  state: { id: string, allow: boolean, switchOnReply: boolean }
} {
  const calls: unknown[][] = []
  const alerts: string[] = []
  const panels: string[] = []
  const entries: Entry[] = []
  let palette!: () => void
  let remove = () => {}
  let run!: (input?: string) => Promise<void>
  const state = { id: 'session1', allow: false, switchOnReply: false }
  const context = {
    data: { on: (type: string, handler: (event: { data: { sessionID: string } }) => void) => {
      if (type === 'session.deleted') remove = () => handler({ data: { sessionID: 'session1' } })
      return () => {}
    } },
    storage: { store: (key: string) => key === 'sidebar' ? [{ open: true }, async () => {}]
      : [connected ? { session1: 'client-key' } : {}] },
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
    keymap: { layer: (factory: () => { bindings?: string[], commands: Entry[] }) => {
      const { commands, bindings } = factory()
      entries.push(...commands)
      run = commands[0].run
      palette = () => {
        assert.equal(commands.some(c => c.bind), false)
        assert.deepEqual(bindings ?? [], [])
        commands.find(c => c.id === 'biff.panel' && c.palette)!.run()
      }
    } },
  }
  tui.setup(context as unknown as Parameters<typeof tui.setup>[0])
  return { run, alerts, calls, state, panels, palette, remove, entries }
}

test('slash completion and palette expose every existing verb, panel and toggle exactly once', async () => {
  const { entries, calls, panels, run } = terminal()
  const expected = ['biff', 'biff:panel', 'biff:toggle', ...actions.map(([, verb]) => `biff:${verb}`)]
  assert.deepEqual(entries.map(entry => entry.slash?.name).sort(), expected.sort())
  assert.equal(new Set(entries.map(entry => entry.id)).size, expected.length)
  assert.ok(entries.every(entry => entry.palette && !entry.bind))
  assert.deepEqual(entries.filter(entry => entry.slash?.arguments).map(entry => entry.id), ['biff.open'])
  const select = async (name: string): Promise<void> => entries.find(entry => entry.slash?.name === name)!.run()
  await select('biff:panel')
  assert.deepEqual(panels, ['biff.mail'])
  await select('biff:read')
  assert.equal(calls.length, 0, 'cancelled read must not reach the server')
  await select('biff:who')
  await run('who')
  assert.deepEqual(calls.map(([call]) => call), Array(2).fill({ action: { sessionID: 'session1', verb: 'who' }, token: 'client-key' }))
})

test('inspection without a saved token requires explicit connection', async () => {
  const { alerts, calls, run } = terminal(false)
  await run('who')
  assert.match(alerts[0], /\/biff connect/)
  assert.deepEqual(calls, [])
})

test('the toggle shortcut follows the same session check as the root command', async () => {
  const { run, entries, state, alerts } = terminal()
  state.id = ''
  await run('toggle')
  await entries.find(entry => entry.slash?.name === 'biff:toggle')!.run()
  assert.deepEqual(alerts, ['Open an existing session first.', 'Open an existing session first.'])
})

test('palette and /biff panel open without a default global key, connecting or reading', async () => {
  const { run, palette, panels, calls, state } = terminal()
  await run('panel')
  assert.deepEqual(panels, ['biff.mail'])
  palette()
  state.id = ''
  palette()
  assert.deepEqual(panels, ['biff.mail', 'biff.mail'])
  assert.deepEqual(calls, [])
})

test('palette sends the active location and session to RPC with no model client', async () => {
  const { run, alerts, calls } = terminal()
  await run()
  const options = calls[0][1] as { signal: AbortSignal }
  assert.ok(options.signal instanceof AbortSignal)
  assert.deepEqual(calls, [[{ action: { sessionID: 'session1', verb: 'status' }, token: 'client-key' },
    { location: { directory: '/repo' }, signal: options.signal }]])
  assert.deepEqual(alerts, ['private'])
})

test('cancelled read makes no request; a late reply stays out of the next session', async () => {
  const { run, alerts, calls, state, panels } = terminal()
  await run('read')
  assert.deepEqual(calls, [])
  state.allow = true
  state.switchOnReply = true
  await run('read')
  assert.equal(calls.length, 1)
  assert.deepEqual(alerts, [])
  state.id = 'session1'
  state.switchOnReply = false
  await run('panel')
  assert.deepEqual(alerts, ['private'])
  assert.deepEqual(panels, ['biff.mail'])
  assert.equal(calls.length, 1)
  await run('panel')
  assert.deepEqual(alerts, ['private'])
})

test('session deletion discards held replies', async () => {
  const { run, alerts, state, remove } = terminal()
  state.allow = true
  state.switchOnReply = true
  await run('read')
  remove()
  state.id = 'session1'
  await run('panel')
  assert.deepEqual(alerts, [])
})

test('talk lines received during a session switch remain with their original terminal', async () => {
  const { run, alerts, calls, state } = terminal()
  state.allow = true
  state.switchOnReply = true
  await run('talk_read')
  await run('panel')
  assert.deepEqual(alerts, [])
  state.id = 'session1'
  await run('talk_read')
  assert.deepEqual(alerts, ['private'])
  assert.equal(calls.length, 1)
})
