// This import must be static so OpenCode resolves its bundled OpenTUI runtime.
import { createElement, insert, setProp } from '@opentui/solid'

export function textNode(text: () => string, compact = false): ReturnType<typeof createElement> {
  const node = createElement('text')
  if (compact) setProp(node, 'flexShrink', 0)
  insert(node, text)
  return node
}
