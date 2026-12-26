"""Encapsulated in-memory LRU and bounded, symlink-guarded v2 disk cache I/O."""

from __future__ import annotations

import json
import os
import stat
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, Literal

from decision_model.cache import has_any_float
from essay_writer.workspace import durable
from essay_writer.workspace.paths import ARCHIVED_NAME, is_link
from essay_writer.workspace.paths import is_archived as is_archived_essay

AuditKind = Literal["plan", "claim", "claim_multimodal"]
AUDIT_CACHE_FILENAME: Final[str] = ".decision-audit-cache.json"
AUDIT_CACHE_LOCK_FILENAME: Final[str] = ".decision-audit-cache.lock"
AUDIT_CACHE_SCHEMA_VERSION: Final[int] = 2
MAX_PLAN_CACHE_ENTRIES: Final[int] = 64
MAX_CLAIM_CACHE_ENTRIES: Final[int] = 512
MAX_MULTIMODAL_CACHE_ENTRIES: Final[int] = 128
MAX_SENTINEL_CACHE_ENTRIES: Final[int] = 256
AUDIT_CACHE_NAMESPACE_CAPS: Final[dict[AuditKind, int]] = {
    "plan": MAX_PLAN_CACHE_ENTRIES,
    "claim": MAX_CLAIM_CACHE_ENTRIES,
    "claim_multimodal": MAX_MULTIMODAL_CACHE_ENTRIES,
}
CACHE_NAMESPACES: Final[tuple[AuditKind, ...]] = ("plan", "claim", "claim_multimodal")
MAX_AUDIT_CACHE_BYTES: Final[int] = 256 * 1024

CacheNamespaceState = tuple[dict[str, dict[str, Any]], list[str]]
CacheNamespaces = dict[AuditKind, CacheNamespaceState]
_MemBucket = OrderedDict[tuple[str, str], dict[str, Any]]
_MemItems = list[tuple[tuple[str, str], dict[str, Any]]]


class LoadedDiskCache(dict[AuditKind, CacheNamespaceState]):
    """Namespace mapping carrying optional top-level ``sentinel`` state from one disk read."""

    def __init__(
        self,
        namespaces: Mapping[AuditKind, CacheNamespaceState],
        sentinel: CacheNamespaceState | None = None,
    ) -> None:
        super().__init__(namespaces)
        self.sentinel: CacheNamespaceState = sentinel if sentinel is not None else ({}, [])


# Module-private process-local LRU state; never exported directly.
_STATE_LOCK = threading.Lock()
_NAMESPACES: dict[AuditKind, _MemBucket] = {}
_SENTINELS: _MemBucket = OrderedDict()


def _mem_dir_key(cache_dir: Path) -> str:
    try:
        return str(cache_dir.resolve())
    except OSError:
        return str(cache_dir)


def _is_flagged(entry: object) -> bool:
    return isinstance(entry, dict) and entry.get("flagged") is True


def _merge_sentinel_entry(existing: object, entry: Mapping[str, Any]) -> dict[str, Any]:
    merged = dict(entry)
    if _is_flagged(existing) and merged.get("flagged") is False:
        merged["flagged"] = True
    return merged


def _snapshot_bucket(bucket: _MemBucket | None, cache_dir: Path | None) -> _MemItems:
    if bucket is None:
        return []
    target_dir = _mem_dir_key(cache_dir) if cache_dir is not None else None
    return [(k, dict(v)) for k, v in bucket.items() if target_dir is None or k[0] == target_dir]


def _lookup_bucket[T](
    bucket: _MemBucket | None,
    mem_key: tuple[str, str],
    validator: Callable[[dict[str, Any]], T | None],
) -> T | None:
    if bucket is None or (mem_entry := bucket.get(mem_key)) is None:
        return None
    hit = validator(mem_entry)
    if hit is not None:
        bucket.move_to_end(mem_key)
    return hit


def clear_mem_cache() -> None:
    """Clear the process-local in-memory audit and sentinel LRU caches."""
    with _STATE_LOCK:
        _NAMESPACES.clear()
        _SENTINELS.clear()


def mem_cache_empty() -> bool:
    """Return True when both in-memory namespace and sentinel caches are empty."""
    with _STATE_LOCK:
        return not _NAMESPACES and not _SENTINELS


