"""
AnySearch backup patent search provider.

CNIPA (Playwright + WAF) is fragile — sometimes it returns nothing or is
blocked. AnySearch is a pure-API alternative: it exposes a JSON-RPC 2.0
endpoint (``https://api.anysearch.com/mcp``) with an ``ip.global`` vertical
that queries EPO DOCDB/INPADOC (100+ countries, incl. CN). No browser, no WAF.

This provider mirrors ``CnipaSearcher.search_terms`` exactly so the search
endpoint can swap providers with no other changes. Results become the same
provider-agnostic ``Citation`` objects (url + publication number + retrieved
timestamp + a local snapshot of the returned record → link-rot proof), so
provenance is preserved identically to the CNIPA path.

The API returns Markdown (not JSON), so ``_parse_results`` extracts fields
from the documented block structure:

    ### N. <title>
    - Title: <t> URL: <url> Assignee: <a> ... Publication: <pubnum>
      Publication Date: <yyyymmdd> Application Date: <d> Application No: <no>
    === Bibliographic Data === ... text: <abstract> ...
"""

from __future__ import annotations

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import requests

from app.models import Citation

ENDPOINT = "https://api.anysearch.com/mcp"
CLIENT_HEADER = "patent-agno2"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _citation_id(project_id: str, key: str) -> str:
    h = hashlib.sha1(f"{project_id}:{key}".encode("utf-8")).hexdigest()
    return f"cit-{h[:12]}"


class AnySearchError(RuntimeError):
    pass


