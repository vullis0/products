# Filing Preview And Equations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make formulas export as native Word equations, make the web final-draft view match formal filing output, align the export action, and remove application-level undo.

**Architecture:** Keep stored draft data unchanged and add presentation-specific renderers at each output boundary. The backend converts LaTeX segments to OMML while the frontend builds a formal numbered view from structured fields. Toolbar changes stay inside the existing StageEditor action boundary.

**Tech Stack:** Python 3.12, python-docx, latex2mathml, docx-equation, React, TypeScript, KaTeX, Vitest, pytest.

---

### Task 1: Native Word equations

**Files:**
- Modify: `requirements-core.txt`
- Modify: `requirements.txt`
- Modify: `app/renderers.py`
- Test: `tests/test_documents_split.py`

- [ ] Add failing tests asserting inline and display LaTeX become native OMML and raw dollar delimiters are absent.
- [ ] Run the focused pytest cases and confirm they fail because the DOCX contains plain LaTeX.
- [ ] Add the two converter dependencies and a bounded LaTeX-to-OMML helper.
- [ ] Append native OMML to ordinary paragraphs and formula-number tables, preserving surrounding text and numbering.
- [ ] Run document tests and confirm all formula cases pass.

### Task 2: Formal web filing view

**Files:**
- Modify: `web/src/components/FinalDraftView.tsx`
- Modify: `web/src/styles.css`
- Test: `web/src/components/FinalCompliancePanel.test.tsx`

- [ ] Add failing tests for continuous `[0001]` numbering and single-number claim rendering.
- [ ] Run the focused Vitest file and confirm the new assertions fail.
- [ ] Add pure helpers that split only real natural paragraphs and build the formal section sequence.
- [ ] Render read-only specification paragraphs and claims with filing classes; keep editors unchanged.
- [ ] Replace raw `pre-wrap` behavior with controlled paragraph and claim-feature layout.
- [ ] Run the focused Vitest file and confirm it passes.

### Task 3: Final toolbar and undo removal

**Files:**
- Modify: `web/src/components/StageEditor.tsx`
- Modify: `web/src/styles.css`
- Test: `web/src/components/FinalCompliancePanel.test.tsx`

- [ ] Add a failing toolbar test requiring `一键导出`, two aligned primary actions, and no app undo control.
- [ ] Remove snapshot state, snapshot calls, the undo handler, and the global undo shortcut.
- [ ] Apply `gen-btn final-stage-action` to both final actions and update the export label/title.
- [ ] Run focused frontend tests and confirm they pass.

### Task 4: End-to-end verification

**Files:**
- Verify: `tests/`
- Verify: `web/src/`
- Generate: `tmp/docx-qa/formula-filing/公式说明书.docx`

- [ ] Run all backend tests except the repository's known broken benchmark collector.
- [ ] Run all frontend tests and the production build.
- [ ] Generate a specification containing the reported Pearson formula and render it to PNG.
- [ ] Inspect every rendered page for equation fidelity, paragraph numbering, clipping, and overlap.
- [ ] Restart the service and verify `/api/health`.
- [ ] Inspect the final page at desktop and 375px, 390px, and 430px viewports.