def snapshot_mem_items(audit_kind: AuditKind, *, cache_dir: Path | None = None) -> _MemItems:
    """Return shallow-copied ``((dir_key, cache_key), entry)`` pairs in LRU order."""
    with _STATE_LOCK:
        return _snapshot_bucket(_NAMESPACES.get(audit_kind), cache_dir)


def snapshot_mem_sentinel_items(*, cache_dir: Path | None = None) -> _MemItems:
    """Return shallow-copied sentinel cache pairs in LRU order."""
    with _STATE_LOCK:
        return _snapshot_bucket(_SENTINELS, cache_dir)


def lookup_mem_entry[T](
    cache_dir: Path,
    audit_kind: AuditKind,
    cache_key: str,
    val: Callable[[dict[str, Any]], T | None],
) -> T | None:
    """Validate and LRU-promote one in-memory namespace entry under the private lock."""
    with _STATE_LOCK:
        return _lookup_bucket(
            _NAMESPACES.get(audit_kind), (_mem_dir_key(cache_dir), cache_key), val
        )


def lookup_mem_sentinel_entry[T](
    cache_dir: Path, sentinel_key: str, val: Callable[[dict[str, Any]], T | None]
) -> T | None:
    """Validate and LRU-promote one in-memory sentinel entry under the private lock."""
    with _STATE_LOCK:
        return _lookup_bucket(_SENTINELS, (_mem_dir_key(cache_dir), sentinel_key), val)


def store_mem_entry(
    cache_dir: Path, audit_kind: AuditKind, cache_key: str, entry: Mapping[str, Any]
) -> None:
    """Store one float-free namespace entry in the bounded process-local LRU cache."""
    if has_any_float(entry):
        return
    mem_key = (_mem_dir_key(cache_dir), cache_key)
    cap = AUDIT_CACHE_NAMESPACE_CAPS[audit_kind]
    with _STATE_LOCK:
        ns_mem = _NAMESPACES.setdefault(audit_kind, OrderedDict())
        ns_mem[mem_key] = dict(entry)
        ns_mem.move_to_end(mem_key)
        while len(ns_mem) > cap:
            ns_mem.popitem(last=False)


def store_mem_sentinel_entry(cache_dir: Path, sentinel_key: str, entry: Mapping[str, Any]) -> None:
    """Store one float-free sentinel entry, preserving sticky ``flagged=True`` values."""
    if has_any_float(entry):
        return
    mem_key = (_mem_dir_key(cache_dir), sentinel_key)
    with _STATE_LOCK:
        _SENTINELS[mem_key] = _merge_sentinel_entry(_SENTINELS.get(mem_key), entry)
        _SENTINELS.move_to_end(mem_key)
        while len(_SENTINELS) > MAX_SENTINEL_CACHE_ENTRIES:
            evict_key = next((k for k, v in _SENTINELS.items() if not _is_flagged(v)), None)
            if evict_key is None:
                _SENTINELS.popitem(last=False)
            else:
                _SENTINELS.pop(evict_key, None)


def store_mem_entries(
    cache_dir: Path,
    items: Sequence[tuple[AuditKind, str, Mapping[str, Any]]],
    sentinel_items: Sequence[tuple[str, Mapping[str, Any]]] = (),
) -> None:
    """Store validated namespace and sentinel entries in the in-memory cache."""
    for audit_kind, cache_key, entry in items:
        store_mem_entry(cache_dir, audit_kind, cache_key, entry)
    for s_key, s_entry in sentinel_items:
        store_mem_sentinel_entry(cache_dir, s_key, s_entry)


def is_safe_regular_dir(directory: Path) -> bool:
    """Return True when ``directory`` is a real directory with no symlink/junction ancestors."""
    try:
        if is_link(directory):
            return False
        starts = (
            (directory.parent, Path.cwd()) if not directory.is_absolute() else (directory.parent,)
        )
        for start in starts:
            cur = start
            while True:
                if is_link(cur) and not durable.is_allowed_os_link(cur):
                    return False
                if cur.parent == cur:
                    break
                cur = cur.parent
        st = directory.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode)


def is_archived_dir(cache_dir: Path, essay_id: str) -> bool:
    """Return True when ``cache_dir`` or ``essay_id`` represents a read-only archived essay."""
    marker = cache_dir / ARCHIVED_NAME
    try:
        if is_link(marker) or marker.exists():
            return True
    except OSError:
        return True
    try:
        return is_archived_essay(essay_id)
    except ValueError:
        return False


def _is_regular_or_missing(path: Path) -> bool:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode)


