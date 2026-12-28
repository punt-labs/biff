import { createSignal } from 'solid-js'
import widthOf from 'string-width'
import { z } from 'zod'
import { address, clean } from './mail.ts'

type Changes = {
  on(name: 'changed', handler: (event: { data: { sessionID: string } }) => void): () => void
}

export function listen(
  events: Changes | undefined,
  current: () => string | undefined,
  refresh: () => Promise<void>,
): () => void {
  if (!events)
    return (): void => {
      /* No event stream to unsubscribe from. */
    }
  return events.on('changed', ({ data }: { data: { sessionID: string } }): void => {
    if (data.sessionID === current()) void refresh()
  })
}

const snapshot = z.object({
  address,
  unread: z.int().nonnegative(),
  enabled: z.boolean(),
  talk: z.boolean(),
  wall: z.boolean(),
  wake: z.boolean().optional(),
  manager: z
    .string()
    .max(129)
    .regex(/^[^\p{Cc}\p{Cf}\p{Zl}\p{Zp}]*$/u)
    .optional(),
  peer: z
    .string()
    .regex(/^[\w.][\w.-]{0,63}(?::[\w][\w.-]{0,63})?$/)
    .optional(),
  delivery: z.enum(['push', 'stale', 'offline']).optional(),
  online: z.int().nonnegative().optional(),
  observedAt: z.number().optional(),
  wallText: z.string().max(1024).optional(),
  expiresAt: z.number().optional(),
})

type State = z.infer<typeof snapshot>
export type Segment = { text: string; tone?: 'warning' | 'success' | 'error' | 'muted'; bold?: boolean }
export type Rows = Segment[][]
export type Placement = 'sidebar' | 'compact'

const reconnecting = 'Biff unavailable. Reconnecting…'
const disconnected = 'Biff disconnected. Run /biff/connect.'
const deniedHint = 'Biff access denied. Check permissions.'
// Match the daemon's two-minute presence window. The observation time is
// private cache metadata, never part of the displayed session count.
const rosterLifetime = 120_000

function rosterRemaining(state: State): number {
  if (state.online == null || state.observedAt == null) return 0
  const age = Date.now() - state.observedAt
  return age >= 0 ? Math.max(0, rosterLifetime - age) : 0
}

function connectionLabel(state: string): string {
  if (state === disconnected || state === '/biff/connect') return '/biff/connect'
  if (state === reconnecting) return 'Offline'
  if (state === 'Biff …') return '…'
  return '/biff/status'
}

function parse(text: string): State | string {
  if (text === reconnecting || text === 'Biff unavailable.') return reconnecting
  if (text === disconnected || text === 'Biff unavailable. Run /biff/connect.') return disconnected
  if (text === 'Run /biff/connect first.') return '/biff/connect'
  if (text.startsWith('Access denied')) return deniedHint
  try {
    return snapshot.parse(JSON.parse(text))
  } catch {
    return 'Biff unavailable'
  }
}

const graphemes = new Intl.Segmenter(undefined, { granularity: 'grapheme' })

function fit(text: string, width: number, suffix: string = '…'): string {
  if (widthOf(text) <= width) return text
  if (width < widthOf(suffix)) return ''
  let used = widthOf(suffix),
    line = ''
  for (const { segment } of graphemes.segment(text)) {
    used += widthOf(segment)
    if (used > width) break
    line += segment
  }
  return line + suffix
}

function preview(raw: string, width: number): string[] {
  const text = clean(raw).replace(/\s+/gu, ' ')
  if (!text || width < 2) return []
  const prefix = fit(text, width, '')
  if (prefix === text) return [text]
  const split = prefix.lastIndexOf(' ')
  const first = split > 0 && text[prefix.length] !== ' ' ? prefix.slice(0, split) : prefix
  return [first, fit(text.slice(first.length).trimStart(), width)]
}

function pair(left: Segment, right: Segment, width: number): Segment[] {
  const tail = fit(right.text, width)
  const lead = fit(left.text, width - widthOf(tail) - 1)
  return [
    { ...left, text: lead + ' '.repeat(Math.max(0, width - widthOf(lead) - widthOf(tail))) },
    { ...right, text: tail },
  ]
}

