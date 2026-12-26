"""Output-directory lexical and confinement validation for compiler deliverables."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from essay_writer.workspace.durable import refuse_repo_write
from essay_writer.workspace.lexical_guards import validate_lexical_path_text
from essay_writer.workspace.paths import has_symlink_ancestor


def resolve_confined_output_dir(
    output_dir: Path | None,
    default_dir: Path,
    *,
    allowed_root: Path,
    error_cls: Callable[..., Exception],
    forbidden_root: Path | None = None,
    outside_message: str,
    traversal_message: str,
    symlink_message: str,
    details: dict[str, Any] | None = None,
) -> Path:
    """Validate an optional caller-supplied output directory lexically, then confine it."""
    if output_dir is None:
        refuse_repo_write(default_dir)
        return default_dir
    raw_out = str(output_dir)
    if raw_out.startswith("~"):
        raise error_cls("invalid-output-dir", outside_message, details=details)
    try:
        dest_dir = validate_lexical_path_text(
            raw_out,
            label="output directory",
            reject_traversal=True,
            reject_backslash_root=True,
            reject_tilde=True,
        )
    except ValueError as exc:
        msg = traversal_message if "traversal" in str(exc) else str(exc)
        raise error_cls("invalid-output-dir", msg, details=details) from exc
    refuse_repo_write(dest_dir)
    if has_symlink_ancestor(dest_dir):
        raise error_cls("invalid-output-dir", symlink_message, details=details)
    try:
        dest_resolved = dest_dir.resolve()
        root_resolved = allowed_root.resolve()
        forbid_resolved = forbidden_root.resolve() if forbidden_root is not None else None
    except OSError as exc:
        raise error_cls("invalid-output-dir", outside_message, details=details) from exc
    if not dest_resolved.is_relative_to(root_resolved) or (
        forbid_resolved is not None and dest_resolved.is_relative_to(forbid_resolved)
    ):
        raise error_cls("invalid-output-dir", outside_message, details=details)
    return dest_dir
