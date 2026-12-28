import { createHash, randomUUID } from 'node:crypto'
import { once } from 'node:events'
import { z } from 'zod'
import { AlreadyEnded, attach, type Attachment, type Identity, type ToolResult } from './daemon.ts'
import { clean, cleanPage, type Action } from './mail.ts'
import type { setupNotices, WakeKind } from './notices.ts'
import type { Diagnostic } from './rpc.ts'

const record = z.strictObject({
  id: z.uuidv4(),
  run: z.uuidv4(),
  user: z.string(),
  owner: z.string().optional(),
  profile: z.string().optional(),
})
const choices = z.strictObject({
  owner: z.string(),
  wake: z.boolean().optional(),
  mesg: z.enum(['y', 'n']).optional(),
  disconnected: z.boolean().optional(),
})
type Choices = z.infer<typeof choices>
const saveWarning = 'Retrying automatically. A restart before saving may restore the old setting.'

// Retry only assignments, never an action such as a toggle, send or model turn.
class Preferences<T> {
  private readonly writes = new Map<string, { value: T; timer?: ReturnType<typeof setTimeout> }>()
  private readonly tails = new Map<string, Promise<void>>()
  private readonly persist: (key: string, value: T) => Promise<unknown>
  private readonly lifetime: AbortSignal

  constructor(stop: AbortSignal, persist: (key: string, value: T) => Promise<unknown>) {
    this.persist = persist
    this.lifetime = stop
    stop.addEventListener(
      'abort',
      (): void => {
        for (const write of this.writes.values()) clearTimeout(write.timer)
        this.writes.clear()
      },
      { once: true },
    )
  }

  pending(key: string): T | undefined {
    return this.writes.get(key)?.value
  }

  save(key: string, value: T): Promise<void> {
    clearTimeout(this.writes.get(key)?.timer)
    const write: { value: T; timer?: ReturnType<typeof setTimeout> } = { value }
    this.writes.set(key, write)
    const attempt = async (delay: number): Promise<void> => {
      const apply = async (): Promise<void> => {
        if (this.writes.get(key) !== write || this.lifetime.aborted) return
        await this.persist(key, value)
        if (this.writes.get(key) === write) this.writes.delete(key)
      }
      const tail = (this.tails.get(key) ?? Promise.resolve()).then(apply, apply)
      this.tails.set(key, tail)
      try {
        await tail
      } catch (error) {
        if (this.writes.get(key) === write && !this.lifetime.aborted) {
          write.timer = setTimeout((): void => {
            void attempt(Math.min(30000, delay * 2)).catch((): void => {
              /* attempt scheduled the next retry. */
            })
          }, delay)
          write.timer.unref?.()
        }
        throw error
      } finally {
        if (this.tails.get(key) === tail) this.tails.delete(key)
      }
    }
    return attempt(500)
  }
}
type Record = z.infer<typeof record>
type Host = {
  cwd: string
  user: string
  get(id: string): Promise<unknown>
  set(id: string, value: Record | Choices | null): Promise<void>
  preference?(profile: string, value?: boolean): Promise<boolean>
  authorize(id: string, verb: string, to: string | undefined, signal: AbortSignal): Promise<void>
  record?(action: Action, text: string, columns?: number, id?: string, signal?: AbortSignal): Promise<void>
  stop: AbortSignal
  notices: ReturnType<typeof setupNotices>
  attach?: typeof attach
}

type Live = { identity: Identity; client: Attachment; notificationRetry?: ReturnType<typeof setTimeout> }
type PendingRead = { verb: 'read' | 'talk_read'; client: Attachment; confirm: () => Promise<void> }
type HeldRead = PendingRead & { messageID: string; expires: number }
type Receipts = Map<string, HeldRead>

