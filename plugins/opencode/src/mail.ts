import { stripVTControlCharacters } from 'node:util'
import { createHash } from 'node:crypto'
import { z } from 'zod'

const sessionID = z.string().regex(/^[A-Za-z0-9_-]{1,128}$/)
export const address = z.string().regex(/^[\w.][\w.-]{0,63}:[\w][\w.-]{0,63}$/)
export const request = z.discriminatedUnion('verb', [
  z.strictObject({ sessionID, verb: z.enum(['connect', 'who', 'status', 'read', 'detach', 'snapshot', 'inbox', 'last', 'wall', 'talk_read', 'talk_end']) }),
  z.strictObject({ sessionID, verb: z.literal('finger'), to: address }),
  z.strictObject({ sessionID, verb: z.literal('talk'), to: address, message: z.string().max(8192).optional() }),
  z.strictObject({ sessionID, verb: z.literal('plan'), message: z.string().max(512) }),
  z.strictObject({ sessionID, verb: z.literal('mesg'), message: z.enum(['y', 'n']) }),
  z.strictObject({ sessionID, verb: z.literal('write'), to: address,
    message: z.string().min(1).max(8192).regex(/^[^\0]+$/) }),
])
export type Action = z.infer<typeof request>
type Reply = { text: string }
type Host = {
  authorize(id: string, verb: Action['verb'], to?: string): Promise<void>
  get(key: string): Promise<unknown>
  set(key: string, value: { owner: string, id: string | null, detaching?: boolean } | null): Promise<void>
  cli(args: string[], signal?: AbortSignal): Promise<string>
}

const cliID = z.string().regex(/^cli-[a-f0-9]{16}$/)
const binding = z.object({ owner: z.string(), id: cliID.nullable(), detaching: z.boolean().optional() })
const sessions = z.array(z.object({ id: cliID, state: z.string() }))
export const clean = (text: string): string => stripVTControlCharacters(text)
  .replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]/g, '').trim()

type Run = (action: Action, signal: AbortSignal | undefined, token: string) => Promise<Reply>

export function mailbox(host: Host): Run {
  const pending = new Map<string, Promise<Reply>>()

  async function execute(action: Action, signal: AbortSignal | undefined, token: string): Promise<Reply> {
    const { sessionID, verb } = action
    const owner = createHash('sha256').update(token).digest('hex')
    let existing: z.infer<typeof binding> | null | undefined
    try {
      existing = binding.nullish().parse(await host.get(sessionID))
      if (existing != null && existing.owner !== owner) {
        return { text: 'Access denied. Use the original terminal profile for this mailbox.' }
      }
      await host.authorize(sessionID, verb, action.verb === 'write' ? action.to : undefined)
    } catch {
      return { text: 'Access denied. Check session, Biff activation and permissions.' }
    }
    try {
      signal?.throwIfAborted()
      if (existing?.detaching) {
        // A crash or a failed removal can leave this marker after a successful end.
        const priorID = existing.id
        const rows = await host.cli(['--json', 'session', 'ls', '--all'], signal)
        const state = sessions.parse(JSON.parse(rows)).find(row => row.id === priorID)?.state
        if (state === 'ended') {
          if (verb === 'detach') {
            await host.set(sessionID, null)
            return { text: 'Mailbox already ended.' }
          }
          existing = null
        } else if (state !== 'live' && state !== 'dormant') {
          return { text: 'Detach uncertain. Check biff session ls --all on the server.' }
        }
      }
      let id: string
      if (existing == null) {
        if (verb !== 'connect') return { text: 'Run /biff connect first.' }
        // Never start a second creation if the first outcome is unknown.
        await host.set(sessionID, { owner, id: null })
        const created = await host.cli(['--json', 'session', 'new'])
        id = cliID.parse(JSON.parse(created).id)
        await host.set(sessionID, { owner, id })
      } else {
        if (!existing.id) return { text: 'Creation uncertain. Check biff session ls before starting a new OpenCode session.' }
        id = existing.id
      }
      const args = ['--session', id]
      if (action.verb === 'write') args.push('write', '--', action.to, action.message)
      else if (verb === 'detach') {
        await host.set(sessionID, { owner, id, detaching: true })
        args.push('session', 'end', id)
      } else args.push(verb === 'connect' ? 'status' : verb)
      const text = await host.cli(args, signal)
      if (verb === 'detach') {
        // Retry only the idempotent storage removal, never the daemon action.
        try {
          await host.set(sessionID, null).catch(() => host.set(sessionID, null))
        } catch {
          return { text: 'Mailbox ended. Retry /biff detach to clear the saved binding or /biff connect to reconnect.' }
        }
      }
      return { text: clean(text) }
    } catch {
      return { text: verb === 'write' ? 'Delivery unknown. Check with the recipient before retrying.'
        : 'Biff unavailable. Check biff doctor and biff session ls on the server.' }
    }
  }

  // A second terminal may request the same mailbox while the daemon is creating it.
  return async (action, signal, token) => {
    const key = action.sessionID
    const next = (pending.get(key) ?? Promise.resolve()).then(() => execute(action, signal, token))
    pending.set(key, next)
    try { return await next } finally {
      if (pending.get(key) === next) pending.delete(key)
    }
  }
}
