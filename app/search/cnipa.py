"""
CNIPA epub search — fast, traceable, human-steerable.

The old provider spawned a whole Chromium per keyword and ran query blocks
serially, wasting the biggest cost (WAF passage) on every single word. The
site (http://epub.cnipa.gov.cn/) is behind a JS anti-bot WAF (202 + $_ts
dynamic token), so we cannot drop Playwright — but we can pass the WAF ONCE
per browser context and then reuse that warm, cookie-bearing context to run
many keywords concurrently across multiple pages.

Every hit is persisted as a Citation with:
  * the live detail url,
  * a local raw-HTML snapshot of the result page (link-rot proof),
  * a retrieval timestamp,
so provenance is captured at the source (fixing the old bug where raw_html
was popped during serialization and no timestamp was ever recorded).

Human steering:
  * caller supplies the exact term list (add/re-run terms),
  * results are returned for review; the store keeps a human-controlled rank
    and add/delete, so the reviewer curates the final comparison set.

This module is import-safe without Playwright installed: the heavy import is
lazy, so the rest of the backend runs even when chromium isn't present.
"""

from __future__ import annotations

import hashlib
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

# Reuse the validated parser and the warm-page search helper.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from app.models import Citation  # noqa: E402


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _citation_id(project_id: str, pub_or_link: str) -> str:
    h = hashlib.sha1(f"{project_id}:{pub_or_link}".encode("utf-8")).hexdigest()
    return f"cit-{h[:12]}"


class CnipaSearchError(RuntimeError):
    pass


