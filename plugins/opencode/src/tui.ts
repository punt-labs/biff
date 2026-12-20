import { Plugin } from '@opencode/plugin/tui'
import { address, request } from './mail.ts'
import { Biff } from './rpc.ts'
import { mount, panelName } from './panel.ts'

export default Plugin.define({
  id: 'biff.tui',
  setup(ctx) {
    const { dialog, router } = ctx.ui
    const rpc = ctx.client.rpc(Biff)
    const [tokens, update] = ctx.storage.store<Record<string, string>>('mailboxes', { initial: {} })
    const current = (): string | undefined => {
      const route = router.current()
      return route.type === 'session' ? route.sessionID : undefined
    }
    async function run(input?: string): Promise<void> {
      const sessionID = current()
      if (!sessionID) return dialog.alert({ title: 'Biff', message: 'Open an existing session first.' })
      const verb = input?.trim() || await dialog.select({
        title: 'Biff', options: ['panel', 'connect', 'status', 'who', 'write', 'read', 'detach']
          .map(value => ({ title: value, value })),
      })
      if (!verb || current() !== sessionID) return
      if (verb === 'panel') {
        ctx.ui.panel.open(panelName)
        return
      }
      let action: unknown = { sessionID, verb }
      if (verb === 'write') {
        const to = await dialog.prompt({ title: 'Recipient (user:tty)', placeholder: 'kai:tty2' })
        if (!to) return
        if (!address.safeParse(to).success) return dialog.alert({ title: 'Biff', message: 'Use user:tty from /biff who.' })
        const message = await dialog.prompt({ title: `Message to ${to}` })
        if (!message || !await dialog.confirm({ title: 'Biff', message: `Send to ${to}?` })) return
        action = { sessionID, verb, to, message }
      }
      const warning = verb === 'connect' ? 'Create or reuse a mailbox? Creation changes this repository’s default Biff CLI session.'
        : verb === 'read' ? 'Read and mark all messages as read, even if display fails?'
        : verb === 'detach' ? 'End this mailbox and move unread mail to your user inbox?' : undefined
      if (warning && !await dialog.confirm({ title: 'Biff', message: warning })) return
      const parsed = request.safeParse(action)
      if (!parsed.success) return dialog.alert({ title: 'Biff', message: 'Use /biff to select an action. Messages must fit in 8192 characters.' })
      if (current() !== sessionID) return
      try {
        if (!tokens[sessionID]) await update(draft => { draft[sessionID] ??= crypto.randomUUID() })
        if (current() !== sessionID) return
        const { text } = await rpc.run({ action: parsed.data, token: tokens[sessionID] },
          { location: ctx.location ?? ctx.data.location.default() })
        if (current() === sessionID) await dialog.alert({ title: `Biff: ${verb}`, message: text })
      } catch {
        if (current() === sessionID) await dialog.alert({ title: 'Biff', message: verb === 'write'
          ? 'Delivery unknown. Check with the recipient before retrying.' : 'Check the Biff server plugin.' })
      }
    }
    ctx.keymap.layer(() => ({ mode: 'global', commands: [{
      id: 'biff.open', title: 'Open Biff', group: 'Biff', palette: true,
      slash: { name: 'biff', arguments: true }, run,
    }, {
      id: 'biff.panel', title: 'Open Biff panel', group: 'Biff', palette: true,
      bind: 'ctrl+shift+b', run: () => run('panel'),
    }], bindings: ['biff.panel'] }))
    if (typeof ctx.ui.slot === 'function') return mount(ctx, current, run)
  },
})
