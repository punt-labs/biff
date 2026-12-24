import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { json } from 'node:stream/consumers'

/**
 * @param {(body: unknown, req: import('node:http').IncomingMessage, res: import('node:http').ServerResponse) => void} handle
 * @returns {import('node:http').Server}
 */
export function jsonServer(handle) {
  return createServer((req, res) => {
    if (req.method !== 'POST') {
      res.writeHead(405).end()
      return
    }
    void json(req)
      .then((body) => handle(body, req, res))
      .catch(
        /** @param {unknown} error */ (error) => {
          res.destroy()
          queueMicrotask(() => {
            throw error
          })
        },
      )
  })
}

/** @param {string | {port: number} | null} address @returns {number} */
export function port(address) {
  assert.ok(address && typeof address === 'object', 'Expected a listening TCP server')
  return address.port
}

/** @template T @param {T | undefined | null} value @returns {NonNullable<T>} */
export function required(value) {
  assert.ok(value != null, 'Missing fixture value')
  return value
}
