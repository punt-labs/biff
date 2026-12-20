// Node's TypeScript loader refuses to strip types inside installed packages.
// Keep this process limited to framing. The server plugin owns all authority.
import { connect } from 'node:net'
import { createInterface } from 'node:readline'

const pending = new Map()
const lines = createInterface({ input: process.stdin })
lines.on('close', () => { for (const socket of pending.values()) socket.destroy() })
lines.on('line', line => {
  let request
  try { request = JSON.parse(line) } catch { return }
  if (request?.method === 'notifications/cancelled') pending.get(request.params?.requestId)?.destroy()
  if (request?.id == null || !request.method) return
  const socket = connect(process.argv[2])
  pending.set(request.id, socket)
  socket.on('error', () => socket.destroy())
  socket.setEncoding('utf8')
  let result = ''
  socket.on('data', chunk => { result += chunk })
  socket.on('close', () => {
    pending.delete(request.id)
    process.stdout.write(result.endsWith('\n') ? result : JSON.stringify({ jsonrpc: '2.0', id: request.id,
      error: { code: -32603, message: 'Biff transport interrupted. Check delivery before retrying.' } }) + '\n')
  })
  socket.write(line + '\n')
})