class AnySearchProvider:
    """Pure-API patent search over AnySearch's ip.global vertical."""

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
        self.api_key = api_key or ""     # empty = anonymous (lower rate limit)
        self.snapshot_dir = Path(snapshot_dir)
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        self.max_results = max(1, min(max_results, 30))
        self.timeout = timeout
        self.proxy_url = (proxy_url or "").strip()
        # When True, keep only Chinese (CN) patents. AnySearch has no country
        # param, but Chinese-keyword queries return CN patents and every record
        # carries an authority / CN-prefixed publication number to filter on.
        self.cn_only = cn_only
        self._lens_cache: dict[str, dict[str, str]] = {}

    def _request_options(self) -> dict:
        if not self.proxy_url:
            return {}
        return {"proxies": {"http": self.proxy_url, "https": self.proxy_url}}

    @staticmethod
    def _is_cn(r: dict) -> bool:
        auth = (r.get("authority") or "").strip().upper()
        pub = (r.get("publication_number") or "").strip().upper()
        return auth == "CN" or pub.startswith("CN")

    # -------------------------------------------------------------- #
    # JSON-RPC call (method tools/call, tool "search")
    # -------------------------------------------------------------- #
    def _call_tool(self, name: str, arguments: dict, timeout: int) -> str:
        headers = {
            "Content-Type": "application/json",
            "X-Anysearch-Client": CLIENT_HEADER,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        request_options = self._request_options()
        # 退避重试：AnySearch 是国内唯一能绕开 Google Patents 封锁的取全文通道，
        # 限流(429)/瞬时网络抖动可恢复，别一次失败就掉到本地（对着被墙的 URL 干等）。
        import time as _time
        resp = None
        for attempt in range(3):
            try:
                resp = requests.post(
                    ENDPOINT,
                    json=payload,
                    headers=headers,
                    timeout=timeout,
                    **request_options,
                )
                resp.raise_for_status()
                break
            except requests.exceptions.RequestException as exc:
                if attempt < 2:
                    _time.sleep((1.0, 2.5)[attempt])
                    continue
                raise AnySearchError(f"AnySearch request failed: {exc}") from exc
        data = resp.json()
        if "error" in data:
            msg = data["error"].get("message", str(data["error"]))
            raise AnySearchError(f"AnySearch API error: {msg}")
        content = data.get("result", {}).get("content", [])
        for item in content:
            if item.get("type") == "text":
                return item.get("text", "")
        return ""

    def _call_search(self, keyword: str) -> str:
        return self._call_tool(
            "search",
            {
                "query": keyword,
                "domain": "ip",
                "sub_domain": "ip.global",
                "sub_domain_params": {"type": "GlobalPatent", "keyword": keyword},
                "max_results": self.max_results,
            },
            timeout=self.timeout,
        )

    def extract(self, url: str) -> str:
        """Fetch a URL's readable full text via AnySearch's extract tool.

        AnySearch fetches the page server-side and returns Markdown, so this
        works even where the sandbox itself cannot reach the target host.
        Used to pull prior-art patent full text from a public Google Patents
        URL for the side-by-side comparison.
        """
        text = self._call_tool("extract", {"url": url}, timeout=max(self.timeout, 60))
        try:
            wrapped = json.loads(text)
        except (TypeError, json.JSONDecodeError):
            return text
        if isinstance(wrapped, dict) and isinstance(wrapped.get("content"), str):
            return wrapped["content"]
        return text

    @staticmethod
    def _has_cjk(text: str) -> bool:
        return any("\u3400" <= ch <= "\u9fff" for ch in (text or ""))

    def _fetch_lens_cn_record(self, publication_number: str) -> dict[str, str]:
        """Fetch original-language CN bibliography from Lens' public record."""
        pub = (publication_number or "").strip().upper()
        if pub in self._lens_cache:
            return self._lens_cache[pub]
        from app.patents import lens_patent_url, parse_lens_patent_record
        url = lens_patent_url(pub)
        result = {"title": "", "abstract": ""}
        if not url:
            self._lens_cache[pub] = result
            return result
        headers = {
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 PatentAgno2/1.0",
        }
        for _ in range(2):
            try:
                response = requests.get(
                    url, headers=headers, timeout=min(max(self.timeout, 10), 25),
                    **self._request_options(),
                )
                response.raise_for_status()
                result = parse_lens_patent_record(response.json())
                break
            except (requests.RequestException, ValueError, TypeError):
                continue
        self._lens_cache[pub] = result
        return result

    def _localize_cn_results(self, records: list[dict]) -> list[dict]:
        """Replace DOCDB English normalization with official Chinese fields."""
        needs = [
            r for r in records
            if self._is_cn(r) and r.get("publication_number")
            and (not self._has_cjk(r.get("title", "")) or not self._has_cjk(r.get("abstract", "")))
        ]
        if needs:
            workers = min(6, len(needs))
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {
                    executor.submit(self._fetch_lens_cn_record, r["publication_number"]): r
                    for r in needs
                }
                for future in as_completed(futures):
                    record = futures[future]
                    try:
                        localized = future.result()
                    except Exception:
                        continue
                    if localized.get("title"):
                        record["title"] = localized["title"]
                    if localized.get("abstract"):
                        record["abstract"] = localized["abstract"]
        return records

    def _google_search_publications(self, term: str) -> list[str]:
        """Find older CN records that already have public, locatable full text."""
        cutoff = f"{datetime.now(timezone.utc).year}0101"
        # `url` itself is a nested query string. Pass it raw and let requests
        # encode it once; pre-encoding here would double-escape `%` and return
        # an empty Google Patents result set.
        query = f"q={term}&country=CN&before=priority:{cutoff}"
        try:
            response = requests.get(
                "https://patents.google.com/xhr/query",
                params={"url": query, "exp": ""},
                headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0 PatentAgno2/1.0"},
                timeout=min(max(self.timeout, 10), 30),
                **self._request_options(),
            )
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError, TypeError):
            return []
        publications: list[str] = []
        for cluster in payload.get("results", {}).get("cluster", []) or []:
            for row in cluster.get("result", []) or []:
                pub = str((row.get("patent") or {}).get("publication_number") or "").strip().upper()
                if pub.startswith("CN") and pub not in publications:
                    publications.append(pub)
        return publications

    def _anysearch_general_publications(self, term: str) -> list[str]:
        """Use AnySearch web discovery to find older, indexed CN documents."""
        try:
            text = self._call_tool(
                "search",
                {"query": f"{term} patent CN", "max_results": 10},
                timeout=self.timeout,
            )
        except AnySearchError:
            return []
        publications: list[str] = []
        for number, kind in re.findall(
            r"(?i)(?<![A-Z0-9])CN[-_\s]?(\d{6,})[-_\s]?([A-Z]\d?)(?![A-Z0-9])",
            text or "",
        ):
            pub = f"CN{number}{kind.upper()}"
            if pub not in publications:
                publications.append(pub)
        return publications

    def _google_fulltext_citation(
        self, project_id: str, publication_number: str, retrieved_at: str,
    ) -> Optional[Citation]:
        from app.patents import (
            has_patent_substance,
            parse_google_patent_html,
            parse_google_patent_markdown,
        )
        url = f"https://patents.google.com/patent/{publication_number}/zh"
        raw = ""
        parsed = {"title": "", "abstract": "", "fulltext": ""}
        try:
            raw = self.extract(url)
            parsed = parse_google_patent_markdown(raw)
        except (AnySearchError, ValueError, TypeError):
            pass
        if not has_patent_substance(parsed.get("fulltext", "")):
            try:
                response = requests.get(
                    url,
                    headers={
                        "Accept": "text/html",
                        "User-Agent": (
                            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                            "AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
                        ),
                    },
                    timeout=min(max(self.timeout, 10), 30),
                    **self._request_options(),
                )
                response.raise_for_status()
                raw = response.text
                parsed = parse_google_patent_html(raw)
            except requests.RequestException:
                return None
        fulltext = parsed.get("fulltext", "")
        if not has_patent_substance(fulltext):
            return None
        snapshot = self._write_snapshot(project_id, publication_number, raw)
        fulltext_dir = self.snapshot_dir.parent / "fulltext"
        fulltext_dir.mkdir(parents=True, exist_ok=True)
        safe = "".join(c if c.isalnum() else "_" for c in publication_number)[:40]
        fulltext_path = fulltext_dir / f"{safe}.md"
        fulltext_path.write_text(fulltext, encoding="utf-8")
        abstract = parsed.get("abstract", "")
        title = parsed.get("title", "") or publication_number
        if not self._has_cjk(title) or not self._has_cjk(abstract):
            localized = self._fetch_lens_cn_record(publication_number)
            title = localized.get("title") or title
            abstract = localized.get("abstract") or abstract
        return Citation(
            id=_citation_id(project_id, publication_number),
            publication_number=publication_number,
            title=title,
            url=url,
            snapshot_path=snapshot,
            fulltext_path=str(fulltext_path),
            retrieved_at=retrieved_at,
            abstract=abstract,
            key_excerpt=abstract[:500],
            source="google_patents",
            added_by="search",
        )

    def _supplement_fulltext_citations(
        self, project_id: str, terms: list[str], retrieved_at: str,
    ) -> list[Citation]:
        """Add older CN candidates whose complete public text is verified now."""
        if not self.cn_only or not self.proxy_url:
            return []
        english = [term for term in terms if re.search(r"[A-Za-z]{3}", term)]
        chinese = [term for term in terms if self._has_cjk(term)]
        preferred = list(dict.fromkeys(english[:2] + chinese[:2])) or terms[:4]
        publications: list[str] = []
        discoveries = []
        with ThreadPoolExecutor(max_workers=min(8, len(preferred) * 2)) as executor:
            for term in preferred:
                discoveries.append(executor.submit(self._anysearch_general_publications, term))
                discoveries.append(executor.submit(self._google_search_publications, term))
            for future in as_completed(discoveries):
                try:
                    discovered = future.result()
                except Exception:
                    discovered = []
                for pub in discovered:
                    if pub not in publications:
                        publications.append(pub)
                    if len(publications) >= 24:
                        break
        if not publications:
            return []
        found: list[Citation] = []
        with ThreadPoolExecutor(max_workers=min(8, len(publications))) as executor:
            futures = {
                executor.submit(self._google_fulltext_citation, project_id, pub, retrieved_at): pub
                for pub in publications
            }
            for future in as_completed(futures):
                try:
                    citation = future.result()
                except Exception:
                    citation = None
                if citation is not None:
                    found.append(citation)
        found.sort(key=lambda c: publications.index(c.publication_number))
        return found[:8]

    # -------------------------------------------------------------- #
    # Markdown response -> Citations
    # -------------------------------------------------------------- #
    @staticmethod
    def _field(header: str, label: str, nexts: list[str]) -> str:
        # capture value after "Label:" up to the next known label or EOL
        stop = "|".join(re.escape(n) for n in nexts)
        pat = rf"{re.escape(label)}:\s*(.*?)(?=\s+(?:{stop}):|$)"
        m = re.search(pat, header)
        return m.group(1).strip() if m else ""

    def _parse_results(self, text: str) -> list[dict]:
        # split into per-result blocks: "### 1. title", "### 2. title", ...
        blocks = re.split(r"\n###\s+\d+\.\s+", "\n" + text)
        out: list[dict] = []
        # note: "Abstract" is a possible inline label (espacenet-style blocks)
        labels = ["Title", "URL", "Assignee", "Inventor", "Authority",
                  "Publication", "Publication Date", "Application Date",
                  "Application No", "Abstract"]
        for blk in blocks[1:]:
            header = blk.split("=== Bibliographic Data ===")[0]

            # URL appears as "URL:" or markdown "- **URL**:"
            url = self._field(header, "URL", labels)
            if not url:
                m = re.search(r"\*\*URL\*\*:\s*(\S+)", header)
                url = m.group(1).strip() if m else ""

            title = self._field(header, "Title", labels) or blk.split("\n", 1)[0].strip()
            pub = self._field(header, "Publication", labels)
            if not pub and url:
                # espacenet blocks embed the number in the url: pn%3DUS... / pn=US...
                m = re.search(r"pn(?:%3D|=)([A-Z]{2}[0-9A-Z]+)", url)
                if m:
                    pub = m.group(1)
            pubdate = self._field(header, "Publication Date", labels)
            assignee = self._field(header, "Assignee", labels)
            authority = self._field(header, "Authority", labels)

            # abstract: patsnap uses "text:" under Bibliographic Data; espacenet
            # uses an inline "Abstract:" right after the title.
            abm = re.search(
                r"\btext:\s*(.*?)(?=\s+(?:application_reference|classification_data|application_no):|$)",
                blk, re.DOTALL,
            )
            if not abm:
                abm = re.search(r"\bAbstract:\s*(.*?)(?=\s+-\s+\*\*|$)", blk, re.DOTALL)
            abstract = re.sub(r"\s+", " ", abm.group(1)).strip() if abm else ""

            # if title captured trailing "Abstract: ..." (inline), trim it
            title = re.split(r"\s+Abstract:\s*", title)[0].strip()

            out.append({
                "title": title, "url": url, "publication_number": pub,
                "publication_date": pubdate, "assignee": assignee,
                "authority": authority, "abstract": abstract, "raw": blk,
            })
        return out

    def _write_snapshot(self, keyword: str, pub: str, raw: str) -> str:
        safe = "".join(c if c.isalnum() else "_" for c in (pub or keyword))[:32]
        ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        path = self.snapshot_dir / f"anysearch_{safe}_{ts}.txt"
        path.write_text(raw, encoding="utf-8")
        return str(path)

    def _to_citation(self, project_id: str, r: dict, retrieved_at: str) -> Optional[Citation]:
        key = r["publication_number"] or r["url"] or r["title"]
        if not key:
            return None
        snap = self._write_snapshot(project_id, r["publication_number"], r["raw"])
        # fold date + assignee + authority into key_excerpt for reviewer context
        ctx = []
        if r["publication_date"]:
            ctx.append(f"公开日 {r['publication_date']}")
        if r["authority"]:
            ctx.append(f"受理局 {r['authority']}")
        if r["assignee"]:
            ctx.append(f"申请人 {r['assignee']}")
        excerpt = ("；".join(ctx) + "。 " if ctx else "") + (r["abstract"][:500])
        # Prefer a PUBLIC, clickable link. AnySearch's patsnap url needs a
        # login; Google Patents by publication number is public.
        from app.patents import public_patent_url
        pub = r["publication_number"]
        url = public_patent_url(pub) or r["url"]
        return Citation(
            id=_citation_id(project_id, key),
            publication_number=pub,
            title=r["title"],
            url=url,
            snapshot_path=snap,
            retrieved_at=retrieved_at,
            abstract=r["abstract"],
            key_excerpt=excerpt,
            source="anysearch",
            added_by="search",
        )

    # -------------------------------------------------------------- #
    # Public: same signature as CnipaSearcher.search_terms
    # -------------------------------------------------------------- #
    def search_terms(
        self,
        project_id: str,
        terms: list[str],
        *,
        on_progress: Optional[Callable[[dict], None]] = None,
    ) -> tuple[list[Citation], list[str]]:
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

        notes: list[str] = []
        by_id: dict[str, Citation] = {}
        emit({"step": "warming_waf"})       # AnySearch has no WAF; report "connecting"
        emit({"step": "waf_ready"})
        total = len(terms)
        for i, term in enumerate(terms, 1):
            try:
                text = self._call_search(term)
                parsed = self._parse_results(text)
                if self.cn_only:
                    parsed = [r for r in parsed if self._is_cn(r)]
                    parsed = self._localize_cn_results(parsed)
                cits = [c for r in parsed if (c := self._to_citation(project_id, r, _utc_now()))]
                for c in cits:
                    existing = by_id.get(c.id)
                    if existing is None or (c.fulltext_path and not existing.fulltext_path):
                        by_id[c.id] = c
                note = f"'{term}': {len(cits)} hits"
                if self.cn_only:
                    note += "（仅中国）"
                notes.append(note)
                emit({"step": "term", "index": i, "total": total, "term": term, "hits": len(cits)})
            except AnySearchError as e:
                notes.append(f"'{term}': error {e}")
                emit({"step": "term", "index": i, "total": total, "term": term, "hits": 0, "error": str(e)})

        retrieved_at = _utc_now()
        emit({"step": "fulltext", "detail": "补充可定位全文的在先专利…"})
        supplements = self._supplement_fulltext_citations(project_id, terms, retrieved_at)
        for citation in supplements:
            existing = by_id.get(citation.id)
            if existing is None or (citation.fulltext_path and not existing.fulltext_path):
                by_id[citation.id] = citation
        if supplements:
            notes.append(f"Google Patents 全文补充: {len(supplements)} hits（仅中国）")

        citations = list(by_id.values())
        for idx, c in enumerate(citations):
            c.rank = idx
        emit({"step": "done", "total_hits": len(citations)})
        return citations, notes
