# Search And Comparison Reliability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Only open search/comparison views after durable completion, show Chinese bibliographic data for CN patents, and retrieve usable prior-art full text for comparison.

**Architecture:** Treat the search stream's final `result` event and successful agent tool results as commit signals; intermediate provider events remain progress only. Normalize CN citations during provider ingestion, and make full-text acquisition accept both Chinese and English patent section structures while retaining the existing anti-fabrication guard.

**Tech Stack:** FastAPI, SQLite, Python requests/Playwright fallbacks, React/TypeScript, Vitest, Pytest.

---

### Task 1: Completion-gated navigation

**Files:**
- Create: `web/src/lib/workflowCompletion.ts`
- Create: `web/src/lib/workflowCompletion.test.ts`
- Modify: `web/src/components/AgentChat.tsx`
- Modify: `web/src/pages/Chat.tsx`

- [ ] Write Vitest cases proving provider `done`, failed tools, and partial comparison results do not navigate, while committed search/comparison results do.
- [ ] Run `npm test -- --run web/src/lib/workflowCompletion.test.ts` from `web` and confirm the tests fail before implementation.
- [ ] Add typed completion classifiers; await `reload()` before invoking `onStageView`; make automatic search return success only after the final SSE `result` event.
- [ ] Run the focused Vitest file and confirm it passes.

### Task 2: Chinese CN citation metadata

**Files:**
- Modify: `app/search/anysearch.py`
- Modify: `tests/test_anysearch_fulltext.py`

- [ ] Add tests for extracting Chinese title/abstract from a Chinese patent document and preserving provenance when localized metadata is unavailable.
- [ ] Run the focused Pytest tests and confirm the new cases fail.
- [ ] Hydrate CN search records from an accessible Chinese source before citation persistence; retain the raw AnySearch snapshot and never label a machine translation as an official title.
- [ ] Run the focused tests and confirm they pass.

### Task 3: Chinese full-text acquisition

**Files:**
- Modify: `app/patents.py`
- Modify: `app/workflow/engine.py`
- Modify: `tests/test_anysearch_fulltext.py`

- [ ] Add tests for Chinese section markers, HTML metadata/body extraction, candidate URL order, and valid body caching.
- [ ] Run the focused Pytest tests and confirm the new cases fail.
- [ ] Accept Chinese and English patent headings, fetch each source once before trying the next source, parse available Chinese HTML/PDF text, and keep rejecting boilerplate-only pages.
- [ ] Run the focused tests and confirm they pass.

### Task 4: End-to-end verification

**Files:**
- Modify only files required by failures found during verification.

- [ ] Run the full Python test suite.
- [ ] Run the full web test suite and production build.
- [ ] Restart the local service if required, re-fetch current project citations/full text, and rerun comparison for `proj-89050ac99a`.
- [ ] Use the 127.0.0.1 UI to verify delayed navigation, Chinese titles, and populated comparison rows without overlap or regressions.
