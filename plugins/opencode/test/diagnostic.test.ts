import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test, { type TestContext } from 'node:test'
import type { Attachment, Snapshot } from '../src/daemon.ts'
import plugin from '../src/index.ts'
import { Biff } from '../src/rpc.ts'
import { sessions } from '../src/sessions.ts'

const sessionID = 'ses_test'
const offline = { bound: false, fresh: false, wake: false, delivery: 'offline' }
const snapshot = { address: 'private', unread: 42, enabled: true, wall: true, talk: true }

void test('diagnostic accepts only a session ID and exposes only health fields', (): void => {
  const { input, output } = Biff.methods.diagnostic
  assert.deepEqual(input.parse({ sessionID }), { sessionID })
  assert.equal(input.safeParse({ sessionID: '../other' }).success, false)
  assert.equal(input.safeParse({ sessionID, token: randomUUID() }).success, false)
  assert.deepEqual(output.parse(offline), offline)
  assert.equal(output.safeParse({ ...offline, ...snapshot }).success, false)
  assert.equal(output.safeParse({ ...offline, delivery: 'private' }).success, false)
})

void test('diagnostic probes only the current attachment and discards private data and late replies', async (t: TestContext): Promise<void> => {
  const store = new Map<string, unknown>()
  const effects: string[] = []
  const stop = new AbortController()
  let connection = new AbortController()
  let probe: Attachment['snapshot'] = async (): Promise<Snapshot> => snapshot
  let denied = false
  type Host = Parameters<typeof sessions>[0]
  const service = sessions({
    cwd: '/repo',
    user: 'opencode',
    stop: stop.signal,
    notices: {
      watch: (): number => effects.push('watch'),
      unwatch: (): number => effects.push('unwatch'),
      status: (): { mode: 'stale'; seq: number } => ({ mode: 'stale', seq: 3 }),
    },
    async authorize(_id: string, verb: string, scope?: string): Promise<void> {
      if (denied) throw Error('private denial')
      if (verb === 'snapshot' && !scope) effects.push('authorized')
    },
    get: async (key: string): Promise<unknown> => store.get(key),
    async set(key: string, value: Parameters<Host['set']>[1]): Promise<void> {
      effects.push('write')
      store.set(key, value)
    },
    async record(): Promise<void> {
      effects.push('record')
    },
    async attach(): Promise<Attachment> {
      effects.push('attach')
      connection = new AbortController()
      return {
        host: 'localhost:1234',
        binding: 'private',
        signal: connection.signal,
        close: (): void => connection.abort(),
        async snapshot(signal?: AbortSignal): Promise<Snapshot> {
          effects.push('snapshot')
          return probe(signal)
        },
        async command(method: string): ReturnType<Attachment['command']> {
          effects.push(method)
          return { text: 'private', error: false, data: null, confirm: assert.fail }
        },
        call: (): never => assert.fail('unexpected tool call'),
        pending: (): never => assert.fail('unexpected notice check'),
      }
    },
  })
  const check = (): ReturnType<typeof service.diagnostic> => service.diagnostic(sessionID, stop.signal)
  assert.deepEqual(await check(), { ...offline, delivery: 'stale' })
  assert.deepEqual(effects, ['authorized'])
  const token = randomUUID()
  const connect = (): ReturnType<typeof service.run> =>
    service.run({ sessionID, verb: 'connect' }, stop.signal, token)
  await connect()
  await service.run({ sessionID, verb: 'wake', message: 'on' }, stop.signal, token)
  effects.length = 0
  const active = { bound: true, fresh: true, wake: true, delivery: 'stale' }
  assert.deepEqual(await check(), active)
  denied = true
  await assert.rejects(check(), /^Error: Diagnostic unavailable$/)
  denied = false
  probe = async (): Promise<Snapshot> => {
    throw Error('private failure')
  }
  assert.deepEqual(await check(), { ...active, fresh: false })
  assert.deepEqual(effects, ['authorized', 'snapshot', 'authorized', 'snapshot'])
  const deadline = new AbortController()
  const timeout = t.mock.method(AbortSignal, 'timeout', (): AbortSignal => deadline.signal)
  let finish!: (value: Snapshot) => void
  probe = async (): Promise<Snapshot> => {
    deadline.abort()
    return new Promise<Snapshot>((resolve: (value: Snapshot) => void): void => {
      finish = resolve
    })
  }
  assert.deepEqual(await check(), { ...active, fresh: false })
  assert.deepEqual(timeout.mock.calls[0]?.arguments, [2000])
  finish(snapshot)
  timeout.mock.restore()
  probe = async (): Promise<Snapshot> => {
    connection.abort()
    return snapshot
  }
  assert.deepEqual(await check(), { ...active, bound: false, fresh: false })
  effects.length = 0
  assert.deepEqual(await check(), { ...active, bound: false, fresh: false })
  assert.deepEqual(effects, ['authorized'])
  stop.abort()
})

