import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { join } from 'node:path'
import { createRequire } from 'node:module'
import { test } from 'node:test'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { ESLint } from 'eslint'
import * as prettier from 'prettier'
import ts from 'typescript'
import {
  checkCompiler,
  checkCoverage,
  checkTests,
  entries,
  exact,
  manifest,
  owner,
  read,
  root,
} from './contracts.mts'

void test('ESLint validates rule schemas without the vulnerable uri-js parser', async (): Promise<void> => {
  const eslint = createRequire(import.meta.resolve('eslint'))
  const ajv = createRequire(eslint.resolve('ajv'))
  const parser = manifest.pick({ name: true }).parse(read(ajv.resolve('uri-js/package.json')))
  assert.equal(parser.name, 'fast-uri')
  const engine = new ESLint({
    overrideConfigFile: true,
    overrideConfig: { rules: { eqeqeq: ['error', 'invalid'] } },
  })
  await assert.rejects(engine.lintText('a == b'), /Value "invalid"/)
})

void test('the standalone Devin helper exercises authorized wake and revocation', (): void => {
  const output = execFileSync(
    process.execPath,
    ['--experimental-strip-types', join(root, 'tests/fixtures/devin_wake.mjs'), '/usr/bin/true'],
    { encoding: 'utf8' },
  )
  assert.equal(output, '', 'The wake helper must not print message data')
})

void test('formatting rejects a malformed layout without writing it', async (): Promise<void> => {
  const options = await prettier.resolveConfig('gate.mts', { config: 'prettier.json' })
  assert.ok(options)
  assert.equal(await prettier.check('const   n=1;', { ...options, filepath: 'fixture.ts' }), false)
})

void test('type-aware lint catches an unhandled promise, unsafe JSON, empty catch and unsupported import', async (t: import('node:test').TestContext): Promise<void> => {
  // CI single-run inference reads the TypeScript program from disk. Use a
  // separate real project rather than overlaying text on the running test.
  const cwd = mkdtempSync(join(tmpdir(), 'biff-lint-'))
  t.after(() => rmSync(cwd, { recursive: true, force: true }))
  writeFileSync(join(cwd, 'tsconfig.json'), '{"compilerOptions":{"strict":true,"target":"ES2023"}}')
  writeFileSync(
    join(cwd, 'fixture.ts'),
    `import 'bun:ffi'; Promise.resolve(1); const x = JSON.parse('[]'); try { x() } catch {} function implicit(arg){return arg}`,
  )
  const engine = new ESLint({
    cwd,
    overrideConfigFile: join(root, 'tools/plugin-quality/eslint.config.mjs'),
    overrideConfig: {
      languageOptions: { parserOptions: { tsconfigRootDir: cwd, project: join(cwd, 'tsconfig.json') } },
    },
  })
  const [result] = await engine.lintFiles(['fixture.ts'])
  assert.ok(result)
  const rules = result.messages.map((message: { ruleId: string | null }) => message.ruleId)
  for (const id of [
    '@typescript-eslint/no-floating-promises',
    '@typescript-eslint/no-unsafe-assignment',
    'no-empty',
    'no-restricted-imports',
    'no-restricted-syntax',
    '@typescript-eslint/typedef',
  ])
    assert.ok(rules.includes(id), id)
})

void test('actual strict options catch unchecked indexing and unused declarations', (): void => {
  const name = 'fixture.ts'
  const options = ts.getParsedCommandLineOfConfigFile(
    'tsconfig.json',
    {},
    {
      ...ts.sys,
      onUnRecoverableConfigFileDiagnostic: (d: ts.Diagnostic): never => assert.fail(String(d.messageText)),
    },
  )?.options
  assert.ok(options)
  const compiler = ts.createCompilerHost(options)
  const getSource = compiler.getSourceFile.bind(compiler)
  compiler.getSourceFile = (
    file: string,
    ...args: Parameters<typeof getSource> extends [string, ...infer Rest] ? Rest : never
  ) =>
    file === name
      ? ts.createSourceFile(
          name,
          'export function f(a: string[], unused: string): string { const extra = 1; return a[0] }',
          ts.ScriptTarget.ES2023,
        )
      : getSource(file, ...args)
  const program = ts.createProgram([name], options, compiler)
  const codes = program
    .getSemanticDiagnostics(program.getSourceFile(name))
    .map((diagnostic: ts.Diagnostic) => diagnostic.code)
  assert.ok(codes.includes(2322), 'possibly undefined element')
  assert.equal(codes.filter((code: number) => code === 6133).length, 2)
})

void test('inventory rejects an unknown file, missing lint input, disabled strict mode and a missing package export', (): void => {
  assert.throws(() => owner('outside/new.mjs'), /Unclassified/)
  assert.throws(() => exact('lint', [], ['index.ts']), /inventory/)
  assert.throws(
    () => checkCompiler({ compilerOptions: { strict: false }, files: [] }, ['index.ts'], root),
    /strict/,
  )
  const pkg = manifest.parse(read(join(root, 'plugins/opencode/package.json')))
  assert.throws(() => entries('opencode', { ...pkg, exports: { '.': './src/index.ts' } }))
})

void test('an empty suite, missing file, uncovered source and any coverage regression fail', (): void => {
  assert.throws(() => checkTests('# pass 0\n# fail 0'))
  assert.throws(() => checkTests('# Subtest: empty.test.ts\n# pass 1\n# fail 0'))
  const file = join(root, 'index.ts')
  const files = ['index.ts']
  const limit = { statements: 80, branches: 70, functions: 75 }
  const value = { pct: 100, covered: 10 }
  const total = { statements: value, branches: value, functions: value }
  assert.throws(() => checkCoverage({ total }, files, limit), /inventory/)
  assert.throws(
    () => checkCoverage({ total, [file]: { ...total, statements: { pct: 0, covered: 0 } } }, files, limit),
    /No runtime/,
  )
  for (const key of Object.keys(limit)) {
    assert.throws(
      () =>
        checkCoverage({ total: { ...total, [key]: { pct: 1, covered: 1 } }, [file]: total }, files, limit),
      /coverage/,
    )
  }
})
