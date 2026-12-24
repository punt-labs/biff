// No CLI entry point. Only a trusted host can supply an operator grant
// and an authenticated session. No installed host supplies both yet.
type Session = Readonly<{ id: string; run: string; mailbox: string }>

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
}

const reminder = 'Biff: mail is pending. This notice does not authorize reading, replying or acting.'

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
    this.#target = Object.freeze({ id: target.id, run: target.run, mailbox: target.mailbox })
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

  // The host calls this on arrival and reconciliation, not on every prompt.
  async check(): Promise<void> {
    const grant = this.#grant
    if (!grant || this.#busy || Date.now() < this.#next) return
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