export function rows(state: State | string, placement: Placement, width: number, open: boolean = true): Rows {
  const sidebar = placement === 'sidebar'
  const title: Segment[] = [{ text: open ? '▼ ' : '▶ ' }, { text: 'Biff', bold: true }]
  if (sidebar && !open) {
    const label =
      typeof state === 'string'
        ? connectionLabel(state)
        : `${state.unread} unread${state.enabled ? '' : ' · mesg off'}${state.wake ? ' · wake' : ''}`
    title.push({
      text: fit(` (${label})`, width - 6),
      tone: typeof state !== 'string' && state.enabled && state.unread ? 'warning' : 'muted',
    })
    return [title]
  }
  if (typeof state === 'string') {
    const label = connectionLabel(state)
    const hint: Segment[] = [{ text: fit((sidebar ? '  ' : 'Biff · ') + label, width), tone: 'muted' }]
    return sidebar ? [title, hint] : [hint]
  }
  // A valid snapshot came from the attached mailbox. Push is a separate link.
  const dot: Segment = { text: '• ', tone: 'success' }
  const count: Segment = {
    text: `${state.unread} unread`,
    tone: state.enabled && state.unread > 0 ? 'warning' : 'muted',
  }
  const online = rosterRemaining(state) > 0 ? state.online : undefined
  const wall = state.wall && (state.expiresAt == null || state.expiresAt > Date.now())
  if (!sidebar) {
    const parts: Segment[] = [{ text: state.address }, count]
    if (state.wake) parts.push({ text: 'WAKE', tone: 'warning' })
    if (!state.enabled) parts.push({ text: 'mesg off', tone: 'muted' })
    if (online != null) parts.splice(1, 0, { text: `${online} online`, tone: 'muted' })
    if (state.talk) parts.push({ text: 'TALK', tone: 'warning' })
    if (wall) parts.push({ text: 'WALL', tone: 'error' })
    const size = (): number =>
      2 + parts.reduce((sum: number, p: Segment) => sum + widthOf(p.text), 0) + 3 * (parts.length - 1)
    if (size() > width && parts[1] !== count) parts.splice(1, 1)
    if (size() > width) parts.shift()
    while (size() > width && parts.length > 1) parts.pop()
    if (size() > width) {
      return [[{ text: fit(String(state.unread), width), tone: count.tone }]]
    }
    return [
      [
        dot,
        ...parts.flatMap((p: Segment, i: number): Segment[] =>
          i ? [{ text: ' · ', tone: 'muted' }, p] : [p],
        ),
      ],
    ]
  }
  const result: Rows = [title, [dot, ...pair({ text: state.address, bold: true }, count, width - 2)]]
  if (!state.enabled) result.push([{ text: '  mesg off', tone: 'muted' }])
  if (state.wake)
    result.push(
      pair(
        { text: state.enabled && state.delivery === 'push' ? '  Wake on' : '  Wake paused', tone: 'warning' },
        { text: '/biff/wake', tone: 'muted' },
        width,
      ),
    )
  if (online != null) {
    const label = `  ${online} session${online === 1 ? '' : 's'} online`
    result.push([{ text: fit(label, width), tone: 'muted' }])
  }
  if (state.talk)
    result.push(
      pair({ text: '  Talk', tone: 'warning' }, { text: fit(state.peer ?? 'pending', width - 8) }, width),
    )
  if (wall) {
    result.push(pair({ text: '  WALL', tone: 'error' }, { text: '/biff/wall', tone: 'muted' }, width))
    for (const line of preview(state.wallText ?? '', width - 2)) result.push([{ text: `  ${line}` }])
  }
  return result
}

function detail(state: State | string): string {
  if (typeof state === 'string') return state
  return [
    `Biff ${state.address}`,
    `${state.unread} unread`,
    `mesg ${state.enabled ? 'y' : 'n'}`,
    state.talk && 'talk',
    state.wall && (state.expiresAt == null || state.expiresAt > Date.now()) && 'wall',
    state.manager && `manager ${state.manager}`,
    state.delivery,
  ]
    .filter(Boolean)
    .join(' · ')
}

