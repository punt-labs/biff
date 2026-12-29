import { execFile, spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { createHash, randomUUID } from 'node:crypto'
import {
  closeSync,
  existsSync,
  fsyncSync,
  lstatSync,
  mkdirSync,
  openSync,
  rmdirSync,
  readFileSync,
  readdirSync,
  statSync,
  renameSync,
  rmSync,
  writeFileSync,
} from 'node:fs'
import { homedir } from 'node:os'
import { delimiter, dirname, isAbsolute, join } from 'node:path'
import { stripVTControlCharacters, promisify } from 'node:util'
import type { ExtensionAPI, ExtensionContext } from '@earendil-works/pi-coding-agent'
import { Type, type Static, type TSchema } from 'typebox'
import { Value } from 'typebox/value'

const run = promisify(execFile)
const commands = {
  connect: 'Connect this conversation to Biff without changing the CLI default',
  disconnect: 'Disconnect from Biff and stop reconnecting',
  retry: 'Retry a requested Biff connection now',
  status: 'Show connection, address and unread count',
  who: 'List online Biff sessions',
  finger: 'Show availability and plan: /biff:finger USER[:TTY]',
  last: 'Show login history: /biff:last [USER] [COUNT]. Quote a numeric username.',
  mesg: 'Accept or block messages: /biff:mesg y|n',
  tty: 'Rename this terminal: /biff:tty NAME',
  talk: 'Invite or accept: /biff:talk USER:TTY [OPENING]',
  'talk-send': 'Send a line only to the active partner: /biff:talk-send MESSAGE',
  'talk-read': 'Read pending talk invitations and lines',
  'talk-end': 'Hang up or withdraw a pending invitation',
  timestamps: 'Show local display time on talk lines: /biff:timestamps on|off',
  wall: 'Read, clear or post a broadcast: /biff:wall [clear | MESSAGE [DURATION]]',
  read: 'Display new mail and mark it read',
  write: 'Send mail: /biff:write USER[:TTY] MESSAGE',
  plan: 'Update your plan: /biff:plan TEXT',
}
const usage = 'Use /biff:status, /biff:who, /biff:read, /biff:write USER[:TTY] MESSAGE or /biff:plan TEXT.'

function historyArgs(text: string): string[] {
  if (!text) return ['last']
  const fields = text.split(/\s+/)
  const count = /^\d+$/.test(fields.at(-1) ?? '') ? Number(fields.pop()) : undefined
  const user = fields[0]?.replace(/^"(\d+)"$/, '$1')
  if (
    fields.length > 1 ||
    (user && !/^[\w.][\w.-]*$/.test(user)) ||
    (count !== undefined && (count < 1 || count > 100))
  ) {
    throw new Error(commands.last)
  }
  return ['last', ...(count === undefined ? [] : ['--count', String(count)]), ...(user ? ['--', user] : [])]
}

function requireSessionWall(): void {
  // With relay overrides the CLI routes wall through a separate CI identity.
  if (Object.keys(process.env).some((key: string) => key.startsWith('BIFF_RELAY_'))) {
    throw new Error('Cannot use the session wall with BIFF_RELAY_* overrides.')
  }
}

function wallArgs(text: string): string[] {
  requireSessionWall()
  if (!text) return ['wall']
  if (text === 'clear') return ['wall', '--clear']
  const duration = /\s\d+[mhd]$/.exec(text)
  const body = text
    .slice(0, duration?.index)
    .trimEnd()
    .replace(/^"([\s\S]*)"$/, '$1')
  if (!body.trim()) throw new Error(commands.wall)
  return ['wall', ...(duration ? ['--duration', duration[0].trim()] : []), '--', body]
}

function commandArgs(input: string): string[] {
  const [verb, recipient] = input.split(/\s+/, 2)
  const tail = input.slice(verb?.length).trimStart()
  if (verb === 'talk' && recipient && /^[\w.][\w.-]*(?::[\w.-]+)?$/.test(recipient)) {
    return ['talk', recipient, tail.slice(recipient.length).trimStart()]
  }
  if (verb === 'timestamps' && (tail === 'on' || tail === 'off')) return ['timestamps', tail]
  if (verb === 'talk-send' && tail) return ['talk-send', tail]
  if (input === 'talk-read' || input === 'talk-end') return [input]
  if (verb === 'last') return historyArgs(tail)
  if (verb === 'wall') return wallArgs(tail)
  if (verb === 'mesg' && (tail === 'y' || tail === 'n')) return ['mesg', tail]
  if (verb === 'tty' && /^[\w.][\w.-]*$/.test(tail)) return ['tty', '--', tail]
  if (verb === 'finger' && /^[\w.][\w.-]*(?::[\w.-]+)?$/.test(tail)) return ['finger', '--', tail]
  if (verb === 'write' && recipient && /^[\w.][\w.-]*(?::[\w.-]+)?$/.test(recipient)) {
    const body = tail.slice(recipient.length).trimStart()
    if (!body) throw new Error(usage)
    return ['write', '--', recipient, body]
  }
  if (verb === 'plan' && tail) return tail === 'clear' ? ['plan', '--clear'] : ['plan', '--', tail]
  if (['who', 'status', 'read'].includes(input)) return [input]
  throw new Error(usage)
}

class EndedAllocation extends Error {}
class CommandRefusal extends Error {}
class CommandOutage extends Error {}

function outageReason(error: unknown): string {
  return error instanceof CommandOutage || error instanceof CommandRefusal || error instanceof MissingCli
    ? ` ${error.message}`
    : ''
}
class MissingCli extends Error {}
class UnconfirmedSession extends Error {}
class OwnerError extends Error {}

function plain(text: string): string {
  return stripVTControlCharacters(text)
    .replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]/gu, '')
    .trim()
}

// Resolve before setting the child directory. Empty and relative PATH entries
// must never let a checkout supply biff or an interpreter from its shebang.
function privateInstall(uid: number, gid: number): boolean {
  // USERGROUPS installations commonly use 0775. The primary group alone
  // is not sufficient: other accounts can share it without explicit membership.
  if (uid !== process.getuid?.() || gid !== process.getgid?.()) return false
  const accounts = readFileSync('/etc/passwd', 'utf8')
    .split('\n')
    .map((line: string) => line.split(':'))
    .filter((fields: string[]) => fields[3] === String(gid))
  const groups = readFileSync('/etc/group', 'utf8')
    .split('\n')
    .map((line: string) => line.split(':'))
    .filter((fields: string[]) => fields[2] === String(gid))
  const [user] = accounts
  const [group] = groups
  return (
    accounts.length === 1 &&
    groups.length === 1 &&
    !!user &&
    !!group &&
    !!user[0] &&
    user[2] === String(uid) &&
    user[0] === group[0] &&
    (group[3] === '' || group[3] === user[0])
  )
}

