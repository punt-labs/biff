import type { TestContext } from 'node:test'
import type { Segment } from '../src/footer.ts'
import assert from 'node:assert/strict'
import test from 'node:test'
import { createComputed, createRoot, createSignal } from 'solid-js/dist/solid.js'

void test('the collapsed sidebar repaints after access returns without a click', async (t: TestContext) => {
  // Load the footer with the TUI's reactive Solid runtime instead of Node's server renderer.
  t.mock.module('solid-js', { namedExports: { createSignal } })
  const { observe } = await import('../src/footer.ts')
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const status = JSON.stringify({ address: 'kai:tty3', unread: 4, talk: false, wall: false, enabled: true })
  let reads = 0
  const watch = observe(
    () => 'bound',
    async () => (++reads === 1 ? 'Access denied.' : status),
  )
  let painted = ''
  const dispose = createRoot((stop: () => void): (() => void) => {
    createComputed((): void => {
      painted = watch
        .rows('sidebar', 48, false)
        .flat()
        .map((part: Segment) => part.text)
        .join('')
    })
    return stop
  })
  t.after((): void => {
    dispose()
    watch.dispose()
  })
  await watch.refresh()
  assert.match(painted, /\/biff\/status/)
  assert.doesNotMatch(painted, /access denied/i)
  t.mock.timers.tick(500)
  await new Promise<void>((resolve: () => void): void => {
    setImmediate(resolve)
  })
  assert.equal(reads, 2)
  assert.match(watch.text(), /4 unread/)
  assert.match(painted, /▶ Biff \(4 unread/)
})
