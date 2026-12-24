import type { Context } from '@opencode/plugin/tui/context'
import { address, request } from './mail.ts'

export const actions = [
  ['c', 'connect', 'Join this agent’s mailbox'],
  ['s', 'status', 'Mailbox status'],
  ['b', 'wake', 'Toggle automatic agent wake'],
  ['d', 'detach', 'End this mailbox'],
  ['i', 'inbox', 'Inspect inbox without marking read'],
  ['r', 'read', 'Read and acknowledge one batch'],
  ['m', 'write', 'Send a message'],
  ['w', 'who', 'People online'],
  ['u', 'finger', 'Inspect a person'],
  ['t', 'talk', 'Invite or send a talk message'],
  ['v', 'talk_read', 'Read talk invitations and lines'],
  ['x', 'talk_end', 'End the conversation'],
  ['p', 'plan', 'Set your plan'],
  ['n', 'mesg', 'Change message notification setting'],
  ['l', 'last', 'Recent sessions'],
  ['a', 'wall', 'View wall'],
] as const

export const usage = new Map<string, string>([
  ['wake', '[on|off]'],
  ['write', 'user:tty message'],
  ['finger', 'user[:tty]'],
  ['talk', 'user[:tty] [message]'],
  ['plan', 'message | --clear'],
  ['mesg', 'on|off|y|n'],
])
type Prepared = { verb: string; to?: string; message?: string }
type Dialogs = Pick<Context['ui']['dialog'], 'prompt' | 'select'>

export function parse(verb: string, raw: string): Prepared | string {
  const args = raw.trim()
  const hint = `Usage: /biff/${verb} ${usage.get(verb) ?? ''}`.trim()
  if (!actions.some(([, name]: (typeof actions)[number]): boolean => verb === name)) return 'Usage: /biff'
  const action: Prepared = { verb }
  if (verb === 'write' || verb === 'talk' || verb === 'finger') {
    const match = /^@?(\S+)(?:\s([\s\S]*))?$/.exec(verb === 'finger' ? args : raw.trimStart())
    if (!match || (verb === 'finger' && match[2]) || (match[2] !== undefined && !match[2].trim())) return hint
    action.to = match[1]
    if (match[2]) action.message = match[2]
  } else if (verb === 'wake' && args) {
    action.message = args
  } else if (verb === 'plan' || verb === 'mesg') {
    if (!args) return hint
    if (verb === 'mesg') action.message = args === 'on' ? 'y' : args === 'off' ? 'n' : args
    else action.message = args === '--clear' ? '' : args
  } else if (args) return hint
  return request.safeParse({ ...action, sessionID: 'check' }).success ? action : hint
}

// Only the explicitly opened picker and panel offer interactive input.
export async function compose(
  verb: string,
  dialog: Dialogs,
  peers: string[],
): Promise<Prepared | string | undefined> {
  if (verb === 'write' || verb === 'talk' || verb === 'finger') {
    const picked = peers.length
      ? await dialog.select({
          title: 'Recipient',
          options: [
            ...peers.map((value: string) => ({ title: value, value })),
            { title: 'Enter an address…', value: '' },
          ],
        })
      : ''
    if (picked === undefined) return
    const to = (picked || (await dialog.prompt({ title: 'Recipient', placeholder: 'kai:tty2' })))
      ?.trim()
      .replace(/^@/, '')
    if (!to) return
    if (/\s/.test(to)) return `Usage: /biff/${verb} ${usage.get(verb)}`
    if (verb === 'finger') return parse(verb, to)
    if (verb === 'write' && !address.safeParse(to).success) return 'Usage: /biff/write user:tty message'
    const message = await dialog.prompt({
      title: `Message to ${to}`,
      placeholder: verb === 'talk' ? 'Leave blank to invite' : 'Enter to send',
    })
    if (message === undefined || (verb === 'write' && !message.trim())) return
    return parse(verb, message === '' ? to : `${to} ${message}`)
  }
  if (verb === 'plan') {
    const message = await dialog.prompt({
      title: 'New plan (visible to others)',
      placeholder: 'Leave blank to clear',
    })
    return message === undefined ? undefined : parse(verb, message || '--clear')
  }
  if (verb === 'mesg') {
    const value = await dialog.select({
      title: 'Message notifications',
      options: [
        { title: 'Enable', value: 'y' },
        { title: 'Disable', value: 'n' },
      ],
    })
    return value ? parse(verb, value) : undefined
  }
  return parse(verb, '')
}
