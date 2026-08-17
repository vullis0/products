"""Optional HTTP reranker for second-stage retrieval."""

from __future__ import annotations

import os

import httpx


_PROVIDER = os.getenv("RERANK_PROVIDER", "none").strip().lower()
_BASE_URL = os.getenv("RERANK_BASE_URL", "").rstrip("/")
_TIMEOUT = float(os.getenv("RERANK_TIMEOUT", "30"))
_MODEL_ID = os.getenv("RERANK_MODEL", "")
_CANDIDATE_LIMIT = max(1, int(os.getenv("RERANK_CANDIDATES", "24")))
_CLIENT: httpx.Client | None = None


def available() -> bool:
    return _PROVIDER in {"http", "workstation"} and bool(_BASE_URL)


def candidate_limit(requested: int, available_count: int) -> int:
    """Keep enough candidates for the caller while bounding normal UI latency."""
    return min(available_count, max(int(requested), _CANDIDATE_LIMIT))


def rerank(
    query: str,
    documents: list[str],
    top_n: int | None = None,
) -> list[tuple[int, float]]:
    if not documents:
        return []
    if not available():
        return [(index, 0.0) for index in range(len(documents))]
    global _CLIENT, _MODEL_ID
    if _CLIENT is None:
        _CLIENT = httpx.Client(base_url=_BASE_URL, timeout=_TIMEOUT)
    response = _CLIENT.post(
        "/v1/rerank",
        json={
            "query": query,
            "documents": documents,
            "top_n": top_n or len(documents),
            "return_documents": False,
        },
    )
    response.raise_for_status()
    payload = response.json()
    if isinstance(payload.get("model"), str) and payload["model"]:
        _MODEL_ID = payload["model"]
    results = payload.get("results")
    if not isinstance(results, list):
        raise RuntimeError("reranker returned invalid results")
    ranked = []
    for item in results:
        index = int(item["index"])
        if index < 0 or index >= len(documents):
            raise RuntimeError(f"reranker returned invalid document index: {index}")
        ranked.append((index, float(item["relevance_score"])))
    return ranked


def status() -> dict:
    return {
        "provider": _PROVIDER,
        "available": available(),
        "model": _MODEL_ID or None,
    }
