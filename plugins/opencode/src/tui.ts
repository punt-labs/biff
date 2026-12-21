import { Plugin } from '@opencode/plugin/tui'
import type { KeymapCommand, KeymapLayer } from '@opencode/plugin/tui/context'
import { request } from './mail.ts'
import { actions, prepare } from './actions.ts'
import { Biff } from './rpc.ts'
import { listen, observe } from './footer.ts'
import { mount } from './panel.ts'

const panelName = 'biff.mail'

export default Plugin.define({
  id: 'biff.tui',
  setup(ctx): Promise<() => void> | void {
    const { dialog, router } = ctx.ui
    let display = (verb: string, message: string, _id: string): Promise<void> => dialog.alert({ title: `Biff: ${verb}`, message })
    const rpc = ctx.client.rpc(Biff)
    const [view, updateView] = ctx.storage.store('sidebar', { initial: { open: true } })
    const toggle = (): void => {
      void updateView((draft): void => { draft.open = !draft.open })
        .catch(() => ctx.ui.toast.show({ message: 'Could not save Biff sidebar preference.', variant: 'error' }))
    }
    const [tokens, update] = ctx.storage.store<Record<string, string>>('mailboxes', { initial: {} })
    // Reads may already be consumed on the server. Keep late results only in
    // this terminal until the operator returns to the originating session.
    type Pending = { title: string, message: string, verb: string }
    const pending = new Map<string, Pending[]>()
    const inFlight = new Set<{ id: string }>()
    const forget = ({ data }: { data: { sessionID: string } }): void => {
      pending.delete(data.sessionID)
      for (const call of inFlight) if (call.id === data.sessionID) inFlight.delete(call)
    }
    const listeners = [ctx.data.on('session.deleted', forget), ctx.data.on('session.moved', forget),
      ctx.data.on('session.archived', forget)]
    function retain(id: string, result: Pending): void {
      pending.set(id, [...pending.get(id) ?? [], result])
    }
    const current = (): string | undefined => {
      const route = router.current()
      return route.type === 'session' ? route.sessionID : undefined
    }
    const status = observe((): string | undefined => {
      const id = current()
      return id && tokens[id] ? `${id}:${tokens[id]}` : undefined
    }, async (): Promise<string> => {
      const sessionID = current()!
      const action = request.parse({ sessionID, verb: 'snapshot' })
      const { text } = await rpc.run({ action, token: tokens[sessionID] },
        { location: ctx.location ?? ctx.data.location.default(), signal: AbortSignal.timeout(4000) })
      return text
    })
    async function run(input?: string, show?: (text: string) => void, cancel?: AbortSignal): Promise<void> {
      const sessionID = current()
      if (!sessionID) return dialog.alert({ title: 'Biff', message: 'Open an existing session first.' })
      const waiting = pending.get(sessionID)
      if (waiting?.length) {
        const item = waiting[0]
        await display(item.verb, item.message, sessionID)
        if (current() === sessionID && pending.get(sessionID)?.[0] === item) {
          const remaining = pending.get(sessionID)!.slice(1)
          if (remaining.length) pending.set(sessionID, remaining)
          else pending.delete(sessionID)
        }
        // A repeat read gets the original batch; other actions still run.
        if (current() !== sessionID || input?.trim() === item.verb) return
      }
      const verb = input?.trim() || await dialog.select({
        title: 'Biff', options: [{ title: 'panel', value: 'panel', description: 'Open keyboard panel' },
          ...actions.map(([, value, description]): { title: string, value: string, description: string } =>
            ({ title: value, value, description }))],
      })
      if (!verb || current() !== sessionID) return
      if (verb === 'toggle') return toggle()
      if (verb === 'panel') {
        ctx.ui.panel.open(panelName)
        return
      }
      if (!tokens[sessionID] && verb !== 'connect') {
        return dialog.alert({ title: 'Biff', message: 'Run /biff connect first.' })
      }
      const action = await prepare(verb, dialog)
      if (!action || current() !== sessionID) return
      const parsed = request.safeParse({ sessionID, ...action })
      if (!parsed.success) return dialog.alert({ title: 'Biff', message: verb === 'plan'
        ? 'Plans must fit in 512 characters.' : 'Check the action and message length (8192 characters maximum).' })
      const call = { id: sessionID }
      inFlight.add(call)
      try {
        if (!tokens[sessionID]) await update((draft): void => { draft[sessionID] ??= crypto.randomUUID() })
        if (current() !== sessionID) return
        const deadline = (): AbortSignal => {
          const timeout = AbortSignal.timeout(60000)
          return cancel ? AbortSignal.any([cancel, timeout]) : timeout
        }
        const options = { location: ctx.location ?? ctx.data.location.default(), signal: deadline() }
        const token = tokens[sessionID]
        let { text } = await rpc.run({ action: parsed.data, token }, options)
        if (verb === 'wake' && text === 'Confirm automatic wake.') {
          if (current() !== sessionID || !inFlight.has(call) || cancel?.aborted) return
          if (!await dialog.confirm({ title: 'Enable automatic wake?', message:
            'Anyone on this relay can spend model turns on mail, Talk or wall activity. Senders are unverified. This grants no permission to act or reply. Enable until detach or plugin restart?' })) return
          if (current() !== sessionID || !inFlight.has(call) || cancel?.aborted) return
          text = (await rpc.run({ action: { sessionID, verb: 'wake', enable: true }, token }, { ...options, signal: deadline() })).text
        }
        if (!inFlight.has(call)) return
        if (current() === sessionID) {
          if (typeof ctx.ui.slot === 'function') void status.refresh(true)
          if (show) show(text)
          else await display(verb, text, sessionID)
        } else if (verb === 'read' || verb === 'talk_read' || verb === 'connect') {
          retain(sessionID, { verb, title: `Biff: ${verb}`, message: text })
        }
      } catch {
        if (!inFlight.has(call)) return
        if (verb === 'connect') {
          const result = { title: 'Biff', message: 'Connection uncertain. Run /biff status before reconnecting.' }
          if (current() === sessionID) await dialog.alert(result)
          else retain(sessionID, { ...result, verb })
          return
        }
        if (cancel?.aborted && !['write', 'talk', 'wall', 'plan', 'mesg', 'detach', 'talk_end'].includes(verb)) return
        if (current() === sessionID) await dialog.alert({ title: 'Biff', message: verb === 'write' || verb === 'talk'
          ? 'Delivery unknown. Check with the recipient before retrying.' : 'Check the Biff server plugin.' })
      } finally { inFlight.delete(call) }
    }
    ctx.keymap.layer((): KeymapLayer => ({ mode: 'global', commands: [{
      id: 'biff.open', title: 'Open Biff', group: 'Biff', palette: true,
      slash: { name: 'biff', arguments: true }, run: (input): Promise<void> => run(input),
    }, {
      id: 'biff.panel', title: 'Open Biff panel', group: 'Biff', palette: true,
      slash: { name: 'biff:panel' },
      run: (): Promise<void> => run('panel'),
    }, {
      id: 'biff.toggle', title: 'Toggle Biff sidebar section', group: 'Biff', palette: true,
      slash: { name: 'biff:toggle' }, run: (): Promise<void> => run('toggle'),
    }, ...actions.map(([, verb, title]): KeymapCommand => ({
      id: `biff.${verb}`, title, group: 'Biff', palette: true,
      slash: { name: `biff:${verb}` }, run: (): Promise<void> => run(verb),
    }))] }))
    if (typeof ctx.ui.slot === 'function') {
      return import('./renderer.ts').then(({ textNode, statusNode, showResult }): () => void => {
        display = (verb: string, message: string, id: string): Promise<void> => showResult(ctx, verb, message, () => current() === id)
        const dispose = mount(ctx, current, run, status, panelName, rows => textNode(ctx, rows), (placement, rows) =>
          statusNode(ctx, placement, width => rows(width, view.open), toggle))
        const events = Object.hasOwn(Biff.events, 'changed') ? rpc.events : undefined
        const unsubscribe = listen(events, current, status.refresh)
        return (): void => {
          for (const remove of listeners) remove()
          inFlight.clear()
          pending.clear()
          unsubscribe()
          dispose()
          status.dispose()
        }
      })
    }
  },
})
