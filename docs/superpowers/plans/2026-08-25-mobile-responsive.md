# Mobile Responsive Interface Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add complete mobile layouts for every application view at widths up to 768px while preserving desktop behavior and styling.

**Architecture:** Keep all business components and API flows intact. Add one mobile drawer state to the shared workspace shell, expose its trigger through the existing top flow navigation, and implement scoped responsive rules for shared layout primitives plus table, form, modal, and action patterns.

**Tech Stack:** React 18, TypeScript, CSS, Vitest, Vite, in-app browser visual verification.

---

### Task 1: Mobile navigation contract

**Files:**
- Modify: `web/src/components/TopFlowNav.tsx`
- Modify: `web/src/pages/Chat.tsx`
- Test: `web/src/components/ResponsiveShell.test.tsx`

- [ ] Write a server-rendered component test that expects a uniquely labelled mobile menu button with `aria-expanded` and verifies existing flow nodes remain present.
- [ ] Run `npm test -- ResponsiveShell.test.tsx` and confirm it fails because the mobile trigger is absent.
- [ ] Add optional mobile-menu props to `TopFlowNav` and render the trigger without changing existing callbacks.
- [ ] Add independent `mobileNavOpen` state, backdrop, close behavior, viewport-change cleanup and navigation cleanup to `Chat`.
- [ ] Re-run the focused test and confirm it passes.

### Task 2: Shared mobile workspace and overlays

**Files:**
- Modify: `web/src/styles.css`

- [ ] Add a `max-width: 768px` block that turns `chat-nav` into a drawer and `ws-app` into a single-column layout.
- [ ] Make the top flow header a fixed-control grid with an internally scrollable node track.
- [ ] Convert auxiliary panels to a full-width mobile work layer and hide the desktop-only expand control.
- [ ] Convert confirmation, overlay, diff and figure dialogs to safe mobile sheets with bounded height and wrapping actions.
- [ ] Verify 375px shell and dialogs have no root horizontal overflow.

### Task 3: Page content, forms, tables and actions

**Files:**
- Modify: `web/src/pages/Comparison.tsx`
- Modify: `web/src/styles.css`

- [ ] Add `data-label` attributes to comparison table cells so mobile CSS can expose semantic field labels.
- [ ] Convert comparison summary and detail tables to mobile card rows without changing accept/reject handlers.
- [ ] Stack document/editor layouts, search cards, final draft fields, forms and action toolbars at 768px.
- [ ] Keep wide document tables inside local scroll containers and assert the root document remains width-bound.

### Task 4: Regression and visual verification

**Files:**
- Generated screenshots: `tmp/browser-qa/mobile-responsive/`

- [ ] Run `npm test` and confirm all tests pass.
- [ ] Run `npm run typecheck` and `npm run build`.
- [ ] Reload the running application so the rebuilt static bundle is served.
- [ ] Capture and inspect every primary page at 375px, 390px and 430px plus desktop at 1440px.
- [ ] Open and inspect history, library, flowchart, references and novelty mobile panels.
- [ ] Check dialogs and forms interactively; fix any visible overlap, clipping or root horizontal scrolling.
- [ ] Re-run tests and build after visual fixes.

