// OpenCode provides this native peer at runtime. Node's offline test install omits it.
declare module '@opentui/solid' {
  interface TextNode { readonly id: string, readonly y: number }
  export function createElement(tag: 'text' | 'span'): TextNode
  export function insert(node: TextNode, accessor: () => string | TextNode[]): void
  export function setProp(node: TextNode, name: 'height' | 'width' | 'wrapMode', value: number | string): void
  export function setProp(node: TextNode, name: 'onSizeChange', value: () => void): void
  export function setProp(node: TextNode, name: 'onMouseDown', value: (event: { button: number, y: number }) => void): void
  export function setProp(node: TextNode, name: 'style', value: { fg: unknown, bold: boolean }, previous: object): void
}
