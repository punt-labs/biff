import { createSignal } from 'solid-js'
import { z } from 'zod'
import { address } from './mail.ts'

type Changes = {
  on(name: 'changed', handler: (event: { data: { sessionID: string } }) => void): () => void
}

export function listen(events: Changes | undefined, current: () => string | undefined,
  refresh: () => Promise<void>): () => void {
  if (!events) return (): void => {}
  return events.on('changed', ({ data }): void => {
    if (data.sessionID === current()) void refresh()
  })
}

const snapshot = z.object({
  address, unread: z.int().nonnegative(), enabled: z.boolean(), talk: z.boolean(), wall: z.boolean(),
  manager: z.string().max(129).regex(/^[^\p{Cc}\p{Cf}\p{Zl}\p{Zp}]*$/u).optional(),
  delivery: z.enum(['push', 'stale', 'offline']).optional(),
})

export function footer(text: string): string {
  try {
    const state = snapshot.parse(JSON.parse(text))
    return [`Biff ${state.address}`, `${state.unread} unread`, `mesg ${state.enabled ? 'y' : 'n'}`,
      state.talk && 'talk', state.wall && 'wall', state.manager && `manager ${state.manager}`, state.delivery]
      .filter(Boolean).join(' · ')
  } catch {
    return 'Biff unavailable'
  }
}

export type Footer = { text(): string, refresh(explicit?: boolean): Promise<void> }

export function observe(identity: () => string | undefined, fetch: () => Promise<string>): Footer {
  const [last, setLast] = createSignal<{ key: string, text: string }>()
  const denied = new Set<string>()
  let active: { key: string, dirty: boolean } | undefined
  return {
    text(): string {
      const key = identity()
      if (!key) return 'Biff · /biff connect'
      const value = last()
      if (denied.has(key)) return 'Biff unavailable'
      return value?.key === key ? value.text : 'Biff …'
    },
    async refresh(explicit = false): Promise<void> {
      const key = identity()
      if (!key || (!explicit && denied.has(key))) return
      if (key === active?.key && !explicit) {
        active.dirty = true
        return
      }
      const pending = { key, dirty: false }
      active = pending
      do {
        pending.dirty = false
        let reply: string
        try { reply = await fetch() } catch { reply = '' }
        if (active !== pending) return
        // A transport failure can recover on the next event. Only an explicit denial
        // should suppress further background requests until the user acts.
        if (reply.startsWith('Access denied')) denied.add(key)
        else denied.delete(key)
        if (identity() !== key) break
        setLast({ key, text: footer(reply) })
      } while (pending.dirty && !denied.has(key))
      active = undefined
    },
  }
}
