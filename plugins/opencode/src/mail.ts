import { stripVTControlCharacters } from 'node:util'
import { z } from 'zod'

const sessionID = z.string().regex(/^[A-Za-z0-9_-]{1,128}$/)
export const address = z.string().regex(/^[\w.][\w.-]{0,63}:[\w][\w.-]{0,63}$/)
export const request = z.discriminatedUnion('verb', [
  z.strictObject({ sessionID, verb: z.enum(['connect', 'who', 'status', 'read', 'detach']) }),
  z.strictObject({ sessionID, verb: z.literal('write'), to: address,
    message: z.string().min(1).max(8192).regex(/^[^\0]+$/) }),
])
type Action = z.infer<typeof request>
type Reply = { text: string }
type Host = {
  authorize(id: string, verb: Action['verb'], to?: string): Promise<void>
  get(key: string): Promise<unknown>
  set(key: string, value: string | null): Promise<void>
  cli(args: string[], signal?: AbortSignal): Promise<string>
}

const cliID = z.string().regex(/^cli-[a-f0-9]{16}$/)
const clean = (text: string) => stripVTControlCharacters(text)
  .replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]/g, '').trim()

export function mailbox(host: Host) {
  const pending = new Map<string, Promise<Reply>>()

  async function execute(action: Action, signal?: AbortSignal): Promise<Reply> {
    const { sessionID, verb } = action
    try {
      await host.authorize(sessionID, verb, action.verb === 'write' ? action.to : undefined)
    } catch {
      return { text: 'Access denied. Check session, Biff activation and permissions.' }
    }
    try {
      const existing = await host.get(sessionID)
      signal?.throwIfAborted()
      let id: string
      if (existing == null) {
        if (verb !== 'connect') return { text: 'Run /biff connect first.' }
        const created = await host.cli(['--json', 'session', 'new'], signal)
        id = cliID.parse(JSON.parse(created).id)
        await host.set(sessionID, id)
      } else {
        id = cliID.parse(existing)
      }
      const args = ['--session', id]
      if (action.verb === 'write') args.push('write', '--', action.to, action.message)
      else if (verb === 'detach') args.push('session', 'end', id)
      else args.push(verb === 'connect' ? 'status' : verb)
      const text = await host.cli(args, signal)
      if (verb === 'detach') await host.set(sessionID, null)
      return { text: clean(text) }
    } catch {
      return { text: verb === 'write' ? 'Delivery unknown. Check with the recipient before retrying.'
        : 'Biff unavailable. Check biff doctor and biff session ls on the server.' }
    }
  }

  // A second terminal may request the same mailbox while the daemon is creating it.
  return async (action: Action, signal?: AbortSignal) => {
    const key = action.sessionID
    const next = (pending.get(key) ?? Promise.resolve()).then(() => execute(action, signal))
    pending.set(key, next)
    try { return await next } finally {
      if (pending.get(key) === next) pending.delete(key)
    }
  }
}
