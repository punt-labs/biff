import assert from 'node:assert/strict'
import { required } from './required.ts'
import test from 'node:test'
import { randomUUID } from 'node:crypto'
import { z } from 'zod'
import { sessions } from '../src/sessions.ts'
import { request, type Action } from '../src/mail.ts'
import type { Attachment, Identity, Snapshot, ToolResult } from '../src/daemon.ts'

type SessionHost = Parameters<typeof sessions>[0]
type Fixture = {
  store: Map<string, unknown>
  host: SessionHost
  run(action: Action, token?: string): ReturnType<ReturnType<typeof sessions>['run']>
  key: string
  state: {
    fail: boolean
    removal: boolean
    confirmed: number
    failEnd: boolean
    failMesg?: 'throw' | 'reject'
    closed: number
    failAck: boolean
  }
  attached: Identity[]
  commands: [string, object][]
  service: ReturnType<typeof sessions>
}

function fixture(): Fixture {
  const store = new Map<string, unknown>()
  const commands: [string, object][] = []
  const attached: Identity[] = []
  const state: Fixture['state'] = {
    fail: false,
    removal: false,
    confirmed: 0,
    failEnd: false,
    closed: 0,
    failAck: false,
  }
  const stop = new AbortController()
  const host: Parameters<typeof sessions>[0] = {
    cwd: '/repo',
    user: 'opencode',
    stop: stop.signal,
    notices: {
      watch(): void {
        /* Mail commands use a fixed push status without a socket. */
      },
      unwatch(): void {
        /* No socket to release. */
      },
      status: () => ({ mode: 'push', seq: 1 }),
    },
    async authorize(id: string): Promise<void> {
      if (id === 'blocked') throw Error('denied')
    },
    get: async (id: string) => store.get(id),
    async set(id: string, record: Parameters<SessionHost['set']>[1]): Promise<void> {
      if (record) store.set(id, record)
      else if (state.removal) throw Error('storage offline')
      else store.delete(id)
    },
    async attach(identity: Identity): Promise<Attachment> {
      attached.push(identity)
      if (state.fail) throw Error('connection lost')
      const cancel = new AbortController()
      return {
        signal: cancel.signal,
        close: () => {
          state.closed++
          cancel.abort()
        },
        host: '127.0.0.1:8424',
        binding: 'local',
        async snapshot(): Promise<Snapshot> {
          return {
            address: 'opencode:tty1',
            unread: 1,
            enabled: true,
            wall: false,
            talk: false,
            manager: 'kai',
          }
        },
        async call(): Promise<ToolResult> {
          return { content: [] }
        },
        async pending(): Promise<string> {
          return 'first'
        },
        async command(method: string, params: object = {}): ReturnType<Attachment['command']> {
          commands.push([method, params])
          if (method === 'mesg' && state.failMesg === 'throw') throw Error('lost reply')
          if (state.failEnd && method === 'end') throw Error('failed end')
          if (method === 'write') throw Error('private text')
          return {
            error: method === 'mesg' && state.failMesg === 'reject',
            text: method === 'talk_read' ? '\n  \x1b[31mresult\x1b[0m\x07  \n' : '\x1b[31mresult\x1b[0m\x07',
            data: method === 'read' ? [{ id: identity.id }] : null,
            ...(method === 'talk_read' ? { batch_id: identity.id } : {}),
            confirm: async () => {
              state.confirmed++
              if (state.failAck) throw Error('private detail')
            },
          }
        },
      }
    },
  }
  const service = sessions(host)
  const key = randomUUID()
  const run = (action: Action, token: string = key) => service.run(action, stop.signal, token)
  return { store, host, run, key, state, attached, commands, service }
}

const connect = { sessionID: 'a', verb: 'connect' } as const

void test('mailbox status omits background transport details and timestamps', async (): Promise<void> => {
  const { host, run } = fixture()
  await run(connect)
  host.notices.status = () => ({ mode: 'stale', seq: 1, lastSuccess: 123456, nextAttempt: 789000 })
  const reply = await run({ ...connect, verb: 'status' })
  assert.equal(reply.text, 'result\nautomatic wake: off')
})
const snapshot = z.object({ wake: z.boolean() })
void test('Talk holds a stable batch across interruption and rechecks Talk permission separately from mail', async () => {
  const { run, host, commands, state, service, key } = fixture()
  await run(connect)
  host.record = async (): Promise<void> => {
    /* History accepted the result. */
  }
  const talk = { ...connect, verb: 'talk_read' } as const
  const page = await run(talk)
  assert.equal(page.text, '\n  result  \n')
  const first = required(page.display)
  assert.deepEqual(commands.at(-1), ['talk_read', { hold: true }])
  const retry = required((await run(talk)).display)
  const mail = required((await run({ ...connect, verb: 'read' })).display)
  assert.equal(first.messageID, retry.messageID)
  assert.notEqual(mail.messageID, retry.messageID)
  assert.notEqual(first.receipt, retry.receipt)
  assert.equal(state.confirmed, 0)
  const checked: string[] = []
  host.authorize = async (_: string, verb: string): Promise<void> => {
    checked.push(verb)
  }
  assert.equal(await service.displayed('a', key, first.receipt, host.stop), true)
  assert.equal(await service.displayed('a', key, first.receipt, host.stop), false)
  assert.equal(await service.displayed('a', key, retry.receipt, host.stop), false)
  assert.equal(await service.displayed('a', key, mail.receipt, host.stop), true)
  assert.deepEqual(checked, ['talk_read', 'read'])
  assert.equal(state.confirmed, 2)
})
void test('a failed Talk receipt leaves another displayed copy eligible to confirm', async () => {
  const { run, host, state, service, key } = fixture()
  await run(connect)
  host.record = async (): Promise<void> => {
    /* Both views accepted the batch. */
  }
  const talk = { ...connect, verb: 'talk_read' } as const
  const first = required((await run(talk)).display)
  const second = required((await run(talk)).display)
  state.failAck = true
  assert.equal(await service.displayed('a', key, first.receipt, host.stop), false)
  state.failAck = false
  assert.equal(await service.displayed('a', key, second.receipt, host.stop), true)
  assert.equal(await service.displayed('a', key, first.receipt, host.stop), false)
  assert.equal(state.confirmed, 2)
})

