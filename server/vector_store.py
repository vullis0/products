"""Vector storage providers.

SQLite remains the local development fallback. In Milvus mode SQLite stores only
the chunk text and an index marker; vector values live in the remote collection.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

import httpx

from . import embedding


@dataclass(frozen=True)
class SearchHit:
    ref_id: int
    source: str
    kind: str
    model: str
    score: float


class MilvusStore:
    def __init__(
        self,
        base_url: str,
        database: str,
        collection: str,
        dimension: int,
        token: str = "",
        timeout: float = 30,
        search_ef: int = 64,
        retries: int = 2,
        client: httpx.Client | None = None,
    ) -> None:
        if not base_url:
            raise ValueError("MILVUS_BASE_URL is required")
        headers = {"Authorization": f"Bearer {token}"} if token else None
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout
        )
        self.database = database
        self.collection = collection
        self.dimension = dimension
        self.search_ef = search_ef
        self.retries = max(0, retries)

    def _post(self, path: str, payload: dict) -> dict:
        response = None
        for attempt in range(self.retries + 1):
            try:
                response = self._client.post(path, json=payload)
                if response.status_code not in {429, 502, 503, 504}:
                    break
            except httpx.TransportError:
                if attempt >= self.retries:
                    raise
            if attempt < self.retries:
                time.sleep(0.25 * (2 ** attempt))
        assert response is not None
        response.raise_for_status()
        body = response.json()
        if body.get("code") != 0:
            raise RuntimeError(
                f"Milvus request failed for {path}: code={body.get('code')} "
                f"message={body.get('message') or body.get('data')}"
            )
        data = body.get("data")
        return data if isinstance(data, dict) else {"items": data}

    def ensure_ready(self, auto_create: bool = False) -> None:
        databases = self._post("/v2/vectordb/databases/list", {}).get("items") or []
        if self.database not in databases:
            if not auto_create:
                raise RuntimeError(f"Milvus database does not exist: {self.database}")
            self._post("/v2/vectordb/databases/create", {"dbName": self.database})

        collections = self._post(
            "/v2/vectordb/collections/list", {"dbName": self.database}
        ).get("items") or []
        if self.collection not in collections:
            if not auto_create:
                raise RuntimeError(f"Milvus collection does not exist: {self.collection}")
            self._create_collection()

        description = self._post(
            "/v2/vectordb/collections/describe",
            {"dbName": self.database, "collectionName": self.collection},
        )
        vector_field = next(
            (field for field in description.get("fields", []) if field.get("name") == "vector"),
            None,
        )
        params = {
            item.get("key"): item.get("value")
            for item in (vector_field or {}).get("params", [])
        }
        actual_dim = int(params.get("dim", 0))
        if actual_dim != self.dimension:
            raise RuntimeError(
                f"Milvus collection dimension mismatch: expected {self.dimension}, got {actual_dim}"
            )

    def _create_collection(self) -> None:
        field = lambda name, data_type, **extra: {
            "fieldName": name,
            "dataType": data_type,
            **extra,
        }
        payload = {
            "dbName": self.database,
            "collectionName": self.collection,
            "schema": {
                "autoID": False,
                "enableDynamicField": False,
                "fields": [
                    field(
                        "chunk_key",
                        "VarChar",
                        isPrimary=True,
                        elementTypeParams={"max_length": "128"},
                    ),
                    field("source", "VarChar", elementTypeParams={"max_length": "16"}),
                    field("ref_id", "Int64"),
                    field("kind", "VarChar", elementTypeParams={"max_length": "32"}),
                    field("model", "VarChar", elementTypeParams={"max_length": "128"}),
                    field(
                        "vector",
                        "FloatVector",
                        elementTypeParams={"dim": str(self.dimension)},
                    ),
                ],
            },
            "indexParams": [
                {
                    "fieldName": "vector",
                    "indexName": "vector_hnsw",
                    "metricType": "COSINE",
                    "indexType": "HNSW",
                    "params": {"M": 16, "efConstruction": 200},
                }
            ],
        }
        self._post("/v2/vectordb/collections/create", payload)

    def upsert(self, source: str, records: list[dict]) -> int:
        if not records:
            return 0
        data = [
            {
                "chunk_key": f"{source}:{int(record['ref_id'])}",
                "source": source,
                "ref_id": int(record["ref_id"]),
                "kind": str(record.get("kind") or source),
                "model": str(record["model"]),
                "vector": record["vector"],
            }
            for record in records
        ]
        result = self._post(
            "/v2/vectordb/entities/upsert",
            {
                "dbName": self.database,
                "collectionName": self.collection,
                "data": data,
            },
        )
        return int(result.get("upsertCount", 0))

    @staticmethod
    def _literal(value: str) -> str:
        return json.dumps(value, ensure_ascii=False)

    def search(
        self,
        vector: list[float],
        source: str,
        limit: int,
        kinds: set[str] | None = None,
        ref_ids: list[int] | None = None,
    ) -> list[SearchHit]:
        limit = int(limit)
        if limit < 1:
            raise ValueError("Milvus search limit must be positive")
        # HNSW requires the explored candidate count to cover the requested top-k.
        # Application recall can expand k substantially (for example 80 * 12), so
        # a fixed ef silently becomes invalid as soon as limit exceeds the default.
        effective_ef = max(self.search_ef, limit)
        filters = [f"source == {self._literal(source)}"]
        if kinds:
            values = ",".join(self._literal(value) for value in sorted(kinds))
            filters.append(f"kind in [{values}]")
        if ref_ids is not None:
            ids = ",".join(str(int(value)) for value in ref_ids)
            if not ids:
                return []
            filters.append(f"ref_id in [{ids}]")
        result = self._post(
            "/v2/vectordb/entities/search",
            {
                "dbName": self.database,
                "collectionName": self.collection,
                "data": [vector],
                "annsField": "vector",
                "filter": " and ".join(filters),
                "limit": limit,
                "outputFields": ["source", "ref_id", "kind", "model"],
                "consistencyLevel": "Strong",
                "searchParams": {"params": {"ef": effective_ef}},
            },
        )
        return [
            SearchHit(
                ref_id=int(item["ref_id"]),
                source=str(item["source"]),
                kind=str(item.get("kind") or ""),
                model=str(item.get("model") or ""),
                score=float(item["distance"]),
            )
            for item in (result.get("items") or [])
        ]

    def delete(self, source: str, ref_ids: list[int]) -> int:
        total = 0
        unique_ids = list(dict.fromkeys(int(value) for value in ref_ids))
        for start in range(0, len(unique_ids), 500):
            batch = unique_ids[start : start + 500]
            values = ",".join(str(value) for value in batch)
            result = self._post(
                "/v2/vectordb/entities/delete",
                {
                    "dbName": self.database,
                    "collectionName": self.collection,
                    "filter": f"source == {self._literal(source)} and ref_id in [{values}]",
                },
            )
            total += int(result.get("deleteCount", 0))
        return total


_PROVIDER = os.getenv("VECTOR_STORE_PROVIDER", "sqlite").strip().lower()
_STORE: MilvusStore | None = None


def provider() -> str:
    return _PROVIDER


def is_milvus() -> bool:
    return _PROVIDER == "milvus"


def get() -> MilvusStore | None:
    global _STORE
    if not is_milvus():
        return None
    if _STORE is None:
        _STORE = MilvusStore(
            base_url=os.getenv("MILVUS_BASE_URL", ""),
            database=os.getenv("MILVUS_DATABASE", "taishun_ysgk"),
            collection=os.getenv("MILVUS_COLLECTION", "ysgk_bge_m3_v1"),
            dimension=embedding.DIM,
            token=os.getenv("MILVUS_TOKEN", ""),
            timeout=float(os.getenv("MILVUS_TIMEOUT", "30")),
            search_ef=int(os.getenv("MILVUS_SEARCH_EF", "64")),
            retries=int(os.getenv("MILVUS_RETRIES", "2")),
        )
    return _STORE


def ensure_ready() -> None:
    store = get()
    if store is not None:
        store.ensure_ready(os.getenv("MILVUS_AUTO_CREATE", "0") == "1")


def index_marker() -> str:
    store = get()
    if store is None:
        return embedding._MODEL_ID
    return (
        f"milvus:{store.database}:{store.collection}:"
        f"{embedding._MODEL_ID}:{embedding.DIM}"
    )


def status() -> dict:
    store = get()
    if store is None:
        return {"provider": "sqlite"}
    return {
        "provider": "milvus",
        "database": store.database,
        "collection": store.collection,
        "dimension": store.dimension,
    }
