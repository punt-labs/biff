import { createSignal } from 'solid-js'
import { z } from 'zod'
import { address } from './mail.ts'

type Changes = {
  on(name: 'changed', handler: (event: { data: { sessionID: string } }) => void): () => void
}

export function listen(events: Changes | undefined, current: () => string | undefined, refresh: () => Promise<void>) {
  return events?.on('changed', ({ data }) => {
    if (data.sessionID === current()) void refresh()
  }) ?? (() => {})
}

const snapshot = z.object({
  address, unread: z.int().nonnegative(), enabled: z.boolean(), talk: z.boolean(), wall: z.boolean(),
  manager: z.string().max(129).regex(/^[^\p{Cc}\p{Cf}\p{Zl}\p{Zp}]*$/u).optional(),
})

export function footer(text: string): string {
  try {
    const state = snapshot.parse(JSON.parse(text))
    return [`Biff ${state.address}`, `${state.unread} unread`, `mesg ${state.enabled ? 'y' : 'n'}`,
      state.talk && 'talk', state.wall && 'wall', state.manager && `manager ${state.manager}`]
      .filter(Boolean).join(' · ')
  } catch {
    return 'Biff unavailable'
  }
}

export function observe(identity: () => string | undefined, fetch: () => Promise<string>) {
  const [last, setLast] = createSignal<{ key: string, text: string }>()
  const paused = new Set<string>()
  let active: { key: string } | undefined
  return {
    text() {
      const key = identity()
      if (!key) return 'Biff · /biff connect'
      const value = last()
      if (paused.has(key)) return 'Biff unavailable'
      return value?.key === key ? value.text : 'Biff …'
    },
    async refresh(explicit = false) {
      const key = identity()
      if (!key || (!explicit && (key === active?.key || paused.has(key)))) return
      const pending = { key }
      active = pending
      let text: string
      try {
        text = footer(await fetch())
      } catch {
        text = 'Biff unavailable'
      }
      if (active !== pending) return
      active = undefined
      if (text === 'Biff unavailable') paused.add(key)
      else paused.delete(key)
      if (identity() === key) setLast({ key, text })
    },
  }
}
