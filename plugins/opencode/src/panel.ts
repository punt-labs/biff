import type { Context, KeymapCommand, KeymapLayer } from '@opencode/plugin/tui/context'
import { createMemo, createSignal, onCleanup, type JSX } from 'solid-js'
import { actions } from './actions.ts'
import { resultRows } from './results.ts'
import type { Footer, Placement, Rows } from './footer.ts'

export function mount(
  ctx: Context,
  current: () => string | undefined,
  run: (verb: string, show: (text: string) => boolean, signal?: AbortSignal) => Promise<void>,
  status: Footer,
  panelName: string,
  textNode: (rows: () => Rows) => object,
  statusNode: (placement: Placement, rows: (width: number, open?: boolean) => Rows) => object,
): () => void {
  const [sidebarSession, setSidebarSession] = createSignal<string>()
  const sidebar = ctx.ui.slot({
    append: 'sidebar.content',
    render: (input: { readonly sessionID: string }): JSX.Element =>
      createMemo((): object | null => {
        const id = input.sessionID
        if (!id || id !== current()) return null
        setSidebarSession(id)
        onCleanup((): void => {
          setSidebarSession((previous: string | undefined) => (previous === id ? undefined : previous))
        })
        void status.refresh()
        return statusNode('sidebar', (width: number, open: boolean | undefined) =>
          status.rows('sidebar', width, open),
        )
      }) as unknown as JSX.Element,
  })
  const footer = ctx.ui.slot({
    append: 'session.composer.top',
    render: (input: { readonly sessionID: string }): JSX.Element =>
      createMemo((): object | null => {
        if (!input.sessionID || input.sessionID !== current() || sidebarSession() === input.sessionID)
          return null
        void status.refresh()
        return statusNode('compact', (width: number) => status.rows('compact', width))
      }) as unknown as JSX.Element,
  })
  const panelSlot = ctx.ui.slot({
    append: 'session.panel',
    render: (panel: import('@opencode/plugin/tui/context').PanelInput): JSX.Element =>
      createMemo((): object | null => {
        if (panel.name !== panelName || panel.sessionID !== current()) return null
        const id = panel.sessionID
        const [result, setResult] = createSignal<{ verb: string; text: string }>()
        const [offset, setOffset] = createSignal(0)
        let sequence = 0
        let pending: AbortController | undefined
        onCleanup((): void => {
          sequence++
          pending?.abort()
        })
        function lines(): Rows {
          const width = Math.max(1, Math.floor(panel.width) - 2)
          const detail = result()
          return detail ? resultRows(detail.verb, detail.text, width) : [[]]
        }
        const focused = (): boolean =>
          panel.focused && panel.name === panelName && panel.sessionID === id && current() === id
        function key(bind: string, action: () => void | Promise<void>): KeymapCommand {
          return { bind, run: (): false | void | Promise<void> => (focused() ? action() : false) }
        }
        ctx.keymap.layer((): KeymapLayer => ({
          enabled: focused,
          commands: [
            ...actions.map(([bind, verb]: (typeof actions)[number]): KeymapCommand =>
              key(bind, async (): Promise<void> => {
                if (pending) return
                pending = new AbortController()
                const request = ++sequence
                try {
                  await run(
                    verb,
                    (text: string): boolean => {
                      if (!focused() || request !== sequence) return false
                      setOffset(0)
                      setResult({ verb, text })
                      return true
                    },
                    verb === 'talk_read' ? undefined : pending.signal,
                  )
                } finally {
                  pending = undefined
                }
              }),
            ),
            key('down', (): void => {
              setOffset((i: number): number => Math.min(lines().length - 1, i + 1))
            }),
            key('up', (): void => {
              setOffset((i: number): number => Math.max(0, i - 1))
            }),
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
          ],
        }))
        return textNode((): Rows => {
          if (current() !== id) return []
          const title = status.rows('compact', panel.width - 2)
          const detail = result()
          if (detail) {
            const rows = lines()
            const start = Math.min(rows.length - 1, offset())
            return [
              ...title,
              [
                { text: detail.verb, bold: true },
                { text: ` · ${start + 1}/${rows.length} · ↑↓ scroll · Esc back`, tone: 'muted' },
              ],
              [],
              ...rows.slice(start),
            ]
          }
          return [
            ...title,
            [],
            ...actions.map(([key, verb, label]: (typeof actions)[number]): Rows[number] => [
              { text: `${key}  `, tone: 'success' },
              { text: verb.padEnd(10), bold: true },
              { text: panel.width >= 50 ? label : '', tone: 'muted' },
            ]),
            [],
            [{ text: 'f  fullscreen     Esc  close', tone: 'muted' }],
          ]
        })
      }) as unknown as JSX.Element,
  })
  return (): void => {
    sidebar()
    footer()
    panelSlot()
  }
}
