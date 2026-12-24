import assert from 'node:assert/strict'
import { z } from 'zod'
import { withDevin } from './devin-peer.mjs'

/** @typedef {import('../src/daemon.ts').Attachment} Attachment */
/** @typedef {(label: string, check: () => Promise<boolean>) => Promise<void>} Wait */
/** @param {Attachment} client */
async function arrivals(client) {
  const result = await client.command('arrivals')
  return z
    .object({ phase: z.string(), talk_lines: z.number(), invites: z.array(z.unknown()) })
    .parse(result.data)
}

/** @param {Parameters<typeof withDevin>[0]} config @param {Wait} until @returns {Promise<void>} */
export async function checkTalk(config, until) {
  await withDevin(config, async (caller, owner, first) => {
    await withDevin(config, async (callee, sibling, second) => {
      await caller('tty', { name: 'caller' })
      await callee('tty', { name: 'callee' })
      await caller('set_poll_interval', { interval: '5m' })
      await callee('set_poll_interval', { interval: '5m' })
      // Declining locally sends nothing. Only the caller can withdraw the invite.
      await caller('talk', { to: 'devin:callee' })
      await until('unanswered invite', async () => (await sibling.snapshot()).talk)
      assert.match(await callee('talk_read'), /wants to talk/)
      assert.match(await caller('talk_end'), /withdrawn\./)
      await until('withdrawal', async () => (await arrivals(sibling)).invites.length === 0)
      assert.equal(second(), '')
      assert.doesNotMatch(await callee('talk_read'), /wants to talk/)
      await caller('talk', { to: 'devin:callee' })
      await until('invitation', async () => (await arrivals(sibling)).invites.length === 1)
      assert.match(second(), /Talk invitation/)
      assert.equal(second(), '')
      assert.equal(first(), '')
      assert.match(await callee('talk_read'), /wants to talk/)
      assert.match(await callee('talk', { to: 'devin:caller' }), /accepted/i)
      // An outgoing invite also sets snapshot.talk. Wait for the caller to connect.
      await until('acceptance', async () => {
        await caller('talk_read')
        return (await arrivals(owner)).phase === 'connected'
      })

      const directions = [
        { send: caller, receive: callee, recipient: sibling, prompt: second, to: 'devin:callee' },
        { send: callee, receive: caller, recipient: owner, prompt: first, to: 'devin:caller' },
      ]
      for (const { send, receive, recipient, prompt, to } of directions) {
        const message = `two words "quoted" \u2603 for ${to}`
        assert.match(await send('talk', { to, message }), /Sent to/)
        await until(`line for ${to}`, async () => Boolean((await arrivals(recipient)).talk_lines))
        const notice = prompt()
        assert.match(notice, /Talk message/)
        assert.ok(!notice.includes(message))
        assert.equal(prompt(), '')
        assert.ok((await receive('talk_read')).includes(message))
        assert.ok(!(await receive('talk_read')).includes(message))
      }
      assert.match(await caller('talk_end'), /ended/)
      await until('hangup', async () => {
        await callee('talk_read')
        return (await arrivals(sibling)).phase === 'idle'
      })
      assert.match(await caller('read_messages'), /No new messages/)
      assert.match(await callee('read_messages'), /No new messages/)
      assert.match(
        await caller('wall', { repo: 'outside', message: 'never broadcast' }),
        /not in your visible repos/,
      )
      assert.match(await callee('wall'), /No active wall/)
      assert.match(await callee('mesg', { enabled: false }), /is n/)
      await caller('wall', { repo: 'repo', message: 'private post', duration: '1h' })
      await until('wall arrival', async () => Boolean((await sibling.snapshot()).wall))
      assert.equal(first(), '')
      assert.equal(second(), '')
      assert.match(await callee('mesg', { enabled: true }), /is y/)
      const wall = second()
      assert.match(wall, /wall post/)
      assert.doesNotMatch(wall, /private post/)
      assert.equal(second(), '')
      assert.match(await callee('wall'), /private post/)
      assert.match(await caller('wall', { repo: 'repo', clear: true }), /Wall cleared/)
      assert.match(await callee('wall'), /No active wall/)
    })
  })
  console.log('Devin: cancel, accept, two-way Talk, hangup, scoped wall and mute passed')
}