function trustedPath(path: string, directory: boolean): boolean {
  try {
    const stat = statSync(path)
    return (
      (directory ? stat.isDirectory() : stat.isFile()) &&
      (stat.uid === 0 || stat.uid === process.getuid?.()) &&
      (stat.mode & 0o002) === 0 &&
      ((stat.mode & 0o020) === 0 || privateInstall(stat.uid, stat.gid)) &&
      (stat.mode & 0o111) !== 0
    )
  } catch {
    return false
  }
}

function executable(env: NodeJS.ProcessEnv): string | undefined {
  for (const dir of (env.PATH ?? '').split(delimiter)) {
    if (!dir) continue
    const file = join(dir, 'biff')
    if (trustedPath(file, false)) return file
  }
  return undefined
}

function missingReason(): string {
  for (const dir of (process.env.PATH ?? '').split(delimiter)) {
    if (!isAbsolute(dir)) continue
    const file = join(dir, 'biff')
    if (!existsSync(file)) continue
    const rejected = trustedPath(dir, true) ? file : dir
    const stat = statSync(rejected, { throwIfNoEntry: false })
    const mode = stat ? ` (0${(stat.mode & 0o777).toString(8)})` : ''
    return `Found ${plain(file)} but refused ${plain(rejected)}${mode}. Check ownership and permissions or use a private bin directory on PATH.`
  }
  return 'Biff unavailable. Check the working directory, install Biff and make sure `biff` is on PATH. Use a private executable and directory, not a shared writable location.'
}

function environment(): { env: NodeJS.ProcessEnv; binary: string | undefined } {
  const env: NodeJS.ProcessEnv = { ...process.env, NO_COLOR: '1', BIFF_CLI_OUTCOMES: '1' }
  const dirs = (env.PATH ?? '')
    .split(delimiter)
    .map((dir: string) => dir.replace(/\/+$/, ''))
    .filter((dir: string) => isAbsolute(dir) && trustedPath(dir, true))
  env.PATH = dirs.join(delimiter)
  const binary = executable(env)
  // Only the child interpreter may use Node's private bin as a fallback.
  const nodeBin = dirname(process.execPath)
  if (!dirs.includes(nodeBin) && trustedPath(nodeBin, true)) env.PATH = [...dirs, nodeBin].join(delimiter)
  delete env.BIFF_SESSION
  delete env.CLAUDE_CODE_SESSION_ID
  return { env, binary }
}

async function cli(
  cwd: string,
  args: string[],
  signal?: AbortSignal,
  unconfirmed?: () => void,
): Promise<string> {
  const { env, binary } = environment()
  signal?.throwIfAborted()
  try {
    // Allow a full 1 MiB daemon frame plus CLI formatting before ending a read.
    if (!binary) throw Object.assign(new Error('Missing Biff executable'), { code: 'ENOENT' })
    const { stdout } = await run(binary, ['--user', 'pi', ...args], {
      cwd,
      env,
      signal,
      timeout: 15000,
      maxBuffer: 2 * 1024 * 1024,
    })
    return stdout
  } catch (error) {
    signal?.throwIfAborted()
    if (
      error instanceof Error &&
      'code' in error &&
      error.code === 3 &&
      'stdout' in error &&
      typeof error.stdout === 'string' &&
      error.stdout &&
      (args[0] === '--json' || args[2] === '--json')
    ) {
      const response: unknown = JSON.parse(error.stdout)
      if (
        args[2] === 'allocate' &&
        Value.Check(
          Type.Object({ code: Type.Literal('allocation_ended') }, { additionalProperties: false }),
          response,
        )
      )
        throw new EndedAllocation('Biff session ended. Retrying with a new allocation.')
      if (Value.Check(Type.Object({ error: Type.String() }), response))
        throw new CommandRefusal(plain(response.error).slice(0, 1024))
      if (args[4] === 'talk') return error.stdout
    }
    // ResultPrinter flushes the batch before waiting for confirmation. Never
    // retry that read or discard its complete output if the reply is lost.
    if (
      unconfirmed &&
      error instanceof Error &&
      'stdout' in error &&
      typeof error.stdout === 'string' &&
      error.stdout.endsWith('\n') &&
      !('code' in error && error.code === 'ERR_CHILD_PROCESS_STDIO_MAXBUFFER')
    ) {
      unconfirmed()
      return error.stdout
    }
    if (error instanceof Error && 'killed' in error && error.killed === true)
      throw new CommandOutage('Biff CLI timed out after 15 seconds.')
    // Node's execFile error includes the entire command, potentially private mail.
    if (error instanceof Error && 'code' in error && error.code === 'ENOENT') {
      throw new MissingCli(
        binary
          ? 'Cannot launch Biff. Check the working directory and interpreter or install Biff again.'
          : missingReason(),
      )
    }
    if (
      error instanceof Error &&
      'code' in error &&
      error.code === 3 &&
      'stderr' in error &&
      typeof error.stderr === 'string'
    ) {
      const diagnostic = plain(error.stderr).slice(0, 1024)
      if (diagnostic) throw new CommandRefusal(diagnostic)
    }
    if (error instanceof Error && 'code' in error && error.code === 1) {
      if (
        (args[0] === '--json' || args[2] === '--json') &&
        'stdout' in error &&
        typeof error.stdout === 'string' &&
        error.stdout.trim()
      ) {
        const response: unknown = JSON.parse(error.stdout)
        if (Value.Check(Type.Object({ error: Type.String() }), response))
          throw new CommandOutage(plain(response.error).slice(0, 1024))
      }
      if ('stderr' in error && typeof error.stderr === 'string' && error.stderr.trim())
        throw new CommandOutage(plain(error.stderr).slice(0, 1024))
    }
    throw new Error('Biff command failed. Check biff doctor and biff session ls before retrying.')
  }
}

class Preferences {
  private readonly directory = join(process.env.HOME || homedir(), '.punt-labs', 'biff', 'pi')
  private readonly path: string

