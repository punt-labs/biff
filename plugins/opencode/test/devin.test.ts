import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { launcher } from './devin-launcher.ts'

void test('the peer uses the shipped stdio command and both lifecycle hooks', () => {
  const root = fileURLToPath(new URL('../../../devin-plugin', import.meta.url))
  const { command, args, start, end } = launcher(root)
  assert.equal(command, 'python3')
  assert.deepEqual(args, ['-I', '-S', `${root}/scripts/biff_session.py`, 'mcp'])
  assert.ok(args[2])
  assert.ok(readFileSync(args[2]).length)
  assert.match(start, /biff_session\.py" session-start$/)
  assert.match(end, /biff_session\.py" session-end$/)
  assert.match(readFileSync(`${root}/profile/devin.toml`, 'utf8'), /^\[devin\]$/m)
})
