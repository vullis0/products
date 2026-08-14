import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const screenCss = readFileSync(new URL('../public/screen.css', import.meta.url), 'utf8');

test('uses the Grainient canvas without retaining the legacy animated light layers', () => {
  assert.match(screenCss, /\.grainient-background\s*\{/);
  assert.doesNotMatch(screenCss, /\.light-field/);
});