void test('saving history alone does not acknowledge a read before terminal confirmation', async () => {
  const { run, host, state, service, key } = fixture()
  await run(connect)
  host.record = async (): Promise<void> => {
    /* History saved; no terminal reply yet. */
  }
  const { receipt } = required((await run({ ...connect, verb: 'read' })).display)
  assert.equal(await service.displayed('a', randomUUID(), receipt, host.stop), false)
  assert.equal(await service.displayed('b', key, receipt, host.stop), false)
  assert.equal(await service.displayed('a', key, randomUUID(), host.stop), false)
  assert.equal(state.confirmed, 0)
  assert.equal(await service.displayed('a', key, receipt, host.stop), true)
  assert.equal(await service.displayed('a', key, receipt, host.stop), false)
  assert.equal(state.confirmed, 1)
})
void test('replaced, revoked and retired reads never confirm a pending batch', async () => {
  const { run, host, state, service, key } = fixture()
  await run(connect)
  host.record = async (): Promise<void> => {
    /* Session history is available. */
  }
  const read = async (): Promise<string> =>
    required((await run({ ...connect, verb: 'read' })).display).receipt
  const first = await read()
  const second = await read()
  assert.equal(await service.displayed('a', key, first, host.stop), false)
  host.authorize = async (): Promise<void> => {
    throw Error('denied')
  }
  assert.equal(await service.displayed('a', key, second, host.stop), false)
  await service.remove('a')
  assert.equal(await service.displayed('a', key, second, host.stop), false)
  assert.equal(state.confirmed, 0)
})
void test('retiring a session while saving a read withholds the acknowledgement and private reply', async () => {
  const { run, host, service, state } = fixture()
  await run(connect)
  let retired: Promise<void> | undefined
  host.record = async (): Promise<void> => {
    retired = service.remove(connect.sessionID)
  }
  const reply = await run({ ...connect, verb: 'read' })
  assert.ok(retired)
  await retired
  assert.equal(state.confirmed, 0)
  assert.doesNotMatch(reply.text, /result/)
})

void test('retirement cancels queued reads and does not affect another mailbox', async () => {
  const { run, host, service, commands, state, key } = fixture()
  await run(connect)
  await run({ ...connect, sessionID: 'b' })
  let retired: Promise<void> | undefined
  host.record = async (action: Action): Promise<void> => {
    if (action.sessionID === 'a') retired = service.remove('a')
  }
  const [first, queued, other] = await Promise.all([
    run({ ...connect, verb: 'read' }),
    run({ ...connect, verb: 'read' }),
    run({ sessionID: 'b', verb: 'read' }),
  ])
  await retired
  assert.match(first.text, /interrupted/)
  assert.match(queued.text, /interrupted/)
  assert.equal(other.text, 'result')
  assert.equal(await service.displayed('b', key, required(other.display).receipt, host.stop), true)
  assert.equal(state.confirmed, 1)
  assert.equal(commands.filter(([method]: [string, object]) => method === 'read').length, 2)
})

void test('disconnect cancels the history write without returning private text', async () => {
  const { run, host, service, key, state } = fixture()
  await run(connect)
  for (const verb of ['inbox', 'read', 'talk_read'] as const) {
    const caller = new AbortController()
    let cancelled = false
    host.record = async (
      _action: Action,
      _text: string,
      _columns?: number,
      _id?: string,
      signal?: AbortSignal,
    ): Promise<void> => {
      caller.abort()
      cancelled = signal?.aborted === true
      signal?.throwIfAborted()
    }
    const reply = await service.run({ ...connect, verb }, caller.signal, key)
    assert.equal(cancelled, true)
    assert.match(reply.text, /interrupted/)
    assert.doesNotMatch(reply.text, /result/)
    assert.equal(state.confirmed, 0)
  }
})

