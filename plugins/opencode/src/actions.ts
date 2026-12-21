import type { Context } from '@opencode/plugin/tui/context'
import { address } from './mail.ts'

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

type Dialogs = Pick<Context['ui']['dialog'], 'prompt' | 'alert' | 'confirm' | 'select'>
type Prepared = { verb: string, to?: string, message?: string }

export async function prepare(verb: string, dialog: Dialogs): Promise<Prepared | undefined> {
  if (!actions.some(([, name]): boolean => name === verb)) {
    await dialog.alert({ title: 'Biff', message: 'Use /biff to select an action.' })
    return
  }
  if (verb === 'write' || verb === 'finger' || verb === 'talk') {
    const format = verb === 'write' ? 'user:tty' : 'user or user:tty'
    const to = await dialog.prompt({ title: `Recipient (${format})`, placeholder: 'kai:tty2' })
    if (!to) return
    const bare = verb !== 'write' && /^[\w.][\w.-]{0,63}$/.test(to)
    if (!bare && !address.safeParse(to).success) {
      await dialog.alert({ title: 'Biff', message: `Use ${format} from /biff who.` })
      return
    }
    if (verb === 'finger') return { verb, to }
    if (verb === 'talk') {
      const message = await dialog.prompt({ title: `Talk to ${to}`, placeholder: 'Leave blank to invite' })
      if (message === undefined) return
      const warning = message ? `Send talk message to ${to}?` : `Invite ${to} to talk?`
      if (!await dialog.confirm({ title: 'Biff', message: warning })) return
      return message ? { verb, to, message } : { verb, to }
    }
    const message = await dialog.prompt({ title: `Message to ${to}` })
    if (message && await dialog.confirm({ title: 'Biff', message: `Send to ${to}?` })) return { verb, to, message }
    return
  }
  if (verb === 'plan') {
    const message = await dialog.prompt({ title: 'New plan (visible to others)', placeholder: 'Leave blank to clear' })
    if (message === undefined) return
    const warning = message === '' ? 'Clear your plan?' : 'Publish this plan?'
    if (await dialog.confirm({ title: 'Biff', message: warning })) return { verb, message }
    return
  }
  if (verb === 'mesg') {
    const message = await dialog.select({ title: 'Message notifications', options: [
      { title: 'Enable', value: 'y' }, { title: 'Disable', value: 'n' },
    ] })
    if (message) return { verb, message }
    return
  }
  const warning = verb === 'connect' ? 'Create or reuse this agent’s mailbox and join it? Your Biff CLI default stays unchanged.'
    : verb === 'talk_end' ? 'End this talk conversation?'
    : verb === 'talk_read' ? 'Read pending talk invitations and lines?'
    : verb === 'read' ? 'Read and mark this batch as read, even if display fails?'
    : verb === 'detach' ? 'End this mailbox and move unread mail to your user inbox?' : undefined
  if (warning && !await dialog.confirm({ title: 'Biff', message: warning })) return
  return { verb }
}
