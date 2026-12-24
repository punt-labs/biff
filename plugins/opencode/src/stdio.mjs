// Node's TypeScript loader refuses to strip types inside installed packages.
// Keep this process limited to framing. The server plugin owns all authority.
import { connect } from 'node:net'
import { createInterface } from 'node:readline'
import { lstatSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, join } from 'node:path'

// The plugin creates a private directory for one Unix socket. No TCP endpoint
// or arbitrary filesystem destination is a valid stdio transport.
function privateSocket() {
  const arg = process.argv[2] ?? ''
  const name = basename(dirname(arg))
  const dir = join(tmpdir(), name)
  const path = join(dir, 'rpc')
  if (!/^biff-oc-[A-Za-z0-9]{6}$/.test(name) || arg !== path) throw Error('Invalid Biff socket')
  const parent = lstatSync(dir)
  const endpoint = lstatSync(path)
  const uid = process.getuid?.()
  if (
    !parent.isDirectory() ||
    parent.uid !== uid ||
    (parent.mode & 0o077) !== 0 ||
    !endpoint.isSocket() ||
    endpoint.uid !== uid
  )
    throw Error('Invalid Biff socket')
  return path
}
const path = privateSocket()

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
  const socket = connect({ path })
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
