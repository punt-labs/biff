// This import must be static so OpenCode resolves its bundled OpenTUI runtime.
import { createElement, insert, setProp } from '@opentui/solid'
import type { Context } from '@opencode/plugin/tui/context'
import { createSignal, onCleanup } from 'solid-js'
import type { Placement, Rows } from './footer.ts'

export function textNode(text: () => string): ReturnType<typeof createElement> {
  const node = createElement('text')
  insert(node, text)
  return node
}

export function statusNode(ctx: Context, placement: Placement, rows: (width: number) => Rows,
  toggle: () => void): ReturnType<typeof createElement> {
  const node = createElement('text')
  const [width, setWidth] = createSignal(placement === 'sidebar' ? 30 : 55)
  setProp(node, 'wrapMode', 'none')
  setProp(node, 'width', '100%')
  if (placement === 'sidebar') {
    setProp(node, 'onMouseDown', event => {
      if (event.button === 0 && event.y === node.y) toggle()
    })
  }
  const measure = (): void => {
    if (!node.isDestroyed && node.width > 0) setWidth(Math.floor(node.width))
  }
  ctx.renderer.root.on('layout-changed', measure)
  onCleanup((): void => { ctx.renderer.root.off('layout-changed', measure) })
  insert(node, () => {
    const lines = rows(width())
    setProp(node, 'height', lines.length)
    return lines.flatMap((line, i) => i ? [{ text: '\n' }, ...line] : line).map(({ text, tone, bold }) => {
      const span = createElement('span')
      if (tone || bold) {
        const fg = !tone ? ctx.theme.text.base : tone === 'muted' ? ctx.theme.text.muted : ctx.theme.text.feedback[tone].base
        setProp(span, 'style', { fg, bold: !!bold }, {})
      }
      insert(span, () => text)
      return span
    })
  })
  return node
}