void test('cancellation before dispatch never creates an entry for an unexecuted command', async () => {
  const { run, host, service, key, commands } = fixture()
  await run(connect)
  const recorded: string[] = []
  host.record = async (_: Action, text: string) => {
    recorded.push(text)
  }
  const stop = new AbortController()
  host.authorize = async () => {
    stop.abort()
  }
  await service.run({ ...connect, verb: 'read' }, stop.signal, key)
  assert.deepEqual(recorded, [])
  assert.deepEqual(
    commands.map(([name]: [string, object]) => name),
    ['status'],
  )
})

void test('retrying an unconfirmed read uses the same session message ID for the same batch', async () => {
  const { run, host, state } = fixture()
  await run(connect)
  state.failAck = true
  const ids: (string | undefined)[] = []
  host.record = async (_: Action, text: string, _width: number | undefined, id: string | undefined) => {
    if (text === 'result') ids.push(id)
  }
  await run({ ...connect, verb: 'read' })
  await run({ ...connect, verb: 'read' })
  assert.ok(ids[0]?.startsWith('msg_'))
  assert.equal(ids[0], ids[1])
})
void test('failed session persistence leaves the batch unread and never retries the operation', async () => {
  const { run, host, state, commands } = fixture()
  await run(connect)
  host.record = async () => {
    throw Error('unavailable')
  }
  const reply = await run({ ...connect, verb: 'read' })
  assert.match(reply.text, /result.*could not save/s)
  assert.equal(state.confirmed, 0)
  assert.equal(commands.filter(([method]: [string, object]) => method === 'read').length, 1)
})

void test('an unpaired caller, failed pairing and passive snapshots cannot add history', async () => {
  const { run, host, store } = fixture()
  const recorded: string[] = []
  host.record = async (_: Action, text: string) => {
    recorded.push(text)
  }
  store.set('a', { id: randomUUID(), run: randomUUID(), user: 'opencode' })
  const authorize = host.authorize
  host.authorize = async () => {
    throw Error('refused')
  }
  await run(connect)
  assert.deepEqual(recorded, [])
  host.authorize = authorize
  await run(connect)
  await run({ ...connect, verb: 'snapshot' })
  await run({ ...connect, verb: 'who' }, randomUUID())
  assert.deepEqual(recorded, ['result'])
})
void test('wake toggles immediately and resumes only for the original owner after retirement', async () => {
  const { run, service, commands } = fixture()
  await run(connect)
  const toggle = { ...connect, verb: 'wake' } as const
  assert.equal(snapshot.parse(JSON.parse((await run({ ...connect, verb: 'snapshot' })).text)).wake, false)
  assert.match((await run(toggle, randomUUID())).text, /denied/)
  assert.match((await run(toggle)).text, /Automatic wake on.*model turns/s)
  assert.equal(snapshot.parse(JSON.parse((await run({ ...connect, verb: 'snapshot' })).text)).wake, true)
  assert.equal((await run(toggle)).text, 'Automatic wake off.')
  assert.equal(
    commands.some(([name]: [string, object]) => name === 'wake'),
    false,
  )
  await run(toggle)
  await service.remove('a')
  assert.equal(service.consent('a', 'retired'), undefined)
  await run(connect)
  assert.equal(snapshot.parse(JSON.parse((await run({ ...connect, verb: 'snapshot' })).text)).wake, true)
})
void test('revoking wake permission blocks dispatch but cannot prevent switching off', async () => {
  const { run, host, service, attached } = fixture()
  await run(connect)
  const toggle = { ...connect, verb: 'wake' } as const
  await run(toggle)
  const check = () => service.eligible('a', required(attached[0]).id, host.stop, 'mail', 1)
  assert.equal(await check(), 'first')
  host.authorize = async () => {
    throw Error('revoked')
  }
  assert.equal(await check(), undefined)
  assert.equal((await run(toggle)).text, 'Automatic wake off.')
})
void test('wake cannot be enabled if background permission checks would fail', async () => {
  const { run, host } = fixture()
  await run(connect)
  host.authorize = async (_: string, verb: string) => {
    if (verb === 'snapshot') throw Error('no background access')
  }
  assert.match((await run({ ...connect, verb: 'wake' })).text, /denied/i)
})
void test('a failed acknowledgement displays the batch with a warning without rereading', async () => {
  const { state, run, commands, host, service, key } = fixture()
  await run(connect)
  state.failAck = true
  const recorded: string[] = []
  host.record = async (_: Action, text: string) => {
    recorded.push(text)
  }
  const { text, display } = await run({ ...connect, verb: 'read' })
  assert.equal(await service.displayed('a', key, required(display).receipt, host.stop), false)
  assert.deepEqual(recorded, ['result'])
  assert.match(text, /result/)
  assert.doesNotMatch(text, /private detail/)
  assert.equal(commands.filter(([verb]: [string, object]) => verb === 'read').length, 1)
})
void test('knowing another session ID never authorizes its mailbox', async () => {
  const { run, commands } = fixture()
  await run(connect)
  for (const verb of ['connect', 'read', 'snapshot', 'detach'] as const) {
    assert.match((await run({ sessionID: 'a', verb }, randomUUID())).text, /denied/i)
  }
  assert.equal(commands.length, 1)
})

