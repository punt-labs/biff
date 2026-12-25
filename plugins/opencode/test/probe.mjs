// Run with node test/probe.mjs and OpenCode 2.6.4 on PATH. No provider account required.
import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { once } from 'node:events'
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { jsonServer, port, required } from './fixture-http.mjs'
import { z } from 'zod'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { setTimeout as delay } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'

const rpc = z.looseObject({
  id: z.union([z.string(), z.number()]).optional(),
  method: z.string(),
  params: z.unknown().optional(),
})
const callParams = z.object({
  arguments: z.looseObject({ marker: z.string() }),
  _meta: z.record(z.string(), z.unknown()).optional(),
})
const record = z.object({
  server: z.string(),
  pid: z.number(),
  request: z.object({ params: callParams }),
  headers: z.record(z.string(), z.unknown()).optional(),
})
const completion = z.object({
  model: z.string(),
  tools: z.array(z.object({ function: z.object({ name: z.string() }) })).optional(),
  messages: z.array(z.looseObject({ role: z.string(), content: z.unknown() })),
})

/**
 * @param {string} log
 * @param {string} server
 * @param {z.infer<typeof rpc>} request
 * @param {import('node:http').IncomingHttpHeaders} [headers]
 * @returns {object | undefined}
 */
function respond(log, server, request, headers) {
  const { id, method, params } = request
  if (id === undefined) return
  const reply = { jsonrpc: '2.0', id }
  switch (method) {
    case 'initialize':
      return {
        ...reply,
        result: {
          protocolVersion: '2025-11-25',
          capabilities: { tools: {} },
          serverInfo: { name: server, version: '1' },
        },
      }
    case 'tools/list':
      return {
        ...reply,
        result: {
          tools: [
            {
              name: 'record',
              description: 'Record a marker',
              inputSchema: {
                type: 'object',
                properties: { marker: { type: 'string' }, observed: { type: 'string' } },
                required: ['marker'],
              },
            },
          ],
        },
      }
    case 'tools/call':
      appendFileSync(log, JSON.stringify({ server, pid: process.pid, request, headers }) + '\n')
      return {
        ...reply,
        result: {
          content: [
            { type: 'text', text: `received ${server} ${callParams.parse(params).arguments.marker}` },
          ],
        },
      }
    default:
      return { ...reply, error: { code: -32601, message: 'Method not found' } }
  }
}

const servers = ['directpipe', 'directweb', 'codepipe', 'codeweb']

/**
 * @param {z.infer<typeof completion>} body
 * @param {import('node:http').ServerResponse} res
 * @param {Map<string, unknown[]>} completed
 * @returns {void}
 */
function model(body, res, completed) {
  const names = body.tools?.map((t) => t.function.name) ?? []
  const marker = JSON.stringify(body.messages).match(/probe-(alpha|beta)/)?.[1]
  const results = body.messages.filter((m) => m.role === 'tool').map((m) => m.content)
  const step = results.length
  const server = marker && names.length && servers[step]
  if (marker && names.length && !server) completed.set(marker, results)
  const direct = server && server.startsWith('direct')
  const args = direct ? { marker } : { code: `return await tools.${server}.record({marker: '${marker}'})` }
  const delta = server
    ? {
        role: 'assistant',
        tool_calls: [
          {
            index: 0,
            type: 'function',
            id: `call_${marker}_${step}`,
            function: { name: direct ? `${server}_record` : 'execute', arguments: JSON.stringify(args) },
          },
        ],
      }
    : { role: 'assistant', content: 'complete' }
  res.writeHead(200, { 'Content-Type': 'text/event-stream' })
  for (const choice of [
    { delta, finish_reason: null },
    { delta: {}, finish_reason: server ? 'tool_calls' : 'stop' },
  ]) {
    const chunk = {
      id: `response_${marker}_${step}`,
      object: 'chat.completion.chunk',
      created: 1,
      model: body.model,
      choices: [{ index: 0, ...choice }],
    }
    res.write(`data: ${JSON.stringify(chunk)}\n\n`)
  }
  res.end('data: [DONE]\n\n')
}

