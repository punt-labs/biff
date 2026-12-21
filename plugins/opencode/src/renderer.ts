// This import must be static so OpenCode resolves its bundled OpenTUI runtime.
import { createElement, insert, setProp } from '@opentui/solid'
import type { Context } from '@opencode/plugin/tui/context'
import { createMemo, createSignal, onCleanup, type JSX } from 'solid-js'
import { resultRows } from './results.ts'
import type { Placement, Rows } from './footer.ts'

type Node = ReturnType<typeof createElement>

export function textNode(ctx: Context, rows: () => Rows): Node {
  const node = createElement('text')
  setProp(node, 'wrapMode', 'none')
  setProp(node, 'width', '100%')
  paint(ctx, node, rows)
  return node
}

export function showResult(ctx: Context, verb: string, message: string, active: () => boolean): Promise<void> {
  const dialog = ctx.ui.dialog
  const size = ['who', 'last', 'read', 'inbox'].includes(verb) ? 'xlarge' : 'large'
  return new Promise<void>(resolve => {
    dialog.show((): JSX.Element => {
      const inset = '   '
      const available = (): number => Math.max(1, Math.min(size === 'xlarge' ? 116 : 88, ctx.renderer.width - 2) - 2 * inset.length)
      const [width, setWidth] = createSignal(available())
      const [height, setHeight] = createSignal(ctx.renderer.height)
      const [offset, setOffset] = createSignal(0)
      const rows = createMemo(() => resultRows(verb, message, width()))
      const page = (): number => Math.max(1, height() - 8)
      const end = (): number => Math.max(0, rows().length - page())
      const start = (): number => Math.min(offset(), end())
      function scroll(delta: number): void { setOffset(Math.max(0, Math.min(end(), start() + delta))) }
      const [open, setOpen] = createSignal(true)
      onCleanup((): void => { setOpen(false) })
      ctx.keymap.layer(() => ({ mode: 'modal', enabled: open, commands: [
        { bind: 'return', run: (): void => dialog.clear() },
        { bind: 'down', run: (): void => scroll(1) }, { bind: 'up', run: (): void => scroll(-1) },
        { bind: 'pagedown', run: (): void => scroll(page()) }, { bind: 'pageup', run: (): void => scroll(-page()) },
        { bind: 'home', run: (): void => scroll(-end()) }, { bind: 'end', run: (): void => scroll(end()) },
      ] }))
      const node = textNode(ctx, (): Rows => {
        if (!active()) return [[{ text: '   Session changed' }]]
        const title = `Biff: ${verb}`.slice(0, Math.max(0, width() - 4))
        const range = `${start() + 1}–${Math.min(rows().length, start() + page())}/${rows().length}`
        const hint = end() ? [`${range}  ↑↓ scroll`, `${range}  ↑↓`, '↑↓'].find(s => s.length + 10 <= width()) ?? '' : ''
        return [
          [{ text: inset + title, bold: true }, { text: 'esc'.padStart(width() - title.length), tone: 'muted' }], [],
          ...rows().slice(start(), start() + page()).map(row => [{ text: inset }, ...row]), [],
          [{ text: inset + hint, tone: 'muted' }, { text: 'ok '.padStart(width() - hint.length - 5), bold: true },
            { text: 'enter', tone: 'muted' }], [],
        ]
      })
      const measure = (): void => {
        setWidth(available())
        setHeight(ctx.renderer.height)
      }
      ctx.renderer.on('resize', measure)
      onCleanup((): void => { ctx.renderer.off('resize', measure) })
      return node as unknown as JSX.Element
    }, resolve)
    dialog.set({ size, centered: true })
  })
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
  paint(ctx, node, () => {
    const lines = rows(width())
    setProp(node, 'height', lines.length)
    return lines
  })
  return node
}

function paint(ctx: Context, node: Node, rows: () => Rows): void {
  insert(node, () => {
    const lines = rows()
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
}
