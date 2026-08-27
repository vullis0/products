# Comparison Highlight Filter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove isolated single-character, whitespace, and punctuation highlights while preserving meaningful consecutive Chinese, Latin, and numeric matches.

**Architecture:** Keep the existing character-level LCS alignment and add a post-alignment filter inside the pure `overlapHtml()` renderer. Export that function for focused Vitest coverage; no backend comparison or similarity logic changes.

**Tech Stack:** React 18, TypeScript ES2020, Vitest, Vite.

**Repository note:** `/Users/vullis/products/patent-agno2` is not a Git repository, so commit steps do not apply.

---

### Task 1: Reproduce And Fix Informative Highlight Filtering

**Files:**
- Create: `web/src/pages/Comparison.test.ts`
- Modify: `web/src/pages/Comparison.tsx:11-43`
- Test: `web/src/pages/Comparison.test.ts`

- [x] **Step 1: Write the failing behavior tests**

Export `overlapHtml` from the page so its current pure behavior can be exercised, then add:

```typescript
import { describe, expect, it } from 'vitest'
import { overlapHtml } from './Comparison'

describe('comparison overlap highlighting', () => {
  it('does not highlight isolated matching characters', () => {
    const result = overlapHtml('甲x乙y丙', '甲a乙b丙')
    expect(result.a).not.toContain('class="ovl"')
    expect(result.b).not.toContain('class="ovl"')
  })

  it('keeps meaningful consecutive Chinese matches', () => {
    const result = overlapHtml('检测隐私政策声明内容', '解析隐私政策声明条目')
    expect(result.a).toContain('<span class="ovl">隐私政策声明</span>')
    expect(result.b).toContain('<span class="ovl">隐私政策声明</span>')
  })

  it('does not include whitespace or punctuation inside highlights', () => {
    const result = overlapHtml('API / APP', 'API / APP')
    expect(result.a).toContain('<span class="ovl">API</span>')
    expect(result.a).toContain('<span class="ovl">APP</span>')
    expect(result.a).not.toContain('<span class="ovl">API / APP</span>')
  })
})
```

- [x] **Step 2: Run the focused test and verify RED**

Run:

```bash
cd /Users/vullis/products/patent-agno2/web
npm test -- src/pages/Comparison.test.ts
```

Expected: isolated characters and the `API / APP` punctuation case fail under the current unfiltered LCS behavior, while the consecutive Chinese case passes.

- [x] **Step 3: Implement the minimal segment filter**

Inside each LCS run, split on anything that is not a Unicode letter or number and mark only consecutive informative segments of length at least 2:

```typescript
const isInformativeChar = (char: string): boolean => /[\p{L}\p{N}]/u.test(char)

function markInformativeRuns(mask: boolean[], text: string, start: number, end: number) {
  let cursor = start
  while (cursor < end) {
    while (cursor < end && !isInformativeChar(text[cursor])) cursor++
    const segmentStart = cursor
    while (cursor < end && isInformativeChar(text[cursor])) cursor++
    if (cursor - segmentStart < 2) continue
    for (let index = segmentStart; index < cursor; index++) mask[index] = true
  }
}
```

Replace direct marking of entire LCS runs with `markInformativeRuns()` for both texts.

- [x] **Step 4: Run focused and complete frontend verification**

Run:

```bash
cd /Users/vullis/products/patent-agno2/web
npm test -- src/pages/Comparison.test.ts
npm test
npm run typecheck
npm run build
```

Expected: all tests, type checking, and production build pass.

### Task 2: Restart And Verify The Real Comparison Page

**Files:**
- Generated: `app/web_dist/**`

- [x] **Step 1: Restart the task-owned service and verify health**

Restart `bash start.sh`, then confirm `GET /api/health` returns `status=ok`.

- [x] **Step 2: Verify current comparison content visually**

Open project `proj-e4c79245c0`, expand a comparison row, and confirm:

```text
No isolated single Chinese characters have yellow backgrounds.
Meaningful consecutive terms such as 隐私政策声明 and API remain highlighted.
Similarity, row acceptance, and comparison counts are unchanged.
The browser error log is empty.
```