def empty_cache_namespaces() -> CacheNamespaces:
    """Return fresh empty state mappings for all v2 cache namespaces."""
    return {ns: ({}, []) for ns in CACHE_NAMESPACES}


def prune_cache_state(entries: Mapping[str, Any], order: Sequence[Any]) -> CacheNamespaceState:
    """Drop orphan, non-dict, and duplicate keys while preserving most-recent order."""
    clean_entries = {k: v for k, v in entries.items() if isinstance(k, str) and isinstance(v, dict)}
    seen: set[str] = set()
    clean_rev: list[str] = []
    for k in reversed(order):
        if isinstance(k, str) and k in clean_entries and k not in seen:
            seen.add(k)
            clean_rev.append(k)
    clean_rev.reverse()
    return {k: clean_entries[k] for k in clean_rev}, clean_rev


def _is_bounded_regular_stat(st: os.stat_result, max_bytes: int) -> bool:
    return not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode) and 0 < st.st_size <= max_bytes


def _prune_ns_obj(obj: object) -> CacheNamespaceState | None:
    if not isinstance(obj, dict):
        return None
    entries, order = obj.get("entries"), obj.get("order")
    if isinstance(entries, dict) and isinstance(order, list):
        return prune_cache_state(entries, order)
    return None


def read_bounded_json_dict(
    path: Path | str,
    *,
    max_bytes: int,
    dir_fd: int | None = None,
) -> dict[str, Any] | None:
    """Read a regular, non-symlink/junction, bounded UTF-8 JSON object rejecting all floats."""
    name = path.name if isinstance(path, Path) else path
    try:
        if dir_fd is not None:
            if not name or "/" in name or "\\" in name or name in {".", ".."}:
                return None
            st = os.lstat(name, dir_fd=dir_fd)
        else:
            child_path = Path(path)
            if is_link(child_path):
                return None
            st = child_path.lstat()
    except OSError:
        return None
    if not _is_bounded_regular_stat(st, max_bytes):
        return None
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(name, flags, dir_fd=dir_fd) if dir_fd is not None else os.open(path, flags)
    except OSError:
        return None
    try:
        fst = os.fstat(fd)
        if not _is_bounded_regular_stat(fst, max_bytes):
            return None
        if dir_fd is None and not os.path.samestat(st, fst):
            return None
        chunks: list[bytes] = []
        total = 0
        while chunk := os.read(fd, 8192):
            total += len(chunk)
            if total > max_bytes:
                return None
            chunks.append(chunk)
        raw_bytes = b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
        return None
    return payload if isinstance(payload, dict) and not has_any_float(payload) else None


def parse_disk_cache_payload(payload: dict[str, Any] | None) -> LoadedDiskCache | None:
    """Parse a decoded schema-v2 disk cache dictionary into pruned namespace and sentinel state."""
    if payload is None or payload.get("schema_version") != AUDIT_CACHE_SCHEMA_VERSION:
        return None
    raw_namespaces = payload.get("namespaces")
    if not isinstance(raw_namespaces, dict):
        return None
    parsed = empty_cache_namespaces()
    for ns in CACHE_NAMESPACES:
        if (ns_state := _prune_ns_obj(raw_namespaces.get(ns))) is not None:
            parsed[ns] = ns_state
    sentinel_state = _prune_ns_obj(payload.get("sentinel")) or ({}, [])
    return LoadedDiskCache(parsed, sentinel_state)


def read_disk_cache(cache_dir: Path) -> LoadedDiskCache | None:
    """Load and parse the schema-v2 audit cache from ``cache_dir`` if safe and valid."""
    if not is_safe_regular_dir(cache_dir):
        return None
    payload = read_bounded_json_dict(
        cache_dir / AUDIT_CACHE_FILENAME, max_bytes=MAX_AUDIT_CACHE_BYTES
    )
    return parse_disk_cache_payload(payload)


def evict_one_sentinel_entry(s_entries: dict[str, dict[str, Any]], s_order: list[str]) -> bool:
    """Evict the oldest unflagged sentinel entry first, falling back to the oldest overall."""
    if not s_order:
        return False
    idx = next((i for i, k in enumerate(s_order) if not _is_flagged(s_entries.get(k))), 0)
    s_entries.pop(s_order.pop(idx), None)
    return True


