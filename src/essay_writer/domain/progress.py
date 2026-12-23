"""Pure Python progress-reporting port with zero transport or I/O dependencies."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

ProgressReporter = Callable[[int, int | None, str], None]

_CURRENT_REPORTER: ContextVar[ProgressReporter | None] = ContextVar(
    "essay_writer_progress_reporter",
    default=None,
)


def current_progress_reporter() -> ProgressReporter | None:
    """Return the active progress reporter for the current execution context, if any."""
    return _CURRENT_REPORTER.get()


@contextmanager
def bind_progress_reporter(reporter: ProgressReporter | None) -> Iterator[None]:
    """Bind ``reporter`` for the duration of the block and restore the prior binding on exit."""
    token = _CURRENT_REPORTER.set(reporter)
    try:
        yield
    finally:
        _CURRENT_REPORTER.reset(token)


def report_progress(progress: int, total: int | None = None, message: str = "") -> None:
    """Emit a coarse plain-English progress update if a reporter is currently bound.

    Silently ignores unbound contexts, invalid numeric values, and reporter errors so
    progress reporting can never disrupt a tool call.
    """
    reporter = _CURRENT_REPORTER.get()
    if reporter is None:
        return

    raw_progress: object = progress
    if isinstance(raw_progress, bool) or not isinstance(raw_progress, int) or raw_progress < 0:
        return

    raw_total: object = total
    clean_total: int | None
    if raw_total is None:
        clean_total = None
    elif isinstance(raw_total, bool) or not isinstance(raw_total, int) or raw_total < 0:
        clean_total = None
    else:
        clean_total = raw_total

    raw_message: object = message
    clean_message = raw_message if isinstance(raw_message, str) else ""

    try:
        reporter(raw_progress, clean_total, clean_message)
    except Exception:
        return


__all__ = [
    "ProgressReporter",
    "bind_progress_reporter",
    "current_progress_reporter",
    "report_progress",
]
