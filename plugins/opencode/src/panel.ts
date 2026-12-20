import type { Context, KeymapCommand, KeymapLayer } from '@opencode/plugin/tui/context'
import { createMemo, createSignal, type JSX } from 'solid-js'
import { actions } from './actions.ts'
import type { Footer } from './footer.ts'

export function mount(ctx: Context, current: () => string | undefined,
  run: (verb: string, show: (text: string) => void, signal?: AbortSignal) => Promise<void>,
  status: Footer,
  panelName: string, textNode: (text: () => string, compact?: boolean) => object): () => void {
  const footer = ctx.ui.slot({ append: 'prompt.footer.status', render: (input): JSX.Element => createMemo((): object | null => {
    if (!input.sessionID || input.sessionID !== current()) return null
    void status.refresh()
    const compact = ctx.ui.panel.current()?.name === panelName
    return textNode((): string => {
      const text = status.text()
      if (!compact) return text
      const unread = text.match(/\b\d+ unread\b/)
      return unread ? `Biff · ${unread[0]}` : text.replace('Biff · /biff connect', '/biff connect')
    }, compact)
  }) as unknown as JSX.Element })
  const panelSlot = ctx.ui.slot({ append: 'session.panel', render: (panel): JSX.Element => createMemo((): object | null => {
    if (panel.name !== panelName || panel.sessionID !== current()) return null
    const id = panel.sessionID
    const [result, setResult] = createSignal<{ verb: string, text: string }>()
    const [offset, setOffset] = createSignal(0)
    let sequence = 0
    let pending: AbortController | undefined
    function lines(): string[] {
      const width = Math.max(1, Math.floor(panel.width) - 2)
      return (result()?.text ?? '').split('\n').flatMap((line): string[] => {
        const chars = Array.from(line)
        return Array.from({ length: Math.max(1, Math.ceil(chars.length / width)) }, (_, i): string =>
          chars.slice(i * width, (i + 1) * width).join(''))
      })
    }
    const focused = (): boolean => panel.focused && panel.name === panelName && panel.sessionID === id && current() === id
    function key(bind: string, action: () => void | Promise<void>): KeymapCommand {
      return { bind, run: (): false | void | Promise<void> => focused() ? action() : false }
    }
    ctx.keymap.layer((): KeymapLayer => ({ enabled: focused, commands: [
      ...actions.map(([bind, verb]): KeymapCommand => key(bind, async (): Promise<void> => {
        if (pending) return
        pending = new AbortController()
        const consumes = verb === 'talk_read' || verb === 'read'
        const request = ++sequence
        try {
          await run(verb, (text): void => {
            if (current() !== id) return
            if (request !== sequence) {
              // A confirmed read can already have drained its batch. Keep it
              // visible to this session even if its panel was closed.
              if (consumes) void ctx.ui.dialog.alert({ title: `Biff: ${verb}`, message: text })
              return
            }
            setOffset(0)
            setResult({ verb, text })
          }, consumes ? undefined : pending.signal)
        } finally { pending = undefined }
      })),
      key('down', (): void => { setOffset((i): number => Math.min(lines().length - 1, i + 1)) }),
      key('up', (): void => { setOffset((i): number => Math.max(0, i - 1)) }),
      key('f', panel.toggleFullscreen),
      key('escape', (): void => {
        sequence++
        if (pending) {
          pending.abort()
          panel.close()
          return
        }
        if (result()) setResult(undefined)
        else panel.close()
      }),
    ] }))
    return textNode((): string => {
      if (current() !== id) return ''
      const detail = result()
      if (detail) {
        const rows = lines()
        const start = Math.min(rows.length - 1, offset())
        return [status.text(), `${detail.verb} · ${start + 1}/${rows.length} · ↑↓ scroll · Esc back`,
          '', ...rows.slice(start)].join('\n')
      }
      return [status.text(), '', ...actions.map(([key, verb, label]): string =>
        panel.width >= 50 ? `${key}  ${verb.padEnd(9)} ${label}` : `${key}  ${verb}`),
        '', 'f  fullscreen', 'Esc  close'].join('\n')
    })
  }) as unknown as JSX.Element })
  return (): void => {
    footer()
    panelSlot()
  }
}
