import assert from 'node:assert/strict'

export function required<T>(value: T | null | undefined): T {
  assert.ok(value !== undefined && value !== null, 'Expected a test fixture value')
  return value
}
