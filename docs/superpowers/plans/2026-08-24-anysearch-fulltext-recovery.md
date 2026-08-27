# AnySearch Fulltext Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Restore real fulltext-backed patent comparison by routing AnySearch through the local proxy, unwrapping its current extract response, and allowing completed batches to be rerun.

**Architecture:** Add an AnySearch-only proxy setting to `AppConfig` and pass it into every `AnySearchProvider`, keeping other model traffic unchanged. Normalize only the extract tool's JSON wrapper before the existing patent-substance guard. Put batch selection in a small tested frontend helper so an all-complete comparison set becomes rerunnable without changing partial-batch behavior.

**Tech Stack:** Python 3.12, requests, FastAPI configuration, pytest, React 18, TypeScript, Vitest, Vite.

**Repository note:** `/Users/vullis/products/patent-agno2` is not a Git repository, so commit steps are replaced with verification checkpoints.

---

### Task 1: Test AnySearch Extract Normalization And Proxy Isolation

**Files:**
- Create: `tests/test_anysearch_fulltext.py`
- Test: `tests/test_anysearch_fulltext.py`

- [x] **Step 1: Write failing extract normalization tests**

Create tests that exercise the real `AnySearchProvider.extract()` method while replacing only its network boundary:

```python
import json

from app.patents import has_patent_substance
from app.search.anysearch import AnySearchProvider


def _provider(tmp_path, proxy_url=None):
    kwargs = {"proxy_url": proxy_url} if proxy_url is not None else {}
    return AnySearchProvider("test-key", tmp_path, **kwargs)


def test_extract_unwraps_json_content(tmp_path, monkeypatch):
    provider = _provider(tmp_path)
    markdown = (
        "## Abstract\n" + "公开摘要" * 30
        + "\n\n## Description\n" + "说明书正文" * 30
        + "\n\n## Claims\n" + "权利要求" * 30
    )
    monkeypatch.setattr(
        provider,
        "_call_tool",
        lambda *args, **kwargs: json.dumps({
            "url": "https://example.test/patent",
            "title": "Patent",
            "content": markdown,
        }),
    )

    assert provider.extract("https://example.test/patent") == markdown
    assert has_patent_substance(markdown)


def test_extract_keeps_legacy_markdown(tmp_path, monkeypatch):
    provider = _provider(tmp_path)
    markdown = "## Abstract\nlegacy response"
    monkeypatch.setattr(provider, "_call_tool", lambda *args, **kwargs: markdown)

    assert provider.extract("https://example.test/patent") == markdown


def test_extract_keeps_json_without_string_content(tmp_path, monkeypatch):
    provider = _provider(tmp_path)
    wrapped = json.dumps({"url": "https://example.test/patent", "content": None})
    monkeypatch.setattr(provider, "_call_tool", lambda *args, **kwargs: wrapped)

    assert provider.extract("https://example.test/patent") == wrapped
```

- [x] **Step 2: Write a failing proxy propagation test**

Add a fake response and capture the keyword arguments sent to `requests.post`:

```python
class _Response:
    def raise_for_status(self):
        return None

    def json(self):
        return {"result": {"content": [{"type": "text", "text": "ok"}]}}


def test_call_tool_uses_only_the_configured_proxy(tmp_path, monkeypatch):
    captured = {}

    def fake_post(*args, **kwargs):
        captured.update(kwargs)
        return _Response()

    monkeypatch.setattr("app.search.anysearch.requests.post", fake_post)
    provider = _provider(tmp_path, proxy_url="http://127.0.0.1:7897")

    assert provider._call_tool("extract", {"url": "https://example.test"}, timeout=1) == "ok"
    assert captured["proxies"] == {
        "http": "http://127.0.0.1:7897",
        "https": "http://127.0.0.1:7897",
    }


def test_call_tool_does_not_inject_proxy_when_unconfigured(tmp_path, monkeypatch):
    captured = {}

    def fake_post(*args, **kwargs):
        captured.update(kwargs)
        return _Response()

    monkeypatch.setattr("app.search.anysearch.requests.post", fake_post)
    provider = _provider(tmp_path)

    assert provider._call_tool("extract", {"url": "https://example.test"}, timeout=1) == "ok"
    assert "proxies" not in captured
```

- [x] **Step 3: Run the focused tests and verify RED**

Run:

```bash
cd /Users/vullis/products/patent-agno2
.venv/bin/pytest tests/test_anysearch_fulltext.py -q
```