function reserve(receipts: Receipts, held: HeldRead): string {
  for (const [token, previous] of receipts) {
    if (
      previous.expires <= Date.now() ||
      (previous.verb === held.verb && (held.verb === 'read' || previous.messageID !== held.messageID))
    )
      receipts.delete(token)
  }
  // Match the daemon's bound on outstanding acknowledgements per attachment.
  const oldest = receipts.keys().next().value
  if (receipts.size >= 256 && oldest) receipts.delete(oldest)
  const receipt = randomUUID()
  receipts.set(receipt, held)
  return receipt
}
type Delivery = {
  paired: boolean
  dispatched?: boolean
  detachGrant?: string
  pending?: PendingRead
  messageID?: string
}
const batch = z.array(z.object({ id: z.uuid() })).min(1)
type TerminalReply = { text: string; unsaved?: boolean; display?: { receipt: string; messageID: string } }
export interface Sessions {
  restore(id: string): Promise<void>
  diagnostic(id: string, signal: AbortSignal): Promise<Diagnostic>
  canResume(profile: string): Promise<boolean>
  displayed(id: string, token: string, receipt: string, signal: AbortSignal): Promise<boolean>
  connection(id: string, generation: string, signal: AbortSignal): Promise<{ port: number; binding: string }>
  current(id: string, generation: string): boolean
  unread(id: string): Promise<boolean>
  eligible(
    id: string,
    generation: string,
    signal: AbortSignal,
    kind: WakeKind,
    seq: number,
  ): Promise<string | undefined>
  consent(id: string, generation: string): AbortSignal | undefined
  poll(id: string, generation: string, signal: AbortSignal): Promise<void>
  call(id: string, name: string, args: { [key: string]: unknown }, signal: AbortSignal): Promise<ToolResult>
  run(
    action: Action,
    signal: AbortSignal,
    token: string,
    columns?: number,
    profile?: string,
  ): Promise<TerminalReply>
  remove(id: string): Promise<void>
}

