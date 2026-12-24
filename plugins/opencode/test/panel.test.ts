import type { Rows } from '../src/footer.ts'
import type { Segment } from '../src/footer.ts'
import assert from 'node:assert/strict'
import { required } from './required.ts'
import test from 'node:test'
import type { Context, KeymapLayer } from '@opencode/plugin/tui/context'
import { mount } from '../src/panel.ts'

void test('session slots isolate routes, respect keyboard focus and release resources on unload', async () => {
  const slots = new Map<string, (props: object) => () => { text(): string } | null>()
  const called: string[] = []
  const shown: boolean[] = []
  const cancelled: boolean[] = []
  let finish: () => void = () => assert.fail('No pending talk read')
  let registered: KeymapLayer | undefined
  const ctx = {
    ui: {
      dialog: { alert: ({ message }: { message: string }) => called.push(message) },
      panel: { current: () => ({ name: 'biff.mail' }) },
      slot: ({ append, render }: { append: string; render: (props: object) => () => null }) => {
        slots.set(append, render)
        return () => slots.delete(append)
      },
    },
    keymap: {
      layer: (factory: () => KeymapLayer): void => {
        registered = factory()
      },
    },
  } as unknown as Context
  const status = {
    text: () => 'Biff kai:tty1 · 2 unread',
    refresh: async (): Promise<void> => {
      /* The mailbox count is fixed. */
    },
    dispose: (): void => {
      /* This fixture owns no timers or sockets. */
    },
    rows: (placement: string) => [[{ text: `${placement} kai:tty1 · 2 unread` }]],
  }
  let active = 's1'
  const dispose = mount(
    ctx,
    () => active,
    async (verb: string, show: (text: string) => boolean, signal?: AbortSignal): Promise<void> => {
      called.push(verb)
      if (verb === 'talk_read' || verb === 'read')
        await new Promise<void>((resolve: (value: void | PromiseLike<void>) => void) => {
          finish = resolve
        })
      shown.push(show('first private line\nsecond private line'))
      if (verb === 'read') cancelled.push(signal?.aborted === true)
    },
    status,
    'biff.mail',
    (rows: () => Rows) => ({
      text: () =>
        rows()
          .map((line: Segment[]) => line.map((part: Segment) => part.text).join(''))
          .join('\n'),
    }),
    (_: import('../src/footer.ts').Placement, rows: (width: number, open?: boolean) => Rows) => ({
      text: () =>
        rows(40)
          .map((line: Segment[]) => line.map((part: Segment) => part.text).join(''))
          .join('\n'),
    }),
  )
  try {
    assert.equal(slots.has('prompt.footer.status'), false)
    assert.ok(slots.has('sidebar.content'))
    const footer = required(slots.get('session.composer.top'))
    const panel = required(slots.get('session.panel'))
    const sidebar = required(slots.get('sidebar.content'))
    assert.equal(footer({ sessionID: 's2' })(), null)
    assert.equal(required(footer({ sessionID: 's1' })()).text(), 'compact kai:tty1 · 2 unread')
    assert.equal(required(sidebar({ sessionID: 's1' })()).text(), 'sidebar kai:tty1 · 2 unread')
    assert.equal(footer({ sessionID: 's1' })(), null)
    const props = {
      name: 'biff.mail',
      sessionID: 's1',
      focused: false,
      width: 60,
      close: () => called.push('closed'),
      toggleFullscreen: () => called.push('fullscreen'),
    }
    assert.equal(panel({ ...props, name: 'other' })(), null)
    const view = required(panel(props)())
    assert.match(view.text(), /Inspect inbox without marking read/)
    const layer = required(registered)
    const key = (bind: string) =>
      required(
        layer.commands?.find(
          (item: import('@opencode/plugin/tui/context').KeymapCommand) => item.bind === bind,
        ),
      ).run()
    const enabled = () => (typeof layer.enabled === 'function' ? layer.enabled() : layer.enabled)
    assert.equal(enabled(), false)
    for (const bind of ['r', 'up', 'down', 'f', 'escape']) assert.equal(await key(bind), false)
    assert.deepEqual(called, [])
    props.focused = true
    const waiting = key('v')
    await key('escape')
    await key('w')
    finish()
    await waiting
    assert.deepEqual(called, ['talk_read', 'closed'])
    assert.doesNotMatch(view.text(), /talk_read ·/)
    const reading = key('r')
    await key('escape')
    finish()
    await reading
    assert.deepEqual(cancelled, [true])
    assert.deepEqual(shown, [false, false])
    assert.doesNotMatch(view.text(), /private/)
    called.length = 0
    assert.equal(enabled(), true)
    await key('i')
    assert.equal(shown.at(-1), true)
    assert.match(view.text(), /first private line/)
    await key('down')
    assert.doesNotMatch(view.text(), /first private line/)
    assert.match(view.text(), /second private line/)
    await key('escape')
    assert.doesNotMatch(view.text(), /private/)
    for (const bind of ['w', 'f', 'escape', 'escape']) await key(bind)
    active = 's2'
    assert.equal(enabled(), false)
    assert.equal(await key('r'), false)
    assert.deepEqual(called, ['inbox', 'who', 'fullscreen', 'closed'])
  } finally {
    dispose()
  }
  assert.equal(slots.size, 0)
})
