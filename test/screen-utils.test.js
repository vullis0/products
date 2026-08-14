import assert from 'node:assert/strict';
import { test } from 'node:test';
import { getWinnerLayout, isRegistrationView, maskGeneratedPhone } from '../public/screen-utils.js';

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

test('selects a readable winner density for each desktop count range', () => {
  assert.deepEqual(getWinnerLayout(4), { density: 'spacious', pageSize: 4, pageCount: 1 });
  assert.deepEqual(getWinnerLayout(8), { density: 'standard', pageSize: 8, pageCount: 1 });
  assert.deepEqual(getWinnerLayout(16), { density: 'compact', pageSize: 16, pageCount: 1 });
  assert.deepEqual(getWinnerLayout(24), { density: 'dense', pageSize: 24, pageCount: 1 });
  assert.deepEqual(getWinnerLayout(40), { density: 'paged', pageSize: 20, pageCount: 2 });
});

test('paginates crowded winner results earlier on compact viewports', () => {
  assert.deepEqual(getWinnerLayout(8, true), { density: 'mobile', pageSize: 8, pageCount: 1 });
  assert.deepEqual(getWinnerLayout(9, true), { density: 'mobile', pageSize: 8, pageCount: 2 });
});