  constructor(cwd: string, sessionId: string) {
    this.path = join(
      this.directory,
      createHash('sha256')
        .update(JSON.stringify([cwd, sessionId]))
        .digest('hex'),
    )
  }

  load(): boolean {
    try {
      const value = readFileSync(this.path, 'utf8')
      if (value === 'on' || value === 'off') return value === 'on'
    } catch (error) {
      if (error instanceof Error && 'code' in error && error.code === 'ENOENT') return false
    }
    throw new Error('Cannot read Biff preference. Check ~/.punt-labs/biff/pi or run /biff:disconnect.')
  }

  save(enabled: boolean): void {
    this.write(this.path, enabled ? 'on' : 'off')
  }

  owner(pid: number, id: string): void {
    this.write(`${this.path}.owner`, `${pid}:${id}`)
  }

  // Publish a unique claim before reading the receipt. Two simultaneous
  // contenders either both back off or one observes the other's claim.
  async exclusive<T>(work: () => Promise<T>): Promise<T> {
    try {
      return await this.withClaim(work)
    } catch (error) {
      if (error instanceof Error && 'code' in error && 'syscall' in error)
        throw new OwnerError(
          'Cannot verify Biff ownership. Check ~/.punt-labs/biff/pi and process permissions. Retrying.',
        )
      throw error
    }
  }

  private async withClaim<T>(work: () => Promise<T>): Promise<T> {
    const dir = `${this.path}.claims`
    mkdirSync(dir, { recursive: true, mode: 0o700 })
    const mine = `${process.pid}-${randomUUID()}`
    const file = join(dir, mine)
    writeFileSync(file, '', { mode: 0o600, flag: 'wx' })
    try {
      for (const name of readdirSync(dir)) {
        if (name === mine) continue
        const pid = Number(name.split('-', 1)[0])
        this.requireExited(pid)
        rmSync(join(dir, name), { force: true })
      }
      return await work()
    } finally {
      rmSync(file, { force: true })
    }
  }

  private requireExited(pid: number): void {
    if (!Number.isSafeInteger(pid) || pid <= 0) throw new OwnerError('Invalid Biff claimant. Retrying.')
    try {
      process.kill(pid, 0)
      throw new OwnerError('Pi session already in use. Retrying after the other process exits.')
    } catch (error) {
      if (!(error instanceof Error && 'code' in error && error.code === 'ESRCH')) throw error
    }
  }

  abandoned(): string | undefined {
    const path = `${this.path}.owner`
    if (!existsSync(path)) return undefined
    const match = /^(\d+):(cli-[0-9a-f]{16}|pending-[0-9a-f]{32})$/.exec(readFileSync(path, 'utf8'))
    if (!match) throw new OwnerError('Invalid Biff owner record. Check ~/.punt-labs/biff/pi. Retrying.')
    const pid = Number(match[1])
    if (pid !== 0) this.requireExited(pid)
    return match[2]
  }

  private write(path: string, value: string): void {
    const temp = `${path}.${randomUUID()}`
    try {
      mkdirSync(this.directory, { recursive: true, mode: 0o700 })
      const fd = openSync(temp, 'wx', 0o600)
      try {
        try {
          writeFileSync(fd, value)
          fsyncSync(fd)
        } finally {
          closeSync(fd)
        }
        renameSync(temp, path)
      } catch (error) {
        rmSync(temp, { force: true })
        throw error
      }
    } catch {
      throw new OwnerError('Biff preference not saved. Check ~/.punt-labs/biff/pi and try again.')
    }
  }
}

const statusFields = Type.Object({
  user: Type.Literal('pi'),
  session_key: Type.String(),
  unread: Type.Integer({ minimum: 0, maximum: Number.MAX_SAFE_INTEGER }),
  arrival_mark: Type.Integer({ minimum: 0 }),
})
const rosterFields = Type.Array(
  Type.Object({
    user: Type.String(),
    tty: Type.String(),
    tty_name: Type.String(),
    repo: Type.String(),
    biff_enabled: Type.Boolean(),
  }),
)

type Mailbox = { repo: string; user: string; tty: string; count: number; isTaking: boolean }

/** Select only this CLI session. Neither the wall nor another person's plan leaves this function. */
type Snapshot = { mailbox: Mailbox; online: { count: number; at: number } }

async function mailbox(
  cwd: string,
  id: string,
  signal: AbortSignal,
  unread: (count: number, mark: number) => void,
): Promise<Snapshot> {
  const args = ['--json', '--session', id]
  const status: unknown = JSON.parse(await cli(cwd, [...args, 'status', '--passive'], signal))
  if (!Value.Check(statusFields, status)) throw new Error('Invalid Biff status')
  signal.throwIfAborted()
  unread(status.unread, status.arrival_mark)
  const rows: unknown = JSON.parse(await cli(cwd, [...args, 'who', '--passive'], signal))
  if (!Value.Check(rosterFields, rows)) throw new Error('Invalid Biff roster')
  const mine = rows.find(
    (row: (typeof rows)[number]) =>
      row.user === status.user && `${row.user}:${row.tty}` === status.session_key,
  )
  if (!mine) throw new Error('Missing Biff session')
  return {
    online: { count: rows.length, at: Date.now() },
    mailbox: {
      repo: mine.repo,
      user: mine.user,
      tty: mine.tty_name,
      count: status.unread,
      isTaking: mine.biff_enabled,
    },
  }
}

class Switch {
  private readonly path: string
  private retry?: NodeJS.Timeout
  private enabled = false
  private stopped = false
  private readonly ctx: Context
  private readonly name: string

  constructor(ctx: Context, session: string, name: 'wake' | 'timestamps') {
    this.ctx = ctx
    this.name = name
    const agent = process.env.PI_CODING_AGENT_DIR || join(process.env.HOME || homedir(), '.pi', 'agent')
    this.path = join(agent, `biff-${name}`, createHash('sha256').update(session).digest('hex'))
    this.persist(false, 1000)
  }

  get choice(): string {
    return this.enabled ? 'on' : 'off'
  }

  set(enabled: boolean): void {
    clearTimeout(this.retry)
    this.enabled = enabled
    this.persist(true, 1000)
  }

  stop(): void {
    this.stopped = true
    clearTimeout(this.retry)
  }

