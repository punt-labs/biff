import { execFile } from 'node:child_process'
import { createHash } from 'node:crypto'
import { stat } from 'node:fs/promises'
import { join } from 'node:path'
import { promisify } from 'node:util'
import { Plugin } from '@opencode/plugin'
import { mailbox } from './mail.ts'
import { Biff } from './rpc.ts'

const exec = promisify(execFile)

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
      .update(JSON.stringify([directory, workspaceID, id])).digest('hex')
    const env = { ...process.env }
    delete env.BIFF_SESSION
    const stop = new AbortController()
    const run = mailbox({
      get: id => ctx.storage.get(key(id)),
      set: async (id, value) => {
        if (value === null) await ctx.storage.remove(key(id))
        else await ctx.storage.set(key(id), value)
      },
      async authorize(sessionID, verb, to) {
        const verify = async (): Promise<void> => {
          const session = await ctx.session.get({ sessionID })
          if (session.parentID || session.time.archived || session.location.directory !== directory ||
              !await enabled(ctx.location.project.directory)) {
            throw Error('Inactive session')
          }
        }
        await verify()
        await ctx.permission.assert({ sessionID, action: 'biff', resources: [to ? `${verb} ${to}` : verb] })
        await verify()
      },
      async cli(args, signal) {
        const result = await exec('biff', args, { cwd: directory, env, signal, timeout: 30000 })
        return result.stdout
      },
    })
    await ctx.rpc.register(Biff, {
      run: ({ action, token }, context) => run(action, AbortSignal.any([context.signal, stop.signal]), token),
    })
    return () => stop.abort()
  },
})