Expected: the wrapped-content assertion fails because `extract()` returns the JSON wrapper unchanged, and the configured-proxy test fails because `AnySearchProvider` does not accept `proxy_url`. Legacy response behavior remains green.

### Task 2: Implement AnySearch Proxy And Extract Normalization

**Files:**
- Modify: `app/search/anysearch.py:24-140`
- Modify: `app/config.py:14-84`
- Modify: `app/api.py:141-160`
- Modify: `app/workflow/engine.py:701-730`
- Modify: `.env.example`
- Modify: `.env`
- Test: `tests/test_anysearch_fulltext.py`

- [x] **Step 1: Add the proxy field to application configuration**

Add the dataclass field and environment mapping:

```python
class AppConfig:
    # existing fields...
    anysearch_api_key: str = ""
    anysearch_enabled: bool = True
    anysearch_proxy_url: str = ""

    @classmethod
    def from_env(cls, project_root: Path) -> "AppConfig":
        # existing setup...
        return cls(
            # existing values...
            anysearch_api_key=_first_env("ANYSEARCH_API_KEY"),
            anysearch_enabled=os.getenv("ANYSEARCH_ENABLED", "true").lower()
            not in {"0", "false", "no"},
            anysearch_proxy_url=os.getenv("ANYSEARCH_PROXY_URL", "").strip(),
        )
```

- [x] **Step 2: Pass the proxy into every AnySearch provider**

Update the search-provider factory in `app/api.py`, plus both the workflow searcher and fulltext fetcher in `app/workflow/engine.py`:

```python
AnySearchProvider(
    api_key=config.anysearch_api_key,
    snapshot_dir=snap,
    max_results=max_results,
    cn_only=cn_only,
    proxy_url=config.anysearch_proxy_url,
)
```

```python
AnySearchProvider(
    api_key=self.config.anysearch_api_key,
    snapshot_dir=_P(self.config.artifacts_root) / "_extract_tmp",
    proxy_url=self.config.anysearch_proxy_url,
)
```

- [x] **Step 3: Add proxy isolation and extract normalization**

Update `AnySearchProvider`:

```python
import json


class AnySearchProvider:
    def __init__(
        self,
        api_key: Optional[str],
        snapshot_dir: Path,
        *,
        max_results: int = 8,
        timeout: int = 40,
        cn_only: bool = False,
        proxy_url: str = "",
    ) -> None:
        # existing assignments...
        self.proxy_url = (proxy_url or "").strip()

    def _call_tool(self, name: str, arguments: dict, timeout: int) -> str:
        # existing headers and payload...
        request_options = {}
        if self.proxy_url:
            request_options["proxies"] = {
                "http": self.proxy_url,
                "https": self.proxy_url,
            }
        # inside retry loop:
        resp = requests.post(
            ENDPOINT,
            json=payload,
            headers=headers,
            timeout=timeout,
            **request_options,
        )

    def extract(self, url: str) -> str:
        text = self._call_tool("extract", {"url": url}, timeout=max(self.timeout, 60))
        try:
            wrapped = json.loads(text)
        except (TypeError, json.JSONDecodeError):
            return text
        if isinstance(wrapped, dict) and isinstance(wrapped.get("content"), str):
            return wrapped["content"]
        return text
```

- [x] **Step 4: Configure the local proxy without changing other outbound traffic**

Add to `.env.example`:

```dotenv
# Optional AnySearch-only HTTP proxy, e.g. local Clash Verge.
# ANYSEARCH_PROXY_URL=http://127.0.0.1:7897
```

Add to the local `.env`:

```dotenv
ANYSEARCH_PROXY_URL=http://127.0.0.1:7897
```

- [x] **Step 5: Run the focused tests and verify GREEN**

Run:

```bash
cd /Users/vullis/products/patent-agno2
.venv/bin/pytest tests/test_anysearch_fulltext.py -q
```

Expected: all AnySearch fulltext tests pass.

### Task 3: Test And Implement Rerunnable Comparison Batches

**Files:**
- Create: `web/src/lib/comparisonBatch.ts`
- Create: `web/src/lib/comparisonBatch.test.ts`
- Modify: `web/src/pages/Comparison.tsx:45-145`
- Test: `web/src/lib/comparisonBatch.test.ts`

- [x] **Step 1: Write failing batch-selection tests**

