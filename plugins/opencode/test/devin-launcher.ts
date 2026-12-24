import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { z } from 'zod'

type Launcher = { command: string; args: string[]; start: string; prompt: string; end: string }

export function launcher(plugin: string): Launcher {
  const manifest = (file: string): unknown => JSON.parse(readFileSync(join(plugin, file), 'utf8'))
  const launcherSchema = z.object({ command: z.string(), args: z.array(z.string()) })
  const server = z.object({ mcpServers: z.object({ biff: launcherSchema }) }).parse(manifest('.mcp.json'))
    .mcpServers.biff
  assert.ok(
    server && typeof server.command === 'string' && Array.isArray(server.args),
    'Expected the Devin plugin to declare a stdio MCP launcher',
  )
  const group = z.object({ hooks: z.array(z.object({ command: z.string() })) })
  const hooks = z.record(z.string(), z.array(group)).parse(manifest('hooks.json'))
  const hook = (event: string): string => {
    const command = hooks[event]?.[0]?.hooks?.[0]?.command
    assert.ok(typeof command === 'string', `Missing Devin ${event} command`)
    return command
  }
  const args = server.args.map((arg: string) => arg.replaceAll('${CLAUDE_PLUGIN_ROOT}', plugin))
  return {
    command: server.command,
    args,
    start: hook('SessionStart'),
    prompt: hook('UserPromptSubmit'),
    end: hook('SessionEnd'),
  }
}