  private persist(write: boolean, delay: number): void {
    if (this.stopped) return
    try {
      if (!write) this.enabled = lstatSync(this.path).isDirectory()
      else if (this.enabled) mkdirSync(this.path, { recursive: true, mode: 0o700 })
      else rmdirSync(this.path)
    } catch (error) {
      if (!this.enabled && error instanceof Error && 'code' in error && error.code === 'ENOENT') return
      if (delay === 1000)
        this.ctx.ui.notify(
          write
            ? `Biff ${this.name} not saved. Retrying. Restart may restore the previous choice.`
            : `Cannot read Biff ${this.name}. Retrying.`,
          'warning',
        )
      this.retry = setTimeout((): void => this.persist(write, Math.min(60000, delay * 2)), delay).unref()
    }
  }
}

class Inbox {
  private previous?: number
  private mark?: number
  private pending = false
  private readonly pi: Host
  private readonly ctx: Context
  private readonly session: string
  private readonly wake: Switch
  readonly timestamps: Switch

  constructor(pi: Host, ctx: Context, session: string) {
    this.pi = pi
    this.ctx = ctx
    this.session = session
    this.wake = new Switch(ctx, session, 'wake')
    this.timestamps = new Switch(ctx, session, 'timestamps')
  }

  get choice(): string {
    return this.wake.choice
  }

  choose(verb: string): void {
    const enabled = verb === 'wake' ? this.choice === 'off' : verb === 'wake-on'
    this.pending = false
    this.wake.set(enabled)
    this.ctx.ui.notify(
      `Biff wake ${this.choice}. ${enabled ? 'New mail can start billed turns.' : 'No new automatic turns.'}`,
      'info',
    )
  }

  read(raw: string): string {
    const page: unknown = JSON.parse(raw)
    if (!Value.Check(Type.Object({ text: Type.String(), more: Type.Integer({ minimum: 0 }) }), page)) {
      throw new Error('Invalid mail page')
    }
    this.pending = false
    this.previous = page.more
    this.mark = undefined
    return plain(page.text)
  }

  observe(count: number, mark: number): void {
    if (this.previous === undefined && count > 0)
      this.ctx.ui.notify(`Biff: ${count} unread. Use /biff:read.`, 'info')
    const increased =
      this.previous !== undefined &&
      (count > this.previous || (count > 0 && this.mark !== undefined && mark > this.mark))
    this.mark = mark
    this.previous = count
    if (count === 0) this.pending = false
    if (increased) {
      this.pending = this.choice === 'on'
      if (!this.pending) this.ctx.ui.notify(`Biff: ${count} unread. Use /biff:read.`, 'info')
    }
    if (!this.pending || !this.ctx.isIdle?.() || this.ctx.sessionManager.getSessionId() !== this.session)
      return
    this.pending = false
    this.pi.sendMessage?.(
      {
        customType: 'biff-inbox',
        content: 'Biff inbox update. Call biff_read to retrieve new mail.',
        display: true,
        details: {},
      },
      { deliverAs: 'followUp', triggerTurn: true },
    )
  }

  reset(): void {
    this.pending = false
    this.previous = undefined
  }

  stop(): void {
    this.wake.stop()
    this.timestamps.stop()
    this.reset()
  }
}

const watchNotices = new Map([
  ['talk_invite', 'Talk invitation. Use /biff:talk-read.'],
  ['talk_accept', 'Talk accepted. Use /biff:talk-read.'],
  ['talk_line', 'Talk activity. Use /biff:talk-read.'],
  ['talk_end', 'Talk ended. Use /biff:talk-read for remaining lines.'],
  ['wall', 'Biff wall updated. Use /biff:wall.'],
  ['degraded', 'Biff relay unavailable. Retrying.'],
  ['recovered', 'Biff relay recovered.'],
])

class Connection {
  private readonly preferences: Preferences
  private readonly ui: Context['ui']
  private desired = false
  private unsaved = false
  private released?: string
  private timer?: NodeJS.Timeout
  private delay = 1000
  private stopped = false
  private lastFailure?: string
  private live = false
  private id?: string
  private uncertain = false
  private allocation?: string
  private partner?: string
  private watching?: AbortController
  private retryWatch?: NodeJS.Timeout
  private watchDelay = 1000
  private listening = false
  private watchFailure?: string
  private readonly watcherId = randomUUID()

  private stopWatch(): void {
    clearTimeout(this.retryWatch)
    this.watching?.abort()
    this.watching = undefined
    this.listening = false
  }

  // biffd hangs up when its last attachment leaves. A watch holds this
  // conversation open between CLI commands without a terminal or a REPL.
  private watch(): void {
    if (!this.poll || this.stopped || !this.live || !this.id || this.watching) return
    clearTimeout(this.retryWatch)
    const { env, binary } = environment()
    // The status read following watch startup reports a missing CLI and retries.
    if (!binary) return
    const controller = new AbortController()
    this.watching = controller
    const child = spawn(
      binary,
      ['--user', 'pi', '--session', this.id, 'watch', '--client-id', this.watcherId],
      {
        cwd: this.cwd,
        env,
        stdio: ['ignore', 'pipe', 'pipe'],
      },
    )
    let diagnostic = ''
    child.stderr.setEncoding('utf8').on('data', (chunk: string): void => {
      diagnostic = (diagnostic + chunk).slice(-1024)
    })
    const lines = createInterface({ input: child.stdout })
    const deadline = setTimeout((): void => {
      child.kill()
    }, 15000).unref()
    controller.signal.addEventListener(
      'abort',
      (): void => {
        clearTimeout(deadline)
        child.kill()
      },
      { once: true },
    )
    lines.on('line', (line: string): void => {
      if (controller.signal.aborted) return
      let notice: unknown
      try {
        notice = JSON.parse(line)
      } catch {
        return
      }
      if (!notice || typeof notice !== 'object' || !('kind' in notice) || typeof notice.kind !== 'string')
        return
      clearTimeout(deadline)
      this.listening = true
      if (this.watchFailure) {
        this.watchFailure = undefined
        this.ui.notify('Biff listener restored.', 'info')
      }
      this.watchDelay = 1000
      if (notice.kind === 'mail') {
        // Allow status to finish even under sustained traffic. Only the
        // optional roster fetch can be interrupted by a newer arrival.
        if (this.reading && !this.fetchingRoster) {
          this.refreshQueued = true
          return
        }
        this.reading?.abort()
        this.reading = undefined
        this.refresh()
      } else if (notice.kind === 'unread') this.refresh()
      else {
        const message = watchNotices.get(notice.kind)
        if (message) this.ui.notify(message, notice.kind === 'degraded' ? 'warning' : 'info')
      }
    })
    child.once('error', (error: NodeJS.ErrnoException): void => {
      diagnostic = `Cannot start biff watch (${error.code ?? 'unknown error'}). Check the Biff executable.`
      lines.close()
    })
    child.once('close', (): void => {
      clearTimeout(deadline)
      if (controller.signal.aborted) return
      this.watching = undefined
      this.listening = false
      const reason = plain(diagnostic) || 'Listener stopped.'
      if (reason !== this.watchFailure) this.ui.notify(`Biff listener reconnecting. ${reason}`, 'warning')
      this.watchFailure = reason
      if (this.partner)
        this.ui.notify(
          'Talk interrupted. Check /biff:talk-read before starting another conversation.',
          'warning',
        )
      this.partner = undefined
      this.retryWatch = setTimeout((): void => {
        if (!this.live || this.stopped || !this.desired) return
        this.live = false
        this.background()
      }, this.watchDelay).unref()
      this.watchDelay = Math.min(60000, this.watchDelay * 2)
    })
  }
  private tail = Promise.resolve()
  readonly cwd: string