void test('two sessions have distinct daemon identities and simultaneous connects are idempotent', async () => {
  const { run, attached } = fixture()
  await Promise.all(['a', 'b', 'a'].map((sessionID: string) => run({ sessionID, verb: 'connect' })))
  assert.equal(attached.length, 2)
  assert.notEqual(required(attached[0]).id, required(attached[1]).id)
  assert.deepEqual(await run({ sessionID: 'a', verb: 'who' }), { text: 'result' })
})

void test('no default mailbox, no command on denied permission or forged identity', async () => {
  const { run, attached } = fixture()
  assert.match((await run({ sessionID: 'blocked', verb: 'connect' })).text, /denied/i)
  assert.match((await run({ sessionID: 'b', verb: 'read' })).text, /connect/i)
  assert.equal(request.safeParse({ sessionID: 'b', verb: 'who', user: 'bob' }).success, false)
  assert.equal(
    request.safeParse({ sessionID: 'b', verb: 'write', to: '--help', message: 'x' }).success,
    false,
  )
  assert.equal(attached.length, 0)
})

void test('literal writes never retry or leak errors', async () => {
  const { run, commands } = fixture()
  await run(connect)
  const message = '--help $(echo unsafe)'
  const result = await run({ sessionID: 'a', verb: 'write', to: 'kai:tty2', message })
  assert.deepEqual(commands.slice(1), [['write', { to: 'kai:tty2', message }]])
  assert.match(result.text, /Delivery unknown/)
  assert.doesNotMatch(result.text, /private/)
})

void test('a failed attachment retries with the same identity and run', async () => {
  const { run, state, attached } = fixture()
  state.fail = true
  await run(connect)
  state.fail = false
  await run(connect)
  assert.equal(attached.length, 2)
  assert.deepEqual(attached[1], attached[0])
})

void test('reloading never reopens a session from a passive snapshot', async () => {
  const { run, attached, key, host } = fixture()
  await run(connect)
  const next = sessions(host)
  await next.run({ ...connect, verb: 'snapshot' }, host.stop, key)
  assert.equal(attached.length, 1)
  await next.run(connect, host.stop, key)
  assert.deepEqual(attached[1], attached[0])
})

void test('startup restores only paired opt-ins through the authorized subscription without a terminal', async (): Promise<void> => {
  const { host, service, key, attached, commands, store } = fixture()
  const profile = randomUUID()
  let enabled = false
  host.preference = async (_: string, value?: boolean): Promise<boolean> => (enabled = value ?? enabled)
  await service.run(connect, host.stop, key, undefined, profile)
  await service.run({ ...connect, verb: 'wake', message: 'on' }, host.stop, key)
  const original = required(attached[0])
  const watched: string[] = []
  host.notices.watch = (id: string, generation: string): void => {
    watched.push(`${id}:${generation}`)
  }
  const next = sessions(host)
  await next.restore('missing')
  enabled = false
  await next.restore('a')
  enabled = true
  const settings = store.get('preferences:a')
  store.set('preferences:a', { owner: 'other', wake: true })
  await next.restore('a')
  store.set('preferences:a', settings)
  const authorize = host.authorize
  host.authorize = async (): Promise<void> => {
    throw Error('checkout disabled')
  }
  await assert.rejects(next.restore('a'), /checkout disabled/)
  host.authorize = authorize
  assert.deepEqual(watched, [])
  await Promise.all([next.restore('a'), next.restore('a')])
  assert.deepEqual(watched, [`a:${original.id}`])
  host.authorize = async (): Promise<void> => {
    throw Error('access denied')
  }
  await assert.rejects(next.connection('a', original.id, host.stop), /access denied/)
  assert.equal(attached.length, 1)
  host.authorize = authorize
  await next.connection('a', original.id, host.stop)
  assert.deepEqual(attached[1], original)
  assert.ok(next.consent('a', original.id))
  assert.deepEqual(commands, [['status', {}]])
  await next.run({ ...connect, verb: 'detach' }, host.stop, key, undefined, profile)
  watched.length = 0
  await sessions(host).restore('a')
  assert.deepEqual(watched, [])
})

void test('returning a conversation to its checkout does not count as explicit disconnect', async (): Promise<void> => {
  const { host, key, service, attached } = fixture()
  const profile = randomUUID()
  let enabled = false
  host.preference = async (_: string, value?: boolean): Promise<boolean> => (enabled = value ?? enabled)
  await service.run(connect, host.stop, key, undefined, profile)
  await service.remove('a')
  const reply = await service.run({ ...connect, verb: 'snapshot' }, host.stop, key, undefined, profile)
  assert.match(reply.text, /opencode:tty1/)
  assert.notEqual(required(attached[0]).id, required(attached[1]).id)
})

