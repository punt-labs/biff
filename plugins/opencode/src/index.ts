import { createHash } from 'node:crypto'
import { stat } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { Plugin } from '@opencode/plugin'
import { sessions } from './sessions.ts'
import { serve } from './mcp.ts'
import { Biff } from './rpc.ts'

async function enabled(root: string): Promise<boolean> {
  const file = async (name: string): Promise<boolean> => {
    try { return (await stat(join(root, '.punt-labs', name))).isFile() }
    catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') return false
      throw error
    }
  }
  return !await file('biff/opt-out') && !await file('local/biff/disabled') &&
    (await file('biff/enabled') || await file('local/biff/enabled'))
}

export default Plugin.define({
  id: 'biff',
  async setup(ctx) {
    const { directory, workspaceID } = ctx.location
    const key = (id: string): string => createHash('sha256')
      .update(JSON.stringify(['agent', directory, workspaceID, id])).digest('hex')
    const stop = new AbortController()
    const agent = sessions({
      cwd: directory, user: 'opencode', stop: stop.signal,
      get: id => ctx.storage.get(key(id)),
      set: async (id, value) => {
        if (value === null) await ctx.storage.remove(key(id))
        else await ctx.storage.set(key(id), value)
      },
      async authorize(sessionID, verb, to) {
        const verify = async (): Promise<void> => {
          const session = await ctx.session.get({ sessionID })
          if (session.parentID || session.time.archived || session.location.directory !== directory ||
              session.projectID !== ctx.location.project.id || workspaceID != null ||
              !await enabled(ctx.location.project.directory)) {
            throw Error('Inactive session')
          }
        }
        await verify()
        await ctx.permission.assert({ sessionID, action: 'biff', resources: [to ? `${verb} ${to}` : verb] })
        await verify()
      },
    })
    const socket = await serve(agent.call, stop.signal)
    await ctx.mcp.transform(editor => {
      if (!editor.get('biff')) editor.set('biff', {
        type: 'local', command: ['node', fileURLToPath(new URL('./stdio.mjs', import.meta.url)), socket],
        protocol: 'legacy', pool: false,
      })
    })
    await ctx.rpc.register(Biff, {
      run: ({ action, token }, context) => agent.run(action, AbortSignal.any([context.signal, stop.signal]), token),
    })
    return () => stop.abort()
  },
})
