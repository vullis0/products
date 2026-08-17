"""Authoritative file storage shared by workstation and local development."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import httpx


class StorageError(RuntimeError):
    pass


def data_root() -> Path:
    configured = (os.getenv("YSGK_DATA_ROOT") or "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    db_path = os.getenv("YSGK_DB_PATH")
    if db_path:
        return Path(db_path).expanduser().resolve().parent
    return (Path(__file__).resolve().parent.parent / "data").resolve()


def remote_enabled() -> bool:
    return (os.getenv("YSGK_RUNTIME_ROLE") or "standalone").strip().lower() == "local-dev"


def normalize_ref(value: str) -> str:
    raw = (value or "").strip().replace("\\", "/")
    path = PurePosixPath(raw)
    if not raw or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise StorageError("文件引用不是受管的相对路径")
    return path.as_posix()


def local_path(ref: str) -> Path:
    normalized = normalize_ref(ref)
    root = data_root()
    candidate = (root / normalized).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise StorageError("文件引用超出受管数据目录") from exc
    return candidate


def _cache_path(ref: str) -> Path:
    root = (
        Path(os.getenv("YSGK_STORAGE_CACHE_DIR") or "")
        if os.getenv("YSGK_STORAGE_CACHE_DIR")
        else Path(__file__).resolve().parent.parent / ".scratch" / "workstation-files"
    ).expanduser().resolve()
    candidate = (root / normalize_ref(ref)).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise StorageError("文件缓存路径越界") from exc
    return candidate


def _remote_request(method: str, ref: str, *, content: bytes | None = None) -> httpx.Response:
    base = (os.getenv("YSGK_STORAGE_BASE_URL") or "").strip().rstrip("/")
    token = (os.getenv("YSGK_STORAGE_TOKEN") or "").strip()
    if not base or not token:
        raise StorageError("本地开发缺少工作站文件存储配置")
    url = f"{base}/internal/storage/{quote(normalize_ref(ref), safe='/')}"
    try:
        return httpx.request(
            method,
            url,
            headers={"X-YSGK-Storage-Token": token},
            content=content,
            timeout=120.0,
            follow_redirects=False,
        )
    except httpx.HTTPError as exc:
        raise StorageError(f"工作站文件存储不可用: {exc}") from exc


def exists(ref: str) -> bool:
    if not remote_enabled():
        return local_path(ref).is_file()
    response = _remote_request("HEAD", ref)
    if response.status_code == 404:
        return False
    if response.status_code != 200:
        raise StorageError(f"工作站文件检查失败: HTTP {response.status_code}")
    return True


def read_bytes(ref: str) -> bytes:
    if not remote_enabled():
        return local_path(ref).read_bytes()
    response = _remote_request("GET", ref)
    if response.status_code == 404:
        raise FileNotFoundError(normalize_ref(ref))
    if response.status_code != 200:
        raise StorageError(f"工作站文件读取失败: HTTP {response.status_code}")
    return response.content


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def write_bytes(ref: str, data: bytes) -> None:
    if not remote_enabled():
        _atomic_write(local_path(ref), data)
        return
    response = _remote_request("PUT", ref, content=data)
    if response.status_code not in {200, 201, 204}:
        raise StorageError(f"工作站文件写入失败: HTTP {response.status_code}")
    _atomic_write(_cache_path(ref), data)


def write_text(ref: str, value: str, *, encoding: str = "utf-8") -> None:
    write_bytes(ref, value.encode(encoding))


def delete(ref: str) -> None:
    if not remote_enabled():
        local_path(ref).unlink(missing_ok=True)
        return
    response = _remote_request("DELETE", ref)
    if response.status_code not in {200, 204, 404}:
        raise StorageError(f"工作站文件删除失败: HTTP {response.status_code}")
    _cache_path(ref).unlink(missing_ok=True)


def materialize(ref: str) -> Path:
    if not remote_enabled():
        return local_path(ref)
    target = _cache_path(ref)
    try:
        payload = read_bytes(ref)
    except FileNotFoundError:
        target.unlink(missing_ok=True)
        return target
    _atomic_write(target, payload)
    return target
