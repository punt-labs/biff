import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { z } from 'zod'

export const root = resolve(fileURLToPath(new URL('../../', import.meta.url)))
export const hosts = ['opencode', 'pi', 'devin'] as const
export type Host = (typeof hosts)[number]
export const source = /\.[cm]?[jt]sx?$/
export const metric = z.object({ pct: z.number().min(0).max(100), covered: z.number().int().nonnegative() })
const counters = z.object({ statements: metric, branches: metric, functions: metric })
export const floor = z.object({
  statements: z.number().positive(),
  branches: z.number().positive(),
  functions: z.number().positive(),
})
export type Floor = z.infer<typeof floor>

export function read(file: string): unknown {
  return JSON.parse(readFileSync(file, 'utf8'))
}

export function owner(file: string): Host {
  if (file.startsWith('plugins/opencode/')) return 'opencode'
  if (file.startsWith('plugins/pi/')) return 'pi'
  if (
    file.startsWith('plugins/devin/scripts/') ||
    file.startsWith('devin-plugin/scripts/') ||
    file === 'tests/fixtures/devin_wake.mjs' ||
    file.startsWith('tools/plugin-quality/')
  )
    return 'devin'
  throw Error(`Unclassified TypeScript/JavaScript: ${file}`)
}

export function runtime(file: string): boolean {
  return (
    !file.endsWith('.d.ts') &&
    (file.startsWith('plugins/opencode/src/') ||
      file.startsWith('plugins/devin/scripts/') ||
      (file.startsWith('plugins/pi/') &&
        !file.startsWith('plugins/pi/test/') &&
        !['plugins/pi/test.mts', 'plugins/pi/smoke.mts'].includes(file)))
  )
}

export function exact(label: string, actual: string[], expected: string[]): void {
  assert.ok(expected.length, `Empty ${label} inventory`)
  const compare = (a: string, b: string): number => a.localeCompare(b)
  assert.deepEqual([...actual].sort(compare), [...expected].sort(compare), `${label} inventory mismatch`)
}

export function checkTests(output: string): void {
  assert.match(output, /^# pass [1-9]\d*\s*$/m, 'No passing tests')
  assert.match(output, /^# fail 0\s*$/m, 'Test runner reported failures')
  assert.match(output, /^# Subtest: (?!.*\.[cm]?[jt]sx?$).+/m, 'No named test cases')
}

export function checkCoverage(report: unknown, files: string[], baseline: Floor): Floor {
  const data = z.record(z.string(), counters).parse(report)
  const rows = Object.entries(data).filter(([key]: [string, z.infer<typeof counters>]) => key !== 'total')
  exact(
    'coverage',
    rows.map(([name]: [string, z.infer<typeof counters>]) => relative(root, name)),
    files,
  )
  for (const [path, row] of rows) assert.ok(row.statements.covered > 0, `No runtime coverage: ${path}`)
  const total = data.total
  assert.ok(total, 'No coverage totals')
  const measured = {
    statements: total.statements.pct,
    branches: total.branches.pct,
    functions: total.functions.pct,
  }
  for (const key of ['statements', 'branches', 'functions'] as const) {
    assert.ok(measured[key] >= baseline[key], `${key} coverage ${measured[key]}% below ${baseline[key]}%`)
  }
  return measured
}

export function checkCompiler(raw: unknown, files: string[], directory: string): void {
  const config = z
    .object({ compilerOptions: z.record(z.string(), z.unknown()), files: z.array(z.string()) })
    .parse(raw)
  for (const option of [
    'strict',
    'noUncheckedIndexedAccess',
    'noUnusedLocals',
    'noUnusedParameters',
    'allowJs',
    'checkJs',
    'noEmit',
  ]) {
    assert.equal(config.compilerOptions[option], true, `Compiler must enable ${option}`)
  }
  exact(
    'compiler',
    config.files.map((file: string) => relative(root, resolve(directory, file))),
    files,
  )
}

export const manifest = z.object({
  name: z.string(),
  version: z.string(),
  engines: z.object({ node: z.string() }),
  exports: z.record(z.string(), z.string()).optional(),
  pi: z.object({ extensions: z.array(z.string()) }).optional(),
  scripts: z.record(z.string(), z.string().min(1)),
  dependencies: z.record(z.string(), z.string()).optional(),
  devDependencies: z.record(z.string(), z.string()),
})

export function entries(host: 'pi' | 'opencode', data: z.infer<typeof manifest>): string[] {
  assert.equal(data.name, `@punt-labs/biff-${host}`)
  if (host === 'pi') {
    assert.deepEqual(data.pi?.extensions, ['./index.ts'])
    return ['./index.ts']
  }
  assert.deepEqual(data.exports, { '.': './src/index.ts', './tui': './src/tui.ts', './rpc': './src/rpc.ts' })
  return Object.values(data.exports)
}
