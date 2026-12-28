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
      session: {
        hook: t.mock.fn(),
        list: (): { data: never[]; cursor: object } => ({ data: [], cursor: {} }),
      },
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
    const request = async (method: string, id: number): Promise<unknown> => {
      const response = once(lines, 'line')
      bridge.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method }) + '\n')
      const [body] = z.tuple([z.string()]).parse(await response)
      return JSON.parse(body)
    }
    const hello = z.object({
      id: z.literal(5),
      result: z.object({ serverInfo: z.object({ name: z.literal('biff') }) }),
    })
    assert.ok(hello.safeParse(await request('initialize', 5)).success)
    const catalog = z.object({
      id: z.literal(6),
      result: z.object({ tools: z.array(z.object({ name: z.string() })) }),
    })
    assert.ok(
      catalog
        .parse(await request('tools/list', 6))
        .result.tools.some((tool: { name: string }) => tool.name === 'read_messages'),
    )
    assert.deepEqual(await request('unknown', 7), {
      jsonrpc: '2.0',
      id: 7,
      error: { code: -32601, message: 'Method not found' },
    })
    assert.equal(ctx.permission.hook.mock.callCount(), 1)
    assert.equal(ctx.rpc.register.mock.callCount(), 1)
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
  const { statusNode, activity, textNode } = await import('../src/renderer.ts')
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
  node.isDestroyed = false
  // A remount reuses this renderer's measurement; a new terminal has none.
  createRoot((dispose: () => void): void => {
    const initialLayout = root.on
    root.on = (): void => undefined
    const delayed = { renderer: { root: { on: t.mock.fn(), off: t.mock.fn() } } }
    const widths: number[] = []
    const labels = (width: number): { text: string }[][] => {
      widths.push(width)
      return [[{ text: '0 unread' }], [{ text: '/biff/wake' }]]
    }
    statusNode(delayed as unknown as typeof ctx, 'sidebar', labels, toggle)
    assert.deepEqual(widths, [])
    statusNode(ctx, 'sidebar', labels, toggle)
    assert.deepEqual(widths, [50])
    root.on = initialLayout
    dispose()
  })
  const measured = t.mock.fn()
  const remove = t.mock.fn()
  const tool = {
    type: 'tool',
    name: 'biff_who',
    state: { status: 'completed', content: [{ type: 'text', text: 'kai:tty1' }] },
  }
  const list = t.mock.fn(() => [{ type: 'assistant', content: [tool, tool, tool] }])
  const panel = {
    renderer: { root, height: 3 },
    theme: { text: { base: 'white', muted: 'gray', feedback: { success: { base: 'green' } } } },
    ui: {
      router: { current: () => ({ type: 'session', sessionID: 'active' }) },
      slot: ({ render }: { render(input: { sessionID: string }): unknown }) => {
        assert.equal(render({ sessionID: 'other' }), node)
        assert.equal(list.mock.callCount(), 0)
        assert.equal(render({ sessionID: 'active' }), node)
        return remove
      },
    },
    keymap: {
      commands: () => [{ id: 'session.verbosity.cycle', title: 'Verbosity: High' }],
      layer: (build: () => { enabled(): boolean; commands: { run(): void | false }[] }): void => {
        const layer = build()
        if (layer.enabled()) {
          assert.equal(layer.commands.length, 2)
          for (const command of layer.commands) assert.equal(command.run(), undefined)
        }
      },
    },
    data: { session: { message: { list } } },
  }
  createRoot((dispose: () => void): void => {
    const context = panel as unknown as Parameters<typeof activity>[0]
    assert.equal(
      textNode(context, () => [[{ text: 'Online', tone: 'success', bold: true }]]),
      node,
    )
    assert.deepEqual(properties.get('style'), { fg: 'green', bold: true })
    const detach = activity(context, measured)
    assert.equal(list.mock.callCount(), 1)
    assert.equal(properties.get('height'), 2)
    assert.deepEqual(
      measured.mock.calls.map((call: { arguments: unknown[] }) => call.arguments),
      [[50], [50]],
    )
    detach()
    dispose()
    assert.equal(remove.mock.callCount(), 1)
    assert.equal(root.off.mock.callCount(), 4)
  })
})
