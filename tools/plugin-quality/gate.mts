/** One inventory for local checks and CI. All paths below are repository relative. */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, relative } from 'node:path'
import { ESLint } from 'eslint'
import * as prettier from 'prettier'
import { z } from 'zod'
import {
  checkCompiler,
  checkCoverage,
  checkTests,
  entries,
  exact,
  floor,
  hosts,
  manifest,
  owner,
  read,
  root,
  runtime,
  source,
  type Host,
} from './contracts.mts'

const tools = join(root, 'tools/plugin-quality')
const host = z.enum(hosts).parse(process.argv[2])
const task = z.enum(['format', 'lint', 'coverage', 'conformance']).parse(process.argv[3])
const cwd = host === 'devin' ? tools : join(root, 'plugins', host)
const npm = z.string().min(1).parse(process.env.npm_execpath)
const files = execFileSync('/usr/bin/git', ['ls-files', '-z', '--cached', '--others', '--exclude-standard'], {
  cwd: root,
  encoding: 'utf8',
  env: { PATH: '/usr/bin:/bin' },
})
  .split('\0')
  .filter((file: string) => source.test(file) && owner(file) === host)
const shipped = files.filter(runtime)
assert.ok(shipped.length, `Missing ${host} source`)

function node(args: string[]): string {
  return execFileSync(process.execPath, args, {
    cwd,
    encoding: 'utf8',
    maxBuffer: 16 * 1024 * 1024,
    stdio: ['ignore', 'pipe', 'inherit'],
  })
}

async function lint(): Promise<void> {
  const engine = new ESLint({
    cwd: root,
    overrideConfigFile: join(tools, 'eslint.config.mjs'),
    overrideConfig: {
      languageOptions: { parserOptions: { project: join(cwd, 'tsconfig.json'), tsconfigRootDir: root } },
    },
  })
  const rows = await engine.lintFiles(files.map((file: string) => join(root, file)))
  exact(
    'ESLint',
    rows.map((row: ESLint.LintResult) => relative(root, row.filePath)),
    files,
  )
  if (rows.some((row: ESLint.LintResult) => row.warningCount || row.errorCount)) {
    console.error(await (await engine.loadFormatter('stylish')).format(rows))
    throw Error(`Lint failed: ${host}`)
  }
}

async function format(): Promise<void> {
  const config = await prettier.resolveConfig(tools, { config: join(tools, 'prettier.json') })
  assert.ok(config)
  const bad: string[] = []
  for (const file of files) {
    if (!(await prettier.check(readFileSync(join(root, file), 'utf8'), { ...config, filepath: file })))
      bad.push(file)
  }
  assert.deepEqual(bad, [], `Run Prettier on: ${bad.join(', ')}`)
}

function releaseDependencies(dest: string): void {
  for (const name of ['package.json', 'package-lock.json']) copyFileSync(join(cwd, name), join(dest, name))
  node([npm, '--prefix', dest, '--offline', 'run', 'deps:release'])
  const present = (dependency: string): boolean =>
    existsSync(join(dest, 'node_modules', dependency, 'package.json'))
  for (const dependency of ['solid-js', '@opencode/plugin', 'ws', 'zod']) {
    assert.ok(present(dependency), `Missing runtime dependency: ${dependency}`)
  }
  for (const dependency of ['@opentui/core', '@opentui/solid', 'typescript', 'eslint']) {
    assert.ok(!present(dependency), `Development or host dependency in release: ${dependency}`)
  }
}

function pack(name: Exclude<Host, 'devin'>): void {
  const pkg = manifest.parse(read(join(cwd, 'package.json')))
  const paths = entries(name, pkg)
  const catalog = z
    .object({ harnesses: z.record(z.string(), z.unknown()) })
    .parse(read(join(root, 'plugins/catalog.json')))
  const row = z.object({ node_minimum: z.string(), host_target: z.string() }).parse(catalog.harnesses[name])
  assert.equal(pkg.engines.node, '>=' + row.node_minimum)
  assert.equal(
    name === 'pi'
      ? pkg.devDependencies['@earendil-works/pi-coding-agent']
      : pkg.dependencies?.['@opencode/plugin'],
    row.host_target,
  )
  assert.ok(pkg.scripts['test:installed'] && pkg.scripts['typecheck:sdk'])
  const dest = mkdtempSync(join(tmpdir(), 'biff-pack-'))
  try {
    const output = node([npm, 'pack', '--offline', '--ignore-scripts', '--json', '--pack-destination', dest])
    const [packed] = z
      .tuple([z.object({ filename: z.string(), files: z.array(z.object({ path: z.string() })) })])
      .parse(JSON.parse(output))
    const runtimePaths = shipped.map((file: string) => relative(cwd, join(root, file)))
    exact(
      'npm pack',
      packed.files.map((f: { path: string }) => f.path),
      ['LICENSE', 'package.json', 'README.md', ...runtimePaths],
    )
    for (const path of paths) assert.ok(runtimePaths.includes(path.slice(2)), `Missing entry ${path}`)
    for (const file of [...runtimePaths, 'package.json']) {
      const bytes = execFileSync('/usr/bin/tar', ['-xOf', join(dest, packed.filename), 'package/' + file])
      assert.ok(bytes.equals(readFileSync(join(cwd, file))), `Packaged bytes differ: ${file}`)
    }
    if (name === 'opencode') releaseDependencies(dest)
  } finally {
    rmSync(dest, { recursive: true, force: true })
  }
}

function coverage(): void {
  const reports = join(tools, 'coverage', host)
  const args = [
    join(tools, 'node_modules/c8/bin/c8.js'),
    '--all',
    '--reporter=text',
    '--reporter=json-summary',
    '--reports-dir=' + reports,
    ...['.js', '.mjs', '.ts', '.mts', '.cts', '.cjs', '.tsx', '.jsx'].map(
      (ext: string) => '--extension=' + ext,
    ),
    ...shipped.flatMap((file: string) => ['--include=' + file]),
    '--src=' + { devin: 'plugins/devin/scripts', pi: 'plugins/pi', opencode: 'plugins/opencode/src' }[host],
    process.execPath,
    npm,
    '--prefix',
    cwd,
    'test',
  ]
  const output = execFileSync(process.execPath, args, {
    cwd: root,
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'inherit'],
    maxBuffer: 16 * 1024 * 1024,
  })
  console.log(output)
  checkTests(output)
  const baseline = z.record(z.enum(hosts), floor).parse(read(join(tools, 'coverage.json')))[host]
  checkCoverage(read(join(reports, 'coverage-summary.json')), shipped, baseline)
}

switch (task) {
  case 'format':
    await format()
    break
  case 'lint':
    await lint()
    break
  case 'coverage':
    coverage()
    break
  case 'conformance': {
    checkCompiler(JSON.parse(node(['node_modules/typescript/bin/tsc', '--showConfig'])), files, cwd)
    if (host !== 'devin') pack(host)
    break
  }
}
console.log(`${host} ${task}: ${files.length} checked, ${shipped.length} runtime`)
