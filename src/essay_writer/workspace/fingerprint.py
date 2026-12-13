"""Canonical JSON for Confirm identity. Same arguments, same digest."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value: Any) -> str:
    return hashlib.sha256(dump(value).encode("utf-8")).hexdigest()


def file_sha256(path: Any) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def file_stat_stamp(path: Any) -> tuple[int, int]:
    """Return ``(mtime_ns, size)`` for sidecar cache freshness checks."""
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size
