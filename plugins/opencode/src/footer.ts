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
  peer: z.string().regex(/^[\w.][\w.-]{0,63}(?::[\w][\w.-]{0,63})?$/).optional(),
  delivery: z.enum(['push', 'stale', 'offline']).optional(),
})

type State = z.infer<typeof snapshot>
export type Segment = { text: string, tone?: 'warning' | 'success' | 'error' | 'muted' }
export type Rows = [Segment[], Segment[]]

function parse(text: string): State | string {
  if (text === 'Run /biff connect first.' || text === 'Biff unavailable. Run /biff connect.') return '/biff connect'
  if (text.startsWith('Access denied')) return 'Biff access denied'
  try {
    return snapshot.parse(JSON.parse(text))
  } catch {
    return 'Biff unavailable'
  }
}

export function rows(state: State | string): Rows {
  if (typeof state === 'string') return [[{ text: state, tone: 'muted' }], [{ text: '▶', tone: 'muted' }]]
  const first: Segment[] = [{ text: state.address },
    { text: ` (${state.enabled ? state.unread : 'n'})`, tone: state.enabled && state.unread ? 'warning' : 'muted' }]
  if (state.manager) first.push({ text: ` · ${state.manager}`, tone: 'muted' })
  if (state.delivery) first.push({ text: ' · ', tone: 'muted' }, state.delivery === 'push'
    ? { text: '●', tone: 'success' } : { text: state.delivery, tone: 'warning' })
  const second: Segment[] = [{ text: '▶', tone: 'muted' }]
  if (state.talk) second.push({ text: state.peer ? ` TALK: ${state.peer}` : ' TALK', tone: 'warning' })
  if (state.wall) second.push({ text: state.talk ? ' · WALL' : ' WALL', tone: 'error' })
  return [first, second]
}

function detail(state: State | string): string {
  if (typeof state === 'string') return state
  return [`Biff ${state.address}`, `${state.unread} unread`, `mesg ${state.enabled ? 'y' : 'n'}`,
    state.talk && 'talk', state.wall && 'wall', state.manager && `manager ${state.manager}`, state.delivery]
    .filter(Boolean).join(' · ')
}

export function footer(text: string): string { return detail(parse(text)) }

export type Footer = { text(): string, rows(): Rows, refresh(explicit?: boolean): Promise<void> }

export function observe(identity: () => string | undefined, fetch: () => Promise<string>): Footer {
  const [last, setLast] = createSignal<{ key: string, state: State | string }>()
  const denied = new Set<string>()
  let active: { key: string, dirty: boolean } | undefined
  function current(): State | string {
    const key = identity()
    if (!key) return '/biff connect'
    const value = last()
    return value?.key === key ? value.state : 'Biff …'
  }
  return {
    text: (): string => detail(current()),
    rows: (): Rows => rows(current()),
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
        setLast({ key, state: parse(reply) })
      } while (pending.dirty && !denied.has(key))
      active = undefined
    },
  }
}
