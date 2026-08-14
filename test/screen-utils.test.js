import assert from 'node:assert/strict';
import { test } from 'node:test';
import { isRegistrationView, maskGeneratedPhone } from '../public/screen-utils.js';

test('generates a masked 11-digit phone display without exposing the full number', () => {
  const masked = maskGeneratedPhone(() => 0.42);
  assert.match(masked, /^1\d\d\*{4}\d{4}$/);
  assert.equal(masked.includes('*'), true);
  assert.equal(masked.length, 11);
});

test('varies the second digit while keeping the leading one fixed', () => {
  const first = maskGeneratedPhone(() => 0);
  const last = maskGeneratedPhone(() => 0.999999);

  assert.equal(first[0], '1');
  assert.equal(last[0], '1');
  assert.notEqual(first[1], last[1]);
});

test('recognizes the forced registration screen view', () => {
  assert.equal(isRegistrationView('?view=register'), true);
  assert.equal(isRegistrationView('?view=register&source=admin'), true);
  assert.equal(isRegistrationView(''), false);
  assert.equal(isRegistrationView('?view=draw'), false);
});
