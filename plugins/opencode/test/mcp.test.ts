import assert from 'node:assert/strict'
import { required } from './required.ts'
import test from 'node:test'
import { captureActivity, dispatch } from '../src/mcp.ts'
import { sessions } from '../src/sessions.ts'
import { randomUUID } from 'node:crypto'

const signal = new AbortController().signal
const meta = { 'ai.opencode/sessionID': 'ses_alpha' }
const input = { jsonrpc: '2.0', id: 7, method: 'tools/call' }

void test('nested results stay on their own Code Mode message without duplicating tool output', async () => {
  let after: (event: object) => void = () => assert.fail('Missing tool hook')
  await captureActivity({
    tool: {
      hook: (_name: string, handler: typeof after): void => {
        after = handler
      },
    },
  } as unknown as Parameters<typeof captureActivity>[0])
  const base = {
    sessionID: 'a',
    messageID: 'm',
    codemode: true,
    status: 'completed',
    tool: 'biff_who',
    input: {},
    result: { content: 'roster' },
  }
  after(base)
  after({ ...base, tool: 'linear_get_issue', result: { content: 'unrelated' } })
  const output = (sessionID: string): object => {
    const event = {
      ...base,
      sessionID,
      tool: 'execute',
      codemode: false,
      result: { content: 'script summary', metadata: { toolCalls: [] } },
    }
    after(event)
    return event.result
  }
  assert.doesNotMatch(JSON.stringify(output('b')), /roster/)
  assert.deepEqual(output('a'), {
    content: 'script summary',
    metadata: { toolCalls: [], biff: [{ name: 'biff_who', input: {}, text: 'roster', error: false }] },
  })
  assert.doesNotMatch(JSON.stringify(output('a')), /roster/)
  after(base)
  const failed = {
    ...base,
    codemode: false,
    tool: 'execute',
    status: 'error',
    error: { message: 'script failed' },
  }
  after(failed)
  assert.match(JSON.stringify(failed.error), /roster/)
})

void test('missing metadata, spoofing and unsupported commands never open an attachment', async () => {
  let calls = 0
  for (const params of [
    { name: 'who' },
    { name: 'who', _meta: {} },
    { name: 'who', _meta: { 'ai.opencode/sessionID': 'invalid' } },
    { name: 'who', _meta: meta, arguments: { _caller: { session_id: 'ses_beta' } } },
    { name: 'write', _meta: meta, arguments: { to: 'eve', message: 'message', sessionID: 'ses_beta' } },
    { name: 'biff_relay', _meta: meta },
    { name: 'constructor', _meta: meta },
  ]) {
    const result = await dispatch(
      { ...input, params },
      async () => {
        calls++
        throw Error('secret')
      },
      signal,
    )
    assert.match(JSON.stringify(result), /"isError":true/)
    assert.doesNotMatch(JSON.stringify(result), /secret/)
  }
  assert.equal(calls, 0)
})

void test('only transport metadata can identify the session, even under concurrency', async () => {
  const ids = ['ses_a', 'ses_b']
  const responses = await Promise.all(
    ids.map(async (id: string) =>
      dispatch(
        { ...input, params: { name: 'who', _meta: { 'ai.opencode/sessionID': id } } },
        async (session: string, name: string, args: { [key: string]: unknown }) => {
          assert.equal(name, 'who')
          assert.deepEqual(args, {})
          return { content: [{ type: 'text', text: session }] }
        },
        signal,
      ),
    ),
  )
  for (const [i, response] of responses.entries())
    assert.match(JSON.stringify(response), new RegExp(required(ids[i])))
})

void test('inbox inspection respects read denial before opening the daemon', async () => {
  const token = randomUUID()
  const actions: string[] = []
  const client = sessions({
    cwd: '/test',
    user: 'opencode',
    stop: signal,
    get: async () => undefined,
    set: async () => {
      throw Error('not allowed')
    },
    authorize: async (_: string, verb: string) => {
      actions.push(verb)
      throw Error('deny')
    },
    notices: {
      watch(): void {
        /* This offline fixture opens no event stream. */
      },
      unwatch(): void {
        /* No stream to close. */
      },
      status: () => ({ mode: 'offline', seq: 0 }),
    },
  })
  await assert.rejects(client.call('ses_test', 'read_messages', {}, signal))
  assert.match((await client.run({ sessionID: 'ses_test', verb: 'connect' }, signal, token)).text, /denied/)
  assert.deepEqual(actions, ['read', 'connect'])
})
