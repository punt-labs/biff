// This import must be static so OpenCode resolves its bundled OpenTUI runtime.
import { createElement, insert, setProp } from '@opentui/solid'
import type { Context } from '@opencode/plugin/tui/context'
import type { Rows } from './footer.ts'

export function textNode(text: () => string): ReturnType<typeof createElement> {
  const node = createElement('text')
  insert(node, text)
  return node
}

export function statusNode(ctx: Context, rows: () => Rows): ReturnType<typeof createElement> {
  const node = createElement('text')
  setProp(node, 'wrapMode', 'none')
  setProp(node, 'height', 2)
  insert(node, () => {
    const [first, second] = rows()
    return [...first, { text: '\n', tone: undefined }, ...second].map(({ text, tone }) => {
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
