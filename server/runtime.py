"""Runtime ownership policy for standalone, workstation, and local development."""

from __future__ import annotations

import os
from dataclasses import dataclass


STANDALONE = "standalone"
WORKSTATION = "workstation"
LOCAL_DEV = "local-dev"
_ROLES = {STANDALONE, WORKSTATION, LOCAL_DEV}


@dataclass(frozen=True)
class RuntimePolicy:
    role: str
    owns_schema: bool
    owns_background_jobs: bool

    @property
    def uses_shared_data(self) -> bool:
        return self.role in {WORKSTATION, LOCAL_DEV}


def current() -> RuntimePolicy:
    role = os.getenv("YSGK_RUNTIME_ROLE", STANDALONE).strip().lower() or STANDALONE
    if role not in _ROLES:
        choices = ", ".join(sorted(_ROLES))
        raise RuntimeError(f"YSGK_RUNTIME_ROLE 必须是以下值之一: {choices}")
    if role == LOCAL_DEV:
        database = os.getenv("YSGK_DB_BACKEND", "sqlite").strip().lower()
        vector_store = os.getenv("VECTOR_STORE_PROVIDER", "sqlite").strip().lower()
        if database != "postgres":
            raise RuntimeError("local-dev 必须配置 YSGK_DB_BACKEND=postgres，禁止回退本地 SQLite")
        if vector_store != "milvus":
            raise RuntimeError("local-dev 必须配置 VECTOR_STORE_PROVIDER=milvus，禁止创建本地向量副本")
        if not (os.getenv("YSGK_STORAGE_BASE_URL") or "").strip():
            raise RuntimeError("local-dev 必须配置 YSGK_STORAGE_BASE_URL，禁止把附件写入本地副本")
        if not (os.getenv("YSGK_STORAGE_TOKEN") or "").strip():
            raise RuntimeError("local-dev 必须配置 YSGK_STORAGE_TOKEN，禁止把附件写入本地副本")
    owns_background_jobs = role in {STANDALONE, WORKSTATION}
    return RuntimePolicy(
        role=role,
        owns_schema=owns_background_jobs,
        owns_background_jobs=owns_background_jobs,
    )


def status() -> dict:
    policy = current()
    return {
        "role": policy.role,
        "shared_data": policy.uses_shared_data,
        "schema_owner": policy.owns_schema,
        "background_job_owner": policy.owns_background_jobs,
        "database_backend": os.getenv("YSGK_DB_BACKEND", "sqlite").strip().lower(),
        "vector_store_provider": os.getenv("VECTOR_STORE_PROVIDER", "sqlite").strip().lower(),
    }