class CnipaSearcher:
    """Warm-context CNIPA searcher: pass WAF once, query many words.

    Usage:
        searcher = CnipaSearcher(snapshot_dir=Path(...))
        hits = searcher.search_terms(project_id, ["异构", "批调度"])

    Concurrency: within one browser context we open up to ``max_parallel``
    pages at a time (bounded to avoid tripping the WAF's rate heuristics).
    """

    def __init__(
        self,
        snapshot_dir: Path,
        *,
        max_parallel: int = 3,
        headless: bool = True,
    ) -> None:
        self.snapshot_dir = Path(snapshot_dir)
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        self.max_parallel = max(1, max_parallel)
        self.headless = headless

    # -------------------------------------------------------------- #
    # Snapshot — capture provenance at the source
    # -------------------------------------------------------------- #
    def _write_snapshot(self, term: str, html: str) -> str:
        safe = "".join(c if c.isalnum() else "_" for c in term)[:24]
        ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        path = self.snapshot_dir / f"epub_{safe}_{ts}.html"
        path.write_text(html, encoding="utf-8")
        return str(path)

    def _hits_to_citations(
        self, project_id: str, hits, snapshot_path: str, retrieved_at: str
    ) -> list[Citation]:
        out: list[Citation] = []
        for h in hits:
            key = h.pub_number or h.link or h.title or ""
            if not key:
                continue
            out.append(
                Citation(
                    id=_citation_id(project_id, key),
                    publication_number=h.pub_number or "",
                    title=h.title or "",
                    url=h.link or "",
                    snapshot_path=snapshot_path,
                    retrieved_at=retrieved_at,
                    abstract=h.abstract or "",
                    key_excerpt=(h.abstract or "")[:500],
                    source="cnipa",
                    added_by="search",
                )
            )
        return out

    # -------------------------------------------------------------- #
    # Concurrent multi-word search over one warm context
    # -------------------------------------------------------------- #
    def search_terms(
        self,
        project_id: str,
        terms: list[str],
        *,
        playwright_factory: Optional[Callable] = None,
        on_progress: Optional[Callable[[dict], None]] = None,
    ) -> tuple[list[Citation], list[str]]:
        """Search all ``terms`` and return (citations, notes).

        Passes the WAF once, then reuses the warm context across pages.
        De-duplicates by citation id so the same patent found under multiple
        terms collapses to one traceable Citation.

        ``on_progress`` (optional) is called with dict events so a caller can
        stream honest step-by-step progress to the UI. Events:
          {"step": "warming_waf"}
          {"step": "term", "index": i, "total": n, "term": t, "hits": k}
          {"step": "parsing"}          (implicit inside term)
          {"step": "done", "total_hits": m}
          {"step": "error", "detail": ...}
        There is no percentage — WAF wait time is unpredictable, so we emit
        real steps + let the client show elapsed time instead of a fake %.
        """
        def emit(ev: dict) -> None:
            if on_progress is not None:
                try:
                    on_progress(ev)
                except Exception:
                    pass

        terms = [t.strip() for t in terms if t and t.strip()]
        if not terms:
            emit({"step": "done", "total_hits": 0})
            return [], ["no search terms provided"]

        # Lazy heavy imports so the backend runs without Playwright installed.
        try:
            from playwright.sync_api import sync_playwright
            from cnipa_epub_crawler import (
                submit_index_search,
                wait_for_epub_home_ready,
                _safe_page_content,
                _launch_browser,
                _new_context,
            )
            from cnipa_epub_parse import parse_search_result_html
        except ImportError as exc:  # pragma: no cover - env dependent
            raise CnipaSearchError(
                "CNIPA search needs Playwright + chromium. Install with "
                "`pip install -r requirements-cnipa.txt && "
                "python -m playwright install chromium`."
            ) from exc

        pw_gen = playwright_factory or sync_playwright
        notes: list[str] = []
        by_id: dict[str, Citation] = {}

        with pw_gen() as p:
            browser = _launch_browser(p)
            context = _new_context(browser)
            try:
                warm = context.new_page()
                # Pass the WAF exactly once for this context.
                emit({"step": "warming_waf"})
                wait_for_epub_home_ready(warm)
                notes.append("WAF passed once; context warm")
                emit({"step": "waf_ready"})

                # Now the context holds the clearance cookie. Reuse it across
                # pages. We keep a modest parallel width to stay under the
                # site's rate heuristics.
                done_terms = 0
                total_terms = len(terms)
                for batch_start in range(0, len(terms), self.max_parallel):
                    batch = terms[batch_start : batch_start + self.max_parallel]
                    pages = [context.new_page() for _ in batch]
                    try:
                        for page, term in zip(pages, batch):
                            try:
                                # Warm context: home is already cleared, so we
                                # navigate straight to the form + submit.
                                submit_index_search_warm(
                                    page,
                                    term,
                                    submit_index_search,
                                    wait_for_epub_home_ready,
                                )
                                html = _safe_page_content(page)
                                snap = self._write_snapshot(term, html)
                                hits = parse_search_result_html(html)
                                cits = self._hits_to_citations(
                                    project_id, hits, snap, _utc_now()
                                )
                                for c in cits:
                                    if c.id not in by_id:
                                        by_id[c.id] = c
                                notes.append(f"'{term}': {len(cits)} hits")
                                done_terms += 1
                                emit({
                                    "step": "term", "index": done_terms,
                                    "total": total_terms, "term": term,
                                    "hits": len(cits),
                                })
                            except Exception as e:  # per-term isolation
                                notes.append(f"'{term}': error {e!r}")
                                done_terms += 1
                                emit({
                                    "step": "term", "index": done_terms,
                                    "total": total_terms, "term": term,
                                    "hits": 0, "error": str(e),
                                })
                    finally:
                        for pg in pages:
                            try:
                                pg.close()
                            except Exception:
                                pass
                warm.close()
            finally:
                context.close()
                browser.close()

        citations = list(by_id.values())
        for i, c in enumerate(citations):
            c.rank = i
        emit({"step": "done", "total_hits": len(citations)})
        return citations, notes


def submit_index_search_warm(
    page,
    term: str,
    submit_index_search,
    wait_for_epub_home_ready,
) -> None:
    """Submit a search on an already-warm context.

    Even with a warm context each new page still needs the home DOM (with
    #searchStr) loaded before submitting; but because the WAF clearance
    cookie is shared, ``wait_for_epub_home_ready`` returns fast instead of
    polling for up to 180s.
    """
    wait_for_epub_home_ready(page)
    submit_index_search(page, term)
