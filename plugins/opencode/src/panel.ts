import type { Context } from '@opencode/plugin/tui/context'
import { createMemo, createSignal, type JSX } from 'solid-js'
import { actions } from './actions.ts'

export function mount(ctx: Context, current: () => string | undefined,
  run: (verb: string, show: (text: string) => void) => Promise<void>,
  status: { text(): string, refresh(): Promise<void> },
  panelName: string, textNode: (text: () => string) => object) {
  const footer = ctx.ui.slot({ append: 'prompt.footer.status', render: input => createMemo(() => {
    if (!input.sessionID || input.sessionID !== current()) return null
    void status.refresh()
    return textNode(status.text)
  }) as unknown as JSX.Element })
  const panelSlot = ctx.ui.slot({ append: 'session.panel', render: panel => createMemo(() => {
    if (panel.name !== panelName || panel.sessionID !== current()) return null
    const id = panel.sessionID
    const [result, setResult] = createSignal<{ verb: string, text: string }>()
    const [offset, setOffset] = createSignal(0)
    let sequence = 0
    function lines() {
      const width = Math.max(1, Math.floor(panel.width) - 2)
      return (result()?.text ?? '').split('\n').flatMap(line => {
        const chars = Array.from(line)
        return Array.from({ length: Math.max(1, Math.ceil(chars.length / width)) }, (_, i) =>
          chars.slice(i * width, (i + 1) * width).join(''))
      })
    }
    ctx.keymap.layer(() => ({ commands: [
      ...actions.map(([bind, verb]) => ({ bind, run: () => {
        if (!panel.focused || current() !== id) return
        const request = ++sequence
        return run(verb, text => {
          if (request !== sequence || current() !== id) return
          setOffset(0)
          setResult({ verb, text })
        })
      } })),
      { bind: 'down', run: () => { setOffset(i => Math.min(lines().length - 1, i + 1)) } },
      { bind: 'up', run: () => { setOffset(i => Math.max(0, i - 1)) } },
      { bind: 'f', run: panel.toggleFullscreen },
      { bind: 'escape', run: () => {
        sequence++
        if (result()) setResult(undefined)
        else panel.close()
      } },
    ] }))
    return textNode(() => {
      if (current() !== id) return ''
      const detail = result()
      if (detail) {
        const rows = lines()
        const start = Math.min(rows.length - 1, offset())
        return [status.text(), `${detail.verb} · ${start + 1}/${rows.length} · ↑↓ scroll · Esc back`,
          '', ...rows.slice(start)].join('\n')
      }
      return [status.text(), '', ...actions.map(([key, verb, label]) =>
        panel.width >= 50 ? `${key}  ${verb.padEnd(8)} ${label}` : `${key}  ${verb}`),
        '', 'f  fullscreen', 'Esc  close'].join('\n')
    })
  }) as unknown as JSX.Element })
  const timer = setInterval(status.refresh, 5000)
  return () => {
    clearInterval(timer)
    footer()
    panelSlot()
  }
}
