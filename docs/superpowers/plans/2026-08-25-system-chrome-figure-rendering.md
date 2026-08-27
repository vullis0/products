# System Chrome Figure Rendering Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Generate filing-figure SVG and PNG files with an installed system browser when Playwright and its managed Chromium are absent.

**Architecture:** Extend browser discovery in `app/mermaid.py`, then add a sandboxed Chrome CLI backend behind the existing mmdc and Playwright backends. Preserve the public rendering functions and API contract so frontend and export logic remain unchanged.

**Tech Stack:** Python 3.12, FastAPI, headless Chrome CLI, vendored Mermaid.js, pytest.

---

### Task 1: Lock Browser Discovery and Backend Selection

**Files:**
- Modify: `tests/test_mermaid_compliance.py`
- Modify: `app/mermaid.py`

- [x] Add a test that supplies a runnable macOS Chrome path while Playwright caches are empty and asserts `_chromium()` returns the system browser.
- [x] Run `./.venv/bin/python -m pytest tests/test_mermaid_compliance.py -q` and verify the new test fails because `_chromium()` does not scan system installations.
- [x] Add common macOS, Linux, and Windows browser paths plus `PATH` executable names to discovery, preserving explicit environment and Playwright cache precedence.
- [x] Re-run the focused test and verify it passes.

### Task 2: Add the Isolated Chrome CLI Renderer

**Files:**
- Modify: `tests/test_mermaid_compliance.py`
- Modify: `app/mermaid.py`

- [x] Add tests asserting the CLI backend is selected when Python Playwright is unavailable, creates valid SVG/PNG outputs, and preserves a previous artifact after a subprocess failure.
- [x] Run the new tests and verify they fail because the CLI backend does not exist.
- [x] Implement temporary-profile Chrome invocation, Mermaid-to-SVG DOM extraction, SVG viewport bounding, and SVG-to-PNG screenshot rendering.
- [x] Make `figures_available()` and `svg_render_available()` return true when either Playwright or the CLI backend is usable.
- [x] Re-run `tests/test_mermaid_compliance.py` and verify all tests pass, including the real-browser integration test on this Mac.
- [x] Block page-level network requests, validate generated SVGs with filing checks, and atomically replace completed output.

### Task 3: Verify the API and Running Application

**Files:**
- Test: `tests/test_final_compliance_api.py`
- Test: `tests/test_figure_compliance.py`

- [x] Run `./.venv/bin/python -m pytest tests/test_mermaid_compliance.py tests/test_final_compliance_api.py tests/test_figure_compliance.py -q` and verify success.
- [x] Run the full runnable test suite to catch regressions; `tests/test_benchmark.py` remains excluded because its pre-existing `benchmark.run.run_check` import is missing.
- [x] Restart the existing server with the project virtual environment.
- [x] Verify `/api/health` reports `figure_render_available: true`.
- [x] POST `/api/projects/proj-e4c79245c0/figures/generate`, verify a successful response, then retrieve the generated SVG and PNG and validate their signatures.
- [x] Confirm the final-page generation flow reports generated figures rather than a renderer error.
