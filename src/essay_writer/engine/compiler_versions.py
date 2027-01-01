"""Read-only version snapshot loading and Word Track Changes comparison."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from essay_writer.domain.ir import ManuscriptIR
from essay_writer.domain.manuscript_codec import manuscript_to_pack
from essay_writer.engine.compiler_paths import resolve_confined_output_dir
from essay_writer.engine.compiler_readiness import CompileError
from essay_writer.install.mac_handoff import copy_deliverable_to_mac
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.word.docx_primitives import extract_docx_body, open_docx_safe
from essay_writer.word.track_changes import TrackChangesSection, write_track_changes_docx
from essay_writer.workspace.durable import is_link, refuse_repo_write
from essay_writer.workspace.lexical_guards import validate_lexical_path_text
from essay_writer.workspace.paths import (
    SETUP_DIRNAME,
    essay_dir,
    essay_id_error,
    has_symlink_ancestor,
    module_code,
    sequence_number,
    workspace_root,
)
from essay_writer.workspace.vnext_projects import canonical_version_number


@dataclass(frozen=True)
class _VersionSnapshot:
    version: int
    docx_sections: tuple[TrackChangesSection, ...]
    manuscript_sections: tuple[TrackChangesSection, ...]
    title: str | None = None

    @property
    def has_content(self) -> bool:
        return bool(self.docx_sections or self.manuscript_sections)


def _sections_from_manuscript(manuscript: ManuscriptIR) -> tuple[TrackChangesSection, ...]:
    pack = manuscript_to_pack(manuscript)
    out: list[TrackChangesSection] = []
    for sec in pack["sections"]:
        heading = str(sec.get("heading") or "").strip()
        body = str(sec.get("body") or "")
        paras = tuple(block.strip() for block in body.split("\n\n") if block.strip())
        if heading or paras:
            out.append(TrackChangesSection(heading=heading, paragraphs=paras))
    return tuple(out)


def _sections_from_docx_source(source: Path | bytes) -> tuple[TrackChangesSection, ...]:
    try:
        document = open_docx_safe(source)
        extracted = extract_docx_body(document)
    except (OSError, ValueError):
        return ()
    out: list[TrackChangesSection] = []
    for sec in extracted.sections:
        heading = str(sec.get("heading") or "").strip()
        body = str(sec.get("body") or "")
        paras = tuple(line.strip() for line in body.splitlines() if line.strip())
        if heading or paras:
            out.append(TrackChangesSection(heading=heading, paragraphs=paras))
    return tuple(out)


def _select_comparable_sections(
    from_snap: _VersionSnapshot,
    to_snap: _VersionSnapshot,
) -> tuple[tuple[TrackChangesSection, ...], tuple[TrackChangesSection, ...]]:
    """Prefer matching formats on both sides so rendered Harvard citations never diff against @S#."""
    if from_snap.docx_sections and to_snap.docx_sections:
        return from_snap.docx_sections, to_snap.docx_sections
    if from_snap.manuscript_sections and to_snap.manuscript_sections:
        return from_snap.manuscript_sections, to_snap.manuscript_sections
    return (
        from_snap.docx_sections or from_snap.manuscript_sections,
        to_snap.docx_sections or to_snap.manuscript_sections,
    )


def _parse_version_arg(raw: object) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return canonical_version_number(str(raw)) if raw >= 1 else None
    if isinstance(raw, str):
        return canonical_version_number(raw)
    return None


def _load_version_snapshot_readonly(
    versions_dir: Path,
    mod: str,
    ver_num: int,
) -> _VersionSnapshot | None:
    ver_dir = versions_dir / str(ver_num)
    if is_link(ver_dir):
        raise CompileError(
            "symlink-refused",
            f"Version {ver_num} of {mod} cannot be read through a symbolic link.",
        )
    if not ver_dir.is_dir():
        return None
    try:
        if not ver_dir.resolve().is_relative_to(versions_dir.resolve()):
            raise CompileError(
                "invalid-version",
                f"Version {ver_num} path escapes the module versions folder.",
            )
    except OSError as exc:
        raise CompileError(
            "invalid-version",
            f"Version {ver_num} of {mod} could not be accessed safely.",
        ) from exc

    db_file = ver_dir / SEQUENCE_DB_NAME
    if is_link(db_file):
        raise CompileError(
            "symlink-refused",
            f"Version {ver_num} record cannot be read through a symbolic link.",
        )
    ms_sections: tuple[TrackChangesSection, ...] = ()
    title: str | None = None
    if db_file.is_file():
        ro_store = SequenceStore.open_readonly(f"{mod}-{ver_num}", db_path=db_file)
        manuscript = ro_store.load_latest_manuscript()
        if manuscript is not None:
            ms_sections = _sections_from_manuscript(manuscript)
            if manuscript.title:
                title = manuscript.title

    docx_file = ver_dir / f"{mod}-final.docx"
    if is_link(docx_file):
        raise CompileError(
            "symlink-refused",
            f"Version {ver_num} Word file cannot be read through a symbolic link.",
        )
    docx_sections: tuple[TrackChangesSection, ...] = ()
    if docx_file.is_file():
        docx_sections = _sections_from_docx_source(docx_file)

    return _VersionSnapshot(
        version=ver_num,
        docx_sections=docx_sections,
        manuscript_sections=ms_sections,
        title=title,
    )