void test('registered diagnostic verifies checkout and rejects interactive snapshot permission', async (t: TestContext): Promise<void> => {
  const directory = await mkdtemp(join(tmpdir(), 'biff-diagnostic-'))
  t.after(async (): Promise<void> => rm(directory, { recursive: true, force: true }))
  const folder = join(directory, '.punt-labs', 'biff')
  await mkdir(folder, { recursive: true })
  await writeFile(join(folder, 'enabled'), '')
  const session = { id: sessionID, time: {}, location: { directory }, projectID: 'repo' }
  type Evaluation = { action: string; resources: string[]; effect: string }
  type Methods = {
    diagnostic(input: { sessionID: string }, context: { signal: AbortSignal }): Promise<unknown>
  }
  let evaluate!: (event: Evaluation) => void
  let methods!: Methods
  let effect = 'allow'
  const permissions: Evaluation[] = []
  const ctx = {
    location: { directory, project: { directory, id: 'repo' } },
    tool: { hook: t.mock.fn() },
    session: {
      hook: t.mock.fn(),
      get: (): typeof session => session,
      list: (): { data: never[]; cursor: object } => ({ data: [], cursor: {} }),
    },
    event: { subscribe: (): never[] => [] },
    mcp: { transform: t.mock.fn() },
    permission: {
      hook(_name: string, handler: typeof evaluate): void {
        evaluate = handler
      },
      assert({ action, resources }: Evaluation): void {
        const event = { action, resources, effect }
        evaluate(event)
        permissions.push(event)
        if (event.effect !== 'allow') throw Error('private denial')
      },
    },
    rpc: {
      register(_schema: unknown, handlers: Methods): void {
        methods = handlers
      },
    },
  }
  const dispose = await plugin.setup(ctx as unknown as Parameters<typeof plugin.setup>[0])
  assert.ok(dispose)
  t.after(dispose)
  const check = (): Promise<unknown> =>
    methods.diagnostic({ sessionID }, { signal: new AbortController().signal })
  assert.deepEqual(await check(), offline)
  assert.deepEqual(permissions[0], { action: 'biff', resources: ['snapshot', 'status'], effect: 'allow' })
  effect = 'ask'
  await assert.rejects(check(), /^Error: Diagnostic unavailable$/)
  assert.equal(permissions[1]?.effect, 'deny')
  effect = 'allow'
  session.id = 'ses_other'
  await assert.rejects(check(), /^Error: Diagnostic unavailable$/)
  session.id = sessionID
  session.time = { archived: 0 }
  await assert.rejects(check(), /^Error: Diagnostic unavailable$/)
  session.time = {}
  session.location.directory = '/other'
  await assert.rejects(check(), /^Error: Diagnostic unavailable$/)
  session.location.directory = directory
  await writeFile(join(folder, 'opt-out'), '')
  await assert.rejects(check(), /^Error: Diagnostic unavailable$/)
  assert.equal(permissions.length, 2)
})