  private readonly inbox: Inbox
  private poll?: NodeJS.Timeout
  private panel?: (facts: object) => void
  private latest?: Snapshot
  private mailboxFailed = false

  wake(verb: string): void {
    this.inbox.choose(verb)
    if (this.latest) this.panel?.({ connected: true, ...this.latest, wake: this.inbox.choice })
  }
  private reading?: AbortController
  private consumingMail = false
  private fetchingRoster = false
  private refreshQueued = false

  observe(send: (facts: object) => void): void {
    this.panel = send
    this.refresh()
  }

  private refresh(): void {
    if (this.stopped) return
    if (!this.live || !this.id) {
      this.reading?.abort()
      this.reading = undefined
      this.latest = undefined
      if (!this.desired) this.inbox.reset()
      this.panel?.(
        this.desired && this.mailboxFailed ? { connected: true, unavailable: true } : { connected: false },
      )
      return
    }
    if (this.reading || this.consumingMail) return
    const reading = new AbortController()
    this.reading = reading
    this.fetchingRoster = false
    this.refreshQueued = false
    const id = this.id
    let observed = false
    const unread = (count: number, mark: number): void => {
      if (reading.signal.aborted || id !== this.id) return
      observed = true
      this.mailboxFailed = false
      this.inbox.observe(count, mark)
      this.fetchingRoster = true
      if (this.refreshQueued) {
        reading.abort()
        this.reading = undefined
        this.refresh()
      }
    }
    const finish = (snapshot?: Snapshot, failure?: unknown): void => {
      if (reading.signal.aborted || id !== this.id) return
      this.reading = undefined
      this.latest = snapshot
      if (!snapshot) {
        if (!observed && !this.mailboxFailed) {
          this.mailboxFailed = true
          const reason =
            failure instanceof MissingCli ||
            failure instanceof CommandRefusal ||
            failure instanceof CommandOutage
              ? failure.message
              : 'Check biff doctor.'
          this.ui.notify(`Cannot check Biff mail. ${reason} Retrying automatically.`, 'warning')
        }
        if (this.poll && !this.listening) {
          this.live = false
          this.schedule()
        }
        this.panel?.({ connected: true, unavailable: true })
        return
      }
      this.panel?.({ connected: true, ...snapshot, wake: this.inbox.choice })
    }
    void mailbox(this.cwd, id, reading.signal, unread).then(finish, (failure: unknown) =>
      finish(undefined, failure),
    )
  }

  constructor(ctx: Context, sessionId: string, pi: Host) {
    this.inbox = new Inbox(pi, ctx, sessionId)
    if (pi.sendMessage)
      this.poll = setInterval((): void => {
        if (this.live) this.refresh()
      }, 15000).unref()
    this.cwd = ctx.cwd
    this.ui = ctx.ui
    this.preferences = new Preferences(ctx.cwd, sessionId)
    this.background()
  }

  private background(): void {
    void this.enqueue(async (): Promise<string> => {
      if (this.stopped) return ''
      try {
        if (this.unsaved) this.saveChoice()
        else this.desired = this.preferences.load()
        this.releaseOwner()
      } catch (error) {
        this.schedule()
        throw error
      }
      if (this.stopped || !this.desired || this.live) return ''
      const previous = this.id
      const message = await this.ensureConnected()
      return previous === this.id ? '' : message
    }).then(
      (message: string): void => {
        if (message) this.ui.notify(message, 'info')
      },
      (error: Error): void => {
        if (this.lastFailure !== error.message) this.ui.notify(error.message, 'warning')
        this.lastFailure = error.message
      },
    )
  }

  private schedule(): void {
    if (this.stopped || this.timer) return
    this.timer = setTimeout((): void => {
      this.timer = undefined
      this.background()
    }, this.delay).unref()
    this.delay = Math.min(60000, this.delay * 2)
  }

  private saveChoice(): void {
    this.unsaved = true
    this.preferences.save(this.desired)
    this.unsaved = false
  }

  private releaseOwner(): void {
    if (!this.released) return
    try {
      this.preferences.owner(0, this.released)
      this.released = undefined
    } catch {
      throw new OwnerError(
        'Biff session ended but the ownership receipt was not saved. Check ~/.punt-labs/biff/pi.',
      )
    }
  }

  private cancel(): void {
    clearTimeout(this.timer)
    this.timer = undefined
    this.delay = 1000
    this.lastFailure = undefined
  }

  private async listed(id: string): Promise<boolean> {
    const rows: unknown = JSON.parse(await cli(this.cwd, ['--json', 'session', 'ls', '--here']))
    if (!Array.isArray(rows)) throw this.recovery()
    return rows.some(
      (row: unknown): boolean =>
        typeof row === 'object' &&
        row !== null &&
        'id' in row &&
        row.id === id &&
        'user' in row &&
        row.user === 'pi' &&
        'state' in row &&
        (row.state === 'live' || row.state === 'dormant'),
    )
  }

