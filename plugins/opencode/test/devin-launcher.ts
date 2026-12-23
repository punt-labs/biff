import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

type Launcher = { command: string, args: string[], start: string, prompt: string, end: string }
type Hooks = Record<string, { hooks: { command: string }[] }[]>

export function launcher(plugin: string): Launcher {
  const manifest = <T>(file: string): T => JSON.parse(readFileSync(join(plugin, file), 'utf8'))
  const server = manifest<{ mcpServers: { biff: Pick<Launcher, 'command' | 'args'> } }>('.mcp.json').mcpServers?.biff
  assert.ok(server && typeof server.command === 'string' && Array.isArray(server.args),
    'Expected the Devin plugin to declare a stdio MCP launcher')
  const hooks = manifest<Hooks>('hooks.json')
  const hook = (event: string): string => {
    const command = hooks[event]?.[0]?.hooks?.[0]?.command
    assert.equal(typeof command, 'string', `Missing Devin ${event} command`)
    return command
  }
  const args = server.args.map((arg: string) => arg.replaceAll('${CLAUDE_PLUGIN_ROOT}', plugin))
  return { command: server.command, args, start: hook('SessionStart'),
    prompt: hook('UserPromptSubmit'), end: hook('SessionEnd') }
}
