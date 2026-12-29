"""Lazy, thread-safe MCP auto-fetch and structured refusal guard for ``camp-cite-cli``."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from typing import Any, Final

from mcp import types

from essay_writer.citations.lean_kernel import (
    LeanKernelUnavailableError,
    default_cache_root,
    locate_camp_cite_cli,
)
from essay_writer.domain.ir import PendingAction
from essay_writer.engine.compiler import CompileError
from essay_writer.install.first_run import ensure_camp_cite_cli
from essay_writer.mcp.camp_cite_errors import (
    extract_lean_kernel_error,
    format_lean_kernel_error,
    has_explicit_cli_path,
    is_auto_download_disabled,
    is_lean_backed_style,
)
from essay_writer.mcp.common import coerce_bool, error_result, optional_str, store_for
from essay_writer.store.sequence_db import SequenceStore

__all__ = [
    "preflight_camp_cite_cli_for_essay_id",
    "preflight_camp_cite_cli_for_store",
    "preflight_pending_tx_camp_cite",
    "preflight_tool_action_camp_cite",
    "reset_autofetch_state",
    "run_with_camp_cite_autofetch",
]

_AUTO_FETCH_LOCK = threading.Lock()
_FAILED_AUTO_FETCH: dict[str, dict[str, Any]] = {}
_PREFLIGHT_ALWAYS_PENDING_ACTIONS: Final[frozenset[str]] = frozenset(
    {"commit_section", "approve_draft"}
)
_PREFLIGHT_DRAFTED_PENDING_ACTIONS: Final[frozenset[str]] = frozenset(
    {"approve_plan", "writing_sheet_import", "writing_sheet_skip", "restore_backup"}
)
_PREFLIGHT_DRAFTED_TOOL_ACTIONS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("essay_draft", "acknowledge_word_count"),
        ("essay_draft", "writing_sheet_import"),
        ("essay_intake", "save_contract"),
        ("essay_research", "approve_plan"),
    }
)


def reset_autofetch_state() -> None:
    """Clear per-process memoized failed auto-download state (for tests or manual retry)."""
    with _AUTO_FETCH_LOCK:
        _FAILED_AUTO_FETCH.clear()


class _AutofetchAttemptedError(LeanKernelUnavailableError):
    """Internal marker carrying an already-attempted download outcome to avoid double retries."""

    def __init__(
        self,
        source: LeanKernelUnavailableError,
        *,
        download_result: Mapping[str, Any] | None,
        attempted: bool,
    ) -> None:
        super().__init__(str(source), code=source.code)
        self.download_result = download_result
        self.attempted = attempted


def _can_auto_download(exc: LeanKernelUnavailableError) -> bool:
    return (
        exc.code == "missing_binary"
        and not has_explicit_cli_path()
        and not is_auto_download_disabled()
    )


def _attempt_autofetch_once(
    exc: LeanKernelUnavailableError,
) -> tuple[bool, LeanKernelUnavailableError, Mapping[str, Any] | None, bool]:
    if not _can_auto_download(exc):
        return False, exc, None, False
    cache_key = str(default_cache_root())
    with _AUTO_FETCH_LOCK:
        try:
            locate_camp_cite_cli()
            _FAILED_AUTO_FETCH.pop(cache_key, None)
            return True, exc, None, False
        except LeanKernelUnavailableError as recheck_exc:
            if not _can_auto_download(recheck_exc):
                return False, recheck_exc, None, False
        cached_failure = _FAILED_AUTO_FETCH.get(cache_key)
        if cached_failure is not None:
            return False, exc, cached_failure, True
        try:
            dl_result = ensure_camp_cite_cli()
        except (LeanKernelUnavailableError, OSError, ValueError) as dl_exc:
            dl_result = {
                "ok": False,
                "status": "error",
                "reason": "download_failed",
                "message": str(dl_exc),
            }
        if isinstance(dl_result, Mapping) and dl_result.get("ok") is True:
            _FAILED_AUTO_FETCH.pop(cache_key, None)
            return True, exc, dl_result, True
        failed_dict = (
            dict(dl_result)
            if isinstance(dl_result, Mapping)
            else {
                "ok": False,
                "status": "error",
                "reason": "download_failed",
                "message": "Could not download camp-cite-cli.",
            }
        )
        _FAILED_AUTO_FETCH[cache_key] = failed_dict
        return False, exc, failed_dict, True


def _lean_refusal_result(
    tool: str,
    action: str,
    exc: LeanKernelUnavailableError,
    *,
    essay_id: str | None = None,
    download_result: Mapping[str, Any] | None = None,
    auto_download_attempted: bool = False,
) -> types.CallToolResult:
    code, summary, next_step, data = format_lean_kernel_error(
        exc,
        download_result=download_result,
        auto_download_attempted=auto_download_attempted,
    )
    return error_result(
        tool,
        action,
        code,
        summary,
        essay_id=essay_id,
        next_step=next_step,
        data=data,
    )


def preflight_camp_cite_cli_for_store(
    store: SequenceStore,
    *,
    only_if_drafted: bool = False,
) -> None:
    """Ensure ``camp-cite-cli`` is ready before a mutating save+gate call needs Lean."""
    if not store.exists():
        return
    if only_if_drafted and store.load_latest_manuscript() is None:
        return
    contract = store.load_contract()
    style = contract.referencing_style if contract is not None else "harvard_ctr"
    if not is_lean_backed_style(style):
        return
    try:
        locate_camp_cite_cli()
    except LeanKernelUnavailableError as exc:
        should_retry, effective_exc, dl_result, attempted = _attempt_autofetch_once(exc)
        if should_retry:
            return
        raise _AutofetchAttemptedError(
            effective_exc,
            download_result=dl_result,
            attempted=attempted,
        ) from exc


def preflight_camp_cite_cli_for_essay_id(
    essay_id: str,
    *,
    args: Mapping[str, Any] | None = None,
    only_if_drafted: bool = False,
) -> None:
    """Preflight ``camp-cite-cli`` for an existing essay before mutating its persisted state."""
    try:
        store = (
            store_for(essay_id, args, read_only=True)
            if args is not None
            else SequenceStore.open_readonly(essay_id)
        )
    except (ValueError, OSError):
        return
    preflight_camp_cite_cli_for_store(store, only_if_drafted=only_if_drafted)


def preflight_tool_action_camp_cite(
    tool: str,
    action: str,
    essay_id: str | None,
    args: Mapping[str, Any],
) -> None:
    """Preflight ``camp-cite-cli`` for mutating MCP tool actions that evaluate gates or phase."""
    if not essay_id:
        return
    key = (tool, action)
    if key == ("essay_draft", "commit_section"):
        is_preview = (
            coerce_bool(args.get("stage_preview"), default=False)
            or optional_str(args, "step") == "preview"
        )
        preflight_camp_cite_cli_for_essay_id(essay_id, args=args, only_if_drafted=is_preview)
        return
    if key in _PREFLIGHT_DRAFTED_TOOL_ACTIONS:
        preflight_camp_cite_cli_for_essay_id(essay_id, args=args, only_if_drafted=True)


def preflight_pending_tx_camp_cite(
    store: SequenceStore,
    pending: PendingAction | None,
    decision: str,
) -> None:
    """Preflight ``camp-cite-cli`` before consuming a staged confirmation that needs Lean."""
    if decision != "confirm" or pending is None:
        return
    if pending.action in _PREFLIGHT_ALWAYS_PENDING_ACTIONS:
        preflight_camp_cite_cli_for_store(store)
    elif pending.action in _PREFLIGHT_DRAFTED_PENDING_ACTIONS:
        preflight_camp_cite_cli_for_store(store, only_if_drafted=True)


def run_with_camp_cite_autofetch(
    tool: str,
    action: str,
    fn: Callable[[], types.CallToolResult],
    *,
    essay_id: str | None = None,
) -> types.CallToolResult:
    """Run an MCP handler, lazily auto-fetching ``camp-cite-cli`` once when eligible."""
    try:
        return fn()
    except _AutofetchAttemptedError as exc:
        return _lean_refusal_result(
            tool,
            action,
            exc,
            essay_id=essay_id,
            download_result=exc.download_result,
            auto_download_attempted=exc.attempted,
        )
    except (LeanKernelUnavailableError, CompileError) as exc:
        lean_exc = extract_lean_kernel_error(exc)
        if lean_exc is None:
            raise
        should_retry, effective_exc, dl_result, attempted = _attempt_autofetch_once(lean_exc)
        if not should_retry:
            return _lean_refusal_result(
                tool,
                action,
                effective_exc,
                essay_id=essay_id,
                download_result=dl_result,
                auto_download_attempted=attempted,
            )
    try:
        return fn()
    except (LeanKernelUnavailableError, CompileError) as retry_exc:
        retry_lean = extract_lean_kernel_error(retry_exc)
        if retry_lean is None:
            raise
        return _lean_refusal_result(
            tool,
            action,
            retry_lean,
            essay_id=essay_id,
            auto_download_attempted=True,
        )