  private async ensureConnected(): Promise<string> {
    try {
      if (!this.id) {
        this.id = await this.preferences.exclusive(async (): Promise<string> => {
          if (!this.allocation) {
            const abandoned = this.preferences.abandoned()
            if (abandoned?.startsWith('pending-')) return this.connect(abandoned.slice(8))
            else if (abandoned && (await this.listed(abandoned))) {
              await cli(this.cwd, ['--session', abandoned, 'session', 'end', abandoned])
            }
          }
          return this.connect()
        })
      } else if (!this.live) {
        if (await this.listed(this.id)) {
          // A dormant session retains its name. Attach by ID to renew it.
          await cli(this.cwd, ['--session', this.id, 'status'])
        } else {
          this.stopWatch()
          this.partner = undefined
          this.reading?.abort()
          this.reading = undefined
          this.latest = undefined
          this.inbox.reset()
          this.id = await this.connect()
        }
      }
      // A confirmed ID supersedes the pending key even if saving the ID fails.
      // Disconnect must never release both receipts.
      this.allocation = undefined
      if (!this.live) this.preferences.owner(process.pid, this.id)
      this.live = true
      this.watch()
      if (this.panel || this.poll) this.refresh()
      this.cancel()
      return `Connected: ${this.id}. Use /biff:status for your address.`
    } catch (error) {
      this.schedule()
      if (error instanceof MissingCli) throw new MissingCli(`Biff on; retrying connection. ${error.message}`)
      if (
        error instanceof UnconfirmedSession ||
        error instanceof OwnerError ||
        error instanceof CommandRefusal
      )
        throw error
      throw new Error(`Biff on; reconnecting.${outageReason(error)} Check biff doctor.`)
    }
  }

  shutdown(): Promise<string> {
    this.stopped = true
    this.stopWatch()
    this.inbox.stop()
    clearInterval(this.poll)
    this.reading?.abort()
    this.cancel()
    return this.enqueue(async (): Promise<string> => {
      try {
        return await this.end()
      } catch (error) {
        // The process can survive /reload. Release this instance's PID but
        // retain the ID so the successor has to verify it before cleanup.
        try {
          if (this.id) this.preferences.owner(0, this.id)
        } catch {
          throw new OwnerError(
            `Biff session may still be live and its ownership receipt could not be saved.${outageReason(error)} Inspect biff session ls and ~/.punt-labs/biff/pi.`,
            { cause: error },
          )
        }
        throw error
      }
    })
  }

  private async end(): Promise<string> {
    this.stopWatch()
    this.partner = undefined
    this.live = false
    this.refresh()
    if (this.allocation && !this.id) {
      this.preferences.owner(0, `pending-${this.allocation}`)
      this.allocation = undefined
    }
    if (this.uncertain) throw this.recovery()
    if (this.id) {
      await cli(this.cwd, ['--session', this.id, 'session', 'end', this.id])
      this.released = this.id
      this.id = undefined
      this.releaseOwner()
    }
    return 'Disconnected'
  }

  private recovery(failure?: unknown): Error {
    return new UnconfirmedSession(
      `Biff ${this.desired ? 'on' : 'off'}; connection unconfirmed.${outageReason(failure)} Check biff doctor and the pi agent registration.` +
        (this.desired ? ' Retrying the same allocation. Use /biff:retry to try now.' : ''),
    )
  }

  private claim(key: string = randomUUID().replaceAll('-', '')): string {
    // A failed write grants no right to skip the next owner check or release
    // another process's receipt on shutdown.
    this.preferences.owner(process.pid, `pending-${key}`)
    this.allocation = key
    return key
  }

  private async connect(key: string | undefined = this.allocation): Promise<string> {
    const claimed = this.claim(key)
    // Only the durable pending receipt supersedes our previous session ID.
    this.id = undefined
    try {
      const raw = await cli(this.cwd, ['--json', 'session', 'allocate', '--key', claimed])
      const record: unknown = JSON.parse(raw)
      if (
        typeof record !== 'object' ||
        record === null ||
        !('user' in record) ||
        record.user !== 'pi' ||
        !('name' in record) ||
        typeof record.name !== 'string' ||
        !record.name ||
        !('state' in record) ||
        (record.state !== 'live' && record.state !== 'dormant') ||
        !('id' in record) ||
        typeof record.id !== 'string' ||
        !/^cli-[0-9a-f]{16}$/.test(record.id)
      ) {
        throw new Error('Invalid Biff session response')
      }
      if (record.state === 'dormant') await cli(this.cwd, ['--session', record.id, 'status'])
      this.uncertain = false
      return record.id
    } catch (error) {
      if (error instanceof MissingCli || error instanceof CommandRefusal) throw error
      if (error instanceof EndedAllocation) {
        this.uncertain = false
        this.claim()
        throw error
      }
      // A failed process or malformed reply can follow successful creation.
      // Reconcile only by the saved key, never a public name.
      this.uncertain = true
      throw this.recovery(error)
    }
  }

  // Serialize creation and shutdown with mail delivery, including across failed calls.
  request(input: string | string[], signal?: AbortSignal): Promise<string> {
    const command = typeof input === 'string' ? input.trim() : input
    return this.enqueue(async (): Promise<string> => {
      try {
        return await this.perform(command, signal)
      } catch (error) {
        if (
          error instanceof UnconfirmedSession ||
          error instanceof MissingCli ||
          error instanceof OwnerError ||
          (error instanceof CommandRefusal && (command === 'connect' || command === 'retry'))
        )
          this.lastFailure = error.message
        throw error
      }
    })
  }

  private enqueue(work: () => Promise<string>): Promise<string> {
    const result = this.tail.then(work)
    this.tail = result.then(
      () => undefined,
      () => undefined,
    )
    return result
  }

  private talkResult(output: string): string {
    const reply: unknown = JSON.parse(output)
    if (
      !Value.Check(
        Type.Object({
          joined: Type.Boolean(),
          phase: Type.Union([Type.Literal('connected'), Type.Literal('inviting'), Type.Literal('idle')]),
          peer: Type.String(),
          text: Type.String(),
          error: Type.Boolean(),
        }),
        reply,
      )
    )
      throw new Error('Invalid Talk response')
    if (reply.joined && reply.phase !== 'idle' && reply.peer) this.partner = reply.peer
    const text = plain(reply.text)
    if (reply.error) throw new CommandRefusal(text)
    return text
  }

