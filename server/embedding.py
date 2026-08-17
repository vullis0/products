"""Embedding providers used by the retrieval layer."""

from __future__ import annotations

from array import array
import math
import os
import sys
import threading
import time
from typing import Protocol

import httpx


class _Backend(Protocol):
    model_id: str
    dimension: int

    def encode(self, texts: list[str]) -> list[list[float]]: ...


_PROVIDER = os.getenv("EMBEDDING_PROVIDER", "local").strip().lower()
_MODEL_ID = os.getenv(
    "EMBEDDING_MODEL",
    "bge-m3" if _PROVIDER in {"http", "workstation"} else "AI-ModelScope/bge-small-zh-v1.5",
)
DIM = int(os.getenv("EMBEDDING_DIMENSION", "1024" if _PROVIDER in {"http", "workstation"} else "512"))
_EMBED_THREADS = int(os.getenv("EMBED_THREADS", "4"))
_BASE_URL = os.getenv("EMBEDDING_BASE_URL", "").rstrip("/")
_TIMEOUT = float(
    os.getenv("EMBEDDING_TIMEOUT", "120" if _PROVIDER == "workstation" else "30")
)

_BACKEND: _Backend | None = None
_TRIED = False
_LOCK = threading.Lock()


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if not math.isfinite(norm) or norm <= 0:
        raise ValueError("embedding service returned a zero or invalid vector")
    return [value / norm for value in vector]


class _HttpBackend:
    def __init__(
        self,
        base_url: str,
        model_id: str,
        dimension: int,
        timeout: float,
        retries: int = 2,
        binary_response: bool = False,
        client: httpx.Client | None = None,
    ) -> None:
        if not base_url:
            raise ValueError("EMBEDDING_BASE_URL is required for workstation embedding")
        self.model_id = model_id
        self.dimension = dimension
        self._client = client or httpx.Client(base_url=base_url, timeout=timeout)
        self.retries = max(0, retries)
        self.binary_response = binary_response

    def encode(self, texts: list[str]) -> list[list[float]]:
        response = None
        request_payload: dict[str, object] = {"input": texts}
        if self.binary_response:
            request_payload["return_binary"] = True
        for attempt in range(self.retries + 1):
            try:
                response = self._client.post("/v1/embeddings", json=request_payload)
                if response.status_code in {429, 502, 503, 504} and attempt < self.retries:
                    time.sleep(0.25 * (2 ** attempt))
                    continue
                response.raise_for_status()
                break
            except httpx.TransportError:
                if attempt >= self.retries:
                    raise
                time.sleep(0.25 * (2 ** attempt))
        assert response is not None
        content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
        if content_type == "application/octet-stream":
            expected_bytes = len(texts) * self.dimension * 4
            if len(response.content) != expected_bytes:
                raise RuntimeError(
                    "embedding binary byte count mismatch: "
                    f"expected {expected_bytes}, got {len(response.content)}"
                )
            values = array("f")
            values.frombytes(response.content)
            if sys.byteorder != "little":
                values.byteswap()
            return [
                _normalize(list(values[start : start + self.dimension]))
                for start in range(0, len(values), self.dimension)
            ]

        payload = response.json()
        data = payload.get("data")
        if not isinstance(data, list) or len(data) != len(texts):
            raise RuntimeError("embedding service returned an unexpected item count")
        vectors: list[list[float]] = []
        for item in data:
            raw = item.get("embedding") if isinstance(item, dict) else None
            if not isinstance(raw, list) or len(raw) != self.dimension:
                raise RuntimeError(
                    f"embedding dimension mismatch: expected {self.dimension}, "
                    f"got {len(raw) if isinstance(raw, list) else 'invalid'}"
                )
            vectors.append(_normalize([float(value) for value in raw]))
        response_model = payload.get("model")
        if isinstance(response_model, str) and response_model:
            self.model_id = response_model
        return vectors


class _LocalBackend:
    def __init__(self, model_id: str, dimension: int) -> None:
        try:
            import torch

            torch.set_num_threads(_EMBED_THREADS)
        except Exception:
            pass
        from modelscope import snapshot_download

        try:
            local_dir = snapshot_download(model_id, local_files_only=True)
        except Exception:
            local_dir = snapshot_download(model_id)
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(local_dir, device="cpu")
        self.model_id = model_id
        self.dimension = dimension

    def encode(self, texts: list[str]) -> list[list[float]]:
        vectors = self._model.encode(
            texts, normalize_embeddings=True, convert_to_numpy=True
        ).tolist()
        for vector in vectors:
            if len(vector) != self.dimension:
                raise RuntimeError(
                    f"local embedding dimension mismatch: expected {self.dimension}, got {len(vector)}"
                )
        return vectors


def _build_backend() -> _Backend:
    if _PROVIDER == "local":
        return _LocalBackend(_MODEL_ID, DIM)
    if _PROVIDER in {"http", "workstation"}:
        backend = _HttpBackend(
            _BASE_URL,
            _MODEL_ID,
            DIM,
            _TIMEOUT,
            retries=int(os.getenv("EMBEDDING_RETRIES", "2")),
            binary_response=os.getenv(
                "EMBEDDING_BINARY_RESPONSE", "1" if _PROVIDER == "workstation" else "0"
            ).strip().lower()
            not in {"0", "false", "no", "off"},
        )
        backend.encode(["health check"])
        return backend
    raise ValueError(f"unsupported EMBEDDING_PROVIDER: {_PROVIDER}")


def _load(block: bool = True) -> _Backend | None:
    global _BACKEND, _TRIED, _MODEL_ID, DIM
    if _TRIED:
        return _BACKEND
    if not _LOCK.acquire(blocking=block):
        return None
    try:
        if _TRIED:
            return _BACKEND
        _TRIED = True
        try:
            _BACKEND = _build_backend()
            _MODEL_ID = _BACKEND.model_id
            DIM = _BACKEND.dimension
            print(f"[embedding] provider={_PROVIDER} model={_MODEL_ID} dim={DIM}")
        except Exception as exc:
            print(f"[embedding] initialization failed: {exc}")
            _BACKEND = None
        return _BACKEND
    finally:
        _LOCK.release()


def available() -> bool:
    return _load(block=False) is not None


def encode(texts: list[str]) -> list[list[float]] | None:
    if not texts:
        return []
    backend = _load()
    if backend is None:
        return None
    vectors = backend.encode(texts)
    global _MODEL_ID
    _MODEL_ID = backend.model_id
    return vectors


def encode_one(text: str) -> list[float] | None:
    result = encode([text])
    return result[0] if result else None


def provider() -> str:
    return _PROVIDER


def index_identity() -> str:
    return f"{_PROVIDER}:{_MODEL_ID}:{DIM}"
