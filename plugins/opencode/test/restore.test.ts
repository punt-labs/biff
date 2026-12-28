import assert from 'node:assert/strict'
import test, { type TestContext } from 'node:test'
import { restoreSessions } from '../src/index.ts'

type Context = Parameters<typeof restoreSessions>[0]
const session = { id: 'a', projectID: 'repo', location: { directory: '/repo' }, time: {} }

void test('remote workspaces never start local discovery or need cancellation', (t: TestContext): void => {
  const list = t.mock.fn((): object => ({ data: [], cursor: {} }))
  const ctx = { location: { workspaceID: 'remote' }, session: { list } }
  const retire = restoreSessions(
    ctx as unknown as Context,
    { restore: t.mock.fn() },
    new AbortController().signal,
  )
  retire('a')
  assert.equal(list.mock.callCount(), 0)
})

void test('startup retries listing and storage separately, pages through only this checkout, and stops on disposal', async (t: TestContext): Promise<void> => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  t.mock.method(console, 'warn', (): void => {
    /* Deliberate transient failures. */
  })
  const stop = new AbortController()
  const seen: string[] = []
  const pages: (string | undefined)[] = []
  const ctx = {
    location: { directory: '/repo', project: { id: 'repo' } },
    session: {
      list({ cursor }: { cursor?: string }): object {
        pages.push(cursor)
        if (pages.length === 1) throw Error('temporarily offline')
        if (cursor) return { data: [{ ...session, id: 'b' }], cursor: {} }
        return {
          data: [
            session,
            { ...session, id: 'child', parentID: 'a' },
            { ...session, id: 'archived', time: { archived: 0 } },
            { ...session, id: 'other', projectID: 'another' },
            { ...session, id: 'moved', location: { directory: '/there' } },
            { ...session, id: 'remote', location: { directory: '/repo', workspaceID: 'remote' } },
          ],
          cursor: { next: 'page2' },
        }
      },
    },
  }
  const agent = {
    async restore(id: string): Promise<void> {
      seen.push(id)
      if (id === 'a') throw Error('storage temporarily unavailable')
    },
  }
  const advance = async (ms: number): Promise<void> => {
    t.mock.timers.tick(ms)
    await new Promise<void>((resolve: () => void): void => {
      setImmediate(resolve)
    })
  }
  const retire = restoreSessions(ctx as unknown as Context, agent, stop.signal)
  await advance(0)
  assert.deepEqual(seen, [])
  await advance(500)
  assert.deepEqual(pages, [undefined, undefined, 'page2'])
  assert.deepEqual(seen, ['a', 'b'])
  await advance(500)
  assert.deepEqual(seen, ['a', 'b', 'a'])
  retire('a')
  await advance(1000)
  assert.equal(seen.length, 3)
  stop.abort()
  await advance(30000)
  assert.equal(seen.length, 3)
})
