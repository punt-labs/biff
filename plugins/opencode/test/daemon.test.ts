import assert from 'node:assert/strict'
import { createHmac } from 'node:crypto'
import { once } from 'node:events'
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { WebSocketServer } from 'ws'
import { z } from 'zod'
import { attach, type Attachment } from '../src/daemon.ts'

async function fixture(
  check: (client: Attachment) => Promise<void>,
  transient: boolean = false,
  phase: string = 'idle',
  changes: object = {},
): Promise<void> {
  const original = process.env.HOME
  const home = await mkdtemp(join(tmpdir(), 'biff-daemon-test-'))
  const dir = join(home, '.punt-labs/biff/run')
  const server = createServer(
    (
      req: import('http').IncomingMessage,
      res: import('http').ServerResponse<import('http').IncomingMessage> & {
        req: import('http').IncomingMessage
      },
    ) => {
      if (req.url?.startsWith('/acks/')) {
        const retry = transient
        transient = false
        return res.writeHead(retry ? 503 : 204).end()
      }
      let raw = ''
      req.setEncoding('utf8')
      req.on('data', (part: string): void => {
        raw += part
      })
      req.on('end', (): void => {
        const { method, id } = z.object({ method: z.string(), id: z.number() }).parse(JSON.parse(raw))
        const result =
          method === 'who'
            ? {
                text: '',
                data: [
                  { user: 'opencode', tty: 'a', kind: 'agent', owner_git: 'manager', launched_by: 'tester' },
                ],
                error: false,
              }
            : method === 'arrivals'
              ? {
                  text: '',
                  error: false,
                  data: {
                    phase,
                    user: 'opencode',
                    tty_name: 'tty1',
                    unread: 0,
                    wall: { text: 'Freeze', expires_at: '2099-01-01T00:00:00Z' },
                    mesg: true,
                    talk_pending: 1,
                    partner: 'jo',
                    partner_tty: 'tty5',
                    invites: [{ from: 'eric', tty: 'tty3' }],
                    ...changes,
                  },
                }
              : method === 'read'
                ? { text: 'hello', data: [], error: false, more: 3 }
                : null
        res.end(
          JSON.stringify({
            version: 3,
            type: 'reply',
            id,
            needs_ack: method === 'read',
            result,
            error: result ? null : { code: 'invalid_params', message: 'private diagnostic' },
          }),
        )
      })
    },
  )
  const ws = new WebSocketServer({ server })
  ws.on('connection', (socket: import('ws').default) =>
    socket.on('message', (data: import('ws').RawData) => {
      const frame = z
        .discriminatedUnion('type', [
          z.object({ type: z.literal('challenge'), client_nonce: z.string() }),
          z.object({ type: z.literal('hello') }),
        ])
        .parse(JSON.parse(data.toString()))
      if (frame.type === 'hello') {
        socket.send(
          JSON.stringify({
            version: 3,
            type: 'reply',
            id: 0,
            result: { protocol: 3, session_key: 'opencode:a', binding: 'fixture' },
          }),
        )
        return
      }
      const daemon_nonce = 'a'.repeat(32)
      const mac = createHmac('sha256', 'test')
        .update('biffd-daemon-v1' + frame.client_nonce + daemon_nonce)
        .digest('hex')
      socket.send(JSON.stringify({ daemon_nonce, mac }))
    }),
  )
  const controller = new AbortController()
  try {
    server.listen(0, '127.0.0.1')
    await once(server, 'listening')
    const address = server.address()
    assert.ok(address && typeof address !== 'string')
    await mkdir(dir, { mode: 0o700, recursive: true })
    await writeFile(join(dir, 'serve.port'), String(address.port))
    await writeFile(join(dir, 'serve.token'), 'test', { mode: 0o600 })
    process.env.HOME = home
    await check(await attach({ id: 'a', run: 'r', user: 'opencode', cwd: home }, controller.signal))
  } finally {
    controller.abort()
    if (original) process.env.HOME = original
    else delete process.env.HOME
    ws.close()
    server.closeAllConnections()
    server.close()
    await rm(home, { recursive: true, force: true })
  }
}

void test('active talk takes precedence over a separate pending invitation', () =>
  fixture(
    async (client: Attachment) => {
      assert.equal((await client.snapshot()).peer, 'jo:tty5')
    },
    false,
    'connected',
  ))

void test('wake rechecks pending work, mute, expiry and the posting tty', async () => {
  const wall = {
    from_user: 'opencode',
    from_tty: 'tty2',
    posted_at: '2026-01-01T00:00:00Z',
    expires_at: '2099-01-01T00:00:00Z',
  }
  const changes = { unread: 1, mark: 321, talk_lines: 1, wall }
  await fixture(
    async (client: Attachment) => {
      assert.equal(await client.pending('mail', 1, client.signal), '321')
      assert.ok(await client.pending('talk_invite', 2, client.signal))
      assert.ok(await client.pending('talk_line', 3, client.signal))
      assert.ok(await client.pending('wall', 4, client.signal))
    },
    false,
    'connected',
    changes,
  )
  for (const state of [
    { ...changes, mesg: false },
    { invites: [], wall: { ...wall, from_tty: 'tty1' } },
    { invites: [], wall: { ...wall, expires_at: '2020-01-01T00:00:00Z' } },
  ]) {
    await fixture(
      async (client: Attachment) => {
        for (const kind of ['mail', 'talk_invite', 'talk_line', 'wall'] as const) {
          assert.equal(await client.pending(kind, 5, client.signal), undefined)
        }
      },
      false,
      'idle',
      state,
    )
  }
})

void test('idle talk indicator names the inviting terminal', () =>
  fixture(async (client: Attachment) => {
    assert.equal((await client.snapshot()).peer, 'eric:tty3')
  }))

void test('the attachment reuses its roster, excludes itself and exposes the active wall', () =>
  fixture(async (client: Attachment) => {
    const state = await client.snapshot()
    assert.equal(state.online, 0)
    assert.equal(state.wallText, 'Freeze')
  }))

void test('retry a transient confirmation failure on the original receipt', () =>
  fixture(async (client: Attachment) => {
    await (await client.command('read')).confirm()
  }, true))

void test('a refusal preserves its code without disclosing raw diagnostics', () =>
  fixture(async (client: Attachment) => {
    const result = await client.command('write')
    assert.ok(result.error)
    assert.match(result.text, /invalid_params/)
    assert.doesNotMatch(result.text, /private diagnostic/)
  }))

void test('acknowledgement has its own deadline after a slow read', (t: import('node:test').TestContext) =>
  fixture(async (client: Attachment) => {
    const deadline = new AbortController()
    const timeout = t.mock.method(AbortSignal, 'timeout', () => deadline.signal)
    const batch = await client.command('read')
    assert.equal(batch.more, 3)
    timeout.mock.restore()
    deadline.abort()
    await batch.confirm()
  }))
