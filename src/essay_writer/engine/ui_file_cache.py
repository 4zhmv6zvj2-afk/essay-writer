"""Bounded thread-safe LRU caches for Companion UI file verification and PDF page projections.

Maintains two distinct cache classes:
1. Read-only UI stat-keyed SHA-256 caches (``read_ui_cached_pdf_sha256``,
   ``verify_ui_deliverable_zip_fd``): strictly for read-only Companion UI
   projections after live symlink/confinement, ``O_NOFOLLOW``, ``fstat``,
   ``samestat``, and file-magic validation on the open descriptor. Never used
   by write, compile, or gate verification paths.
2. Live-SHA-keyed PDF page-index projection cache
   (``cached_pdf_page_index_and_total``): keyed on ``(path, dev, ino, mtime_ns,
   size, actual_sha256, gaps_stat)`` where ``actual_sha256`` is always verified
   before lookup (live uncached SHA-256 for compile/gate callers, stat-cached UI
   SHA-256 for UI page maps).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import stat
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

_UI_CACHE_MAX: Final[int] = 256
_OOXML_ZIP_MAGIC: Final[bytes] = b"PK\x03\x04"
_READ_CHUNK_BYTES: Final[int] = 65536
_MAX_DELIVERABLE_BYTES: Final[int] = 100 * 1024 * 1024

_PDF_PAGE_INDEX_CACHE_LOCK: Final[threading.Lock] = threading.Lock()
_PDF_PAGE_INDEX_CACHE: OrderedDict[
    tuple[str, int, int, int, int, str, tuple[int, int]],
    tuple[Mapping[str, tuple[int, int]], int],
] = OrderedDict()

_UI_PDF_SHA_CACHE_LOCK: Final[threading.Lock] = threading.Lock()
_UI_PDF_SHA_CACHE: OrderedDict[tuple[str, int, int, int, int], str] = OrderedDict()

_UI_DELIVERABLE_CACHE_LOCK: Final[threading.Lock] = threading.Lock()
_UI_DELIVERABLE_CACHE: OrderedDict[tuple[str, int, int, int, int, str], bool] = OrderedDict()


def _lru_get[K, V](lock: threading.Lock, cache: OrderedDict[K, V], key: K) -> V | None:
    with lock:
        hit = cache.get(key)
        if hit is not None:
            cache.move_to_end(key)
        return hit


def _lru_put[K, V](lock: threading.Lock, cache: OrderedDict[K, V], key: K, value: V) -> None:
    with lock:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > _UI_CACHE_MAX:
            cache.popitem(last=False)


def cached_pdf_page_index_and_total(
    target: Path,
    st: os.stat_result,
    actual_sha: str,
    gaps_sig: tuple[int, int],
    *,
    cite_essay_id: str | None,
    extract_fn: Callable[..., tuple[Mapping[str, tuple[int, int]], int]],
) -> tuple[Mapping[str, tuple[int, int]], int]:
    """Return cached or freshly extracted ``(index_map, total_pages)`` with zero disk writes."""
    cache_key = (
        str(target),
        st.st_dev,
        st.st_ino,
        st.st_mtime_ns,
        st.st_size,
        actual_sha,
        gaps_sig,
    )
    cached = _lru_get(_PDF_PAGE_INDEX_CACHE_LOCK, _PDF_PAGE_INDEX_CACHE, cache_key)
    if cached is not None:
        return cached
    page_index_map, total_pages = extract_fn(target, essay_id=cite_essay_id)
    frozen_entry: tuple[Mapping[str, tuple[int, int]], int] = (
        MappingProxyType(dict(page_index_map)),
        total_pages,
    )
    _lru_put(_PDF_PAGE_INDEX_CACHE_LOCK, _PDF_PAGE_INDEX_CACHE, cache_key, frozen_entry)
    return frozen_entry


def read_ui_cached_pdf_sha256(
    target: Path,
    *,
    max_bytes: int,
    read_regular_pdf_fn: Callable[..., Any],
) -> tuple[os.stat_result, str] | None:
    """Probe a confined PDF live (``O_NOFOLLOW`` + ``samestat`` + magic), then consult UI SHA cache."""
    probe = read_regular_pdf_fn(
        target,
        max_bytes=max_bytes,
        require_nonempty=True,
        require_pdf_magic=True,
        compute_sha256=False,
        return_bytes=False,
    )
    st = probe.stat_result
    cache_key = (str(target), st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
    cached_sha = _lru_get(_UI_PDF_SHA_CACHE_LOCK, _UI_PDF_SHA_CACHE, cache_key)
    if cached_sha is not None:
        return st, cached_sha

    hashed = read_regular_pdf_fn(
        target,
        max_bytes=max_bytes,
        require_nonempty=True,
        require_pdf_magic=True,
        compute_sha256=True,
        return_bytes=False,
    )
    if hashed.sha256 is None:
        return None
    hashed_st = hashed.stat_result
    hashed_key = (
        str(target),
        hashed_st.st_dev,
        hashed_st.st_ino,
        hashed_st.st_mtime_ns,
        hashed_st.st_size,
    )
    _lru_put(_UI_PDF_SHA_CACHE_LOCK, _UI_PDF_SHA_CACHE, hashed_key, hashed.sha256)
    return hashed_st, hashed.sha256


def verify_ui_deliverable_zip_fd(
    fd: int,
    expected_sha256: str,
    *,
    candidate: Path | None = None,
    max_bytes: int = _MAX_DELIVERABLE_BYTES,
) -> bool:
    """Verify regular file, live OOXML magic, and SHA-256 on ``fd`` with optional UI stat cache."""
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > max_bytes:
            return False

        head = b""
        while len(head) < 4:
            chunk = os.read(fd, 4 - len(head))
            if not chunk:
                break
            head += chunk
        if head != _OOXML_ZIP_MAGIC:
            return False

        expected_norm = expected_sha256.lower()
        cache_key: tuple[str, int, int, int, int, str] | None = None
        if candidate is not None:
            cache_key = (
                str(candidate),
                st.st_dev,
                st.st_ino,
                st.st_mtime_ns,
                st.st_size,
                expected_norm,
            )
            if _lru_get(_UI_DELIVERABLE_CACHE_LOCK, _UI_DELIVERABLE_CACHE, cache_key) is True:
                return True

        hasher = hashlib.sha256(head)
        total = len(head)
        while True:
            chunk = os.read(fd, _READ_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                return False
            hasher.update(chunk)
        matched = hmac.compare_digest(hasher.hexdigest().lower(), expected_norm)
        if matched and cache_key is not None:
            _lru_put(_UI_DELIVERABLE_CACHE_LOCK, _UI_DELIVERABLE_CACHE, cache_key, True)
        return matched
    except OSError:
        return False