```typescript
import { describe, expect, it } from 'vitest'
import { selectComparisonBatch } from './comparisonBatch'

const patents = [{ id: 'a' }, { id: 'b' }, { id: 'c' }]

describe('comparison batch selection', () => {
  it('processes only missing comparisons while a batch is incomplete', () => {
    expect(selectComparisonBatch(patents, { a: {} })).toEqual([
      { id: 'b' },
      { id: 'c' },
    ])
  })

  it('processes every patent when all comparisons already exist', () => {
    expect(selectComparisonBatch(patents, { a: {}, b: {}, c: {} })).toEqual(patents)
  })
})
```

- [x] **Step 2: Run the test and verify RED**

Run:

```bash
cd /Users/vullis/products/patent-agno2/web
npm test -- src/lib/comparisonBatch.test.ts
```

Expected: FAIL because `comparisonBatch.ts` does not exist.

- [x] **Step 3: Implement the minimal pure helper**

```typescript
export function selectComparisonBatch<T extends { id: string }>(
  patents: T[],
  comparisons: Record<string, unknown>,
): T[] {
  const missing = patents.filter(patent => !comparisons[patent.id])
  return missing.length ? missing : patents
}
```

- [x] **Step 4: Wire the helper and rerun label into the page**

Import the helper and replace the inline selection in `runCompareAll()`:

```typescript
import { selectComparisonBatch } from '../lib/comparisonBatch'

async function runCompareAll() {
  const todo = selectComparisonBatch(patents, comparisons)
  if (!todo.length) { toast('暂无可比对文献'); return }
  // existing batch execution follows
}
```

Use the already-computed `comparedCount` to render the label:

```tsx
{batch.on
  ? <><Icon name="bolt" /> 一键比对中… {batch.done}/{batch.total}</>
  : <><Icon name="bolt" /> {comparedCount === patents.length && patents.length > 0 ? '重新比对全部' : '一键比对全部'}</>}
```

- [x] **Step 5: Run frontend tests and type checking**

Run:

```bash
cd /Users/vullis/products/patent-agno2/web
npm test
npm run typecheck
```

Expected: all tests pass and TypeScript exits 0.

### Task 4: Build, Restart, And Verify Real Fulltext Comparison

**Files:**
- Generated: `app/web_dist/**`
- Runtime: `runtime/artifacts/proj-e4c79245c0/fulltext/**`
- Runtime: `runtime/patent.db`

- [x] **Step 1: Run the relevant automated verification**

```bash
cd /Users/vullis/products/patent-agno2
.venv/bin/pytest tests/test_anysearch_fulltext.py tests/test_attachments_kb.py tests/test_documents_split.py -q
cd /Users/vullis/products/patent-agno2/web
npm test
npm run typecheck
npm run build
```

Expected: backend focused tests, frontend tests, type checking, and production build all pass.

- [x] **Step 2: Restart the task-owned Uvicorn server**

Stop only the current task-owned server process/session, then run:

```bash
cd /Users/vullis/products/patent-agno2
bash start.sh
```

Expected: Uvicorn listens on `0.0.0.0:8800` and `/api/health` returns `status=ok`.

- [x] **Step 3: Verify one real fulltext fetch before spending model calls**

Call the existing fulltext endpoint for `CN118885383A` and verify:

```text
source=fulltext
source_used=anysearch
fulltext contains Abstract, Description, and Claims
runtime/artifacts/proj-e4c79245c0/fulltext/CN118885383A.md exists
```

- [x] **Step 4: Rerun the current selected comparisons**

Use the comparison page's “重新比对全部” action for project `proj-e4c79245c0`. Wait for all four selected patents to complete. This is an explicitly requested product workflow and may call the configured model once per patent.

- [x] **Step 5: Verify persisted evidence and UI behavior**

Confirm:

```text
Each successfully fetched citation has a non-empty fulltext_path.
The comparison payload contains non-empty aligned_pairs where the texts overlap.
Every displayed draft_quote is locatable in the disclosure payload.
Every displayed patent_quote is locatable in the cached patent fulltext.
The comparison page shows expandable dimension rows, highlighting, similarity, and acceptance controls.
No browser console errors appear.
```

- [x] **Step 6: Record unrelated suite limitations honestly**

Run the complete backend suite once. If collection still fails only because `tests/test_benchmark.py` imports the pre-existing missing `benchmark.run.run_check`, report that separately without changing unrelated benchmark code.