  private route(args: string[]): string[] {
    const [verb, value, opening] = args
    if (verb === 'read') return ['read', '--page']
    if (verb === 'talk' && value)
      return ['--json', 'session', 'talk', '--', value, ...(opening ? [opening] : [])]
    if (verb === 'talk-read' || verb === 'talk-end') return ['session', verb]
    if (verb !== 'talk-send') return args
    if (!value || value.trim().toLowerCase() === 'end') throw new Error('Use /biff:talk-end to hang up.')
    if (!this.partner) throw new Error('Start or accept a conversation with /biff:talk first.')
    return ['session', 'talk', '--line', '--', this.partner, value]
  }

  private async perform(input: string | string[], signal?: AbortSignal): Promise<string> {
    if (input === 'connect' || input === 'disconnect') {
      const enabled = input === 'connect'
      this.desired = enabled
      this.cancel()
      try {
        this.saveChoice()
        this.releaseOwner()
      } catch {
        this.schedule()
        const warning = 'Preference not saved. Retrying automatically. A restart may restore the old setting.'
        if (enabled) throw new Error(`Biff on; connection pending. ${warning}`)
        try {
          await this.end()
        } catch (error) {
          if (error instanceof OwnerError || error instanceof UnconfirmedSession)
            throw new Error(`Biff off. ${error.message} ${warning}`)
          throw new Error(
            `Biff off; cleanup incomplete.${outageReason(error)} Check biff session ls. ${warning}`,
          )
        }
        throw new Error(`Biff off. ${warning}`)
      }
      if (!enabled) {
        try {
          return await this.end()
        } catch (error) {
          if (this.released) this.schedule()
          if (error instanceof UnconfirmedSession || error instanceof OwnerError) throw error
          throw new Error(`Biff off; cleanup failed.${outageReason(error)} Inspect biff session ls.`, {
            cause: error,
          })
        }
      }
      if (this.uncertain) {
        this.schedule()
        throw this.recovery()
      }
      return this.ensureConnected()
    }
    if (input === 'retry' && this.desired) {
      this.live = false
      return this.ensureConnected()
    }
    if (input === 'status' && !this.live) {
      return this.desired ? 'Biff on; reconnecting.' : 'Biff off. Run /biff:connect.'
    }
    if (this.uncertain) throw this.recovery()
    const args = typeof input === 'string' ? commandArgs(input) : input
    if (!this.desired) throw new Error('Run /biff:connect first.')
    if (!this.live || !this.id) throw new Error('Biff on; reconnecting. Check /biff:status.')
    if (args[0] === 'timestamps') {
      this.inbox.timestamps.set(args[1] === 'on')
      return `Talk timestamps ${this.inbox.timestamps.choice}.`
    }
    const routed = this.route(args)
    if ((routed[0] === 'session' || args[0] === 'talk') && this.poll && !this.listening)
      throw new Error('Biff talk is reconnecting. Wait for the listener before trying again.')
    signal?.throwIfAborted()
    if (args[0] === 'read') {
      this.consumingMail = true
      this.reading?.abort()
      this.reading = undefined
    }
    // Only observations can safely discard their result after dispatch. A
    // write, invite or read may already have committed before the CLI exits.
    const cancellable = ['who', 'status', 'finger', 'last'].includes(args[0] ?? '')
    const requestSignal = cancellable ? signal : undefined
    try {
      const consuming = args[0] === 'read' || args[0] === 'talk-read'
      const output = await cli(
        this.cwd,
        ['--session', this.id, ...routed],
        requestSignal,
        consuming
          ? (): void =>
              this.ui.notify('Biff read confirmation uncertain. These messages may appear again.', 'warning')
          : undefined,
      )
      if (args[0] === 'talk') return this.talkResult(output)
      const result = args[0] === 'read' ? this.inbox.read(output) : plain(output)
      if (args[0] === 'talk-end') this.partner = undefined
      if (args[0] === 'talk-read' && this.inbox.timestamps.choice === 'on') {
        const time = new Date().toTimeString().slice(0, 5)
        return result
          .split('\n')
          .map((line: string) => `[${time}] ${line}`)
          .join('\n')
      }
      if ((this.panel || this.poll) && (args[0] === 'tty' || args[0] === 'mesg')) {
        this.reading?.abort()
        this.reading = undefined
        this.refresh()
      }
      if (args[0] !== 'status') return result
      const listener = this.poll ? `; listener ${this.listening ? 'ready' : 'reconnecting'}` : ''
      return `Biff on; connected: ${this.id}${listener}\n${result}`
    } catch (error) {
      requestSignal?.throwIfAborted()
      if (error instanceof CommandRefusal) throw error
      // A refused command is not a hangup. Preserve the attachment while
      // checking the session, or the daemon will end an active talk.
      this.live = false
      this.refresh()
      this.schedule()
      throw new Error(
        `Biff command failed; retrying connection only.${outageReason(error)} Check delivery before resending.`,
        {
          cause: error,
        },
      )
    } finally {
      if (this.consumingMail) {
        this.consumingMail = false
        if (this.panel || this.poll) this.refresh()
      }
    }
  }
}

type Context = Pick<ExtensionContext, 'cwd'> & {
  isIdle?(): boolean
  sessionManager: Pick<ExtensionContext['sessionManager'], 'getSessionId'>
  ui: Pick<ExtensionContext['ui'], 'notify'>
}
const parameters = Type.Object({}, { additionalProperties: false })
type TextResult = { content: { type: 'text'; text: string }[]; details: Record<string, never> }
interface Host {
  sendMessage?: ExtensionAPI['sendMessage']
  events?: Pick<ExtensionAPI['events'], 'on' | 'emit'>
  on(
    name: 'session_start' | 'session_shutdown',
    handler: (event: unknown, ctx: Context) => void | Promise<void>,
  ): void
  registerCommand(
    name: string,
    spec: { description: string; handler(input: string, ctx: Context): Promise<void> },
  ): void
  registerTool(tool: {
    name: string
    label: string
    description: string
    parameters: TSchema
    execute(
      call: string,
      params: unknown,
      signal: AbortSignal | undefined,
      update: unknown,
      ctx: Context,
    ): Promise<TextResult>
  }): void
}