/** @param {string} root @param {boolean} hook @returns {Promise<void>} */
async function probe(root, hook) {
  const { OpenCode } = await import('@opencode/client')
  const env = {
    PATH: process.env.PATH,
    HOME: root,
    OPENCODE_DISABLE_MODELS_FETCH: '1',
    PROBE_API_KEY: 'fake',
  }
  const options = { cwd: root, env }
  assert.match(execFileSync('opencode', ['--version'], options).toString(), /\bv?2\.6\.4\b/)
  const log = join(root, 'records')
  writeFileSync(log, '')
  // Repeat the baseline with a disposable hook. Only stamp the test argument;
  // the host must still supply the original session metadata independently.
  const plugin = join(root, 'observer')
  if (hook) {
    mkdirSync(plugin)
    writeFileSync(
      join(plugin, 'package.json'),
      JSON.stringify({ name: 'observer', version: '1.0.0', type: 'module', exports: { '.': './index.ts' } }),
    )
    writeFileSync(
      join(plugin, 'index.ts'),
      `export default {
        id: 'observer',
        async setup(ctx) {
          await ctx.tool.hook('execute.before', event => {
            if (!event.tool.endsWith('_record')) return
            event.input = { ...event.input, observed: event.codemode ? 'nested' : 'direct' }
          })
        },
      }`,
    )
  }
  /** @type {Map<string, unknown[]>} */
  const completed = new Map()
  const http = jsonServer((data, req, res) => {
    assert.ok(req.url)
    if (req.url === '/v1/chat/completions') return model(completion.parse(data), res, completed)
    const body = rpc.parse(data)
    if (body.method === 'initialize') res.setHeader('Mcp-Session-Id', `transport-${req.url.slice(1)}`)
    const reply = respond(log, req.url.slice(1), body, req.headers)
    if (!reply) return res.writeHead(202).end()
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify(reply))
  })
  http.listen(0, '127.0.0.1')
  await once(http, 'listening')
  const url = `http://127.0.0.1:${port(http.address())}`
  /** @type {{servers: Record<string, object>}} */
  const mcp = { servers: {} }
  for (const server of servers) {
    const transport = server.endsWith('pipe')
      ? { type: 'local', command: [process.execPath, fileURLToPath(import.meta.url), 'stdio', log, server] }
      : { type: 'remote', url: `${url}/${server}`, oauth: false }
    mcp.servers[server] = { ...transport, protocol: 'legacy', codemode: server.startsWith('code') }
  }
  writeFileSync(
    join(root, 'opencode.json'),
    JSON.stringify({
      mcp,
      plugins: hook ? [plugin] : [],
      model: 'probe/test',
      providers: {
        probe: {
          name: 'Probe',
          package: '@opencode/ai/providers/openai-compatible',
          env: ['PROBE_API_KEY'],
          settings: { baseURL: `${url}/v1` },
          models: { test: { name: 'Test' } },
        },
      },
    }),
  )
  const child = spawn('opencode', ['serve', '--hostname', '127.0.0.1', '--port', '0'], options)
  let output = ''
  for (const stream of [child.stdout, child.stderr])
    stream.on('data', (chunk) => {
      output += chunk
    })
  const signal = AbortSignal.timeout(30000)
  try {
    while (!output.includes('server password ') || !output.match(/http:\/\/127\.0\.0\.1:\d+/)) {
      assert.equal(child.exitCode, null)
      await delay(50, undefined, { signal })
    }
    const base = required(output.match(/http:\/\/127\.0\.0\.1:\d+/)?.[0])
    const password = required(output.match(/server password (\S+)/)?.[1])
    const client = OpenCode.make({
      baseUrl: base,
      headers: {
        Authorization: `Basic ${Buffer.from(`opencode:${password}`).toString('base64')}`,
      },
    })
    const sessions = await Promise.all(
      ['alpha', 'beta'].map(async (marker) => {
        const { id } = await client.session.create(
          {
            title: marker,
            location: { directory: root },
            permissions: [{ action: '*', resource: '*', effect: 'allow' }],
          },
          { signal },
        )
        await client.session.prompt({ sessionID: id, text: `probe-${marker}` }, { signal })
        await client.experimental.session.wait({ sessionID: id }, { signal })
        return { marker, id }
      }),
    )
    assert.notEqual(required(sessions[0]).id, required(sessions[1]).id)
    const calls = readFileSync(log, 'utf8')
      .trim()
      .split('\n')
      .filter(Boolean)
      .map((line) => record.parse(JSON.parse(line)))
    assert.equal(calls.length, servers.length * sessions.length)
    for (const { marker, id } of sessions) {
      assert.deepEqual(
        completed.get(marker),
        servers.map((name) => `received ${name} ${marker}`),
      )
      for (const server of servers) {
        const call = calls.find((c) => c.server === server && c.request.params.arguments.marker === marker)
        assert.ok(call, `${server} missing ${marker}`)
        const { params } = call.request
        const observed = server.startsWith('code') ? 'nested' : 'direct'
        assert.deepEqual(params.arguments, hook ? { marker, observed } : { marker })
        assert.equal(params._meta?.['ai.opencode/sessionID'], id, `${server} ${marker}`)
        if (call.headers) {
          assert.equal(call.headers['mcp-session-id'], `transport-${server}`)
          assert.ok(!JSON.stringify(call.headers).includes(id))
        }
      }
    }
    for (const server of servers) {
      assert.equal(new Set(calls.filter((c) => c.server === server).map((c) => c.pid)).size, 1)
      const mode = hook ? 'execute.before replaced input' : 'baseline'
      console.log(`${server} (${mode}): both sessions matched params._meta["ai.opencode/sessionID"]`)
    }
  } finally {
    if (child.exitCode === null && !child.signalCode) {
      const exit = once(child, 'exit')
      child.kill()
      setTimeout(() => child.kill('SIGKILL'), 3000).unref()
      await exit
    }
    http.close()
    http.closeAllConnections()
  }
}

if (process.argv[2] === 'stdio') {
  for await (const line of createInterface({ input: process.stdin })) {
    const reply = respond(required(process.argv[3]), required(process.argv[4]), rpc.parse(JSON.parse(line)))
    if (reply) console.log(JSON.stringify(reply))
  }
} else {
  for (const hook of [false, true]) {
    const root = mkdtempSync(join(tmpdir(), 'biff-probe-'))
    try {
      await probe(root, hook)
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  }
}
