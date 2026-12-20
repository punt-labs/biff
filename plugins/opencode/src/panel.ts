import type { Context } from '@opencode/plugin/tui/context'
import { createMemo } from 'solid-js'

export const panelName = 'biff.mail'

// OpenCode supplies the renderer. Keep Node-only RPC clients independent of native OpenTUI.
const renderer = '@opentui/solid'
type Renderer = {
  createElement(tag: 'text'): object
  insert(node: object, text: () => string): void
}

const keys = { c: 'connect', s: 'status', w: 'who', m: 'write', r: 'read', d: 'detach' }

export async function mount(ctx: Context, current: () => string | undefined,
  run: (verb: string) => Promise<void>) {
  const { createElement, insert }: Renderer = await import(renderer)
  return ctx.ui.slot({ append: 'session.panel', render: panel => createMemo(() => {
    if (panel.name !== panelName || panel.sessionID !== current()) return null
    const id = panel.sessionID
    ctx.keymap.layer(() => ({ commands: [
      ...Object.entries(keys).map(([bind, verb]) => ({ bind, run: () => {
        if (panel.focused && current() === id) return run(verb)
      } })),
      { bind: 'f', run: panel.toggleFullscreen },
      { bind: 'escape', run: panel.close },
    ] }))
    const node = createElement('text')
    insert(node, () => ['Biff', '', ...Object.entries(keys).map(([key, verb]) => `${key}  ${verb}`),
      '', 'f  fullscreen', 'Esc  close'].join('\n'))
    return node
  }) })
}
