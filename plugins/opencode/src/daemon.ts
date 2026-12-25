import { createHmac, randomBytes, randomUUID, timingSafeEqual } from 'node:crypto'
import { constants } from 'node:fs'
import { lstat, open } from 'node:fs/promises'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import WebSocket from 'ws'
import { z } from 'zod'
import type { WakeKind } from './notices.ts'

const version = 3
const maxBytes = 1048576
const nonce = z.string().regex(/^[a-f0-9]{32}$/)
const capability = z.string().regex(/^[a-zA-Z0-9_-]{1,128}$/)
const proof = z.object({ daemon_nonce: nonce, mac: z.string().regex(/^[a-f0-9]{64}$/) })
const ended = z.object({ error: z.object({ code: z.literal('session_ended') }) })
const hello = z.object({
  version: z.literal(version),
  type: z.literal('reply'),
  id: z.literal(0),
  result: z.object({ binding: capability, protocol: z.literal(version), session_key: z.string() }),
})
const reply = z.object({
  version: z.literal(version),
  type: z.literal('reply'),
  id: z.number().int(),
  error: z.null().optional(),
  needs_ack: z.boolean(),
  result: z.object({
    text: z.string(),
    data: z.unknown(),
    error: z.boolean(),
    more: z.number().int().nonnegative().optional(),
    batch_id: z.uuidv4().optional(),
  }),
})
const refusal = z.object({
  version: z.literal(version),
  type: z.literal('reply'),
  id: z.number().int(),
  result: z.null().optional(),
  error: z.object({
    code: z.enum([
      'unsupported_version',
      'bad_hello',
      'session_conflict',
      'session_replaced',
      'session_ended',
      'unknown_method',
      'invalid_params',
      'already_subscribed',
      'relay_closed',
      'internal',
    ]),
  }),
})
const job = z.object({ job_id: capability, request_id: z.number().int() })
const roster = z.array(
  z.object({
    user: z.string(),
    tty: z.string(),
    kind: z.string(),
    owner_git: z.string(),
    launched_by: z.string(),
  }),
)
const arrivals = z.object({
  user: z.string(),
  tty_name: z.string().min(1),
  unread: z.number().int().nonnegative(),
  mesg: z.boolean(),
  talk_pending: z.number().int(),
  phase: z.string(),
  wall: z.unknown(),
  invites: z.array(z.object({ from: z.string(), tty: z.string().optional() })).optional(),
  partner: z.string().optional(),
  partner_tty: z.string().optional(),
  mark: z.number().nonnegative().optional(),
  talk_lines: z.int().nonnegative().optional(),
})

async function file(dir: string, name: string): Promise<string> {
  const handle = await open(join(dir, name), constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
  try {
    const info = await handle.stat()
    if (
      !info.isFile() ||
      info.uid !== process.getuid?.() ||
      info.size > 1024 ||
      (name === 'serve.token' && info.mode & 0o077)
    )
      throw Error('Unsafe Biff runtime file')
    return (await handle.readFile('utf8')).trim()
  } finally {
    await handle.close()
  }
}

async function endpoint(): Promise<{ host: string; token: string }> {
  const dir = join(homedir(), '.punt-labs/biff/run')
  const info = await lstat(dir)
  if (!info.isDirectory() || info.uid !== process.getuid?.() || info.mode & 0o022)
    throw Error('Unsafe Biff runtime')
  const port = z.coerce
    .number()
    .int()
    .min(1)
    .max(65535)
    .parse(await file(dir, 'serve.port'))
  const token: string = await file(dir, 'serve.token')
  if (!token) throw Error('Missing Biff credential')
  return { host: `127.0.0.1:${port}`, token }
}

function challenge(): { version: number; type: string; client_nonce: string } {
  return { version, type: 'challenge', client_nonce: randomBytes(16).toString('hex') }
}

function authenticate(
  token: string,
  client: string,
  frame: unknown,
  host: string = '',
): { daemon_nonce: string; mac: string } {
  const { daemon_nonce, mac } = proof.parse(frame)
  const sign = (text: string) => createHmac('sha256', token).update(text).digest()
  const expected = sign(`biffd-daemon-v1${host}${client}${daemon_nonce}`)
  if (!timingSafeEqual(expected, Buffer.from(mac, 'hex'))) throw Error('Invalid Biff daemon proof')
  return { daemon_nonce, mac: sign(`biffd-client-v1${daemon_nonce}${client}`).toString('hex') }
}

class RetryConfirmation extends Error {}

async function request(
  host: string,
  path: string,
  signal: AbortSignal,
  body?: object,
  headers: Record<string, string> = {},
): Promise<{ status: number; data: unknown }> {
  const res = await fetch(`http://${host}${path}`, {
    method: body ? 'POST' : 'GET',
    signal,
    redirect: 'error',
    headers: { 'Content-Type': 'application/json', ...headers },
    body: body && JSON.stringify(body),
  })
  if (!res.ok) {
    await res.body?.cancel()
    if (path.startsWith('/acks/') && res.status === 503) throw new RetryConfirmation()
    throw Error(`Biff HTTP ${res.status}`)
  }
  if (path.startsWith('/acks/') && res.status !== 204) {
    await res.body?.cancel()
    throw Error('Missing Biff read receipt')
  }
  if (res.status === 204) return { status: res.status, data: null }
  const reader = res.body!.getReader()
  const parts: Uint8Array[] = []
  let size = 0
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > 2 * maxBytes) throw Error('Oversized Biff response')
      parts.push(value)
    }
  } finally {
    await reader.cancel()
  }
  return { status: res.status, data: JSON.parse(Buffer.concat(parts).toString()) as unknown }
}