export function sessions(host: Host): Sessions {
  const live = new Map<string, Live>()
  const generations = new Map<string, string>()
  const retries = new Map<string, { owner: string; generation: string; cancel: AbortController }>()
  // The controller cancels active work. The saved choice survives independently.
  const waking = new Map<string, AbortController>()
  const paused = new Set<string>()
  const restoring = new Set<string>()
  const mutedWake = new Set<string>()
  const settingsKey = (id: string): string => `preferences:${id}`
  const preferences = new Preferences<Choices>(host.stop, async (id: string, value: Choices): Promise<void> =>
    host.set(settingsKey(id), value),
  )
  const profiles = new Preferences<boolean>(
    host.stop,
    async (profile: string, value: boolean): Promise<boolean | undefined> =>
      host.preference?.(profile, value),
  )
  async function canResume(profile: string): Promise<boolean> {
    return profiles.pending(profile) ?? (await host.preference?.(profile)) ?? false
  }
  async function settings(id: string): Promise<Choices | undefined> {
    return preferences.pending(id) ?? choices.optional().parse((await host.get(settingsKey(id))) ?? undefined)
  }
  function activate(id: string): void {
    if (!mutedWake.has(id) && !paused.has(id) && !waking.has(id)) waking.set(id, new AbortController())
  }
  function revoke(id: string): boolean {
    waking.get(id)?.abort()
    return waking.delete(id)
  }
  const locks = new Map<string, Promise<unknown>>()
  const reads = new Map<AbortController, string>()
  const pending = new Map<string, Receipts>()
  async function serialized<T>(id: string, work: () => Promise<T>): Promise<T> {
    const result = (locks.get(id) ?? Promise.resolve()).then(work, work)
    locks.set(id, result)
    try {
      return await result
    } finally {
      if (locks.get(id) === result) locks.delete(id)
    }
  }
  async function restoreNotifications(
    id: string,
    current: Live,
    owner: string,
    delay: number,
  ): Promise<void> {
    const signal = AbortSignal.any([host.stop, current.client.signal, AbortSignal.timeout(5000)])
    try {
      const preference = await settings(id)
      if (preference?.owner !== owner || !preference.mesg || preference.disconnected) return
      await host.authorize(id, 'snapshot', 'mesg', signal)
      signal.throwIfAborted()
      const result = await current.client.command('mesg', { value: preference.mesg }, signal)
      if (result.error) throw Error('Notification setting unavailable')
      current.notificationRetry = undefined
    } catch {
      retryNotifications(id, current, owner, delay)
    }
  }
  function retryNotifications(id: string, current: Live, owner: string, delay: number): void {
    if (current.client.signal.aborted || host.stop.aborted || paused.has(id)) return
    clearTimeout(current.notificationRetry)
    const timer = setTimeout((): void => {
      void serialized(id, async (): Promise<void> => {
        if (live.get(id) === current && current.notificationRetry === timer && !paused.has(id))
          await restoreNotifications(id, current, owner, Math.min(delay * 2, 30000))
      })
    }, delay)
    current.notificationRetry = timer
    timer.unref?.()
  }
  async function open(
    id: string,
    saved: Record,
    signal: AbortSignal,
    restore: boolean = true,
  ): Promise<Live> {
    if (paused.has(id)) throw Error('Biff disconnected. Run /biff/connect.')
    host.stop.throwIfAborted()
    signal.throwIfAborted()
    const previous = live.get(id)
    if (previous?.identity.id === saved.id && !previous.client.signal.aborted) return previous
    previous?.client.close()
    pending.delete(id)
    const identity = { id: saved.id, run: saved.run, user: saved.user, cwd: host.cwd }
    // Request cancellation owns the handshake only. Once attached the socket
    // belongs to the plugin, so the original RPC deadline cannot close it.
    const handshake = new AbortController()
    const cancel = (): void => handshake.abort()
    signal.addEventListener('abort', cancel, { once: true })
    let client: Attachment
    try {
      client = await (host.attach ?? attach)(identity, AbortSignal.any([host.stop, handshake.signal]))
    } finally {
      signal.removeEventListener('abort', cancel)
    }
    if (signal.aborted || host.stop.aborted) {
      client.close()
      throw Error('Attachment cancelled')
    }
    const current: Live = { identity, client }
    try {
      const preference = await settings(id)
      if (preference && preference.owner === saved.owner) {
        if (preference.disconnected) throw Error('Disconnected')
        if (restore && preference.mesg) await restoreNotifications(id, current, preference.owner, 500)
        if (preference.wake) activate(id)
      }
      signal.throwIfAborted()
      host.stop.throwIfAborted()
    } catch (error) {
      client.close()
      throw error
    }
    live.set(id, current)
    generations.set(id, saved.id)
    host.notices.watch(id, saved.id)
    client.signal.addEventListener(
      'abort',
      () => {
        clearTimeout(current.notificationRetry)
        if (live.get(id) === current) live.delete(id)
      },
      { once: true },
    )
    return current
  }
  async function lookup(id: string): Promise<Record | null | undefined> {
    const saved = record.nullish().parse(await host.get(id))
    if (saved && saved.user !== host.user) throw Error('Identity changed')
    return saved
  }
  async function end(id: string, saved: Record): Promise<string> {
    pending.delete(id)
    revoke(id)
    host.notices.unwatch(id)
    generations.delete(id)
    let client = live.get(id)?.client
    try {
      // End-only hello can retire a recorded session after reload but cannot create one.
      client ??= await (host.attach ?? attach)(
        { id: saved.id, run: saved.run, user: saved.user, cwd: host.cwd },
        host.stop,
        true,
      )
      const result = await client.command('end')
      if (result.error) throw Error('End failed')
      await host.set(id, null)
      return result.text
    } catch (error) {
      if (!(error instanceof AlreadyEnded)) throw error
      await host.set(id, null)
      return 'Session already ended.'
    } finally {
      client?.close()
    }
  }
  async function join(
    id: string,
    saved: Record,
    signal: AbortSignal,
    restore: boolean = true,
  ): Promise<Live | undefined> {
    try {
      return await open(id, saved, signal, restore)
    } catch {
      // A first failure has no subscription yet. Use the same bounded backoff
      // as a dropped subscription, without ever replaying a user command.
      signal.throwIfAborted()
      host.stop.throwIfAborted()
      generations.set(id, saved.id)
      host.notices.watch(id, saved.id)
      return undefined
    }
  }
  async function terminal(
    action: Action,
    signal: AbortSignal,
    token: string,
    delivery: Delivery,
    profile?: string,
  ): Promise<string> {
    const { sessionID: id, verb } = action
    const owner = createHash('sha256').update(token).digest('hex')
    const prior = await lookup(id)
    // A terminal can revoke its own opt-in without knowing any mailbox secret.
    // Do not open, end, record a result in, or otherwise touch that mailbox.
    if (verb === 'detach' && profile && host.preference && prior?.owner !== owner) {
      signal.throwIfAborted()
      try {
        await host.authorize(id, 'detach', undefined, signal)
      } catch {
        return 'Access denied. Check session, Biff activation and permissions.'
      }
      signal.throwIfAborted()
      try {
        await profiles.save(profile, false)
      } catch {
        return `Automatic connection off. Could not save. ${saveWarning}`
      }
      return 'Automatic connection off. No paired mailbox to end.'
    }
    if (prior?.owner && prior.owner !== owner) return 'Access denied. Use the original terminal profile.'
    const stored = await settings(id)
    const desired: Choices = stored?.owner === owner ? stored : { owner }
    let warning = ''
    if (stored?.disconnected && desired.owner === stored.owner && (verb === 'wake' || verb === 'mesg')) {
      const change =
        verb === 'wake'
          ? { wake: action.message ? action.message === 'on' : !desired.wake }
          : { mesg: action.message }
      if ('wake' in change) {
        if (change.wake) mutedWake.delete(id)
        else mutedWake.add(id)
      }
      try {
        await preferences.save(id, { ...desired, ...change })
      } catch {
        warning = ` Could not save. ${saveWarning}`
      }
      const state =
        'wake' in change
          ? `Automatic wake ${change.wake ? 'on' : 'off'}`
          : `Notifications ${change.mesg === 'y' ? 'on' : 'off'}`
      return `${state}. Paused until you connect.${warning}`
    }
    if ((paused.has(id) || stored?.disconnected) && verb !== 'connect' && verb !== 'detach')
      return 'Biff disconnected. Run /biff/connect.'
    // A profile preference can never pair with an existing agent mailbox.
    if (prior && !prior.owner && verb !== 'connect') return 'Run /biff/connect first.'
    const legacy =
      verb === 'snapshot' && profile && prior?.owner === owner && !prior.profile && !stored?.disconnected
    const resume =
      verb === 'snapshot' &&
      !live.has(id) &&
      !generations.has(id) &&
      (!prior || prior.owner === owner) &&
      profile &&
      (legacy || (await canResume(profile)))
    if (!prior?.owner && verb !== 'connect' && !resume) return 'Run /biff/connect first.'
    signal.throwIfAborted()
    delivery.paired = !!prior?.owner
    if (verb === 'wake' && (action.message === 'off' || (!action.message && desired.wake))) {
      mutedWake.add(id)
      revoke(id)
      delivery.dispatched = true
      try {
        await preferences.save(id, { ...desired, wake: false })
      } catch {
        return `Automatic wake off. Could not save. ${saveWarning}`
      }
      return 'Automatic wake off.'
    }
    try {
      signal.throwIfAborted()
      if (resume) await host.authorize(id, 'snapshot', 'connect', signal)
      else if (verb === 'wake') await host.authorize(id, 'snapshot', 'wake', signal)
      else if (verb !== 'detach' || !prior || delivery.detachGrant !== prior.id) {
        await host.authorize(id, verb, 'to' in action ? action.to : undefined, signal)
      }
      if (verb === 'connect' && prior && !prior.owner) await host.authorize(id, 'pair', undefined, signal)
    } catch {
      return 'Access denied. Check session, Biff activation and permissions.'
    }
    signal.throwIfAborted()
    const saved = {
      ...(prior ?? { id: randomUUID(), run: randomUUID(), user: host.user }),
      owner,
      ...(profile ? { profile } : {}),
    }
    if (verb === 'connect' || (resume && legacy)) {
      if (profile) {
        try {
          await profiles.save(profile, true)
        } catch {
          warning = `\nBiff could not remember this checkout. ${saveWarning}`
        }
      }
      if (stored?.disconnected) await preferences.save(id, { ...desired, disconnected: false })
      await host.set(id, saved)
      paused.delete(id)
    }
    if (verb === 'snapshot') {
      if (resume && !prior) await host.set(id, saved)
      signal.throwIfAborted()
      const current = resume ? await join(id, saved, signal) : live.get(id)
      if (!current && generations.has(id)) return 'Biff unavailable. Reconnecting…'
      if (!current || current.identity.id !== saved.id) return 'Biff unavailable. Run /biff/connect.'
      const data = await current.client.snapshot()
      const permitted = async (scope: string): Promise<boolean> => {
        try {
          await host.authorize(id, 'snapshot', scope, signal)
          return true
        } catch {
          return false
        }
      }
      if (!(await permitted('who'))) {
        delete data.online
        delete data.observedAt
      }
      if (data.wall && !(await permitted('wall'))) delete data.wallText
      signal.throwIfAborted()
      return JSON.stringify({ ...data, wake: waking.has(id), delivery: host.notices.status(id).mode })
    }
    if (verb === 'detach') {
      signal.throwIfAborted()
      delivery.dispatched = true
      paused.add(id)
      revoke(id)
      host.notices.unwatch(id)
      generations.delete(id)
      let problem = ''
      try {
        await preferences.save(id, { ...desired, disconnected: true })
      } catch {
        problem = ` Could not save the disconnect. ${saveWarning}`
      }
      if (profile) {
        try {
          await profiles.save(profile, false)
        } catch {
          problem = ` Could not clear automatic connection. ${saveWarning}`
        }
      }
      try {
        return (await end(id, saved)) + problem
      } catch {
        return (
          'Detach uncertain. Notifications are paused. Check biff who before reconnecting or retrying detach.' +
          problem
        )
      }
    }
    delivery.paired = true
    if (verb === 'wake') {
      try {
        await preferences.save(id, { ...desired, wake: true })
      } catch {
        warning = ` Could not save automatic wake. ${saveWarning}`
      }
      delivery.dispatched = true
      mutedWake.delete(id)
      activate(id)
      const active = await join(id, saved, signal)
      return (
        'Automatic wake on. Any relay sender can spend model turns. Run /biff/wake-off to stop.' +
        (active ? '' : ' Biff unavailable. Reconnecting…') +
        warning
      )
    }
    if (verb === 'mesg') {
      try {
        await preferences.save(id, { ...desired, mesg: action.message })
      } catch {
        warning = ` Could not save notifications. ${saveWarning}`
      }
    }
    const current =
      verb === 'connect' || verb === 'mesg'
        ? await join(id, saved, signal, verb !== 'mesg')
        : await open(id, saved, signal)
    signal.throwIfAborted()
    delivery.dispatched = true
    if (!current) return `Biff unavailable. Reconnecting…${warning}`
    const { client } = current
    if (verb === 'mesg') {
      clearTimeout(current.notificationRetry)
      current.notificationRetry = undefined
    } else if (current.notificationRetry && (verb === 'connect' || verb === 'status')) {
      warning +=
        '\nNotification setting pending. Retrying automatically; check mesg and snapshot permissions.'
    }
    const method = verb === 'connect' ? 'status' : verb === 'inbox' ? 'read' : verb
    const { sessionID: _, verb: __, ...args } = action
    const params =
      action.verb === 'finger'
        ? { user: action.to }
        : action.verb === 'mesg'
          ? { value: action.message }
          : args
    let result: Awaited<ReturnType<Attachment['command']>>
    try {
      result = await client.command(method, verb === 'talk_read' ? { hold: true } : params, signal)
    } catch (error) {
      if (verb !== 'mesg') throw error
      retryNotifications(id, current, owner, 500)
      return `Notification setting unconfirmed. Retrying automatically.${warning}`
    }
    if (verb === 'mesg' && result.error) {
      retryNotifications(id, current, owner, 500)
      warning += ' Notification setting pending. Retrying automatically.'
    }
    if ((verb === 'read' || verb === 'talk_read') && !result.error) {
      const items = batch.safeParse(result.data)
      const ids = verb === 'talk_read' ? result.batch_id : items.data?.map((item: { id: string }) => item.id)
      if (ids) {
        delivery.pending = { verb, client, confirm: result.confirm }
        delivery.messageID =
          'msg_' +
          createHash('sha256')
            .update(JSON.stringify([id, saved.id, ids]))
            .digest('hex')
      }
    }
    const more = result.more
      ? verb === 'talk_read'
        ? `\n${result.more} more Talk pages. Read Talk again to continue.`
        : `\n${result.more} more unread. Read again for the next batch.`
      : ''
    const text = (verb === 'talk_read' ? cleanPage(result.text) : clean(result.text)) + more + warning
    if (verb !== 'status') return text
    const status = host.notices.status(id)
    const mode = `automatic wake: ${waking.has(id) ? 'on' : 'off'}`
    return [
      text,
      mode,
      `delivery: ${status.mode}`,
      status.lastSuccess && `last success: ${new Date(status.lastSuccess).toISOString()}`,
      status.nextAttempt && `retry: ${new Date(status.nextAttempt).toISOString()}`,
      waking.has(id) && status.nextPoll && `poll after: ${new Date(status.nextPoll).toISOString()}`,
    ]
      .filter(Boolean)
      .join('\n')
  }
  return {
    canResume,
    async restore(id: string): Promise<void> {
      await serialized(id, async (): Promise<void> => {
        if (host.stop.aborted || paused.has(id) || generations.has(id)) return
        restoring.add(id)
        try {
          const saved = await lookup(id)
          if (!saved?.owner || !saved.profile || !(await canResume(saved.profile))) return
          const desired = await settings(id)
          if (desired && (desired.owner !== saved.owner || desired.disconnected)) return
          await host.authorize(id, 'snapshot', 'connect', host.stop)
          if (host.stop.aborted || !restoring.has(id)) return
          // Reuse the subscription's permission checks, cancellation and backoff.
          // Never synthesize a terminal action or create a new pairing on startup.
          generations.set(id, saved.id)
          host.notices.watch(id, saved.id)
        } finally {
          restoring.delete(id)
        }
      })
    },
    async diagnostic(id: string, signal: AbortSignal): Promise<Diagnostic> {
      const request = AbortSignal.any([signal, host.stop])
      try {
        await host.authorize(id, 'snapshot', undefined, request)
        request.throwIfAborted()
      } catch {
        throw Error('Diagnostic unavailable')
      }
      // Observe without joining the command queue: a pending connect or approval
      // must neither delay the probe nor count as a live binding.
      const attached = (): Live | undefined => {
        const current = live.get(id)
        if (current && !current.client.signal.aborted && generations.get(id) === current.identity.id)
          return current
      }
      const initial = attached()
      let fresh = false
      if (initial) {
        const deadline = AbortSignal.any([request, initial.client.signal, AbortSignal.timeout(2000)])
        try {
          await Promise.race([once(deadline, 'abort'), initial.client.snapshot(deadline)])
          fresh = !deadline.aborted
        } catch {
          // A failed read does not close the attachment or revoke consent.
        }
      }
      if (request.aborted) throw Error('Diagnostic unavailable')
      const current = attached()
      return {
        bound: !!current,
        fresh: fresh && current === initial,
        wake: generations.has(id) && waking.has(id),
        delivery: host.notices.status(id).mode,
      }
    },
    async displayed(id: string, token: string, receipt: string, signal: AbortSignal): Promise<boolean> {
      return serialized(id, async (): Promise<boolean> => {
        const batches = pending.get(id)
        const held = batches?.get(receipt)
        if (!batches || !held || held.expires <= Date.now()) return false
        const saved = await lookup(id)
        const current = live.get(id)
        if (
          !current ||
          current.client !== held.client ||
          current.identity.id !== saved?.id ||
          current.identity.run !== saved.run ||
          saved.owner !== createHash('sha256').update(token).digest('hex')
        )
          return false
        try {
          await host.authorize(id, held.verb, undefined, signal)
          if (
            pending.get(id)?.get(receipt) !== held ||
            held.client.signal.aborted ||
            signal.aborted ||
            host.stop.aborted ||
            held.expires <= Date.now()
          )
            return false
          batches.delete(receipt)
          await held.confirm()
          for (const [key, item] of batches)
            if (item.verb === held.verb && item.messageID === held.messageID) batches.delete(key)
          return true
        } catch {
          return false
        }
      })
    },
    async poll(id: string, generation: string, signal: AbortSignal): Promise<void> {
      await host.authorize(id, 'snapshot', 'wake', signal)
      const current = live.get(id)
      if (!current || current.identity.id !== generation || !waking.has(id)) throw Error('Inactive session')
      signal.throwIfAborted()
      await current.client.snapshot()
      signal.throwIfAborted()
    },
    consent(id: string, generation: string): AbortSignal | undefined {
      return generations.get(id) === generation ? waking.get(id)?.signal : undefined
    },
    async eligible(
      id: string,
      generation: string,
      signal: AbortSignal,
      kind: WakeKind,
      seq: number,
    ): Promise<string | undefined> {
      const current = live.get(id)
      const consent = waking.get(id)
      if (!current || current.identity.id !== generation || !consent) return
      try {
        await host.authorize(id, 'snapshot', 'wake', signal)
      } catch {
        return
      }
      const key = await current.client.pending(kind, seq, signal)
      if (live.get(id) === current && waking.get(id) === consent && !signal.aborted) return key
    },
    async connection(
      id: string,
      generation: string,
      signal: AbortSignal,
    ): Promise<{ port: number; binding: string }> {
      return serialized(id, async () => {
        const saved = await lookup(id)
        if (!saved || saved.id !== generation || generations.get(id) !== generation)
          throw Error('Expired session')
        if (!live.has(id) && saved.owner) await host.authorize(id, 'snapshot', 'connect', signal)
        signal.throwIfAborted()
        const cancel = new AbortController()
        if (!live.has(id) && saved.owner) retries.set(id, { owner: saved.owner, generation, cancel })
        try {
          const { client } = await open(id, saved, AbortSignal.any([signal, cancel.signal]))
          return { port: Number(client.host.split(':')[1]), binding: client.binding }
        } finally {
          retries.delete(id)
        }
      })
    },
    current(id: string, generation: string): boolean {
      return generations.get(id) === generation
    },
    async unread(id: string): Promise<boolean> {
      const current = live.get(id)
      if (!current) return false
      const state = await current.client.snapshot()
      return state.enabled && state.unread > 0
    },
    async call(
      id: string,
      name: string,
      args: { [key: string]: unknown },
      signal: AbortSignal,
    ): Promise<ToolResult> {
      return serialized(id, async () => {
        signal.throwIfAborted()
        const recipient = name === 'finger' ? args.user : args.to
        await host.authorize(
          id,
          name === 'read_messages' ? 'read' : name,
          typeof recipient === 'string' ? recipient.replace(/^@/, '') : undefined,
          signal,
        )
        signal.throwIfAborted()
        let saved = await lookup(id)
        if (paused.has(id) || (await settings(id))?.disconnected)
          throw Error('Biff disconnected. Run /biff/connect.')
        if (!saved) {
          saved = { id: randomUUID(), run: randomUUID(), user: host.user }
          await host.set(id, saved)
        }
        const active = await open(id, saved, signal, name !== 'mesg')
        const result = await active.client.call(name, args, signal)
        if (name === 'mesg' && !result.isError && typeof args.enabled === 'boolean' && saved.owner) {
          clearTimeout(active.notificationRetry)
          active.notificationRetry = undefined
          const prior = await settings(id)
          try {
            await preferences.save(id, {
              ...(prior?.owner === saved.owner ? prior : {}),
              owner: saved.owner,
              mesg: args.enabled ? 'y' : 'n',
            })
          } catch {
            result.content.push({ type: 'text', text: `Could not save notifications. ${saveWarning}` })
          }
        }
        return result
      })
    },
    async run(
      action: Action,
      signal: AbortSignal,
      token: string,
      columns?: number,
      profile?: string,
    ): Promise<TerminalReply> {
      const delivery: Delivery = { paired: false }
      const retry = retries.get(action.sessionID)
      if (
        action.verb === 'detach' &&
        retry &&
        retry.owner === createHash('sha256').update(token).digest('hex')
      ) {
        try {
          await host.authorize(action.sessionID, 'detach', undefined, signal)
          signal.throwIfAborted()
        } catch {
          return { text: 'Access denied. Check session, Biff activation and permissions.', unsaved: true }
        }
        if (retries.get(action.sessionID) === retry) {
          delivery.detachGrant = retry.generation
          retry.cancel.abort()
        }
      }
      // Register before joining the queue: retirement must also cancel queued reads.
      const read = ['read', 'inbox', 'talk_read'].includes(action.verb) ? new AbortController() : undefined
      if (read) {
        reads.set(read, action.sessionID)
        signal = AbortSignal.any([signal, host.stop, read.signal])
      }
      const interrupted = { text: 'Read interrupted. Check the original session.', unsaved: true }
      try {
        const reply = await serialized(action.sessionID, async (): Promise<TerminalReply> => {
          if (read && signal.aborted) return interrupted
          let text: string
          try {
            text = await terminal(action, signal, token, delivery, profile)
          } catch {
            text =
              (action.verb === 'connect' || action.verb === 'snapshot') && generations.has(action.sessionID)
                ? 'Biff unavailable. Reconnecting…'
                : ['write', 'talk'].includes(action.verb)
                  ? 'Delivery unknown. Check before retrying.'
                  : 'Biff unavailable. Check the agent identity, biff doctor and daemon status.'
          }
          if (read && signal.aborted) return interrupted
          if (action.verb === 'snapshot') return { text }
          if (!delivery.paired || (signal.aborted && !delivery.dispatched)) return { text, unsaved: true }
          if (host.record) {
            try {
              await host.record(action, text, columns, delivery.messageID, read ? signal : undefined)
            } catch {
              if (read && signal.aborted) return interrupted
              return { text: `${text}\nBiff could not save this result in the session.`, unsaved: true }
            }
          }
          if (read && signal.aborted) return interrupted
          if (delivery.pending && delivery.messageID && host.record) {
            const batches = pending.get(action.sessionID) ?? new Map<string, HeldRead>()
            const receipt = reserve(batches, {
              ...delivery.pending,
              messageID: delivery.messageID,
              expires: Date.now() + 60000,
            })
            pending.set(action.sessionID, batches)
            return { text, display: { receipt, messageID: delivery.messageID } }
          }
          return { text }
        })
        return read && signal.aborted ? interrupted : reply
      } finally {
        if (read) reads.delete(read)
      }
    },
    async remove(id: string): Promise<void> {
      // A move or archive retires this attachment, not the user's opt-in.
      restoring.delete(id)
      pending.delete(id)
      for (const [read, sessionID] of reads) if (sessionID === id) read.abort()
      revoke(id)
      host.notices.unwatch(id)
      return serialized(id, async () => {
        const saved = await lookup(id)
        if (saved) await end(id, saved)
      })
    },
  }
}
