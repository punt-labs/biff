import assert from 'node:assert/strict'
import test from 'node:test'
import { parse, compose } from '../src/actions.ts'

void test('complete commands take direct arguments without shell expansion or confirmation', () => {
  assert.deepEqual(parse('write', '@kai:tty1 Ready for  review?\n$HOME'), {
    verb: 'write',
    to: 'kai:tty1',
    message: 'Ready for  review?\n$HOME',
  })
  assert.deepEqual(parse('talk', 'jo'), { verb: 'talk', to: 'jo' })
  assert.deepEqual(parse('talk', 'jo:tty2 hello world'), {
    verb: 'talk',
    to: 'jo:tty2',
    message: 'hello world',
  })
  assert.deepEqual(parse('finger', 'kai'), { verb: 'finger', to: 'kai' })
  assert.deepEqual(parse('mesg', 'n'), { verb: 'mesg', message: 'n' })
  assert.deepEqual(parse('mesg', 'off'), { verb: 'mesg', message: 'n' })
  assert.deepEqual(parse('mesg', 'on'), { verb: 'mesg', message: 'y' })
  for (const message of ['on', 'off']) assert.deepEqual(parse('wake', message), { verb: 'wake', message })
  assert.deepEqual(parse('plan', 'a new plan'), { verb: 'plan', message: 'a new plan' })
  assert.deepEqual(parse('plan', '--clear'), { verb: 'plan', message: '' })
  for (const verb of ['connect', 'read', 'talk_read', 'talk_end', 'detach', 'wake'])
    assert.deepEqual(parse(verb, ''), { verb })
})

void test('incomplete or malformed commands return usage without changing anything', () => {
  for (const [verb, input] of [
    ['write', 'kai hi'],
    ['write', 'kai:a'],
    ['finger', 'two names'],
    ['plan', ''],
    ['talk', ''],
    ['mesg', 'maybe'],
    ['read', 'extra'],
    ['wake', 'maybe'],
    ['snapshot', ''],
    ['write', 'bad: hi'],
  ] as const) {
    assert.match(String(parse(verb, input)), /Usage: \/biff/)
  }
})

void test('optional composer completes roster addresses and preserves multiline input and cancellation', async () => {
  const dialog: Parameters<typeof compose>[1] = {
    select: async <Value>({
      options,
    }: import('@opencode/plugin/tui/context').DialogSelectOptions<Value>): Promise<Value | undefined> =>
      options[0]?.value,
    prompt: async () => 'one\ntwo',
  }
  assert.deepEqual(await compose('write', dialog, ['kai:tty2']), {
    verb: 'write',
    to: 'kai:tty2',
    message: 'one\ntwo',
  })
  assert.equal(await compose('write', { ...dialog, prompt: async () => undefined }, ['kai:tty2']), undefined)
})

void test('a malformed recipient cannot inject a Talk line into a blank invitation', async () => {
  const replies = ['kai accidental', '']
  const result = await compose(
    'talk',
    { prompt: async () => replies.shift(), select: async () => undefined },
    [],
  )
  assert.equal(typeof result, 'string')
  assert.deepEqual(replies, [''])
})

void test('only an omitted Talk line invites; preserve message whitespace', async () => {
  const replies = ['kai', '   ']
  assert.equal(
    typeof (await compose(
      'talk',
      { prompt: async () => replies.shift(), select: async () => undefined },
      [],
    )),
    'string',
  )
  assert.deepEqual(parse('talk', 'kai hello  \n'), { verb: 'talk', to: 'kai', message: 'hello  \n' })
  assert.deepEqual(parse('write', 'kai:a  hi\n'), { verb: 'write', to: 'kai:a', message: ' hi\n' })
})
