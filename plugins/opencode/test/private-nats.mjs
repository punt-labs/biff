import { spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { once } from 'node:events'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

export async function privateNats({ root, repo, directory, env }, services, until) {
  const secret = randomUUID()
  const config = join(root, 'nats.conf')
  writeFileSync(config, `listen: "127.0.0.1:-1"\nauthorization { token: "${secret}" }\njetstream { store_dir: ${JSON.stringify(join(root, 'store'))} }\n`, { mode: 0o600 })
  const relay = spawn('nats-server', ['-c', config], { cwd: directory, env, stdio: ['ignore', 'pipe', 'pipe'] })
  let output = ''
  for (const stream of [relay.stdout, relay.stderr]) stream.on('data', chunk => { output += chunk })
  await once(relay, 'spawn')
  services.push(relay)
  const port = await until(() => output.match(/Listening for client connections on 127\.0\.0\.1:(\d+)/)?.[1])
  mkdirSync(join(repo, '.punt-labs/biff'), { recursive: true })
  writeFileSync(join(repo, '.punt-labs/biff/config.local.yaml'), `relay:\n  type: nats\n  url: nats://127.0.0.1:${port}\n  auth:\n    token: "${secret}"\n`, { mode: 0o600 })
}