def serialize_and_fit_cache_v2(
    namespaces: CacheNamespaces,
    sentinel: CacheNamespaceState | None = None,
    *,
    max_bytes: int = MAX_AUDIT_CACHE_BYTES,
) -> str | None:
    """Cap, prune, and serialize schema-v2 cache state to fit within ``max_bytes``."""
    for ns in CACHE_NAMESPACES:
        pruned_entries, clean_order = prune_cache_state(*namespaces[ns])
        cap = AUDIT_CACHE_NAMESPACE_CAPS[ns]
        while len(clean_order) > cap:
            pruned_entries.pop(clean_order.pop(0), None)
        namespaces[ns] = (pruned_entries, clean_order)
    s_entries, s_order = prune_cache_state(*sentinel) if sentinel is not None else ({}, [])
    while len(s_order) > MAX_SENTINEL_CACHE_ENTRIES and evict_one_sentinel_entry(
        s_entries, s_order
    ):
        pass

    def _encode() -> str:
        ns_doc = {
            ns: {"entries": namespaces[ns][0], "order": namespaces[ns][1]}
            for ns in CACHE_NAMESPACES
        }
        doc: dict[str, Any] = {"schema_version": AUDIT_CACHE_SCHEMA_VERSION, "namespaces": ns_doc}
        if s_order:
            doc["sentinel"] = {"entries": s_entries, "order": s_order}
        return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"

    payload_text = _encode()
    while len(payload_text.encode("utf-8")) > max_bytes:
        candidates = [
            (len(namespaces[ns][1]), AUDIT_CACHE_NAMESPACE_CAPS[ns], ns)
            for ns in CACHE_NAMESPACES
            if namespaces[ns][1]
        ]
        if candidates:
            _, _, victim_ns = max(candidates)
            v_entries, v_order = namespaces[victim_ns]
            v_entries.pop(v_order.pop(0), None)
        elif not s_order or not evict_one_sentinel_entry(s_entries, s_order):
            return None
        payload_text = _encode()
    return payload_text


def write_disk_cache_many(
    cache_dir: Path,
    essay_id: str,
    validated_items: Sequence[tuple[AuditKind, str, dict[str, Any]]],
    validated_sentinel: Sequence[tuple[str, dict[str, Any]]] = (),
    *,
    force_memory_only: bool = False,
    max_bytes: int = MAX_AUDIT_CACHE_BYTES,
) -> None:
    """Persist validated entries atomically under a 0600 file lock, or fall back to memory."""
    if not validated_items and not validated_sentinel:
        return

    def _fallback() -> None:
        store_mem_entries(cache_dir, validated_items, validated_sentinel)

    cache_path = cache_dir / AUDIT_CACHE_FILENAME
    lock_path = cache_dir / AUDIT_CACHE_LOCK_FILENAME
    if (
        force_memory_only
        or not is_safe_regular_dir(cache_dir)
        or is_archived_dir(cache_dir, essay_id)
        or durable.repo_save_refused(cache_path)
        or not _is_regular_or_missing(cache_path)
        or not _is_regular_or_missing(lock_path)
    ):
        _fallback()
        return

    try:
        durable.refuse_repo_write(cache_path)
        with durable.file_lock(lock_path, file_mode=0o600):
            if not is_safe_regular_dir(cache_dir) or not _is_regular_or_missing(cache_path):
                _fallback()
                return
            loaded = read_disk_cache(cache_dir)
            namespaces: CacheNamespaces = (
                dict(loaded) if loaded is not None else empty_cache_namespaces()
            )
            raw_sent: CacheNamespaceState = (
                loaded.sentinel if isinstance(loaded, LoadedDiskCache) else ({}, [])
            )
            s_entries: dict[str, dict[str, Any]] = dict(raw_sent[0])
            s_order: list[str] = list(raw_sent[1])
            for audit_kind, cache_key, entry in validated_items:
                entries, order = namespaces[audit_kind]
                entries[cache_key] = dict(entry)
                namespaces[audit_kind] = (
                    entries,
                    [k for k in order if k != cache_key and k in entries] + [cache_key],
                )
            for s_key, s_entry in validated_sentinel:
                s_entries[s_key] = _merge_sentinel_entry(s_entries.get(s_key), s_entry)
                s_order = [k for k in s_order if k != s_key and k in s_entries] + [s_key]
            payload_text = serialize_and_fit_cache_v2(
                namespaces, (s_entries, s_order), max_bytes=max_bytes
            )
            if payload_text is None:
                _fallback()
                return
            durable.replace_secret_text(cache_path, payload_text)
    except (OSError, durable.RepoSaveRefused, RuntimeError):
        _fallback()