void test('checkout opt-in restores an owned session and gives a new session a distinct mailbox', async (): Promise<void> => {
  const { host, attached, key, service, store } = fixture()
  const profile = randomUUID()
  const preferences = new Set<string>()
  const config = {
    ...host,
    async preference(id: string, value?: boolean): Promise<boolean> {
      if (value === true) preferences.add(id)
      if (value === false) preferences.delete(id)
      return preferences.has(id)
    },
  }
  const first = sessions(config)
  await first.run(connect, host.stop, key, undefined, profile)
  await first.run({ ...connect, verb: 'wake' }, host.stop, key)
  const next = sessions(config)
  const passive = (
    sessionID: string,
    token: string,
    client: string = profile,
  ): ReturnType<typeof service.run> =>
    next.run({ sessionID, verb: 'snapshot' }, host.stop, token, undefined, client)
  assert.match((await passive('a', randomUUID())).text, /denied/)
  await passive('a', key, randomUUID())
  await passive('blocked', randomUUID())
  assert.equal(attached.length, 1)
  assert.equal(snapshot.parse(JSON.parse((await passive('a', key)).text)).wake, true)
  assert.deepEqual(attached[1], attached[0])
  const other = randomUUID()
  assert.equal(snapshot.parse(JSON.parse((await passive('b', other)).text)).wake, false)
  assert.equal(attached.length, 3)
  assert.notEqual(required(attached[2]).id, required(attached[0]).id)
  await service.call('agent', 'who', {}, host.stop)
  const existing = store.get('agent')
  const permissions: string[] = []
  config.authorize = async (_: string, verb: string): Promise<void> => {
    permissions.push(verb)
  }
  assert.match((await passive('agent', randomUUID())).text, /connect/)
  assert.deepEqual(permissions, [])
  assert.deepEqual(store.get('agent'), existing)
  await next.run({ sessionID: 'b', verb: 'detach' }, host.stop, other, undefined, profile)
  assert.match((await passive('c', randomUUID())).text, /connect/)
  assert.equal(store.has('c'), false)
})

void test('an older paired session migrates without granting access to another terminal', async (): Promise<void> => {
  const { run, host, attached, key } = fixture()
  await run(connect)
  const profile = randomUUID()
  let enabled = false
  host.preference = async (_: string, value?: boolean): Promise<boolean> => (enabled = value ?? enabled)
  const server = sessions(host)
  const preview = (token: string): ReturnType<typeof run> =>
    server.run({ ...connect, verb: 'snapshot' }, host.stop, token, undefined, profile)
  assert.match((await preview(randomUUID())).text, /denied/)
  assert.equal(enabled, false)
  assert.equal(snapshot.parse(JSON.parse((await preview(key)).text)).wake, false)
  assert.equal(enabled, true)
  assert.deepEqual(attached[0], attached[1])
})

void test('offline wake on replaces a prior mute on reconnect', async (): Promise<void> => {
  const { run, service, attached } = fixture()
  await run(connect)
  await run({ ...connect, verb: 'wake', message: 'off' })
  await run({ ...connect, verb: 'detach' })
  assert.match((await run({ ...connect, verb: 'wake', message: 'on' })).text, /Paused/)
  await run(connect)
  assert.ok(service.consent('a', required(attached.at(-1)).id))
})

void test('offline wake warns about failed storage without reconnecting', async (): Promise<void> => {
  const { run, host, attached } = fixture()
  await run(connect)
  await run({ ...connect, verb: 'detach' })
  host.set = async (): Promise<void> => {
    throw Error('disk full')
  }
  assert.match((await run({ ...connect, verb: 'wake', message: 'off' })).text, /wake off.*retrying.*restart/i)
  assert.equal(attached.length, 1)
})

void test('a disconnected mailbox stays disconnected for agent calls and remembers offline notification changes', async (): Promise<void> => {
  const { run, host, state, key, attached, commands } = fixture()
  await run(connect)
  state.failEnd = true
  await run({ ...connect, verb: 'detach' })
  const server = sessions(host)
  await assert.rejects(server.call('a', 'who', {}, host.stop), /disconnected/)
  assert.match((await server.run({ ...connect, verb: 'snapshot' }, host.stop, key)).text, /disconnected/)
  assert.match(
    (await server.run({ ...connect, verb: 'mesg', message: 'n' }, host.stop, key)).text,
    /Notifications off/,
  )
  assert.equal(attached.length, 1)
  await server.run(connect, host.stop, key)
  assert.deepEqual(commands.slice(-2), [
    ['mesg', { value: 'n' }],
    ['status', {}],
  ])
})

void test('denying background notification restoration leaves the mailbox usable and retries separately', async (t: import('node:test').TestContext): Promise<void> => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { run, host, key, commands } = fixture()
  await run(connect)
  await run({ ...connect, verb: 'mesg', message: 'n' })
  const server = sessions(host)
  host.authorize = async (_id: string, verb: string): Promise<void> => {
    if (verb === 'snapshot') throw Error('permission')
  }
  const result = await server.run(connect, host.stop, key)
  assert.match(result.text, /result/)
  assert.match(result.text, /notification.*retry/i)
  assert.equal((await server.run({ ...connect, verb: 'who' }, host.stop, key)).text, 'result')
  host.authorize = async (): Promise<void> => {
    /* Restored. */
  }
  t.mock.timers.tick(500)
  await new Promise<void>((resolve: () => void): void => {
    setImmediate(resolve)
  })
  assert.deepEqual(commands.at(-1), ['mesg', { value: 'n' }])
})

