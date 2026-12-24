import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { test, type TestContext } from 'node:test'
import { createRoot } from 'solid-js'
import { z } from 'zod'
import plugin from '../src/index.ts'
import { fileURLToPath } from 'node:url'

void test('stdio refuses a socket outside the server private directory before reading input', (): void => {
  const entry = fileURLToPath(new URL('../src/stdio.mjs', import.meta.url))
  for (const path of ['4040', '/tmp/foreign/rpc', 'rpc', 'http://127.0.0.1/']) {
    const child = spawnSync(process.execPath, [entry, path], { input: '', encoding: 'utf8', timeout: 5000 })
    assert.equal(child.status, 1)
    assert.match(child.stderr, /Invalid Biff socket/)
  }
})

void test(
  'server registers a private stdio bridge that answers an MCP ping',
  { timeout: 10000 },
  async (t: TestContext): Promise<void> => {
    const entries = new Map<string, unknown>()
    const ctx = {
      location: { directory: process.cwd(), project: { directory: process.cwd() } },
      tool: { hook: t.mock.fn() },
      permission: { hook: t.mock.fn() },
      session: { hook: t.mock.fn() },
      event: { subscribe: (): never[] => [] },
      rpc: { register: t.mock.fn() },
      mcp: { transform: (edit: (editor: Map<string, unknown>) => void): void => edit(entries) },
    }
    // Only the setup hooks are supplied; no client, model or live session is used.
    const dispose = await plugin.setup(ctx as unknown as Parameters<typeof plugin.setup>[0])
    assert.ok(dispose)
    t.after(dispose)
    const {
      command: [, entry, socket],
    } = z
      .object({
        command: z.tuple([z.literal('node'), z.string(), z.string()]),
        pool: z.literal(false),
      })
      .parse(entries.get('biff'))
    assert.ok(entry.endsWith('/src/stdio.mjs'))
    const bridge = spawn(process.execPath, [entry, socket])
    t.after((): void => {
      if (bridge.exitCode === null) bridge.kill()
    })
    const lines = createInterface({ input: bridge.stdout })
    const reply = once(lines, 'line')
    bridge.stdin.write('invalid\n{"jsonrpc":"2.0","id":4,"method":"ping"}\n')
    const [line] = z.tuple([z.string()]).parse(await reply)
    assert.deepEqual(JSON.parse(line), { jsonrpc: '2.0', id: 4, result: {} })
    const exit = once(bridge, 'exit')
    bridge.stdin.end()
    assert.deepEqual(await exit, [0, null])
  },
)

void test('renderer honors measured width and toggles only on the live heading', async (t: TestContext): Promise<void> => {
  const properties = new Map<string, unknown>()
  const node = { width: 50, y: 8, isDestroyed: false }
  t.mock.module('@opentui/solid', {
    namedExports: {
      createElement: (tag: string): object => (tag === 'text' ? node : {}),
      setProp: (_: unknown, key: string, value: unknown): void => {
        properties.set(key, value)
      },
      insert: (_: unknown, value: () => unknown): unknown => value(),
    },
  })
  const { statusNode } = await import('../src/renderer.ts')
  const root = {
    on: (name: string, measure: () => void): void => {
      assert.equal(name, 'layout-changed')
      measure()
    },
    off: t.mock.fn(),
  }
  const toggle = t.mock.fn()
  // The native rendering library is supplied by the terminal, tested by test:installed.
  const ctx = { renderer: { root } } as unknown as Parameters<typeof statusNode>[0]
  createRoot((dispose: () => void): void => {
    const rendered = statusNode(
      ctx,
      'sidebar',
      (width: number) => {
        assert.equal(width, 50)
        return [[{ text: 'Biff' }]]
      },
      toggle,
    )
    assert.equal(rendered, node)
    const click = z
      .custom<(event: { button: number; y: number }) => void>(
        (value: unknown): boolean => typeof value === 'function',
      )
      .parse(properties.get('onMouseDown'))
    click({ button: 0, y: 7 })
    click({ button: 1, y: 8 })
    click({ button: 0, y: 8 })
    node.isDestroyed = true
    click({ button: 0, y: 8 })
    assert.equal(toggle.mock.callCount(), 1)
    dispose()
    assert.equal(root.off.mock.callCount(), 1)
  })
})