export function footer(text: string): string {
  return detail(parse(text))
}

export type Footer = {
  text(): string
  rows(placement: Placement, width: number, open?: boolean): Rows
  refresh(explicit?: boolean): Promise<void>
  dispose(): void
}

export function observe(identity: () => string | undefined, fetch: () => Promise<string>): Footer {
  const [last, setLast] = createSignal<{ key: string; state: State | string }>()
  const denied = new Set<string>()
  let active: { key: string; dirty: boolean } | undefined
  let expiry: ReturnType<typeof setTimeout> | undefined
  let rosterExpiry: ReturnType<typeof setTimeout> | undefined
  let retry: ReturnType<typeof setTimeout> | undefined
  let backoff = 500
  let retryKey: string | undefined
  let disposed = false
  function replace(key: string, state: State | string): void {
    clearTimeout(expiry)
    clearTimeout(rosterExpiry)
    if (typeof state !== 'string' && state.wall && state.expiresAt != null) {
      const remaining = state.expiresAt - Date.now()
      if (remaining <= 0) state = { ...state, wall: false, wallText: undefined }
      else {
        const post = state
        expiry = setTimeout(
          (): void => {
            if (last()?.state === post) replace(key, post)
          },
          Math.min(remaining, 2_147_483_647),
        )
      }
    }
    if (typeof state !== 'string') {
      const remaining = rosterRemaining(state)
      const current = state
      if (remaining > 0)
        rosterExpiry = setTimeout((): void => {
          if (last()?.state === current) replace(key, { ...current, online: undefined })
        }, remaining)
    }
    setLast({ key, state })
  }
  function current(): State | string {
    const key = identity()
    if (!key) return '/biff/connect'
    // Read the signal even while denied so recovery repaints the mounted view.
    const value = last()
    if (denied.has(key)) return deniedHint
    return value?.key === key ? value.state : 'Biff …'
  }
  function schedule(key: string): void {
    retry = setTimeout((): void => {
      retry = undefined
      if (identity() !== key) return
      // Snapshot reads never prompt. Only the timer or explicit action may recheck a denial.
      denied.delete(key)
      void view.refresh()
    }, backoff)
    backoff = Math.min(30000, backoff * 2)
  }
  const view: Footer = {
    dispose(): void {
      disposed = true
      clearTimeout(retry)
      active = undefined
      clearTimeout(expiry)
      clearTimeout(rosterExpiry)
      denied.clear()
      setLast(undefined)
    },
    text: (): string => detail(current()),
    rows: (placement: Placement, width: number, open?: boolean): Rows =>
      rows(current(), placement, width, open),
    async refresh(explicit: boolean | undefined = false): Promise<void> {
      if (disposed) return
      const key = identity()
      if (key && !explicit && denied.has(key) && (active?.key === key || (retryKey === key && retry))) return
      clearTimeout(retry)
      retry = undefined
      if (retryKey !== key || explicit) backoff = 500
      retryKey = key
      if (!key) {
        active = undefined
        return
      }
      if (!explicit && denied.has(key)) {
        schedule(key)
        return
      }
      if (key === active?.key && !explicit) {
        active.dirty = true
        return
      }
      const pending = { key, dirty: false }
      active = pending
      do {
        pending.dirty = false
        let state: State | string
        try {
          state = parse(await fetch())
        } catch {
          state = reconnecting
        }
        if (active !== pending) return
        if (state === deniedHint) {
          denied.add(key)
          if (last()?.key === key && identity() !== key) replace(key, deniedHint)
        } else denied.delete(key)
        if (identity() !== key) break
        replace(key, state)
        if (typeof state === 'string' && state !== '/biff/connect' && state !== disconnected) {
          schedule(key)
          break
        }
        backoff = 500
      } while (pending.dirty)
      active = undefined
    },
  }
  return view
}
