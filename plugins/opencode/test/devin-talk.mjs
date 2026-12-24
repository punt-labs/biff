import assert from 'node:assert/strict'
import { withDevin } from './devin-peer.mjs'

export async function checkTalk(config, until) {
  await withDevin(config, async (caller, owner, first) => {
    await withDevin(config, async (callee, sibling, second) => {
      await caller('tty', { name: 'caller' })
      await callee('tty', { name: 'callee' })
      await caller('set_poll_interval', { interval: '5m' })
      await callee('set_poll_interval', { interval: '5m' })
      await caller('talk', { to: 'devin:callee' })
      await until('invitation', async () => (await sibling.snapshot()).talk)
      assert.match(second(), /Talk invitation/)
      assert.equal(second(), '')
      assert.equal(first(), '')
      assert.match(await callee('talk_read'), /wants to talk/)
      assert.match(await callee('talk', { to: 'devin:caller' }), /accepted/i)
      // An outgoing invite also sets snapshot.talk. Wait for the caller to connect.
      await until('acceptance', async () => {
        await caller('talk_read')
        return (await owner.command('arrivals')).data.phase === 'connected'
      })

      for (const [send, receive, recipient, prompt, to, message] of [
        [caller, callee, sibling, second, 'devin:callee', 'two words "quoted" \u2603'],
        [callee, caller, owner, first, 'devin:caller', 'reply with three words'],
      ]) {
        assert.match(await send('talk', { to, message }), /Sent to/)
        // Sending does not establish that the line has reached the other end.
        await until(`line for ${to}`, async () => (await recipient.command('arrivals')).data.talk_lines > 0)
        const notice = prompt()
        assert.match(notice, /Talk message/)
        assert.ok(!notice.includes(message))
        assert.equal(prompt(), '')
        assert.ok((await receive('talk_read')).includes(message))
        assert.ok(!(await receive('talk_read')).includes(message))
      }
      assert.match(await caller('talk_end'), /ended/)
      await until('hangup', async () => /end|hang|hung|closed/i.test(await callee('talk_read')) ||
        !(await sibling.snapshot()).talk)
      assert.match(await caller('read_messages'), /No new messages/)
      assert.match(await callee('read_messages'), /No new messages/)
      await caller('wall', { message: 'private post', duration: '1h' })
      await until('wall arrival', async () => (await sibling.snapshot()).wall)
      assert.equal(first(), '')
      const wall = second()
      assert.match(wall, /wall post/)
      assert.doesNotMatch(wall, /private post/)
      assert.equal(second(), '')
    })
  })
  console.log('Two Devin launchers: invite, accept, both lines, hangup, no mail and private Talk and wall notices passed')
}