function bearer(binding: string): Record<string, string> {
  const Authorization: string = `Bearer ${binding}`
  return { Authorization }
}

export type Identity = { id: string; run: string; cwd: string; user: string }
export type Snapshot = {
  address: string
  unread: number
  enabled: boolean
  talk: boolean
  wall: boolean
  manager?: string
  peer?: string
  online?: number
  observedAt?: number
  wallText?: string
  expiresAt?: number
}
export type ToolResult = { content: { type: 'text'; text: string }[]; isError?: boolean }
type Result = z.infer<typeof reply>['result'] & { confirm(): Promise<void> }
export type Attachment = {
  pending(kind: WakeKind, seq: number, signal: AbortSignal): Promise<string | undefined>
  command(method: string, params?: object, cancel?: AbortSignal): Promise<Result>
  snapshot(cancel?: AbortSignal): Promise<Snapshot>
  call(name: string, args: object, cancel: AbortSignal): Promise<ToolResult>
  close(): void
  signal: AbortSignal
  host: string
  binding: string
}
export class AlreadyEnded extends Error {}

// A live authenticated attachment selects the agent before HTTP calls join it.
export async function attach(
  identity: Identity,
  stop: AbortSignal,
  ends: boolean = false,
): Promise<Attachment> {
  const { host, token } = await endpoint()
  stop.throwIfAborted()
  const socket = new WebSocket(`ws://${host}/session`, { maxPayload: maxBytes, handshakeTimeout: 5000 })
  const controller = new AbortController()
  const close = () => {
    controller.abort()
    socket.terminate()
  }
  stop.addEventListener('abort', close, { once: true })
  socket.once('close', () => {
    controller.abort()
    stop.removeEventListener('abort', close)
  })
  const start = challenge()
  const timer = setTimeout(close, 12000)
  try {
    const { binding, session_key } = await new Promise<z.infer<typeof hello>['result']>(
      (resolve: (value: z.infer<typeof hello>['result']) => void, reject: (reason: unknown) => void) => {
        const fail = () => reject(Error('Biff attachment failed'))
        socket.on('error', fail)
        socket.once('close', fail)
        socket.once('open', () => socket.send(JSON.stringify(start)))
        socket.once('message', (raw: WebSocket.RawData): void => {
          try {
            const { mac } = authenticate(token, start.client_nonce, JSON.parse(raw.toString()))
            socket.once('message', (data: WebSocket.RawData): void => {
              try {
                const answer: unknown = JSON.parse(data.toString())
                if (ends && ended.safeParse(answer).success) return reject(new AlreadyEnded())
                resolve(hello.parse(answer).result)
              } catch {
                fail()
              }
            })
            socket.send(
              JSON.stringify({
                version,
                type: 'hello',
                client: 'plugin',
                mac,
                user: identity.user,
                session_id: identity.id,
                main_agent_id: identity.run,
                cwd: identity.cwd,
                ends,
                relay: {},
              }),
            )
          } catch {
            fail()
          }
        })
      },
    )
    clearTimeout(timer)
    const signal = controller.signal
    let serial = 0
    const headers = bearer(binding)
    let presence: { online: number; observedAt: number } | undefined
    async function command(
      method: string,
      params: object = {},
      cancel: AbortSignal = signal,
    ): Promise<Result> {
      if (ends && method !== 'end') throw Error('End-only attachment')
      const timeout = AbortSignal.any([signal, cancel, AbortSignal.timeout(30000)])
      const id = ++serial
      const body = { version, type: 'request', id, method, params }
      let response = await request(host, `/commands/${method}`, timeout, body, {
        ...headers,
        'Idempotency-Key': randomUUID(),
      })
      while (response.status === 202) {
        const pending = job.parse(response.data)
        if (pending.request_id !== id) throw Error('Mismatched job')
        await delay(60, undefined, { signal: timeout })
        response = await request(host, `/jobs/${pending.job_id}`, timeout, undefined, headers)
      }
      const rejected = refusal.safeParse(response.data)
      if (rejected.success && rejected.data.id === id) {
        const code = rejected.data.error.code
        const hint =
          code === 'internal' ? 'Check delivery before retrying.' : 'Check the request and session.'
        return {
          error: true,
          text: `Biff: ${code}. ${hint}`,
          data: null,
          confirm: (): Promise<void> => Promise.resolve(),
        }
      }
      const frame = reply.parse(response.data)
      if (frame.id !== id) throw Error('Mismatched Biff response')
      // Reuse the registration and explicit /biff/who responses. Refreshing the
      // UI must never call who itself: the daemon counts that as user activity.
      if (method === 'who' && !frame.result.error) {
        const visible = roster.parse(frame.result.data)
        presence = {
          online: visible.filter(
            (row: z.infer<typeof roster>[number]) => `${row.user}:${row.tty}` !== session_key,
          ).length,
          observedAt: Date.now(),
        }
      }
      return {
        ...frame.result,
        confirm: async (): Promise<void> => {
          if (!frame.needs_ack) return
          const deadline = AbortSignal.any([signal, cancel, AbortSignal.timeout(10000)])
          try {
            await request(host, `/acks/${id}`, deadline, {}, headers)
          } catch (error) {
            if (!(error instanceof RetryConfirmation)) throw error
            await delay(100, undefined, { signal: deadline })
            await request(host, `/acks/${id}`, deadline, {}, headers)
          }
        },
      }
    }
    let manager: string | undefined
    if (!ends) {
      const rows = roster.parse((await command('who')).data)
      const me = rows.find((row: z.infer<typeof roster>[number]) => `${row.user}:${row.tty}` === session_key)
      if (!me || me.kind !== 'agent' || me.user !== identity.user) {
        if (me && me.user === identity.user) await command('end')
        throw Error('Expected a registered Ethos agent')
      }
      manager = [me.owner_git, me.launched_by].find(
        (name: string) => /^[\w.-]+$/.test(name) && name !== me.user,
      )
    }
    async function inspect(cancel: AbortSignal): Promise<z.infer<typeof arrivals>> {
      const result = await command('arrivals', {}, cancel)
      if (result.error) throw Error('Snapshot unavailable')
      const data = arrivals.parse(result.data)
      if (data.user !== identity.user) throw Error('Agent changed')
      return data
    }
    async function pending(kind: WakeKind, seq: number, cancel: AbortSignal): Promise<string | undefined> {
      const data = await inspect(cancel)
      if (!data.mesg) return
      if (kind === 'mail') return data.unread && data.mark ? String(data.mark) : undefined
      if (kind === 'talk_invite') return data.invites?.length ? String(seq) : undefined
      if (kind === 'talk_line') return data.talk_lines ? String(seq) : undefined
      const wall = z
        .object({
          from_user: z.string(),
          from_tty: z.string(),
          posted_at: z.string(),
          expires_at: z.string(),
        })
        .safeParse(data.wall)
      if (!wall.success || !(Date.parse(wall.data.expires_at) > Date.now())) return
      const { from_user, from_tty, posted_at } = wall.data
      if (from_user === data.user && from_tty === data.tty_name) return
      return JSON.stringify([posted_at, from_user, from_tty])
    }
    async function snapshot(cancel: AbortSignal = signal): Promise<Snapshot> {
      const data = await inspect(cancel)
      const invite = data.invites?.[0]
      const [user, tty] =
        data.phase !== 'idle' ? [data.partner, data.partner_tty] : [invite?.from, invite?.tty]
      const peer =
        user && /^[\w.][\w.-]{0,63}$/.test(user) && (!tty || /^[\w][\w.-]{0,63}$/.test(tty))
          ? tty
            ? `${user}:${tty}`
            : user
          : undefined
      const post = z.object({ text: z.string(), expires_at: z.string() }).safeParse(data.wall)
      const expiresAt = post.success ? Date.parse(post.data.expires_at) : 0
      const wall = expiresAt > Date.now()
      return {
        address: `${data.user}:${data.tty_name}`,
        unread: data.unread,
        enabled: data.mesg,
        peer,
        ...presence,
        wall,
        wallText: wall ? post.data?.text : undefined,
        expiresAt: wall ? expiresAt : undefined,
        talk: data.talk_pending > 0 || data.phase !== 'idle',
        manager,
      }
    }
    async function call(name: string, args: object, cancel: AbortSignal): Promise<ToolResult> {
      if (ends) throw Error('End-only attachment')
      // The HTTP endpoint admits a ticket once. Never retry a tool call.
      const timeout = AbortSignal.any([signal, cancel, AbortSignal.timeout(45000)])
      const start = challenge()
      const frame = await request(host, '/auth/challenge', timeout, start)
      const verified = authenticate(token, start.client_nonce, frame.data, `${host}:`)
      const bound = await request(host, '/auth/bind', timeout, verified)
      const ticket = z.object({ binding: capability }).parse(bound.data).binding
      const id = ++serial
      const response = await request(
        host,
        '/mcp',
        timeout,
        { jsonrpc: '2.0', id, method: 'tools/call', params: { name, arguments: args } },
        {
          ...bearer(ticket),
          Accept: 'application/json, text/event-stream',
          'X-Biff-Session': identity.id,
          'X-Biff-Run': identity.run,
          'X-Biff-Cwd': identity.cwd,
        },
      )
      return z
        .object({
          id: z.literal(id),
          result: z.object({
            content: z.array(z.object({ type: z.literal('text'), text: z.string() })),
            isError: z.boolean().optional(),
          }),
        })
        .parse(response.data).result
    }
    return { command, snapshot, pending, call, close, signal, host, binding }
  } catch (error) {
    close()
    throw error
  } finally {
    clearTimeout(timer)
  }
}
