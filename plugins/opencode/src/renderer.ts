// This import must be static so OpenCode resolves its bundled OpenTUI runtime.
import { createElement, insert, setProp } from '@opentui/solid'
import type { Context } from '@opencode/plugin/tui/context'
import { createSignal } from 'solid-js'
import type { Placement, Rows } from './footer.ts'

export function textNode(text: () => string): ReturnType<typeof createElement> {
  const node = createElement('text')
  insert(node, text)
  return node
}

export function statusNode(ctx: Context, placement: Placement, rows: (width: number) => Rows): ReturnType<typeof createElement> {
  const node = createElement('text')
  const [width, setWidth] = createSignal(placement === 'sidebar' ? 30 : 55)
  setProp(node, 'wrapMode', 'none')
  setProp(node, 'width', '100%')
  setProp(node, 'onSizeChange', function (this: { width: number }): void {
    if (this.width > 0) setWidth(Math.floor(this.width))
  })
  insert(node, () => {
    const lines = rows(width())
    setProp(node, 'height', lines.length)
    return lines.flatMap((line, i) => i ? [{ text: '\n', tone: undefined }, ...line] : line).map(({ text, tone }) => {
      const span = createElement('span')
      if (tone) {
        const fg = tone === 'muted' ? ctx.theme.text.muted : ctx.theme.text.feedback[tone].base
        setProp(span, 'style', { fg }, {})
      }
      insert(span, () => text)
      return span
    })
  })
  return node
}
