import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const screenCss = readFileSync(new URL('../public/screen.css', import.meta.url), 'utf8');

test('keeps animated full-screen light layers free of costly live filters', () => {
  assert.doesNotMatch(screenCss, /\.light-field[^{}]*\{[^}]*mix-blend-mode\s*:/s);
  assert.doesNotMatch(screenCss, /\.light-field\s*\{[^}]*filter\s*:/s);
  assert.doesNotMatch(screenCss, /\.light-field::before[^{}]*\.light-field::after[^{}]*\{[^}]*filter\s*:\s*blur/s);
});
