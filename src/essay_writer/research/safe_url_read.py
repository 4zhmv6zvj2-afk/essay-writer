"""Bounded stream-reading and HTTP 429 quota-cap helpers for ``safe_url``."""

from __future__ import annotations

import json
import math
import time
from typing import Any

READ_CHUNK = 64 * 1024
QUOTA_INSPECT_BYTES = 16_384

_QUOTA_CAP_PHRASES = (
    "hard_cap_reached",
    "hard cap",
    "usage cap",
    "usage limit",
    "monthly cap",
    "monthly limit",
    "credit limit",
    "credits exhausted",
    "out of credits",
    "plan limit",
    "spending limit",
)
_QUOTA_QUALIFIERS = ("cap", "limit", "exceed", "reach", "exhaust", "period", "usage")


def is_quota_cap_text(text: str) -> bool:
    """True when error text describes a billing or usage quota cap rather than transient throttling."""
    if not isinstance(text, str) or not text.strip():
        return False
    folded = text.casefold()
    if any(phrase in folded for phrase in _QUOTA_CAP_PHRASES):
        return True
    if "billing" in folded and any(word in folded for word in _QUOTA_QUALIFIERS):
        return True
    return "quota" in folded and any(word in folded for word in _QUOTA_QUALIFIERS)


def is_quota_cap_body(body: bytes) -> bool:
    """True when an HTTP 429 body signals a billing or quota cap."""
    if not body:
        return False
    sample = body[:QUOTA_INSPECT_BYTES].decode("utf-8", errors="ignore")
    if not sample.strip():
        return False
    try:
        payload = json.loads(sample)
    except (json.JSONDecodeError, RecursionError, ValueError):
        payload = None
    if isinstance(payload, dict):
        for key in ("error", "code", "type", "detail", "message"):
            value = payload.get(key)
            if isinstance(value, str) and is_quota_cap_text(value):
                return True
            if isinstance(value, dict):
                for nested_key in ("code", "type", "detail", "message"):
                    nested_val = value.get(nested_key)
                    if isinstance(nested_val, str) and is_quota_cap_text(nested_val):
                        return True
    return is_quota_cap_text(sample)


def header_value(headers: Any, name: str) -> str | None:
    """Read a header case-insensitively from a mapping-like headers object."""
    getter = getattr(headers, "get", None)
    if not callable(getter):
        return None
    value = getter(name)
    if value is None:
        value = getter(name.casefold())
    return None if value is None else str(value)


def declared_too_large(headers: Any, max_bytes: int) -> bool:
    """True when Content-Length parses as an integer greater than ``max_bytes``."""
    declared = header_value(headers, "Content-Length")
    if declared is None:
        return False
    try:
        length = int(declared.strip())
    except ValueError:
        return False
    return length > max_bytes


def find_socket(raw: Any) -> Any:
    """Walk response wrapper layers to locate an underlying socket with ``settimeout``."""
    seen: set[int] = set()
    cur = raw
    for _ in range(6):
        if cur is None or id(cur) in seen:
            return None
        seen.add(id(cur))
        if callable(getattr(cur, "settimeout", None)):
            return cur
        nxt = None
        for attr in ("_sock", "sock", "raw", "fp"):
            candidate = getattr(cur, attr, None)
            if candidate is not None and id(candidate) not in seen:
                nxt = candidate
                break
        if nxt is None:
            return None
        cur = nxt
    return None


def read_single_chunk(raw: Any, size: int) -> bytes:
    """Prefer single-recv ``read1()`` (or ``raw.fp.read1()``) before falling back to ``read()``."""
    read1 = getattr(raw, "read1", None)
    if callable(read1):
        return read1(size)
    fp = getattr(raw, "fp", None)
    fp_read1 = getattr(fp, "read1", None)
    if callable(fp_read1):
        return fp_read1(size)
    return raw.read(size)


def read_capped_stream(
    raw: Any,
    headers: Any,
    max_bytes: int,
    *,
    too_large_cls: type[Exception],
    too_large_copy: str,
    clock: Any = None,
    read_budget: float | None = None,
    deadline_at: float | None = None,
    truncate: bool = False,
) -> bytes:
    """Read a response stream using single-recv reads and shrinking socket timeouts."""
    if not truncate and declared_too_large(headers, max_bytes):
        raise too_large_cls(too_large_copy)
    now_fn = clock.now if clock is not None else time.monotonic
    deadline: float | None = None
    if clock is not None and read_budget is not None and read_budget > 0:
        deadline = clock.now() + float(read_budget)
    if deadline_at is not None:
        deadline = deadline_at if deadline is None else min(deadline, deadline_at)
    sock = find_socket(raw) if deadline is not None else None
    initial_timeout: float | None = None
    if sock is not None:
        get_timeout = getattr(sock, "gettimeout", None)
        if callable(get_timeout):
            try:
                raw_timeout = get_timeout()
            except OSError:
                raw_timeout = None
            if (
                isinstance(raw_timeout, (int, float))
                and not isinstance(raw_timeout, bool)
                and math.isfinite(raw_timeout)
                and raw_timeout > 0
            ):
                initial_timeout = float(raw_timeout)
    chunks: list[bytes] = []
    total = 0
    while True:
        if deadline is not None:
            remaining = deadline - now_fn()
            if remaining <= 0:
                raise TimeoutError("read deadline exceeded")
            if sock is not None:
                bounded = (
                    min(initial_timeout, remaining) if initial_timeout is not None else remaining
                )
                try:
                    sock.settimeout(max(0.001, bounded))
                except OSError:
                    pass
        ask = min(READ_CHUNK, max_bytes - total) if truncate else READ_CHUNK
        if truncate and ask <= 0:
            break
        chunk = read_single_chunk(raw, ask)
        if not chunk:
            break
        if deadline is not None and now_fn() > deadline:
            raise TimeoutError("read deadline exceeded")
        total += len(chunk)
        if total > max_bytes:
            if truncate:
                chunks.append(chunk[: max_bytes - (total - len(chunk))])
                break
            raise too_large_cls(too_large_copy)
        chunks.append(chunk)
    return b"".join(chunks)