void test('a failed notification command retries on the same attachment', async (t: import('node:test').TestContext): Promise<void> => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  for (const failure of ['throw', 'reject'] as const) {
    const { run, commands, state, attached } = fixture()
    await run(connect)
    state.failMesg = failure
    const reply = await run({ ...connect, verb: 'mesg', message: 'n' })
    delete state.failMesg
    t.mock.timers.tick(500)
    await run({ ...connect, verb: 'who' })
    assert.deepEqual(commands.slice(1), [
      ['mesg', { value: 'n' }],
      ['mesg', { value: 'n' }],
      ['who', {}],
    ])
    assert.match(reply.text, /retrying/i)
    assert.equal(attached.length, 1)
  }
})

void test('a tool notification change replaces the terminal setting on reconnect', async (): Promise<void> => {
  const { host, run, service, key, commands } = fixture()
  await run(connect)
  await run({ ...connect, verb: 'mesg', message: 'n' })
  await service.call('a', 'mesg', { enabled: true }, host.stop)
  await sessions(host).run(connect, host.stop, key)
  assert.deepEqual(commands.at(-2), ['mesg', { value: 'y' }])
})

void test('wake off cancels immediately and retries a failed save until it sticks', async (t: import('node:test').TestContext): Promise<void> => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { host, run, service, key, attached } = fixture()
  await run(connect)
  await run({ ...connect, verb: 'wake', message: 'on' })
  const save = host.set
  let attempts = 0
  host.set = async (id: string, value: Parameters<SessionHost['set']>[1]): Promise<void> => {
    if (++attempts < 3) throw Error('disk full')
    await save(id, value)
  }
  const result = await run({ ...connect, verb: 'wake', message: 'off' })
  assert.match(result.text, /retrying/i)
  assert.equal(service.consent('a', required(attached[0]).id), undefined)
  for (const delay of [500, 1000]) {
    t.mock.timers.tick(delay)
    await new Promise<void>((resolve: () => void): void => {
      setImmediate(resolve)
    })
  }
  assert.equal(attempts, 3)
  const restarted = sessions(host)
  await restarted.run(connect, host.stop, key)
  assert.equal(restarted.consent('a', required(attached[0]).id), undefined)
})

void test('a preference write failure cannot leave wake and retries active after detach', async (): Promise<void> => {
  const { service, run, host, key, attached } = fixture()
  await run(connect)
  await run({ ...connect, verb: 'wake' })
  host.preference = async (): Promise<never> => {
    throw Error('settings offline')
  }
  const reply = await service.run({ ...connect, verb: 'detach' }, host.stop, key, undefined, randomUUID())
  assert.match(reply.text, /retry/i)
  assert.equal(service.consent('a', required(attached[0]).id), undefined)
  assert.equal(service.current('a', required(attached[0]).id), false)
})

void test('cold start arms one retry watcher, rechecks access and stops on detach', async (): Promise<void> => {
  const { host, run, state, attached, service } = fixture()
  const watches = new Map<string, string>()
  host.notices.watch = (id: string, generation: string): void => {
    watches.set(id, generation)
  }
  host.notices.unwatch = (id: string): void => {
    watches.delete(id)
  }
  state.fail = true
  await run(connect)
  assert.equal(watches.get('a'), required(attached[0]).id)
  state.fail = false
  const authorize = host.authorize
  host.authorize = async (): Promise<void> => {
    throw Error('permission revoked')
  }
  await assert.rejects(service.connection('a', required(attached[0]).id, host.stop))
  assert.equal(attached.length, 1)
  host.authorize = authorize
  await service.connection('a', required(attached[0]).id, host.stop)
  assert.deepEqual(attached[1], attached[0])
  await run({ ...connect, verb: 'detach' })
  assert.equal(watches.size, 0)
  await assert.rejects(service.connection('a', required(attached[0]).id, host.stop))
})

void test('losing a connect reply preserves an authorized opt-in without keeping the cancelled handshake', async (): Promise<void> => {
  const { host, key } = fixture()
  const cancel = new AbortController()
  let writes = 0,
    watchers = 0
  host.attach = async (): Promise<never> => {
    cancel.abort()
    throw Error('unreachable')
  }
  host.preference = async (): Promise<boolean> => {
    writes++
    return true
  }
  host.notices.watch = (): void => {
    watchers++
  }
  await sessions(host).run(connect, cancel.signal, key, undefined, randomUUID())
  assert.deepEqual([writes, watchers], [1, 0])
})