function biff(pi: Host): void {
  const sessions = new Map<string, Connection>()
  const events = pi.events
  const unsubscribe: (() => void)[] = []
  function snapshot(input: unknown): void {
    if (!Value.Check(Type.Object({ session: Type.String() }), input)) return
    const { session } = input
    sessions.get(session)?.observe((facts: object): void => {
      events?.emit('punt-panel:biff', { session, ...facts })
    })
  }
  function current(ctx: Context): Connection {
    const connection = sessions.get(ctx.sessionManager.getSessionId())
    if (!connection || connection.cwd !== ctx.cwd) throw new Error('No matching Pi session. Reload Pi.')
    return connection
  }

  pi.on('session_start', (_event: unknown, ctx: Context): void => {
    const key = ctx.sessionManager.getSessionId()
    if (key && !sessions.has(key)) {
      sessions.set(key, new Connection(ctx, key, pi))
      if (events && !unsubscribe.length) {
        unsubscribe.push(
          events.on('punt-panel:ready', snapshot),
          events.on('punt-panel:biff:refresh', snapshot),
        )
      }
      events?.emit('punt-panel:biff:available', { session: key })
    }
  })
  pi.on('session_shutdown', async (_event: unknown, ctx: Context): Promise<void> => {
    const key = ctx.sessionManager.getSessionId()
    const connection = sessions.get(key)
    sessions.delete(key)
    if (!sessions.size) for (const stop of unsubscribe.splice(0)) stop()
    try {
      await connection?.shutdown()
    } catch (error) {
      ctx.ui.notify(
        error instanceof UnconfirmedSession || error instanceof OwnerError
          ? error.message
          : `Biff cleanup failed.${outageReason(error)} Inspect biff session ls.`,
        'warning',
      )
    }
  })
  for (const verb of ['wake', 'wake-on', 'wake-off']) {
    pi.registerCommand(`biff:${verb}`, {
      description: 'Control automatic Biff turns for this conversation. May incur charges.',
      async handler(input: string, ctx: Context): Promise<void> {
        if (input.trim()) {
          ctx.ui.notify(`Use /biff:${verb} without arguments.`, 'error')
          return
        }
        current(ctx).wake(verb)
      },
    })
  }
  for (const [verb, description] of Object.entries(commands)) {
    pi.registerCommand(`biff:${verb}`, {
      description,
      async handler(input: string, ctx: Context): Promise<void> {
        try {
          ctx.ui.notify(await current(ctx).request(`${verb} ${input}`), 'info')
        } catch (error) {
          ctx.ui.notify(error instanceof Error ? error.message : 'Biff failed', 'error')
        }
      },
    })
  }
  registerTools(pi, current)
}

function registerTools(pi: Host, current: (ctx: Context) => Connection): void {
  function tool<T extends TSchema>(
    verb: Exclude<keyof typeof commands, 'connect' | 'disconnect' | 'retry'>,
    schema: T,
    args: (params: Static<T>) => string[],
  ): void {
    pi.registerTool({
      name: verb === 'talk' ? 'biff_talk_start' : `biff_${verb.replaceAll('-', '_')}`,
      label: `Biff ${verb}`,
      description: commands[verb],
      parameters: schema,
      async execute(
        _call: string,
        params: unknown,
        signal: AbortSignal | undefined,
        _update: unknown,
        ctx: Context,
      ): Promise<TextResult> {
        if (!Value.Check(schema, params)) throw new Error(`Invalid biff_${verb} arguments`)
        try {
          const text = await current(ctx).request([verb, ...args(params)], signal)
          return { content: [{ type: 'text', text }], details: {} }
        } catch (error) {
          if (error instanceof UnconfirmedSession)
            throw new Error('Biff connection unconfirmed. Leave recovery to the user.')
          throw error
        }
      },
    })
  }
  const closed = { additionalProperties: false }
  const address = Type.String({ pattern: '^[A-Za-z0-9_.][A-Za-z0-9_.-]*(?::[A-Za-z0-9_.-]+)?$' })
  const name = Type.String({ pattern: '^[A-Za-z0-9_.][A-Za-z0-9_.-]*$' })
  const message = Type.String({ minLength: 1, pattern: '\\S' })
  for (const verb of ['who', 'read', 'status'] as const) tool(verb, parameters, () => [])
  tool(
    'talk',
    Type.Object({ to: address, opening: Type.Optional(message) }, closed),
    (p: { to: string; opening?: string }) => [p.to, p.opening ?? ''],
  )
  tool('talk-read', parameters, () => [])
  tool('talk-send', Type.Object({ message }, closed), (p: { message: string }) => [p.message])
  tool('talk-end', parameters, () => [])
  tool(
    'timestamps',
    Type.Object({ value: Type.String({ pattern: '^(on|off)$' }) }, closed),
    (p: { value: string }) => [p.value],
  )
  tool('finger', Type.Object({ user: address }, closed), (p: { user: string }) => ['--', p.user])
  tool('write', Type.Object({ to: address, message }, closed), (p: { to: string; message: string }) => [
    '--',
    p.to,
    p.message,
  ])
  tool('tty', Type.Object({ name }, closed), (p: { name: string }) => ['--', p.name])
  tool('mesg', Type.Object({ value: Type.String({ pattern: '^[yn]$' }) }, closed), (p: { value: string }) => [
    p.value,
  ])
  tool(
    'last',
    Type.Object(
      { user: Type.Optional(name), count: Type.Optional(Type.Integer({ minimum: 1, maximum: 100 })) },
      closed,
    ),
    (p: { count?: number; user?: string }) => [
      ...(p.count === undefined ? [] : ['--count', String(p.count)]),
      ...(p.user ? ['--', p.user] : []),
    ],
  )
  tool(
    'plan',
    Type.Object({ text: Type.Optional(message), clear: Type.Optional(Type.Boolean()) }, closed),
    (p: { clear?: boolean; text?: string }) => {
      if (p.clear && !p.text) return ['--clear']
      if (p.text && !p.clear) return ['--', p.text]
      throw new Error('Invalid plan: supply text or clear')
    },
  )
  tool(
    'wall',
    Type.Object(
      {
        action: Type.String({ pattern: '^(read|post|clear)$' }),
        message: Type.Optional(message),
        duration: Type.Optional(Type.String({ pattern: '^[0-9]+[mhd]$' })),
      },
      closed,
    ),
    (p: { action: string; message?: string; duration?: string }) => {
      requireSessionWall()
      if (p.action === 'post' && p.message)
        return [...(p.duration ? ['--duration', p.duration] : []), '--', p.message]
      if (p.action === 'post' || p.message || p.duration) throw new Error('Invalid wall arguments')
      return p.action === 'clear' ? ['--clear'] : []
    },
  )
}

export default biff satisfies (pi: ExtensionAPI) => void
