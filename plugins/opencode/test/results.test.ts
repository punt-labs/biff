import type { Segment } from '../src/footer.ts'
import assert from 'node:assert/strict'
import { required } from './required.ts'
import test from 'node:test'
import widthOf from 'string-width'
import { agentRows, managerEntry, resultRows } from '../src/results.ts'

const who = `▶  NAME               K    MGR        REPO                 IDLE  S  P  HOST
   opencode:tty1      [A]  jfreeman   punt-labs/biff       0m    +  -  pembroke
   jim:tty2                           punt-labs/vox        2h    -  +  okinos`

void test('agent activity follows native verbosity for direct and Code Mode tools', () => {
  const part = (name: string, text: string, nested?: string) => ({
    type: 'tool',
    name,
    state: {
      status: 'completed',
      content: [{ type: 'text', text }],
      metadata: { toolCalls: nested ? [{ tool: nested }] : [] },
      input: {},
    },
  })
  const messages = [
    {
      type: 'assistant',
      content: [
        part('biff_who', who),
        part('execute', 'team message', 'biff.read_messages'),
        part('execute', 'other tool', 'linear.get_issue'),
      ],
    },
  ]
  const show = (level: string): string =>
    agentRows(messages, `Verbosity: ${level}`, 100)
      .flat()
      .map((p: Segment) => p.text)
      .join('')
  assert.equal(show('Low'), '')
  assert.match(show('Medium'), /who.*online/)
  assert.doesNotMatch(show('Medium'), /team message/)
  assert.match(show('High'), /opencode:tty1.*team message/)
  assert.doesNotMatch(show('High'), /other tool/)
})

function render(verb: string, text: string, width: number): string[] {
  const lines = resultRows(verb, text, width).map((row: Segment[]) =>
    row.map((part: Segment) => part.text).join(''),
  )
  for (const line of lines) assert.ok(widthOf(line) <= width, line)
  return lines
}

void test('wide roster keeps headers aligned, including blank agent and manager fields', () => {
  const lines = render('who', who, 110)
  assert.deepEqual(
    lines,
    who.split('\n').map((line: string) => line.slice(3)),
  )
  const rows = resultRows('who', who, 110)
  assert.ok(rows[0]?.[0]?.bold && rows[1]?.[0]?.bold)
  assert.equal(rows[1][1]?.tone, 'success')
  assert.equal(rows[1].at(-1)?.tone, 'muted')
})

void test('mixed Code Mode activity shows Biff results without displaying unrelated output', () => {
  const messages = [
    {
      type: 'assistant',
      content: [
        {
          type: 'tool',
          name: 'execute',
          state: {
            status: 'completed',
            content: [{ type: 'text', text: 'unrelated output' }],
            metadata: {
              toolCalls: [{ tool: 'biff.who' }, { tool: 'linear.get_issue' }],
              biff: [{ name: 'biff_who', input: {}, text: who, error: false }],
            },
          },
        },
      ],
    },
  ]
  const high = agentRows(messages, 'Verbosity: High', 100)
    .flat()
    .map((p: Segment) => p.text)
    .join('')
  assert.match(high, /opencode:tty1/)
  assert.doesNotMatch(high, /unrelated/)
})

void test('manager roster reflows in the transcript while model input keeps the exact snapshot', () => {
  const action = { sessionID: 'session1', verb: 'who' } as const
  const entry = managerEntry(action, who, 38)
  assert.match(entry.description, /Host: pembroke/)
  assert.ok(entry.text.includes(who))
  assert.ok(!entry.text.includes(action.sessionID))
  assert.match(managerEntry(action, who, 110).description, /NAME .*HOST/)
})

void test('small screens retain roster fields and full dates in history', () => {
  assert.ok(render('who', who, 52).length <= 9)
  const last = `▶  NAME          REPO            HOST      LOGIN             LOGOUT            DURATION
   kai:tty4      punt-labs/biff  pembroke  Sun Dec 20 23:30  still logged in   -`
  for (const width of [24, 42, 54, 72]) {
    const text = render('who', who, width).join('\n')
    assert.match(text, /Manager: jfreeman/)
    assert.match(text, /Host: okinos/)
    assert.match(render('last', last, width).join('\n'), /Logout: still logged in/)
  }
})

void test('mail preserves continuation text, wide glyphs and receipt warnings', () => {
  const mail = `Read receipt unconfirmed.\n▶  1 new message\n   FROM        DATE              MESSAGE\n   kai:tty2    Sun Dec 20 23:30  你好👩‍💻 hello\n                                 next line`
  for (const width of [24, 42, 110]) {
    const text = render('read', mail, width).join('\n')
    assert.match(text, /Read receipt/)
    assert.match(text, /你好👩‍💻 hello/)
    assert.match(text, /next line/)
  }
})

void test('long prose and unbroken tokens survive reflow without splitting clusters', () => {
  const wall = 'A release freeze until 5pm ' + '界👩‍💻'.repeat(100)
  assert.equal(render('wall', wall, 29).join(''), wall)
})

void test('daemon code point padding survives grapheme clusters before the next column', () => {
  const unicode = who.replace('jfreeman', 'kai👍🏽 ')
  assert.match(render('who', unicode, 42).join('\n'), /Repo: punt-labs\/biff/)
  const [header, first] = render('who', unicode, 110)
  assert.ok(header && first)
  assert.equal(widthOf(required(first.split('punt-labs')[0])), header.indexOf('REPO'))
})
