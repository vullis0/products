import assert from 'node:assert/strict';
import { test } from 'node:test';
import { maskGeneratedPhone } from '../public/screen-utils.js';

test('generates a masked 11-digit phone display without exposing the full number', () => {
  const masked = maskGeneratedPhone(() => 0.42);
  assert.match(masked, /^1\d\d\*{4}\d{4}$/);
  assert.equal(masked.includes('*'), true);
  assert.equal(masked.length, 11);
});
