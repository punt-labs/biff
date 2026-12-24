// Node's TypeScript loader refuses to strip types inside installed packages.
// Keep this process limited to framing. The server plugin owns all authority.
import { connect } from 'node:net'
import { createInterface } from 'node:readline'

/** @type {Map<unknown, import('node:net').Socket>} */
const pending = new Map()
const lines = createInterface({ input: process.stdin })
lines.on('close', () => {
  for (const socket of pending.values()) socket.destroy()
})
lines.on('line', (line) => {
  /** @type {unknown} */
  let request
  try {
    request = JSON.parse(line)
  } catch {
    return
  }
  if (!request || typeof request !== 'object' || !('method' in request) || !request.method) return
  if (request.method === 'notifications/cancelled' && 'params' in request) {
    const { params } = request
    if (params && typeof params === 'object' && 'requestId' in params)
      pending.get(params.requestId)?.destroy()
  }
  if (!('id' in request) || request.id == null) return
  const { id } = request
  const path = process.argv[2]
  if (path === undefined) throw new TypeError('Missing Biff socket path')
  const socket = connect(path)
  pending.set(id, socket)
  socket.on('error', () => socket.destroy())
  socket.setEncoding('utf8')
  let result = ''
  socket.on('data', (chunk) => {
    result += chunk
  })
  socket.on('close', () => {
    pending.delete(id)
    process.stdout.write(
      result.endsWith('\n')
        ? result
        : JSON.stringify({
            jsonrpc: '2.0',
            id,
            error: { code: -32603, message: 'Biff transport interrupted. Check delivery before retrying.' },
          }) + '\n',
    )
  })
  socket.write(line + '\n')
})
