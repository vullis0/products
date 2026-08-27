# Final Figures Tab Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make “说明书附图” the fourth and only figure-management tab in the final draft while preserving all existing export behavior.

**Architecture:** Keep figure persistence, generation, save serialization and export in their existing APIs and `StageEditor`. Add a focused figure-management view inside `FinalDraftView`, pass the existing generation callback into it, and remove the duplicate disclosure and abstract displays. Reuse existing semantic CSS variables and lightbox behavior with a responsive grid.

**Tech Stack:** React 18, TypeScript, Vite, Vitest, server-rendered component tests, existing FastAPI export endpoints.

---

### Task 1: Lock the fourth-tab behavior with failing tests

**Files:**
- Create: `web/src/components/FinalDraftFigures.test.tsx`
- Modify: `web/src/components/FinalCompliancePanel.test.tsx`
- Test: `web/src/components/FinalDraftFigures.test.tsx`

- [ ] Add a server-rendered component test that expects `FinalFiguresView` to render the figure count, regenerate action, all thumbnails, one abstract-figure selector, and no selection preview in the abstract document.
- [ ] Change the field-location expectation for `abstract_figure_index` from `abstract` to `figures`.
- [ ] Run `npm test -- FinalDraftFigures.test.tsx FinalCompliancePanel.test.tsx` in `web/` and confirm failure because the fourth tab and `FinalFiguresView` do not exist.

Expected assertions include:

```tsx
expect(html).toContain('说明书附图')
expect(html).toContain('共 2 张')
expect(html).toContain('重新生成')
expect(html).toContain('图1')
expect(html).toContain('图2')
expect(html).toContain('设置摘要附图')
expect(finalFieldTab('abstract_figure_index')).toBe('figures')
```

### Task 2: Add the final figure-management tab

**Files:**
- Modify: `web/src/components/FinalDraftView.tsx`
- Modify: `web/src/components/StageEditor.tsx`
- Test: `web/src/components/FinalDraftFigures.test.tsx`

- [ ] Extend `TabType` to `'spec' | 'claims' | 'abstract' | 'figures'` and map `abstract_figure_index` compliance locations to `figures`.
- [ ] Add an `onGenerateFigures: () => Promise<void> | void` prop to `FinalDraftView` and pass the existing `generateFigures` function from `StageEditor`.
- [ ] Add a fourth tab button after “说明书摘要”:

```tsx
<button
  type="button"
  role="tab"
  aria-selected={activeTab === 'figures'}
  className={activeTab === 'figures' ? 'tab active' : 'tab'}
  onClick={() => { void changeTab('figures') }}
>
  说明书附图
</button>
```

- [ ] Implement and export `FinalFiguresView` with a generation action, an empty state, a stable thumbnail grid, click-to-open lightbox, and an abstract-figure selector. Use the existing figure URLs and no new API calls.
- [ ] Remove the abstract-figure selector and preview from the `abstract` tab.
- [ ] Remove the final-stage header generation button and the disclosure-stage `<FiguresGallery>` rendering.
- [ ] Delete the now-unused `FiguresGallery` implementation; keep or relocate the reusable lightbox next to `FinalFiguresView`.
- [ ] Run the focused tests and confirm they pass.

### Task 3: Apply desktop and mobile layout

**Files:**
- Modify: `web/src/styles.css`
- Test: `web/src/components/ResponsiveShell.test.tsx`

- [ ] Add a CSS source assertion for a four-column or horizontally scrollable final tab list at the 768px breakpoint and a one-column figure grid at narrow width.
- [ ] Run `npm test -- ResponsiveShell.test.tsx` and confirm failure before the new responsive selectors exist.
- [ ] Style `.final-figures`, `.final-figures-head`, `.final-figures-grid`, `.final-figure-item`, `.final-figure-preview`, and `.final-figure-abstract` with existing `--surface`, `--line`, `--accent`, `--ink` and radius/shadow tokens.
- [ ] Keep desktop tabs inline. At `max-width: 768px`, make `.final-tab-list` a non-wrapping, internally scrollable strip and give every tab a stable minimum width; make the figure grid one column at 375–430px.
- [ ] Run the focused responsive and component tests and confirm they pass.

### Task 4: Verify build, UI and export contract

**Files:**
- Build output only: `app/web_dist/`
- Verify: existing backend export APIs

- [ ] Run `npm test` and `npm run build` in `web/`; expect zero failures and a successful Vite build.
- [ ] Confirm the built assets are served by the running backend and refresh `http://127.0.0.1:8800/#/p/proj-e4c79245c0/final`.
- [ ] At 1440px verify exactly four final tabs, no top generation button, no abstract-tab image, and a working figure thumbnail/lightbox/selector in the fourth tab.
- [ ] At 390px verify the tab strip scrolls internally, the grid is one column, controls do not overlap, and the page has no nonessential horizontal overflow.
- [ ] Request `/api/projects/proj-e4c79245c0/export/final?doc=all` and inspect the ZIP entries to confirm the existing document and figure files remain present.
- [ ] Re-run the focused frontend tests after visual fixes.

The directory is not a Git repository, so commit steps are intentionally omitted; no repository can receive commits.

---

### Verification outcome (2026-08-25)

- Focused component and responsive tests: 60 passed.
- Full frontend suite: 93 passed; TypeScript check and production Vite build passed.
- Final export API suite: 51 passed, including exact five-book ZIP entries and embedded figure bytes.
- Browser QA: four tabs at desktop width; working thumbnail/lightbox/selector; no duplicate gallery in the abstract or disclosure views.
- Responsive QA: 375px, 390px and 430px all had `scrollWidth === clientWidth`; the tab strip scrolled internally and kept the selected fourth tab visible.
- The current `proj-e4c79245c0` export request correctly returned 409 because it already has two blocking compliance issues (`FD-CLAIM-002` and `FD-FIGURE-001`). Patent content was not mutated merely to bypass that guard.
- Keyboard QA: the lightbox focuses its close button, traps Tab/Shift+Tab, closes with Escape, and restores focus to the originating thumbnail.
- Runtime health: model and figure renderer are available; browser console reported no errors.
- Independent read-only re-review: READY after the refresh-preservation and modal-focus fixes.
