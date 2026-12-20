// OpenCode provides this native peer at runtime. Node's offline test install omits it.
declare module '@opentui/solid' {
  interface TextNode { readonly id: string }
  export function createElement(tag: 'text'): TextNode
  export function insert(node: TextNode, accessor: () => string): void
  export function setProp(node: TextNode, name: 'flexShrink', value: number): number
}
