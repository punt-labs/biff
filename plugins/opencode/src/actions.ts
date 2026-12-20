import type { Context } from '@opencode/plugin/tui/context'
import { address } from './mail.ts'

export const actions = [
  ['i', 'inbox', 'Inspect inbox without marking read'],
  ['r', 'read', 'Read and mark all read'],
  ['m', 'write', 'Send a message'],
  ['w', 'who', 'People online'],
  ['u', 'finger', 'Inspect a person'],
  ['t', 'talk', 'Invite to talk'],
  ['p', 'plan', 'Set your plan'],
  ['n', 'mesg', 'Change message notification setting'],
  ['l', 'last', 'Recent sessions'],
  ['a', 'wall', 'View wall'],
  ['s', 'status', 'Mailbox status'],
  ['c', 'connect', 'Connect a mailbox'],
  ['d', 'detach', 'End this mailbox'],
] as const

type Dialogs = Pick<Context['ui']['dialog'], 'prompt' | 'alert' | 'confirm' | 'select'>

export async function prepare(verb: string, dialog: Dialogs) {
  if (!actions.some(([, name]) => name === verb)) {
    await dialog.alert({ title: 'Biff', message: 'Use /biff to select an action.' })
    return
  }
  if (verb === 'write' || verb === 'finger' || verb === 'talk') {
    const to = await dialog.prompt({ title: 'Recipient (user:tty)', placeholder: 'kai:tty2' })
    if (!to) return
    if (!address.safeParse(to).success) {
      await dialog.alert({ title: 'Biff', message: 'Use user:tty from /biff who.' })
      return
    }
    if (verb === 'finger') return { verb, to }
    if (verb === 'talk') {
      if (await dialog.confirm({ title: 'Biff', message: `Invite ${to} to talk?` })) return { verb, to }
      return
    }
    const message = await dialog.prompt({ title: `Message to ${to}` })
    if (message && await dialog.confirm({ title: 'Biff', message: `Send to ${to}?` })) return { verb, to, message }
    return
  }
  if (verb === 'plan') {
    const message = await dialog.prompt({ title: 'New plan (visible to others)' })
    if (message && await dialog.confirm({ title: 'Biff', message: 'Publish this plan?' })) return { verb, message }
    return
  }
  if (verb === 'mesg') {
    const message = await dialog.select({ title: 'Message notifications', options: [
      { title: 'Enable', value: 'y' }, { title: 'Disable', value: 'n' },
    ] })
    if (message) return { verb, message }
    return
  }
  const warning = verb === 'connect' ? 'Create or reuse a mailbox? Creation changes this repository’s default Biff CLI session.'
    : verb === 'read' ? 'Read and mark all messages as read, even if display fails?'
    : verb === 'detach' ? 'End this mailbox and move unread mail to your user inbox?' : undefined
  if (warning && !await dialog.confirm({ title: 'Biff', message: warning })) return
  return { verb }
}
