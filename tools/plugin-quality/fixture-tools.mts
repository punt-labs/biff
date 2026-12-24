import { realpathSync, statSync } from 'node:fs'
import { delimiter, isAbsolute, join } from 'node:path'

/** Resolve tools before entering the disposable host's checkout and PATH. */
export function executable(name: 'pi' | 'biff' | 'biffd' | 'opencode' | 'tmux' | 'nats-server'): string {
  for (const directory of (process.env.PATH ?? '').split(delimiter)) {
    if (!isAbsolute(directory) || directory.includes('/node_modules/')) continue
    const file = join(directory, name)
    const stat = statSync(file, { throwIfNoEntry: false })
    if (!stat?.isFile() || !(stat.mode & 0o111)) continue
    for (const entry of [stat, statSync(directory)]) {
      if ((entry.uid !== 0 && entry.uid !== process.getuid?.()) || entry.mode & 0o002) {
        throw Error(`Untrusted test executable: ${file}`)
      }
    }
    return realpathSync(file)
  }
  throw Error(`Missing test executable: ${name}`)
}
