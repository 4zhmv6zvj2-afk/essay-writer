"""MCP notifications/progress bridge and worker-thread offloading helpers."""

from __future__ import annotations

import threading
import unicodedata
from collections.abc import Callable, Mapping
from typing import Any, Final

import anyio
import anyio.from_thread
import anyio.lowlevel
import anyio.to_thread

from essay_writer.diagnostics.redaction import scrub
from essay_writer.domain.progress import ProgressReporter, bind_progress_reporter
from essay_writer.workspace.paths import bind_workspace_root, bound_workspace_root

MAX_PROGRESS_TOKEN_CHARS: Final[int] = 128
MAX_PROGRESS_MESSAGE_CHARS: Final[int] = 240


def _normalize_progress_token(raw: Any) -> str | int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned or len(cleaned) > MAX_PROGRESS_TOKEN_CHARS:
            return None
        return cleaned
    return None


def extract_progress_token(ctx: Any) -> str | int | None:
    """Extract a validated ``progressToken`` from an MCP request context's ``meta``."""
    meta = getattr(ctx, "meta", None)
    if meta is None:
        return None

    raw: Any = None
    if isinstance(meta, Mapping):
        if "progressToken" in meta:
            raw = meta.get("progressToken")
        if raw is None and "progress_token" in meta:
            raw = meta.get("progress_token")
    else:
        raw = getattr(meta, "progressToken", None)
        if raw is None:
            raw = getattr(meta, "progress_token", None)

    return _normalize_progress_token(raw)


def _strip_controls_and_collapse(text: str) -> str:
    chars: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch in ("\r", "\n", "\t"):
            chars.append(" ")
            continue
        if code <= 0x1F or 0x7F <= code <= 0x9F:
            continue
        if unicodedata.category(ch) in ("Cc", "Cf"):
            continue
        chars.append(ch)
    return " ".join("".join(chars).split()).strip()


def sanitize_progress_message(message: str) -> str:
    """Scrub secrets/paths, strip control and BiDi characters, normalize spaces, and cap length."""
    raw_msg: object = message
    if not isinstance(raw_msg, str) or not raw_msg:
        return ""
    first_pass = scrub(raw_msg)
    stripped = _strip_controls_and_collapse(first_pass)
    second_pass = _strip_controls_and_collapse(scrub(stripped))
    if len(second_pass) > MAX_PROGRESS_MESSAGE_CHARS:
        return second_pass[:MAX_PROGRESS_MESSAGE_CHARS].rstrip()
    return second_pass


def build_mcp_progress_reporter(
    *,
    session: Any,
    progress_token: str | int | None,
    related_request_id: Any = None,
    loop_token: Any = None,
) -> ProgressReporter | None:
    """Build a thread-safe reporter bridging worker threads to MCP ``notifications/progress``."""
    token = _normalize_progress_token(progress_token)
    if token is None:
        return None
    send_fn = getattr(session, "send_progress_notification", None)
    if not callable(send_fn):
        return None

    effective_loop_token = loop_token
    if effective_loop_token is None:
        try:
            effective_loop_token = anyio.lowlevel.current_token()
        except Exception:
            effective_loop_token = None

    closed = threading.Event()

    async def _send(
        progress_value: float,
        total_value: float | None,
        clean_message: str,
    ) -> None:
        await send_fn(
            token,
            progress_value,
            total_value,
            clean_message,
            related_request_id,
        )

    def _report(progress: int, total: int | None, message: str) -> None:
        if closed.is_set():
            return
        raw_progress: object = progress
        if isinstance(raw_progress, bool) or not isinstance(raw_progress, int) or raw_progress < 0:
            return
        raw_total: object = total
        clean_total: float | None
        if raw_total is None:
            clean_total = None
        elif isinstance(raw_total, bool) or not isinstance(raw_total, int) or raw_total < 0:
            clean_total = None
        else:
            clean_total = float(raw_total)
        clean_message = sanitize_progress_message(message)
        try:
            if effective_loop_token is not None:
                anyio.from_thread.run(
                    _send,
                    float(raw_progress),
                    clean_total,
                    clean_message,
                    token=effective_loop_token,
                )
            else:
                anyio.from_thread.run(
                    _send,
                    float(raw_progress),
                    clean_total,
                    clean_message,
                )
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            closed.set()

    return _report


def build_request_progress_reporter(ctx: Any) -> ProgressReporter | None:
    """Build a progress reporter for ``ctx`` when the client supplied a valid ``progressToken``."""
    token = extract_progress_token(ctx)
    if token is None:
        return None
    return build_mcp_progress_reporter(
        session=getattr(ctx, "session", None),
        progress_token=token,
        related_request_id=getattr(ctx, "request_id", None),
    )


async def run_sync_with_progress[T](
    progress_reporter: ProgressReporter | None,
    fn: Callable[..., T],
    /,
    *args: Any,
    **kwargs: Any,
) -> T:
    """Run blocking ``fn`` in an AnyIO worker thread with ``progress_reporter`` bound."""
    bound_root = bound_workspace_root()

    def _invoke() -> T:
        previous = bound_workspace_root()
        bind_workspace_root(bound_root)
        try:
            with bind_progress_reporter(progress_reporter):
                return fn(*args, **kwargs)
        finally:
            bind_workspace_root(previous)

    return await anyio.to_thread.run_sync(_invoke)


__all__ = [
    "MAX_PROGRESS_MESSAGE_CHARS",
    "MAX_PROGRESS_TOKEN_CHARS",
    "build_mcp_progress_reporter",
    "build_request_progress_reporter",
    "extract_progress_token",
    "run_sync_with_progress",
    "sanitize_progress_message",
]