void test('wake on and off survive server reload, daemon loss and an explicit reconnect', async (): Promise<void> => {
  const { host, key, service, state } = fixture()
  const profile = randomUUID()
  let connected = false
  host.preference = async (_: string, value?: boolean): Promise<boolean> => (connected = value ?? connected)
  const call = (
    server: ReturnType<typeof sessions>,
    verb: 'connect' | 'detach' | 'snapshot' | 'wake',
    message?: 'on' | 'off',
  ): ReturnType<typeof service.run> =>
    server.run(
      request.parse({ ...connect, verb, ...(message ? { message } : {}) }),
      host.stop,
      key,
      undefined,
      profile,
    )
  await call(service, 'connect')
  assert.match((await call(service, 'wake', 'on')).text, /Automatic wake on/)
  assert.match((await call(service, 'wake', 'on')).text, /Automatic wake on/)
  state.fail = true
  const second = sessions(host)
  assert.match((await call(second, 'snapshot')).text, /Reconnecting/)
  assert.equal((await call(second, 'wake', 'off')).text, 'Automatic wake off.')
  assert.equal((await call(second, 'wake', 'off')).text, 'Automatic wake off.')
  state.fail = false
  const third = sessions(host)
  assert.equal(snapshot.parse(JSON.parse((await call(third, 'snapshot')).text)).wake, false)
  await call(third, 'wake', 'on')
  await call(third, 'detach')
  assert.equal(connected, false)
  const fourth = sessions(host)
  assert.match((await call(fourth, 'snapshot')).text, /connect/)
  await call(fourth, 'connect')
  assert.equal(snapshot.parse(JSON.parse((await call(fourth, 'snapshot')).text)).wake, true)
})

void test('a cancelled retry closes the late socket without starting another watcher', async (): Promise<void> => {
  const { host, service, run, state, attached } = fixture()
  const cancel = new AbortController()
  let watches = 0
  host.notices.watch = (): void => {
    watches++
  }
  state.fail = true
  await run(connect)
  state.fail = false
  const attach = required(host.attach)
  host.attach = async (...args: Parameters<typeof attach>): ReturnType<typeof attach> => {
    cancel.abort()
    return attach(...args)
  }
  await assert.rejects(service.connection('a', required(attached[0]).id, cancel.signal))
  assert.deepEqual([watches, state.closed], [1, 1])
})

void test('an authorized detach interrupts a stalled retry handshake', async (): Promise<void> => {
  const { host, service, run, state, attached } = fixture()
  state.fail = true
  await run(connect)
  state.fail = false
  const attach = required(host.attach)
  let started: () => void = () => assert.fail('Missing handshake resolver')
  const entered = new Promise<void>((resolve: () => void): void => {
    started = resolve
  })
  let fail: (error: Error) => void = () => assert.fail('Missing handshake rejection')
  const stalled = new Promise<never>((_: unknown, reject: (error: Error) => void): void => {
    fail = reject
  })
  host.attach = async (
    identity: Identity,
    signal: AbortSignal,
    ends?: boolean,
  ): ReturnType<typeof attach> => {
    if (ends) return attach(identity, signal, true)
    started()
    signal.addEventListener('abort', (): void => fail(Error('cancelled')), { once: true })
    return stalled
  }
  const retry = assert.rejects(service.connection('a', required(attached[0]).id, host.stop))
  await entered
  const authorize = host.authorize
  host.authorize = async (): Promise<void> => {
    throw Error('denied')
  }
  assert.match((await run({ ...connect, verb: 'detach' })).text, /denied/)
  assert.equal(service.current('a', required(attached[0]).id), true)
  host.authorize = authorize
  const detach = run({ ...connect, verb: 'detach' })
  await new Promise<void>((resolve: () => void): void => {
    setImmediate(resolve)
  })
  try {
    assert.equal(service.current('a', required(attached[0]).id), false)
  } finally {
    fail(Error('timeout'))
    await retry
    await detach
  }
})

void test('detach before the first preview clears only the profile preference', async (): Promise<void> => {
  const { host, key, service, store, attached } = fixture()
  let enabled = true
  host.preference = async (_: string, value?: boolean): Promise<boolean> => {
    enabled = value ?? enabled
    return enabled
  }
  const profile = randomUUID()
  for (const id of ['fresh', 'agent']) {
    if (id === 'agent') await service.call(id, 'who', {}, host.stop)
    enabled = true
    const prior = store.get(id)
    const count = attached.length
    await service.run({ sessionID: id, verb: 'detach' }, host.stop, key, undefined, profile)
    assert.equal(enabled, false)
    assert.equal(store.get(id), prior)
    assert.equal(attached.length, count)
  }
})

void test('an opted-in profile can opt out without the credential for another terminal’s mailbox', async (): Promise<void> => {
  const { host, service, run, store, attached, commands } = fixture()
  const profile = randomUUID()
  let enabled = true
  host.preference = async (id: string, value?: boolean): Promise<boolean> => {
    assert.equal(id, profile)
    enabled = value ?? enabled
    return enabled
  }
  await run(connect)
  const saved = store.get('a')
  const result = await service.run(
    { ...connect, verb: 'detach' },
    host.stop,
    randomUUID(),
    undefined,
    profile,
  )
  assert.equal(enabled, false)
  assert.match(result.text, /Automatic connection off/)
  assert.equal(store.get('a'), saved)
  assert.equal(service.current('a', required(attached[0]).id), true)
  assert.deepEqual(
    commands.map(([verb]: [string, object]): string => verb),
    ['status'],
  )
})

