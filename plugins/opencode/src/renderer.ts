// This import must be static so OpenCode resolves its bundled OpenTUI runtime.
import { createElement, insert } from '@opentui/solid'

export function textNode(text: () => string) {
  const node = createElement('text')
  insert(node, text)
  return node
}
