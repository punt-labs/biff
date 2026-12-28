// This import must be static so OpenCode resolves its bundled OpenTUI runtime.
import { createElement, insert, setProp } from '@opentui/solid'
import type { MouseEvent, Renderable } from '@opentui/core'
import type { Context } from '@opencode/plugin/tui/context'
import { createMemo, createSignal, onCleanup, type JSX } from 'solid-js'
import { agentRows } from './results.ts'
import type { Placement, Rows, Segment } from './footer.ts'

type Node = ReturnType<typeof createElement>

// The peer returns BaseRenderable for every tag. Only layout nodes expose geometry.
function isLayoutNode(node: Node): node is Node & Pick<Renderable, 'width' | 'y' | 'isDestroyed'> {
  return (
    'isDestroyed' in node &&
    typeof node.isDestroyed === 'boolean' &&
    !node.isDestroyed &&
    'width' in node &&
    typeof node.width === 'number' &&
    'y' in node &&
    typeof node.y === 'number'
  )
}

export function activity(ctx: Context, measured: (width: number) => void): () => void {
  let warned = false
  return ctx.ui.slot({
    prepend: 'session.composer.top',
    render: (input: { readonly sessionID: string }): JSX.Element => {
      let mounted = true
      const active = (): boolean => {
        const route = ctx.ui.router.current()
        return mounted && route.type === 'session' && route.sessionID === input.sessionID
      }
      const [width, setWidth] = createSignal(70)
      const [height, setHeight] = createSignal(ctx.renderer.height)
      const [offset, setOffset] = createSignal(0)
      const data = createMemo((): Rows => {
        const id = input.sessionID
        if (!active()) return []
        const level =
          ctx.keymap
            .commands()
            .find(
              (c: import('@opencode/plugin/tui/context').KeymapCommand) => c.id === 'session.verbosity.cycle',
            )?.title ?? ''
        if (level && !/^Verbosity: (Low|Medium|High)$/.test(level) && !warned) {
          warned = true
          console.warn('Biff: unknown OpenCode verbosity label; using native tool display')
        }
        return agentRows(ctx.data.session.message.list(id), level, width())
      })
      const page = (): number => Math.max(1, Math.floor(height() / 3))
      const last = (): number => Math.max(0, data().length - page())
      const start = (): number => Math.min(offset(), last())
      const scroll = (delta: number): void => {
        setOffset(Math.max(0, Math.min(last(), start() + delta)))
      }
      // OpenCode disposes layers with their Solid owner. Keep the enable predicate
      // independent of commands() to avoid recursively evaluating the keymap.
      ctx.keymap.layer(() => ({
        enabled: active,
        commands: [
          { bind: 'alt+up', run: (): void | false => (last() ? scroll(-page()) : false) },
          { bind: 'alt+down', run: (): void | false => (last() ? scroll(page()) : false) },
        ],
      }))
      const node = createElement('text')
      setProp(node, 'width', '100%')
      setProp(node, 'wrapMode', 'none')
      paint(ctx, node, (): Rows => {
        const lines = data().slice(start(), start() + page())
        if (last())
          lines.push([
            {
              text: `${start() + 1}–${start() + lines.length}/${data().length} · alt+↑↓ scroll`,
              tone: 'muted',
            },
          ])
        setProp(node, 'height', lines.length)
        return lines
      })
      function measure(): void {
        if (!isLayoutNode(node) || !node.width) return
        measured(node.width)
        setWidth(Math.max(1, node.width - 1))
        setHeight(ctx.renderer.height)
      }
      ctx.renderer.root.on('layout-changed', measure)
      onCleanup((): void => {
        mounted = false
        ctx.renderer.root.off('layout-changed', measure)
      })
      return node as unknown as JSX.Element
    },
  })
}

export function textNode(ctx: Context, rows: () => Rows): Node {
  const node = createElement('text')
  setProp(node, 'wrapMode', 'none')
  setProp(node, 'width', '100%')
  paint(ctx, node, rows)
  return node
}

// The host can remount a populated sidebar before the next layout event.
const sidebarWidths = new WeakMap<Context['renderer'], number>()

export function statusNode(
  ctx: Context,
  placement: Placement,
  rows: (width: number) => Rows,
  toggle: () => void,
): ReturnType<typeof createElement> {
  const node = createElement('text')
  const [width, setWidth] = createSignal(placement === 'sidebar' ? sidebarWidths.get(ctx.renderer) : 55)
  setProp(node, 'wrapMode', 'none')
  setProp(node, 'width', '100%')
  if (placement === 'sidebar') {
    setProp(node, 'onMouseDown', (event: MouseEvent): void => {
      if (event.button === 0 && isLayoutNode(node) && event.y === node.y) toggle()
    })
  }
  const measure = (): void => {
    if (!isLayoutNode(node) || node.width < 1) return
    const measured = Math.floor(node.width)
    if (placement === 'sidebar') sidebarWidths.set(ctx.renderer, measured)
    setWidth(measured)
  }
  ctx.renderer.root.on('layout-changed', measure)
  onCleanup((): void => {
    ctx.renderer.root.off('layout-changed', measure)
  })
  paint(ctx, node, () => {
    const measured = width()
    if (measured === undefined) return []
    const lines = rows(measured)
    setProp(node, 'height', lines.length)
    return lines
  })
  return node
}

function paint(ctx: Context, node: Node, rows: () => Rows): void {
  insert(node, () => {
    const lines = rows()
    return lines
      .flatMap((line: Segment[], i: number) => (i ? [{ text: '\n' }, ...line] : line))
      .map(({ text, tone, bold }: Segment) => {
        const span = createElement('span')
        if (tone || bold) {
          const fg = !tone
            ? ctx.theme.text.base
            : tone === 'muted'
              ? ctx.theme.text.muted
              : ctx.theme.text.feedback[tone].base
          setProp(span, 'style', { fg, bold: !!bold }, {})
        }
        insert(span, () => text)
        return span
      })
  })
}
