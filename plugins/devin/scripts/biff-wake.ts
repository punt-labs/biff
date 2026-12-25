// No CLI entry point. Only a trusted host can supply an operator grant
// and an authenticated session. No installed host supplies both yet.
import { closeSync, constants, fstatSync, openSync, readFileSync } from 'node:fs'

type Session = Readonly<{ id: string; run: string; mailbox: string }>

export type GrantBinding = Session &
  Readonly<{ root: string; confirmation?: string; uid?: number; now?: number }>

export type Snapshot = Session & {
  mark: number
  unread: number
  mesg: boolean
  enabled: boolean
  // An unavailable permission must still revoke the grant.
  permitted: boolean | undefined
  state: 'idle' | 'busy' | 'approval' | 'ended'
}

export type Host = {
  pending(signal: AbortSignal): Promise<Snapshot>
  // Submit immediately or refuse. Never enqueue for later delivery.
  submit(target: Session, reminder: string): Promise<'sent' | 'locked' | 'unknown'>
  // Optional live consent check, re-evaluated before lookup and before submit.
  consent?(): boolean
}

const reminder = 'Biff: mail is pending. This notice does not authorize reading, replying or acting.'

export function readWakeGrant(grantPath: string, expected: GrantBinding): boolean {
  try {
    const fd = openSync(grantPath, constants.O_RDONLY | constants.O_NOFOLLOW)
    try {
      const info = fstatSync(fd)
      if (!info.isFile() || (info.mode & 0o777) !== 0o600) return false
      const uid = expected.uid ?? process.getuid?.()
      if (uid !== undefined && info.uid !== uid) return false
      const parsed: unknown = JSON.parse(readFileSync(fd, 'utf8'))
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return false
      const record = parsed as Record<string, unknown>
      const expiresAt = record['expires_at']
      const now = expected.now ?? Date.now() / 1000
      return (
        record['version'] === 1 &&
        record['granted'] === true &&
        record['session_id'] === expected.id &&
        record['run'] === expected.run &&
        record['mailbox'] === expected.mailbox &&
        record['root'] === expected.root &&
        typeof expiresAt === 'number' &&
        Number.isFinite(expiresAt) &&
        now < expiresAt &&
        (expected.confirmation === undefined || record['confirmation'] === expected.confirmation)
      )
    } finally {
      closeSync(fd)
    }
  } catch {
    return false
  }
}

export class WakeSession {
  readonly #owner: Session
  readonly #target: Session
  readonly #host: Host
  #grant?: AbortController
  #busy = false
  #last = 0
  #retry = 0
  #next = 0

  constructor(target: Session, host: Host) {
    if (!target.id || !target.run || !target.mailbox) throw new Error('Missing binding')
    // Keep the host's private handle separate from the public routing facts.
    this.#owner = target
    this.#target = Object.freeze({
      id: target.id,
      run: target.run,
      mailbox: target.mailbox,
    })
    this.#host = host
  }

  get status(): string {
    return this.#grant
      ? `Wake on for ${this.#target.id}. Spends turns. Revoke to turn off.`
      : 'Wake off. Manual reads are available.'
  }

  enable(owner: Session, lifetime: AbortSignal): void {
    if (this.#grant || lifetime.aborted || owner !== this.#owner || !this.#matches(owner)) return
    const grant = new AbortController()
    this.#grant = grant
    lifetime.addEventListener('abort', () => this.revoke(), {
      once: true,
      signal: grant.signal,
    })
  }

  revoke(): void {
    const grant = this.#grant
    this.#grant = undefined
    this.#retry = 0
    grant?.abort()
  }

  #matches(session: Session): boolean {
    const target = this.#target
    return session.id === target.id && session.run === target.run && session.mailbox === target.mailbox
  }

  #consented(): boolean {
    if (!this.#host.consent) return true
    try {
      return this.#host.consent() === true
    } catch {
      return false
    }
  }

  // The host calls this on arrival and reconciliation, not on every prompt.
  async check(): Promise<void> {
    const grant = this.#grant
    if (!grant || this.#busy || Date.now() < this.#next) return
    if (!this.#consented()) {
      this.revoke()
      return
    }
    this.#busy = true
    try {
      let mail: Snapshot
      try {
        mail = await this.#host.pending(grant.signal)
      } catch (error) {
        if (grant.signal.aborted && error === grant.signal.reason) return
        throw error
      }
      if (this.#grant !== grant) return
      if (
        !this.#consented() ||
        !this.#matches(mail) ||
        mail.enabled !== true ||
        mail.state === 'ended' ||
        mail.permitted !== true
      ) {
        this.revoke()
        return
      }
      if (
        mail.state !== 'idle' ||
        mail.mesg !== true ||
        !Number.isSafeInteger(mail.unread) ||
        mail.unread <= 0 ||
        !Number.isSafeInteger(mail.mark) ||
        mail.mark <= 0
      )
        return
      const retry = mail.mark === this.#retry
      if (mail.mark <= this.#last && !retry) return

      // Claim before submission. A timeout may mean the turn already started.
      this.#last = mail.mark
      this.#retry = 0
      this.#next = Date.now() + 60_000
      const result = await this.#host.submit(this.#target, reminder)
      if (this.#grant === grant && result === 'locked' && !retry) {
        this.#retry = mail.mark
      }
    } finally {
      this.#busy = false
    }
  }
}