def _available_saved_versions(versions_dir: Path, mod: str) -> list[int]:
    if not versions_dir.is_dir() or is_link(versions_dir):
        return []
    found: list[int] = []
    try:
        children = sorted(versions_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    for child in children:
        if is_link(child) or not child.is_dir():
            continue
        ver_num = canonical_version_number(child.name)
        if ver_num is None or child.name != str(ver_num):
            continue
        try:
            snap = _load_version_snapshot_readonly(versions_dir, mod, ver_num)
        except (CompileError, OSError, ValueError):
            continue
        if snap is not None and snap.has_content:
            found.append(ver_num)
    return sorted(found)


def _format_available_versions_sentence(mod: str, versions: Sequence[int]) -> str:
    if not versions:
        return f"No saved versions with a draft or compiled Word file exist yet for {mod}."
    listed = ", ".join(f"Version {num}" for num in versions)
    return f"Available saved versions for {mod}: {listed}."


def maybe_write_compiled_track_changes(
    *,
    essay_id: str,
    store_essay_id: str,
    prefix: str,
    dest_dir: Path,
    manuscript: ManuscriptIR,
    final_docx_bytes: bytes,
) -> tuple[Path | None, str | None]:
    """Emit a v(N-1)-to-vN Track Changes ``.docx`` alongside compiled deliverables when applicable."""
    curr_version = sequence_number(essay_id) or sequence_number(store_essay_id)
    if curr_version is None or curr_version < 2:
        return None, None
    prev_version = curr_version - 1
    versions_dir = essay_dir(prefix) / "versions"
    if not versions_dir.is_dir() or has_symlink_ancestor(versions_dir) or is_link(versions_dir):
        return None, None
    try:
        prev_snap = _load_version_snapshot_readonly(versions_dir, prefix, prev_version)
    except (CompileError, OSError, ValueError):
        return None, None
    if prev_snap is None or not prev_snap.has_content:
        return None, None
    curr_snap = _VersionSnapshot(
        version=curr_version,
        docx_sections=_sections_from_docx_source(final_docx_bytes),
        manuscript_sections=_sections_from_manuscript(manuscript),
        title=manuscript.title or prefix,
    )
    from_secs, to_secs = _select_comparable_sections(prev_snap, curr_snap)
    if not (from_secs or to_secs):
        return None, None
    candidate_tc = dest_dir / f"{prefix}-track-changes-v{prev_version}-to-v{curr_version}.docx"
    refuse_repo_write(candidate_tc)
    tc_stats = write_track_changes_docx(
        candidate_tc,
        module=prefix,
        from_version=prev_version,
        to_version=curr_version,
        from_sections=from_secs,
        to_sections=to_secs,
        title=manuscript.title or prefix,
    )
    return tc_stats.output_path, tc_stats.sha256


def _resolve_comparison_module(essay_id_or_module: str) -> str:
    if not isinstance(essay_id_or_module, str) or not essay_id_or_module.strip():
        raise CompileError("invalid-input", "Please provide an essay ID or module code.")
    try:
        mod = module_code(essay_id_or_module.strip())
    except ValueError as exc:
        raise CompileError(
            "invalid-input", "Please provide a valid essay ID or module code."
        ) from exc
    if essay_id_error(mod) is not None:
        raise CompileError("invalid-input", f"{essay_id_or_module!r} is not a valid module code.")
    return mod


def _resolve_essays_root(app_root: Path | str | None) -> Path:
    if app_root is None:
        return workspace_root() / SETUP_DIRNAME
    root_path = Path(app_root)
    if (root_path / SETUP_DIRNAME).is_dir():
        return root_path / SETUP_DIRNAME
    if root_path.name == SETUP_DIRNAME:
        return root_path
    return root_path / SETUP_DIRNAME


def _load_comparison_pair(
    versions_dir: Path,
    mod: str,
    from_version: int | str,
    to_version: int | str,
    available: Sequence[int],
) -> tuple[int, int, _VersionSnapshot, _VersionSnapshot]:
    avail_sentence = _format_available_versions_sentence(mod, available)
    from_num = _parse_version_arg(from_version)
    to_num = _parse_version_arg(to_version)
    if from_num is None or to_num is None:
        raise CompileError(
            "invalid-version",
            f"Choose two valid positive version numbers to compare (for example, Version 1 and Version 2). {avail_sentence}",
            details={"module": mod, "available_versions": list(available)},
        )
    if from_num == to_num:
        raise CompileError(
            "same-version",
            f"Choose two different versions to compare (both were Version {from_num}). {avail_sentence}",
            details={"module": mod, "available_versions": list(available)},
        )
    loaded_snaps: list[_VersionSnapshot] = []
    for ver_num in (from_num, to_num):
        snap = _load_version_snapshot_readonly(versions_dir, mod, ver_num)
        if snap is None or not snap.has_content:
            raise CompileError(
                "missing-version",
                f"Version {ver_num} of {mod} does not exist or has no saved draft yet. {avail_sentence}",
                details={
                    "module": mod,
                    "missing_version": ver_num,
                    "available_versions": list(available),
                },
            )
        loaded_snaps.append(snap)
    return from_num, to_num, loaded_snaps[0], loaded_snaps[1]


def generate_version_track_changes(
    app_root: Path | str | None,
    essay_id_or_module: str,
    from_version: int | str,
    to_version: int | str,
    *,
    output_dir: Path | None = None,
    copy_to_documents: bool = False,
    documents_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate a read-only Word Track Changes comparison between any two saved versions.

    Reads both versions strictly read-only (never mutating or unarchiving any version folder)
    and writes ``<module>-track-changes-v<from>-to-v<to>.docx`` under ``<module>/comparisons/``
    (or a validated ``output_dir`` inside ``<module>`` outside ``versions/``).
    """
    mod = _resolve_comparison_module(essay_id_or_module)
    module_dir = _resolve_essays_root(app_root) / mod
    versions_dir = module_dir / "versions"
    if has_symlink_ancestor(module_dir) or has_symlink_ancestor(versions_dir):
        raise CompileError(
            "symlink-refused",
            "Version comparisons cannot use symbolic link folders.",
            details={"module": mod},
        )

    available = _available_saved_versions(versions_dir, mod)
    from_num, to_num, from_snap, to_snap = _load_comparison_pair(
        versions_dir, mod, from_version, to_version, available
    )

    tc_details = {"module": mod, "available_versions": available}
    if documents_dir is not None:
        try:
            documents_dir = validate_lexical_path_text(
                str(documents_dir),
                label="Documents folder",
                reject_traversal=True,
                reject_backslash_root=True,
            )
        except ValueError as exc:
            raise CompileError("invalid-output-dir", str(exc), details=tc_details) from exc
    dest_dir = resolve_confined_output_dir(
        output_dir,
        module_dir / "comparisons",
        allowed_root=module_dir,
        error_cls=CompileError,
        forbidden_root=versions_dir,
        outside_message="Comparison files can only be written inside the module folder (never inside archived versions).",
        traversal_message="Comparison files cannot use parent-directory traversal.",
        symlink_message="Comparison files cannot be written through a symbolic link.",
        details=tc_details,
    )
    if output_dir is None and has_symlink_ancestor(dest_dir):
        raise CompileError(
            "symlink-refused",
            "Comparison files cannot be written through a symbolic link.",
            details=tc_details,
        )

    out_path = dest_dir / f"{mod}-track-changes-v{from_num}-to-v{to_num}.docx"
    refuse_repo_write(out_path)
    if is_link(out_path):
        raise CompileError(
            "symlink-refused",
            "Comparison files cannot overwrite a symbolic link.",
            details=tc_details,
        )

    from_secs, to_secs = _select_comparable_sections(from_snap, to_snap)
    stats = write_track_changes_docx(
        out_path,
        module=mod,
        from_version=from_num,
        to_version=to_num,
        from_sections=from_secs,
        to_sections=to_secs,
        title=to_snap.title or from_snap.title or mod,
    )

    copied_docs: list[dict[str, Any]] = []
    if copy_to_documents:
        copied_docs.append(
            copy_deliverable_to_mac(
                stats.output_path,
                mac_dir=documents_dir,
                confine_to_handoff_root=True,
            )
        )

    return {
        "ok": True,
        "module": mod,
        "from_version": from_num,
        "to_version": to_num,
        "from_sequence_id": f"{mod}-{from_num}",
        "to_sequence_id": f"{mod}-{to_num}",
        "track_changes_path": str(stats.output_path),
        "track_changes_sha256": stats.sha256,
        "filename": stats.output_path.name,
        "insertions": stats.insertions,
        "deletions": stats.deletions,
        "unchanged_words": stats.unchanged_words,
        "changed_paragraphs": stats.changed_paragraphs,
        "sections_compared": stats.sections_compared,
        "available_versions": available,
        "copied_to_documents": copied_docs,
    }
