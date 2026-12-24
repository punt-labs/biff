import tseslint from 'typescript-eslint'
import node from 'eslint-plugin-n'
import { defineConfig } from 'eslint/config'

export default defineConfig(
  {
    files: ['**/*.{js,jsx,mjs,cjs,ts,tsx,mts,cts}'],
    languageOptions: {
      parser: tseslint.parser,
      parserOptions: { project: './tsconfig.json', tsconfigRootDir: process.cwd() },
    },
    plugins: { '@typescript-eslint': tseslint.plugin, n: node },
    rules: {
      'no-empty': 'error',
      'no-empty-function': 'error',
      'no-async-promise-executor': 'error',
      'no-unsafe-finally': 'error',
      'no-restricted-imports': ['error', { patterns: ['bun:*', 'npm:*', 'deno:*', 'http:*', 'https:*'] }],
      '@typescript-eslint/ban-ts-comment': 'error',
      '@typescript-eslint/no-explicit-any': 'error',
      '@typescript-eslint/no-floating-promises': 'error',
      '@typescript-eslint/no-misused-promises': 'error',
      '@typescript-eslint/no-unsafe-argument': 'error',
      '@typescript-eslint/no-unsafe-assignment': 'error',
      '@typescript-eslint/no-unsafe-call': 'error',
      '@typescript-eslint/no-unsafe-member-access': 'error',
      '@typescript-eslint/no-unsafe-return': 'error',
      'n/no-unsupported-features/node-builtins': ['error', { version: '>=22.19.0' }],
      'n/no-unsupported-features/es-builtins': ['error', { version: '>=22.19.0' }],
    },
  },
  {
    files: ['**/*.{ts,tsx,mts,cts}'],
    rules: {
      '@typescript-eslint/typedef': ['error', { arrowParameter: true, parameter: true }],
      'no-restricted-syntax': [
        'error',
        {
          selector:
            'FunctionDeclaration:not([returnType]), Property[method=true] > FunctionExpression:not([returnType]), MethodDefinition:not([kind="constructor"]) > FunctionExpression:not([returnType])',
          message: 'Declare the return type of named functions and methods.',
        },
      ],
    },
  },
)