void test('a cancelled automatic snapshot closes a late attachment without arming retries', async (): Promise<void> => {
  const { host, state, key, service } = fixture()
  const cancel = new AbortController()
  const attach = required(host.attach)
  let watches = 0
  host.preference = async (): Promise<boolean> => true
  host.attach = async (...args: Parameters<typeof attach>): ReturnType<typeof attach> => {
    cancel.abort()
    return attach(...args)
  }
  host.notices.watch = (): void => {
    watches++
  }
  await service.run({ ...connect, verb: 'snapshot' }, cancel.signal, key, undefined, randomUUID())
  assert.deepEqual([watches, state.closed], [0, 1])
})

void test('detach finishes after preference removal starts even if the terminal closes', async (): Promise<void> => {
  const { host, service, key, store } = fixture()
  const profile = randomUUID()
  const cancel = new AbortController()
  host.preference = async (_: string, value?: boolean): Promise<boolean> => {
    if (value === false) cancel.abort()
    return !!value
  }
  await service.run(connect, host.stop, key, undefined, profile)
  await service.run({ ...connect, verb: 'detach' }, cancel.signal, key, undefined, profile)
  assert.equal(store.has('a'), false)
  assert.deepEqual([...store.keys()], ['preferences:a'])
})

void test('failure to save a preference still connects and warns the manager', async (): Promise<void> => {
  const { host, service, key, attached } = fixture()
  host.preference = async (): Promise<boolean> => {
    throw Error('private storage error')
  }
  const reply = await service.run(connect, host.stop, key, undefined, randomUUID())
  assert.equal(attached.length, 1)
  assert.match(reply.text, /could not remember/)
  assert.doesNotMatch(reply.text, /private/)
})

void test('an interrupted detach retains ownership and never transfers a mailbox', async () => {
  const { run, state, attached, host } = fixture()
  await run(connect)
  state.removal = true
  assert.match((await run({ ...connect, verb: 'detach' })).text, /Detach uncertain/)
  assert.match((await sessions(host).run(connect, host.stop, randomUUID())).text, /denied/)
  assert.equal(attached.length, 1)
})

void test('deletion after a reload retires the recorded session without creating a new one', async () => {
  const { run, host, attached, store, commands } = fixture()
  await run(connect)
  await sessions(host).remove('a')
  assert.equal(store.size, 0)
  assert.equal(commands.at(-1)?.[0], 'end')
  assert.deepEqual(attached[1], attached[0])
})

void test('failed session retirement closes the connection and can be retried', async () => {
  const { run, service, state, store } = fixture()
  await run(connect)
  state.failEnd = true
  await assert.rejects(service.remove('a'))
  assert.equal(state.closed, 1)
  state.failEnd = false
  await service.remove('a')
  assert.equal(store.size, 0)
})

void test('inspect users and initiate talk without allowing a bare mail destination', () => {
  for (const verb of ['finger', 'talk'])
    assert.ok(request.safeParse({ sessionID: 'a', verb, to: 'kai' }).success)
  assert.ok(!request.safeParse({ sessionID: 'a', verb: 'write', to: 'kai', message: 'hello' }).success)
})

void test('a cancelled queue entry never starts an approval', async () => {
  const { host, run } = fixture()
  let calls = 0
  host.authorize = async () => {
    calls++
  }
  const cancel = new AbortController()
  const client = sessions(host)
  const first = run(connect)
  const second = client.run(connect, cancel.signal, randomUUID())
  cancel.abort()
  await Promise.all([first, second])
  assert.equal(calls, 1)
})

void test('an agent-created mailbox requires separate pairing permission for a new client', async () => {
  const { host, service, run } = fixture()
  host.authorize = async (_: string, verb: string) => {
    if (verb === 'pair') throw Error('unverified client')
  }
  await service.call('a', 'who', {}, new AbortController().signal)
  assert.match((await run(connect)).text, /denied/)
})

void test('recipient grants apply to both accepted spellings', async () => {
  const { service, host } = fixture()
  host.authorize = async (_: string, verb: string, to: string | undefined) => {
    if (to === 'kai:tty2') throw Error(`blocked ${verb}`)
  }
  for (const name of ['write', 'talk', 'finger']) {
    for (const to of ['kai:tty2', '@kai:tty2']) {
      const input = name === 'finger' ? { user: to } : { to, message: 'hello' }
      await assert.rejects(service.call('a', name, input, host.stop), /blocked/)
    }
  }
})

void test('disconnect invalidates the current generation until a newer binding replaces it', async () => {
  const { run, host, service, attached } = fixture()
  let close: () => void = () => assert.fail('No active attachment')
  const attach = required(host.attach)
  host.attach = async (...args: Parameters<typeof attach>) => {
    const connection = await attach(...args)
    close = connection.close
    return connection
  }
  await run(connect)
  close()
  assert.ok(service.current('a', required(attached[0]).id))
  assert.match((await run({ ...connect, verb: 'snapshot' })).text, /unavailable/i)
  await service.remove('a')
  assert.equal(service.current('a', required(attached[0]).id), false)
})
