import type { Rows } from './footer.ts'
import { Plugin } from '@opencode/plugin/tui'
import type { Context, KeymapCommand, KeymapLayer } from '@opencode/plugin/tui/context'
import { address, request } from './mail.ts'
import { actions, compose, parse, usage } from './actions.ts'
import { Biff } from './rpc.ts'
import { listen, observe } from './footer.ts'
import { mount } from './panel.ts'

const panelName = 'biff.mail'
const menu = [
  ['', 'panel', 'Open keyboard panel'],
  ['', 'toggle', 'Toggle Biff sidebar section'],
  ['', 'wake-on', 'Turn on automatic wake'],
  ['', 'wake-off', 'Turn off automatic wake'],
  ['', 'disconnect', 'Disconnect Biff and stop reconnecting'],
  ...actions,
] as const

export default Plugin.define({
  id: 'biff.tui',
  setup(ctx: Context): Promise<() => void> | (() => void) {
    const { dialog, router } = ctx.ui
    const rpc = ctx.client.rpc(Biff)
    let contentWidth: number | undefined
    const [view, updateView] = ctx.storage.store('sidebar', { initial: { open: true } })
    const [tokens, update] = ctx.storage.store<Record<string, string>>('mailboxes', { initial: {} })
    const [profile, saveProfile] = ctx.storage.store<{ id?: string }>('connection-profile', { initial: {} })
    async function ensureCredential(id: string): Promise<void> {
      if (!tokens[id])
        await update((draft: Record<string, string>): void => {
          draft[id] ??= crypto.randomUUID()
        })
    }
    const recipients = new Map<string, string[]>()
    const inFlight = new Set<{ id: string }>()
    const forget = ({ data }: { data: { sessionID: string } }): void => {
      recipients.delete(data.sessionID)
      for (const call of inFlight) if (call.id === data.sessionID) inFlight.delete(call)
    }
    const listeners = [ctx.data.on('session.deleted', forget), ctx.data.on('session.archived', forget)]
    const current = (): string | undefined => {
      const route = router.current()
      return route.type === 'session' ? route.sessionID : undefined
    }
    const notice = (message: string): void => {
      ctx.ui.toast.show({ message, variant: 'warning' })
    }
    const status = observe(
      (): string | undefined => {
        const id = current()
        const key = profile.id ?? (id && tokens[id])
        if (!id || !key) return undefined
        const location = ctx.data.session.get(id)?.location ?? ctx.location ?? ctx.data.location.default()
        return JSON.stringify([
          id,
          key,
          location.directory,
          'workspaceID' in location ? location.workspaceID : null,
        ])
      },
      async (): Promise<string> => {
        const sessionID = current()
        if (!sessionID) return ''
        const action = request.parse({ sessionID, verb: 'snapshot' })
        const location =
          ctx.data.session.get(sessionID)?.location ?? ctx.location ?? ctx.data.location.default()
        // Upgrade an already paired terminal. The server checks the matching
        // owner before accepting the older per-session credential.
        if (tokens[sessionID] && !profile.id)
          await saveProfile((draft: { id?: string }): void => {
            draft.id ??= crypto.randomUUID()
          })
        if (
          !tokens[sessionID] &&
          (!profile.id ||
            !(await rpc.canResume({ profile: profile.id }, { location, signal: AbortSignal.timeout(4000) })))
        )
          return 'Run /biff/connect first.'
        if (current() !== sessionID) return ''
        await ensureCredential(sessionID)
        if (current() !== sessionID) return ''
        const token = tokens[sessionID]
        if (!token) return 'Run /biff/connect first.'
        const { text } = await rpc.run(
          { action, token, profile: profile.id },
          { location, signal: AbortSignal.timeout(4000) },
        )
        return text
      },
    )
    listeners.push(
      ctx.data.on('session.moved', (event: { data: { sessionID: string } }): void => {
        forget(event)
        if (current() === event.data.sessionID) void status.refresh(true)
      }),
      ctx.data.on('server.connected', (): void => {
        void status.refresh()
      }),
    )
    async function run(
      verb: string,
      input?: string,
      show?: (text: string) => boolean,
      cancel?: AbortSignal,
    ): Promise<void> {
      if (verb === 'wake-on' || verb === 'wake-off') return run('wake', verb.slice(5), show, cancel)
      if (verb === 'disconnect') return run('detach', '', show, cancel)
      const sessionID = current()
      if (!sessionID) return notice('Open an existing session first.')
      if (verb === 'toggle') {
        await updateView((draft: { open: boolean }): void => {
          draft.open = !draft.open
        }).catch(() => notice('Could not save Biff sidebar preference.'))
        return
      }
      if (verb === 'panel') {
        ctx.ui.panel.open(panelName)
        return
      }
      if (!tokens[sessionID] && verb !== 'connect' && !(verb === 'detach' && profile.id))
        return notice('Run /biff/connect first.')
      const prepared =
        input === undefined
          ? await compose(verb, dialog, recipients.get(sessionID) ?? [])
          : parse(verb, input)
      if (current() !== sessionID || cancel?.aborted || !prepared) return
      if (typeof prepared === 'string') return notice(prepared)
      const action = request.parse({ sessionID, ...prepared })
      const call = { id: sessionID }
      inFlight.add(call)
      try {
        if (verb === 'connect' && !profile.id)
          await saveProfile((draft: { id?: string }): void => {
            draft.id ??= crypto.randomUUID()
          })
        if (verb !== 'detach') await ensureCredential(sessionID)
        if (current() !== sessionID || !inFlight.has(call)) return
        const deadline = AbortSignal.timeout(60000)
        const columns =
          ctx.renderer &&
          Math.max(16, Math.min(1024, ctx.renderer.width - 12, (contentWidth ?? ctx.renderer.width) - 8))
        const token = tokens[sessionID] ?? crypto.randomUUID()
        const location =
          ctx.data.session.get(sessionID)?.location ?? ctx.location ?? ctx.data.location.default()
        const signal = cancel ? AbortSignal.any([cancel, deadline]) : deadline
        const result = await rpc.run(
          {
            action,
            token,
            columns,
            ...(verb === 'connect' || verb === 'detach' ? { profile: profile.id } : {}),
          },
          { location, signal },
        )
        if (!inFlight.has(call)) return
        if (verb === 'who')
          recipients.set(
            sessionID,
            result.text
              .split('\n')
              .map((line: string): string => line.trim().split(/\s+/, 1)[0] ?? '')
              .filter((value: string) => address.safeParse(value).success),
          )
        if (verb === 'detach') recipients.delete(sessionID)
        if (current() !== sessionID || signal.aborted) return
        if (show && !show(result.text)) return
        if (!show && result.unsaved) notice(result.text)
        if (result.display) {
          const { receipt, messageID } = result.display
          const { message, pending } = ctx.data.session
          const visible = (): boolean =>
            pending.list(sessionID).some((entry: { id: string }) => entry.id === messageID) ||
            !!message.get(sessionID, messageID)
          if (!show && !visible()) {
            await pending.sync(sessionID)
            for (let retry = 0; retry < 20 && !visible(); retry++) {
              if (!inFlight.has(call) || current() !== sessionID || signal.aborted) return
              await new Promise<void>((resolve: () => void): void => {
                setTimeout(resolve, 50)
              })
            }
          }
          if (!inFlight.has(call) || current() !== sessionID || signal.aborted) return
          const confirmed =
            (show || visible()) && (await rpc.displayed({ sessionID, token, receipt }, { location, signal }))
          if (!inFlight.has(call) || current() !== sessionID || signal.aborted) return
          if (!confirmed) notice('Read receipt unconfirmed. This batch may appear again.')
        }
        if (typeof ctx.ui.slot === 'function') void status.refresh(true)
      } catch {
        if (current() !== sessionID || !inFlight.has(call) || cancel?.aborted) return
        notice(
          verb === 'write' || verb === 'talk'
            ? 'Delivery unknown. Check with the recipient before retrying.'
            : 'Biff response unavailable. Check /biff/status before retrying.',
        )
      } finally {
        inFlight.delete(call)
      }
    }
    ctx.keymap.layer((): KeymapLayer => ({
      mode: 'global',
      commands: [
        {
          id: 'biff.open',
          title: 'Open Biff',
          group: 'Biff',
          palette: true,
          slash: { name: 'biff' },
          run: async (): Promise<void> => {
            const id = current()
            const selected = await dialog.select({
              title: 'Biff',
              options: menu.map(([, value, description]: (typeof menu)[number]) => ({
                title: value,
                value,
                description,
              })),
            })
            if (selected && id === current()) await run(selected)
          },
        },
        ...menu.map(([, verb, title]: (typeof menu)[number]): KeymapCommand => ({
          id: `biff.${verb}`,
          title,
          group: 'Biff',
          palette: true,
          slash: { name: `biff/${verb}`, ...(usage.has(verb) && verb !== 'wake' ? { arguments: true } : {}) },
          run: (input?: string): Promise<void> => run(verb, input ?? ''),
        })),
      ],
    }))
    function cleanup(): void {
      for (const remove of listeners) remove()
      inFlight.clear()
      recipients.clear()
      status.dispose()
    }
    if (typeof ctx.ui.slot === 'function') {
      return import('./renderer.ts')
        .then(({ textNode, statusNode, activity }: typeof import('./renderer.ts')): (() => void) => {
          const removeActivity = activity(ctx, (width: number): void => {
            contentWidth = width
          })
          const dispose = mount(
            ctx,
            current,
            (verb: string, show: (text: string) => boolean, signal: AbortSignal | undefined) =>
              run(verb, undefined, show, signal),
            status,
            panelName,
            (rows: () => Rows) => textNode(ctx, rows),
            (placement: import('./footer.ts').Placement, rows: (width: number, open?: boolean) => Rows) =>
              statusNode(
                ctx,
                placement,
                (width: number) => rows(width, view.open),
                () => {
                  void run('toggle')
                },
              ),
          )
          const unsubscribe = listen(rpc.events, current, status.refresh)
          return (): void => {
            cleanup()
            unsubscribe()
            removeActivity()
            dispose()
          }
        })
        .catch((error: unknown): never => {
          cleanup()
          throw error
        })
    }
    return cleanup
  },
})
