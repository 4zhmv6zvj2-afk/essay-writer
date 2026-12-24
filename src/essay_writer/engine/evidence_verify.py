"""Disk-verified evidence opening and downloaded-PDF checks for essay-writer vNext.

Enforces the hard rule: if a source file is not downloaded and opened on disk
inside the essay folder, it cannot be saved as verified evidence or cited in a
compiled essay. Reuses ``citations/`` PDF and grounding modules for all PDF/text extraction
(zero duplicate PDF parsing) and stays strictly free of MCP/server imports.
"""

from __future__ import annotations

import os
import re
import stat
import threading
from collections import OrderedDict
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from essay_writer.citations.citation_grounding import page_span_printed
from essay_writer.citations.cite_open import (
    extract_printed_page_index_map_and_total,
    extract_printed_page_map,
    open_for_citation,
    read_gathered_text,
)
from essay_writer.citations.pdf_gaps import GAPS_NAME
from essay_writer.citations.pdf_io import (
    MAX_PAGE_IMAGE_PDF_BYTES,
    RegularPdfRead,
    read_regular_pdf,
)
from essay_writer.citations.pdf_visual import extract_printed_page_visual_metrics
from essay_writer.domain.ir import (
    AssignmentContract,
    EvidenceCatalog,
    EvidenceRecord,
    GateFinding,
)
from essay_writer.domain.manuscript_codec import quote_appears_in_text
from essay_writer.domain.progress import report_progress
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.known_paths import research_file
from essay_writer.workspace.paths import (
    essay_dir,
    is_link,
    kb1_module_dir,
    locator_target,
    refuse_absolute_symlink_chain,
    uploads_dir,
    work_dir,
)

_WINDOWS_DRIVE_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z]:")
_NON_ALNUM_RE: Final[re.Pattern[str]] = re.compile(r"[^a-z0-9]+")
_SKIP_SCAN_DIRS: Final[frozenset[str]] = frozenset(
    {
        "backups",
        "extracted-text",
        "output",
        "student-outline",
        "tracking",
    }
)
_PDF_PAGE_INDEX_CACHE_MAX: Final[int] = 256
_PDF_PAGE_INDEX_CACHE_LOCK: Final[threading.Lock] = threading.Lock()
_PDF_PAGE_INDEX_CACHE: OrderedDict[
    tuple[str, int, int, int, int, str, tuple[int, int]],
    tuple[Mapping[str, tuple[int, int]], int],
] = OrderedDict()


@dataclass(frozen=True)
class VerifiedEvidenceBundle:
    """Verified catalog bound to on-disk SHA-256 digests, printed pages, and opened texts."""

    catalog: EvidenceCatalog
    texts_by_source_id: Mapping[str, str]
    gathered_texts: tuple[str, ...]
    edge_stripped_texts_by_source_id: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType({})
    )


@dataclass(frozen=True)
class LoadedEvidenceTexts:
    """Opened on-disk texts for saved evidence plus hard blockers for missing/changed files."""

    gathered_texts: tuple[str, ...]
    texts_by_source_id: Mapping[str, str]
    disk_blockers: tuple[GateFinding, ...]
    edge_stripped_texts_by_source_id: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType({})
    )
    page_maps_by_source_id: Mapping[str, Mapping[str, str]] = field(
        default_factory=lambda: MappingProxyType({})
    )


def cite_essay_id_for_target(essay_id: str, target: Path) -> str | None:
    """Return ``essay_id`` when ``target`` falls inside its confined research paths, else ``None``."""
    try:
        if research_file(essay_id, str(target)) is not None:
            return essay_id
    except ValueError:
        return None
    return None


def _subject_label(source_id: str | None) -> str:
    if isinstance(source_id, str) and source_id.strip():
        return f"Source @{source_id.strip()}"
    return "The requested file"


def _file_path_subject(source_id: str | None) -> str:
    if isinstance(source_id, str) and source_id.strip():
        return f"Source @{source_id.strip()} file path"
    return "The requested file path"


def validate_locator_parts(locator: str, source_id: str | None) -> list[str]:
    subject = _subject_label(source_id)
    if not isinstance(locator, str) or not locator.strip():
        raise ValueError(
            f"{subject} could not be verified because no downloaded file path was provided."
        )
    raw = locator.strip().replace("\\", "/")
    if "\x00" in raw:
        raise ValueError(f"{subject} has an invalid file path containing null bytes ({locator!r}).")
    if raw.startswith("/") or raw.startswith("~") or _WINDOWS_DRIVE_RE.match(raw):
        raise ValueError(
            f"{subject} must use a relative path inside the essay folder, not an absolute path ({locator!r})."
        )
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts:
        raise ValueError(
            f"{subject} could not be verified because its downloaded file path is empty."
        )
    if any(part == ".." for part in parts):
        raise ValueError(
            f"{_file_path_subject(source_id)} cannot escape the essay folder ({locator!r})."
        )
    if any(part.startswith(".") for part in parts):
        raise ValueError(
            f"{_file_path_subject(source_id)} cannot reference hidden files or folders ({locator!r})."
        )
    return parts


def _confine_no_symlink(base: Path, rel_parts: Sequence[str], *, source_id: str | None) -> Path:
    subject = _subject_label(source_id)
    if is_link(base):
        raise ValueError(f"{subject} could not be verified because the essay folder is a symlink.")
    base_abs = base if base.is_absolute() else Path(os.path.abspath(base))
    try:
        refuse_absolute_symlink_chain(base_abs)
    except OSError as exc:
        raise ValueError(
            f"{subject} could not be verified because a parent folder is a symlink."
        ) from exc
    cur = base
    for part in rel_parts:
        cur = cur / part
        if is_link(cur):
            raise ValueError(f"{subject} cannot use a symlinked file or folder ({part!r}).")
    base_resolved = base.resolve()
    target_resolved = cur.resolve()
    if not target_resolved.is_relative_to(base_resolved):
        raise ValueError(f"{_file_path_subject(source_id)} escapes the essay folder.")
    return target_resolved


def _workspace_fallback_root(
    essay_id: str,
    parts: Sequence[str],
) -> tuple[Path, Sequence[str]] | None:
    if not parts:
        return None
    if parts[0] == "uploads" and len(parts) >= 3:
        return uploads_dir(essay_id), parts[2:]
    if parts[0] == "kb1" and len(parts) >= 3:
        return kb1_module_dir(essay_id), parts[2:]
    if parts[0] == "Essay-writer" and len(parts) >= 4 and parts[2] == "kb1":
        return essay_dir(essay_id) / "kb1", parts[3:]
    if parts[0] == "Essay-writer" and len(parts) == 3:
        return essay_dir(essay_id), parts[2:]
    return None


def _is_default_work_root(essay_id: str, base_dir: Path | None) -> bool:
    if base_dir is None:
        return True
    try:
        return Path(base_dir).resolve() == work_dir(essay_id).resolve()
    except OSError:
        return False


def _workspace_locator_target_no_symlink(
    essay_id: str,
    locator: str,
    parts: Sequence[str],
    *,
    source_id: str | None,
) -> Path | None:
    try:
        kind, target = locator_target(essay_id, locator)
    except ValueError:
        return None
    if target is None or kind not in {"upload", "kb1-file", "brief"}:
        return None
    fallback = _workspace_fallback_root(essay_id, parts)
    if fallback is None:
        return None
    fb_root, fb_rel_parts = fallback
    return _confine_no_symlink(fb_root, fb_rel_parts, source_id=source_id)


def _check_chain_oserror(base: Path, rel_parts: Sequence[str], *, root_label: str) -> None:
    base_abs = base if base.is_absolute() else Path(os.path.abspath(base))
    refuse_absolute_symlink_chain(base_abs)
    if is_link(base):
        raise OSError(f"{root_label} cannot be a symlink.")
    cur = base
    for part in rel_parts:
        cur = cur / part
        if is_link(cur):
            raise OSError(f"{part} cannot be a symlink.")


def check_locator_symlink_chain(
    essay_id: str,
    parts: Sequence[str],
    base_dir: Path,
) -> None:
    """Verify ``base_dir``, relative locator parts, and workspace fallback roots are link-free."""
    _check_chain_oserror(base_dir, parts, root_label="The essay folder")
    if not parts or parts[0] not in {"uploads", "Essay-writer", "kb1"}:
        return
    direct_candidate = base_dir.joinpath(*parts)
    if direct_candidate.exists() or is_link(direct_candidate):
        return
    if not _is_default_work_root(essay_id, base_dir):
        return
    fallback = _workspace_fallback_root(essay_id, parts)
    if fallback is not None:
        fb_root, fb_rel_parts = fallback
        _check_chain_oserror(fb_root, fb_rel_parts, root_label=fb_root.name)


def resolve_evidence_path(
    essay_id: str,
    locator: str,
    *,
    source_id: str | None,
    base_dir: Path | None = None,
) -> Path:
    subject = _subject_label(source_id)
    parts = validate_locator_parts(locator, source_id)
    root = Path(base_dir) if base_dir is not None else work_dir(essay_id)

    candidate = _confine_no_symlink(root, parts, source_id=source_id)
    target = candidate
    if (
        not candidate.exists()
        and parts[0] in {"uploads", "Essay-writer", "kb1"}
        and _is_default_work_root(essay_id, base_dir)
    ):
        ws_target = _workspace_locator_target_no_symlink(
            essay_id, locator, parts, source_id=source_id
        )
        if ws_target is not None:
            target = ws_target

    if is_link(target):
        raise ValueError(f"{subject} cannot use a symlinked file or folder ({locator!r}).")
    if not target.exists():
        raise ValueError(
            f"{subject} could not be verified because its downloaded file was not found "
            f"in the essay folder ({locator})."
        )
    if target.is_dir() or not target.is_file():
        raise ValueError(
            f"{subject} could not be verified because its locator does not point to a "
            f"regular file ({locator})."
        )
    try:
        size = target.stat().st_size
    except OSError as exc:
        raise ValueError(f"{subject} could not be read from disk ({locator}): {exc}") from exc
    if size <= 0:
        raise ValueError(
            f"{subject} could not be verified because the downloaded file is empty ({locator})."
        )
    return target


def _confine_pdf_target(
    essay_id: str,
    locator: str,
    *,
    source_id: str | None = None,
    base_dir: Path | None = None,
) -> tuple[Path | None, bool]:
    """Confine ``locator`` to a non-link ``.pdf`` path; return ``(resolved_path, missing_on_disk)``."""
    try:
        parts = validate_locator_parts(locator, source_id)
        root = Path(base_dir) if base_dir is not None else work_dir(essay_id)
        check_locator_symlink_chain(essay_id, parts, root)
        target = resolve_evidence_path(essay_id, locator, source_id=source_id, base_dir=base_dir)
        if target.suffix.lower() != ".pdf":
            return None, False
        return target.resolve(), False
    except (OSError, ValueError):
        return None, True


def _verify_confined_pdf(
    essay_id: str,
    locator: str,
    *,
    source_id: str | None = None,
    base_dir: Path | None = None,
    compute_sha256: bool = False,
) -> tuple[Path | None, RegularPdfRead | None, bool]:
    """Confine and validate a local PDF via ``O_NOFOLLOW`` + ``samestat`` + ``%PDF-`` magic."""
    resolved, missing = _confine_pdf_target(
        essay_id, locator, source_id=source_id, base_dir=base_dir
    )
    if resolved is None:
        return None, None, missing
    try:
        pdf_read = read_regular_pdf(
            resolved,
            max_bytes=MAX_PAGE_IMAGE_PDF_BYTES,
            require_nonempty=True,
            require_pdf_magic=True,
            compute_sha256=compute_sha256,
            return_bytes=False,
        )
        return resolved, pdf_read, False
    except OSError:
        return None, None, True


def _read_verified_file_sha(target: Path) -> tuple[str, bool]:
    """Read SHA-256 for an already-confined source file (``O_NOFOLLOW`` + ``samestat`` for PDFs)."""
    if target.suffix.lower() == ".pdf":
        pdf_read = read_regular_pdf(
            target,
            max_bytes=MAX_PAGE_IMAGE_PDF_BYTES,
            require_nonempty=True,
            require_pdf_magic=False,
            compute_sha256=True,
            return_bytes=False,
        )
        if pdf_read.sha256 is None:
            raise OSError(f"{target.name} could not be hashed.")
        return pdf_read.sha256, pdf_read.is_pdf
    if is_link(target):
        raise OSError(f"{target.name} cannot be a symlink.")
    return file_sha256(target), False


def resolve_verified_pdf_uri(
    essay_id: str,
    locator: str,
    *,
    source_id: str | None = None,
    base_dir: Path | None = None,
) -> tuple[str | None, bool]:
    """Return ``(pdf_file_uri, missing_on_disk)`` for a confined, non-symlink source locator.

    Checks ``refuse_absolute_symlink_chain`` on the pre-``resolve()`` root (and on any
    workspace fallback root resolved by ``locator_target``) before delegating to
    ``resolve_evidence_path`` so symlinked ancestors above ``base_dir`` cannot slip
    through. Returns ``(None, False)`` for valid non-PDF files, ``(None, True)`` for
    missing/invalid/symlinked/escaping/empty/unreadable locators, and never raises.
    """
    target, _pdf_read, missing = _verify_confined_pdf(
        essay_id,
        locator,
        source_id=source_id,
        base_dir=base_dir,
        compute_sha256=False,
    )
    if target is None:
        return None, missing
    return target.as_uri(), False


def _open_verified_file(
    target: Path,
    essay_id: str,
    *,
    source_id: str | None,
    locator: str,
    read_only: bool = False,
) -> tuple[str, tuple[str, ...], bool, str, Mapping[str, str]]:
    """Open an already-confined file via ``cite_open`` and return text, pages, pdf flag, body, and page map."""
    subject = _subject_label(source_id)
    cite_essay_id = cite_essay_id_for_target(essay_id, target)

    if target.suffix.lower() == ".pdf":
        opened = open_for_citation(target, cite_essay_id, write_cache=not read_only)
        text = opened.text
        if not text.strip():
            raise ValueError(
                f"{subject} could not be verified because no readable text could be "
                f"extracted from the PDF ({locator})."
            )
        return text, opened.printed_pages, True, opened.body_text, opened.cleaned_page_map

    text = read_gathered_text(target, cite_essay_id)
    if not text.strip():
        raise ValueError(
            f"{subject} could not be verified because no readable text could be "
            f"extracted from the downloaded file ({locator})."
        )
    return text, (), False, "", MappingProxyType({})


def inspect_downloaded_source(
    essay_id: str,
    locator: str,
    *,
    base_dir: Path | None = None,
    offset: int = 0,
    max_chars: int = 12000,
) -> dict[str, Any]:
    """Read-only inspection of a downloaded PDF or text file inside the essay folder.

    Reuses ``resolve_evidence_path`` (symlink-, traversal-, and hidden-path-safe),
    single-fd PDF verification, and ``_open_verified_file(..., read_only=True)`` so callers get
    verified hashes, printed page numbers, and extracted text slices directly through
    MCP without mutating disk or writing sidecar caches.
    """
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a non-negative integer.")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars <= 0:
        raise ValueError("max_chars must be a positive integer.")

    target = resolve_evidence_path(
        essay_id,
        locator,
        source_id=None,
        base_dir=base_dir,
    )
    actual_sha, is_pdf_magic = _read_verified_file_sha(target)
    if target.suffix.lower() == ".pdf" and not is_pdf_magic:
        raise ValueError(
            f"The requested file could not be verified because no readable text could be "
            f"extracted from the PDF ({locator})."
        )
    text, printed_pages, is_pdf, _edge_stripped, _page_map = _open_verified_file(
        target,
        essay_id,
        source_id=None,
        locator=locator,
        read_only=True,
    )
    total_chars = len(text)
    clamped_offset = min(offset, total_chars)
    effective_max = min(max_chars, 100_000)
    sliced = text[clamped_offset : clamped_offset + effective_max]
    truncated = (clamped_offset + len(sliced)) < total_chars
    return {
        "locator": locator.strip().replace("\\", "/"),
        "file_sha256": actual_sha,
        "is_pdf": is_pdf,
        "printed_pages": list(printed_pages),
        "total_chars": total_chars,
        "offset": clamped_offset,
        "truncated": truncated,
        "untrusted": True,
        "untrusted_notice": UNTRUSTED_FENCE,
        "text": sliced,
    }


def verify_and_open_evidence(
    essay_id: str,
    catalog: EvidenceCatalog,
    *,
    base_dir: Path | None = None,
) -> VerifiedEvidenceBundle:
    """Verify every source in ``catalog`` against a real downloaded file on disk.

    Refuses missing files, symlinks, path traversal, empty files, hash mismatches,
    fabricated PDF pages, and quotes not present in the opened source text.
    """
    if not isinstance(catalog, EvidenceCatalog):
        raise TypeError(f"catalog must be EvidenceCatalog, got {type(catalog).__name__}")

    verified_records: list[EvidenceRecord] = []
    texts_map: dict[str, str] = {}
    edge_stripped_map: dict[str, str] = {}
    gathered_list: list[str] = []

    for rec in catalog.records:
        target = resolve_evidence_path(
            essay_id,
            rec.locator,
            source_id=rec.source_id,
            base_dir=base_dir,
        )
        try:
            actual_sha, is_pdf_magic = _read_verified_file_sha(target)
        except OSError as exc:
            raise ValueError(
                f"Source @{rec.source_id} could not be read from disk ({rec.locator}): {exc}"
            ) from exc
        if rec.file_sha256 and rec.file_sha256 != actual_sha:
            raise ValueError(
                f"Source @{rec.source_id} could not be verified because its downloaded file hash "
                f"does not match the file on disk ({rec.locator})."
            )
        if target.suffix.lower() == ".pdf" and not is_pdf_magic:
            raise ValueError(
                f"Source @{rec.source_id} could not be verified because no readable text could be "
                f"extracted from the PDF ({rec.locator})."
            )

        text, extracted_pages, is_pdf, edge_stripped_text, _page_map = _open_verified_file(
            target,
            essay_id,
            source_id=rec.source_id,
            locator=rec.locator,
        )

        verified_pages = rec.printed_pages
        if is_pdf:
            if not rec.printed_pages:
                verified_pages = extracted_pages
            else:
                if not extracted_pages:
                    raise ValueError(
                        f"Source @{rec.source_id} claims printed page(s) {', '.join(rec.printed_pages)}, "
                        f"but no printed page numbers were found in the opened PDF ({rec.locator})."
                    )
                missing_pages = [
                    p for p in rec.printed_pages if not page_span_printed(p, extracted_pages)
                ]
                if missing_pages:
                    raise ValueError(
                        f"Source @{rec.source_id} claims printed page(s) {', '.join(missing_pages)} "
                        f"not found in the opened PDF ({rec.locator}; found pages: "
                        f"{', '.join(extracted_pages[:10])})."
                    )

        for quote in rec.quotes:
            if quote.strip() and not (
                quote_appears_in_text(quote, text)
                or (bool(edge_stripped_text) and quote_appears_in_text(quote, edge_stripped_text))
            ):
                raise ValueError(
                    f"Source @{rec.source_id} contains a quote that was not found in the opened "
                    f"file ({rec.locator})."
                )

        verified_rec = replace(
            rec,
            file_sha256=actual_sha,
            printed_pages=verified_pages,
        )
        verified_records.append(verified_rec)
        texts_map[rec.source_id] = text
        if edge_stripped_text:
            edge_stripped_map[rec.source_id] = edge_stripped_text
        gathered_list.append(text)

    verified_catalog = EvidenceCatalog(records=tuple(verified_records))
    return VerifiedEvidenceBundle(
        catalog=verified_catalog,
        texts_by_source_id=MappingProxyType(texts_map),
        gathered_texts=tuple(gathered_list),
        edge_stripped_texts_by_source_id=MappingProxyType(edge_stripped_map),
    )


def evidence_files_fingerprint(
    essay_id: str,
    evidence: EvidenceCatalog | None,
    *,
    base_dir: Path | None = None,
) -> tuple[tuple[str, str, int, int], ...]:
    """Capture lightweight ``os.lstat`` metadata for each evidence file without opening PDFs."""
    if evidence is None or not evidence.records:
        return ()
    entries: list[tuple[str, str, int, int]] = []
    for rec in evidence.records:
        locator = rec.locator.strip()
        if not locator:
            entries.append((rec.source_id, "", -1, -1))
            continue
        try:
            target = resolve_evidence_path(
                essay_id,
                locator,
                source_id=rec.source_id,
                base_dir=base_dir,
            )
            if is_link(target):
                entries.append((rec.source_id, locator, -1, -1))
                continue
            st = os.lstat(target)
        except (ValueError, OSError):
            entries.append((rec.source_id, locator, -1, -1))
            continue
        if not stat.S_ISREG(st.st_mode):
            entries.append((rec.source_id, locator, -1, -1))
            continue
        entries.append((rec.source_id, str(target), st.st_mtime_ns, st.st_size))
    return tuple(entries)


def _disk_blocker(
    code: str,
    message: str,
    *,
    remediation: str,
    excerpt: str = "",
) -> GateFinding:
    return GateFinding(
        code=code,
        severity="blocker",
        gate_group="citation",
        message=message,
        excerpt=excerpt[:180],
        remediation=remediation,
    )


def load_verified_source_texts(
    essay_id: str,
    evidence: EvidenceCatalog | None,
    *,
    base_dir: Path | None = None,
    read_only: bool = True,
) -> LoadedEvidenceTexts:
    """Open every saved source file on disk and report blockers for missing or tampered files."""
    if evidence is None or not evidence.records:
        return LoadedEvidenceTexts(
            gathered_texts=(),
            texts_by_source_id=MappingProxyType({}),
            disk_blockers=(),
        )

    texts_map: dict[str, str] = {}
    edge_stripped_map: dict[str, str] = {}
    page_maps: dict[str, Mapping[str, str]] = {}
    gathered_list: list[str] = []
    blockers: list[GateFinding] = []
    download_fix = (
        "Download the full-text file into the essay folder and re-save verified evidence."
    )
    replace_fix = "Replace the unreadable file with a text-readable downloaded PDF or document."

    for rec in evidence.records:
        if not rec.locator.strip():
            blockers.append(
                _disk_blocker(
                    "citation-unopened-source",
                    f"Source @{rec.source_id} ({rec.title}) has no downloaded file path on disk.",
                    remediation=download_fix,
                )
            )
            continue

        try:
            target = resolve_evidence_path(
                essay_id, rec.locator, source_id=rec.source_id, base_dir=base_dir
            )
        except (ValueError, OSError) as exc:
            blockers.append(
                _disk_blocker(
                    "citation-unopened-source",
                    str(exc),
                    excerpt=rec.locator,
                    remediation=download_fix,
                )
            )
            continue

        try:
            actual_sha, is_pdf_magic = _read_verified_file_sha(target)
        except OSError as exc:
            blockers.append(
                _disk_blocker(
                    "citation-unopened-source",
                    f"Source @{rec.source_id} could not be read on disk ({rec.locator}): {exc}",
                    excerpt=rec.locator,
                    remediation="Check that the downloaded source file is readable and re-verify it.",
                )
            )
            continue

        if rec.file_sha256 and actual_sha != rec.file_sha256:
            blockers.append(
                _disk_blocker(
                    "citation-source-changed",
                    f"Downloaded file for source @{rec.source_id} ({rec.locator}) changed on disk "
                    "after verification.",
                    excerpt=rec.locator,
                    remediation=(
                        "Re-run evidence verification after replacing or updating a downloaded source file."
                    ),
                )
            )
            continue

        if target.suffix.lower() == ".pdf" and not is_pdf_magic:
            blockers.append(
                _disk_blocker(
                    "citation-unopened-source",
                    f"Source @{rec.source_id} could not be verified because no readable text "
                    f"could be extracted from the PDF ({rec.locator}).",
                    excerpt=rec.locator,
                    remediation=replace_fix,
                )
            )
            continue

        try:
            text, _pages, is_pdf, edge_stripped_text, cleaned_page_map = _open_verified_file(
                target,
                essay_id,
                source_id=rec.source_id,
                locator=rec.locator,
                read_only=read_only,
            )
        except (ValueError, OSError) as exc:
            blockers.append(
                _disk_blocker(
                    "citation-unopened-source",
                    str(exc),
                    excerpt=rec.locator,
                    remediation=replace_fix,
                )
            )
            continue

        texts_map[rec.source_id] = text
        if edge_stripped_text:
            edge_stripped_map[rec.source_id] = edge_stripped_text
        if is_pdf and not rec.retracted and cleaned_page_map:
            page_maps[rec.source_id] = cleaned_page_map
        gathered_list.append(text)

    return LoadedEvidenceTexts(
        gathered_texts=tuple(gathered_list),
        texts_by_source_id=MappingProxyType(texts_map),
        disk_blockers=tuple(blockers),
        edge_stripped_texts_by_source_id=MappingProxyType(edge_stripped_map),
        page_maps_by_source_id=MappingProxyType(page_maps),
    )


def _iter_verified_pdf_records(
    essay_id: str,
    evidence: EvidenceCatalog | None,
    *,
    base_dir: Path | None = None,
    only_source_ids: Collection[str] | None = None,
) -> Iterator[tuple[EvidenceRecord, Path, os.stat_result, str, str | None]]:
    """Yield verified non-retracted PDF records with single-fd ``O_NOFOLLOW`` + ``samestat`` + SHA-256."""
    if evidence is None or not evidence.records:
        return
    wanted = set(only_source_ids) if only_source_ids is not None else None
    seen_targets: dict[Path, tuple[os.stat_result, str, str | None] | None] = {}
    for rec in evidence.records:
        if rec.retracted or not rec.locator.strip():
            continue
        if wanted is not None and rec.source_id not in wanted:
            continue
        target, _missing = _confine_pdf_target(
            essay_id, rec.locator, source_id=rec.source_id, base_dir=base_dir
        )
        if target is None:
            continue
        if target in seen_targets:
            seen_entry = seen_targets[target]
        else:
            try:
                pdf_read = read_regular_pdf(
                    target,
                    max_bytes=MAX_PAGE_IMAGE_PDF_BYTES,
                    require_nonempty=True,
                    require_pdf_magic=True,
                    compute_sha256=True,
                    return_bytes=False,
                )
            except OSError:
                seen_targets[target] = None
                continue
            if pdf_read.sha256 is None:
                seen_targets[target] = None
                continue
            seen_entry = (
                pdf_read.stat_result,
                pdf_read.sha256,
                cite_essay_id_for_target(essay_id, target),
            )
            seen_targets[target] = seen_entry
        if seen_entry is None:
            continue
        st, actual_sha, cite_essay_id = seen_entry
        if rec.file_sha256 and actual_sha != rec.file_sha256:
            continue
        yield rec, target, st, actual_sha, cite_essay_id


def load_verified_source_page_maps(
    essay_id: str,
    evidence: EvidenceCatalog | None,
    *,
    base_dir: Path | None = None,
    only_source_ids: Collection[str] | None = None,
) -> Mapping[str, Mapping[str, str]]:
    """Read-only printed-page text maps for verified non-retracted PDF sources."""
    out: dict[str, Mapping[str, str]] = {}
    for rec, target, _st, _sha, cite_essay_id in _iter_verified_pdf_records(
        essay_id,
        evidence,
        base_dir=base_dir,
        only_source_ids=only_source_ids,
    ):
        page_map = extract_printed_page_map(target, essay_id=cite_essay_id)
        if page_map:
            out[rec.source_id] = MappingProxyType(page_map)
    return MappingProxyType(out)


def _pdf_gaps_stat_sig(target: Path) -> tuple[int, int]:
    gaps_path = target.parent / GAPS_NAME
    try:
        if not is_link(gaps_path) and gaps_path.is_file():
            st = os.lstat(gaps_path)
            if stat.S_ISREG(st.st_mode):
                return (st.st_mtime_ns, st.st_size)
    except OSError:
        pass
    return (0, 0)


def _cached_pdf_page_index_and_total(
    target: Path,
    st: os.stat_result,
    actual_sha: str,
    *,
    cite_essay_id: str | None,
) -> tuple[Mapping[str, tuple[int, int]], int]:
    """Return cached or freshly extracted ``(index_map, total_pages)`` with zero disk writes."""
    cache_key = (
        str(target),
        st.st_dev,
        st.st_ino,
        st.st_mtime_ns,
        st.st_size,
        actual_sha,
        _pdf_gaps_stat_sig(target),
    )
    with _PDF_PAGE_INDEX_CACHE_LOCK:
        cached = _PDF_PAGE_INDEX_CACHE.get(cache_key)
        if cached is not None:
            _PDF_PAGE_INDEX_CACHE.move_to_end(cache_key)
            return cached

    page_index_map, total_pages = extract_printed_page_index_map_and_total(
        target, essay_id=cite_essay_id
    )
    frozen_entry: tuple[Mapping[str, tuple[int, int]], int] = (
        MappingProxyType(dict(page_index_map)),
        total_pages,
    )
    with _PDF_PAGE_INDEX_CACHE_LOCK:
        _PDF_PAGE_INDEX_CACHE[cache_key] = frozen_entry
        _PDF_PAGE_INDEX_CACHE.move_to_end(cache_key)
        while len(_PDF_PAGE_INDEX_CACHE) > _PDF_PAGE_INDEX_CACHE_MAX:
            _PDF_PAGE_INDEX_CACHE.popitem(last=False)
    return frozen_entry


def _load_verified_pdf_page_index_and_totals(
    essay_id: str,
    evidence: EvidenceCatalog | None,
    *,
    base_dir: Path | None = None,
    only_source_ids: Collection[str] | None = None,
) -> tuple[dict[str, Path], dict[str, dict[str, tuple[int, int]]], dict[str, int]]:
    """Read-only hash-verified PDF paths, printed-page index maps, and physical page counts."""
    pdf_paths: dict[str, Path] = {}
    index_maps: dict[str, dict[str, tuple[int, int]]] = {}
    total_pages_by_id: dict[str, int] = {}
    for rec, target, st, actual_sha, cite_essay_id in _iter_verified_pdf_records(
        essay_id,
        evidence,
        base_dir=base_dir,
        only_source_ids=only_source_ids,
    ):
        page_index_map, total_pages = _cached_pdf_page_index_and_total(
            target,
            st,
            actual_sha,
            cite_essay_id=cite_essay_id,
        )
        if page_index_map:
            pdf_paths[rec.source_id] = target
            index_maps[rec.source_id] = dict(page_index_map)
        if total_pages > 0:
            total_pages_by_id[rec.source_id] = total_pages
    return pdf_paths, index_maps, total_pages_by_id


def load_verified_pdf_page_index_maps(
    essay_id: str,
    evidence: EvidenceCatalog | None,
    *,
    base_dir: Path | None = None,
    only_source_ids: Collection[str] | None = None,
) -> tuple[dict[str, Path], dict[str, dict[str, tuple[int, int]]]]:
    """Read-only hash-verified PDF paths and printed-page index maps (skipping retracted/tampered/symlinks)."""
    pdf_paths, index_maps, _totals = _load_verified_pdf_page_index_and_totals(
        essay_id,
        evidence,
        base_dir=base_dir,
        only_source_ids=only_source_ids,
    )
    return pdf_paths, index_maps


def load_verified_pdf_ui_page_maps(
    essay_id: str,
    evidence: EvidenceCatalog | None,
    *,
    base_dir: Path | None = None,
    only_source_ids: Collection[str] | None = None,
) -> tuple[dict[str, dict[str, int]], dict[str, int]]:
    """Read-only 1-based physical PDF page maps and total page counts for verified local PDFs."""
    _pdf_paths, index_maps, total_pages_by_id = _load_verified_pdf_page_index_and_totals(
        essay_id,
        evidence,
        base_dir=base_dir,
        only_source_ids=only_source_ids,
    )
    page_maps_1based: dict[str, dict[str, int]] = {}
    for sid, raw_map in index_maps.items():
        total = total_pages_by_id.get(sid)
        converted: dict[str, int] = {}
        for label, (page_idx_0, _chars) in raw_map.items():
            phys = page_idx_0 + 1
            if phys >= 1 and (total is None or phys <= total):
                converted[label] = phys
        if converted:
            page_maps_1based[sid] = converted
    return page_maps_1based, total_pages_by_id


def load_verified_pdf_page_visual_metrics(
    essay_id: str,
    evidence: EvidenceCatalog | None,
    *,
    base_dir: Path | None = None,
    only_source_ids: Collection[str] | None = None,
) -> tuple[dict[str, Path], dict[str, dict[str, tuple[int, int, float, bool]]]]:
    """Read-only hash-verified PDF paths and per-page visual metrics (skipping retracted/tampered/symlinks)."""
    pdf_paths: dict[str, Path] = {}
    metrics_maps: dict[str, dict[str, tuple[int, int, float, bool]]] = {}
    for rec, target, _st, _sha, cite_essay_id in _iter_verified_pdf_records(
        essay_id,
        evidence,
        base_dir=base_dir,
        only_source_ids=only_source_ids,
    ):
        page_metrics = extract_printed_page_visual_metrics(target, essay_id=cite_essay_id)
        if page_metrics:
            pdf_paths[rec.source_id] = target
            metrics_maps[rec.source_id] = page_metrics
    return pdf_paths, metrics_maps


_NON_SOURCE_UPLOAD_PDF_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:^|[\s_-])(?:assignment[\s_-]*brief|module[\s_-]*brief|coursework[\s_-]*brief|"
    r"essay[\s_-]*brief|brief|marking[\s_-]*rubric|marking[\s_-]*scheme|mark[\s_-]*scheme|"
    r"rubric|assessment[\s_-]*criteria)(?:[\s_-]*\d+)?\.pdf$"
)


def _collect_pdf_candidates_no_symlink(
    folder: Path,
    *,
    prefix: str,
    recursive: bool,
    out: list[tuple[Path, str, bool]],
    skip_brief_names: bool = False,
) -> None:
    if is_link(folder) or not folder.is_dir():
        return
    try:
        entries = sorted(folder.iterdir(), key=lambda p: p.name.casefold())
    except OSError:
        return
    for entry in entries:
        name = entry.name
        if name.startswith(".") or is_link(entry):
            continue
        if entry.is_dir():
            if not recursive:
                continue
            if name.casefold() in _SKIP_SCAN_DIRS or name.endswith("-read-parts"):
                continue
            sub_prefix = f"{prefix}/{name}" if prefix else name
            _collect_pdf_candidates_no_symlink(
                entry,
                prefix=sub_prefix,
                recursive=True,
                out=out,
                skip_brief_names=skip_brief_names,
            )
            continue
        if not entry.is_file() or entry.suffix.lower() != ".pdf":
            continue
        rel_name = f"{prefix}/{name}" if prefix else name
        out.append((entry, rel_name, skip_brief_names))


def _slug(value: str) -> str:
    return _NON_ALNUM_RE.sub("", value.casefold())


def _paper_matches_downloaded(
    paper: Mapping[str, Any],
    downloaded_files: Sequence[str],
) -> bool:
    lowered_paths = {p.replace("\\", "/").casefold() for p in downloaded_files}
    lowered_names = {Path(p).name.casefold() for p in downloaded_files}
    file_slugs = [_slug(Path(p).stem) for p in downloaded_files]

    for key in ("locator", "filename", "file", "path"):
        val = paper.get(key)
        if isinstance(val, str) and val.strip():
            norm = val.strip().replace("\\", "/").casefold()
            if norm in lowered_paths or Path(norm).name in lowered_names:
                return True

    doi = paper.get("doi")
    if isinstance(doi, str) and doi.strip():
        doi_slug = _slug(doi)
        if len(doi_slug) >= 6 and any(doi_slug in fs for fs in file_slugs):
            return True

    title = paper.get("title")
    if isinstance(title, str) and title.strip():
        title_slug = _slug(title)
        if len(title_slug) >= 8 and any(
            (len(fs) >= 8 and (fs in title_slug or title_slug[:18] in fs)) for fs in file_slugs
        ):
            return True

    return False


def check_downloaded_pdfs(
    essay_id: str,
    *,
    contract: AssignmentContract | None,
    candidate_papers: Sequence[Mapping[str, Any]] = (),
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Check real downloaded PDFs in the essay folder against ``contract.gather_floor``.

    Auto-passes (``needs_student_download=False``) when enough real full-text PDFs
    are already on disk, and lists missing/paywalled candidate papers when more
    downloads are needed via the student's university library.
    """
    default_work = work_dir(essay_id)
    root = Path(base_dir) if base_dir is not None else default_work

    candidate_entries: list[tuple[Path, str, bool]] = []
    _collect_pdf_candidates_no_symlink(
        root,
        prefix="",
        recursive=False,
        out=candidate_entries,
    )
    for sub in ("sources", "papers"):
        _collect_pdf_candidates_no_symlink(
            root / sub,
            prefix=sub,
            recursive=True,
            out=candidate_entries,
        )

    include_uploads = base_dir is None
    if not include_uploads:
        try:
            include_uploads = root.resolve() == default_work.resolve()
        except OSError:
            include_uploads = False
    skip_hashes = frozenset(
        h
        for h in (
            contract.brief_sha256 if contract is not None else None,
            contract.rubric_sha256 if contract is not None else None,
        )
        if isinstance(h, str) and h
    )
    if include_uploads:
        up_dir = uploads_dir(essay_id)
        _collect_pdf_candidates_no_symlink(
            up_dir,
            prefix=f"uploads/{up_dir.name}",
            recursive=True,
            out=candidate_entries,
            skip_brief_names=True,
        )

    downloaded_files: list[str] = []
    seen_real: set[Path] = set()
    total_candidates = len(candidate_entries)
    pdf_label = "PDF" if total_candidates == 1 else "PDFs"
    for checked_idx, (entry, rel_name, is_upload_candidate) in enumerate(
        candidate_entries, start=1
    ):
        try:
            if is_upload_candidate and _NON_SOURCE_UPLOAD_PDF_RE.search(entry.name):
                continue
            need_sha = bool(is_upload_candidate and skip_hashes)
            try:
                if entry.suffix.lower() != ".pdf":
                    continue
                refuse_absolute_symlink_chain(entry)
                pdf_read = read_regular_pdf(
                    entry,
                    max_bytes=MAX_PAGE_IMAGE_PDF_BYTES,
                    require_nonempty=True,
                    require_pdf_magic=True,
                    compute_sha256=need_sha,
                    return_bytes=False,
                )
            except OSError:
                continue
            if need_sha and pdf_read.sha256 in skip_hashes:
                continue
            real = entry.resolve()
            if real in seen_real:
                continue
            seen_real.add(real)
            downloaded_files.append(rel_name)
        finally:
            report_progress(
                checked_idx,
                total_candidates,
                f"Checked {checked_idx} of {total_candidates} {pdf_label}",
            )

    missing_papers: list[dict[str, Any]] = []
    for paper in candidate_papers:
        raw_paper: object = paper
        if not isinstance(raw_paper, Mapping):
            continue
        if _paper_matches_downloaded(paper, downloaded_files):
            continue
        missing_entry: dict[str, Any] = {
            "title": str(paper.get("title") or "Untitled paper").strip(),
            "authors": paper.get("authors") or paper.get("author") or "",
            "year": str(paper.get("year") or "").strip(),
            "doi": str(paper.get("doi") or "").strip() or None,
            "url": str(paper.get("url") or "").strip() or None,
            "reason": "Not yet downloaded on disk; download the full-text PDF via your university library.",
        }
        missing_papers.append(missing_entry)

    gather_floor = contract.gather_floor if contract is not None else 0
    downloaded_count = len(downloaded_files)
    if gather_floor > 0:
        needs_student_download = downloaded_count < gather_floor
    else:
        needs_student_download = bool(missing_papers) or downloaded_count == 0

    if not needs_student_download:
        if gather_floor > 0:
            summary = (
                f"Found {downloaded_count} downloaded PDF(s) on disk, meeting the requirement of "
                f"{gather_floor}. Ready to verify and read sources."
            )
        else:
            summary = f"Found {downloaded_count} downloaded PDF(s) on disk. Ready to verify and read sources."
    else:
        if gather_floor > 0:
            short = max(0, gather_floor - downloaded_count)
            base_msg = (
                f"Found {downloaded_count} of {gather_floor} required PDF(s) on disk. "
                f"Please download at least {short} more full-text PDF(s) via your university library "
                "into the essay folder."
            )
        else:
            base_msg = (
                "No full-text PDFs were found in the essay folder yet. "
                "Please download the needed full-text PDF(s) via your university library."
            )
        if missing_papers:
            base_msg += f" ({len(missing_papers)} candidate paper(s) still missing on disk.)"
        summary = base_msg

    return {
        "needs_student_download": needs_student_download,
        "downloaded_count": downloaded_count,
        "gather_floor": gather_floor,
        "downloaded_files": downloaded_files,
        "missing_papers": missing_papers,
        "summary": summary,
    }


def _format_printed_pages_clause(pages: Sequence[str]) -> str:
    cleaned = [p.strip() for p in pages if isinstance(p, str) and p.strip()]
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return f"(p. {cleaned[0]})"
    if len(cleaned) <= 4:
        return f"(pp. {', '.join(cleaned)})"
    return f"(pp. {', '.join(cleaned[:3])}, ...)"


def build_source_provenance_badge(
    record: EvidenceRecord,
    registry_check: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a plain-English provenance badge combining registry checks with disk PDF opening.

    Pure and composable: performs zero network or filesystem I/O. Shows clearly what the
    local opened-file verification proved alongside public registry existence results.
    """
    locator = record.locator.strip()
    file_opened = bool(record.file_sha256.strip() or locator)
    is_pdf = locator.lower().endswith(".pdf")
    file_label = "PDF" if is_pdf else "Source file"
    pages = [p.strip() for p in record.printed_pages if isinstance(p, str) and p.strip()]
    has_quotes = any(isinstance(q, str) and q.strip() for q in record.quotes)
    quote_verified = file_opened and has_quotes
    page_clause = _format_printed_pages_clause(pages)

    if not file_opened:
        local_clause = "Source file not opened"
    elif quote_verified:
        local_clause = (
            f"{file_label} opened & quote verified {page_clause}".strip()
            if page_clause
            else f"{file_label} opened & quote verified"
        )
    else:
        local_clause = (
            f"{file_label} opened {page_clause}".strip() if page_clause else f"{file_label} opened"
        )

    if registry_check is None:
        offline_skipped = True
        checked_registries: list[str] = []
        confirmed_registries: list[str] = []
        retracted_by_registry = False
        raw_registry_badge = ""
    else:
        offline_skipped = bool(registry_check.get("offline_skipped"))
        raw_checked = registry_check.get("checked_registries")
        checked_registries = (
            [str(item).strip() for item in raw_checked if isinstance(item, str) and item.strip()]
            if isinstance(raw_checked, Sequence) and not isinstance(raw_checked, (str, bytes))
            else []
        )
        raw_confirmed = registry_check.get("confirmed_registries")
        confirmed_registries = (
            sorted(
                {
                    str(item).strip()
                    for item in raw_confirmed
                    if isinstance(item, str) and item.strip()
                }
            )
            if isinstance(raw_confirmed, Sequence) and not isinstance(raw_confirmed, (str, bytes))
            else []
        )
        retracted_by_registry = bool(registry_check.get("retracted_by_registry"))
        raw_registry_badge = (
            str(registry_check.get("badge")).strip()
            if isinstance(registry_check.get("badge"), str)
            else ""
        )

    two_of_three_confirmed = len(confirmed_registries) >= 2
    retracted = bool(record.retracted or retracted_by_registry)

    if raw_registry_badge:
        registry_badge = raw_registry_badge
    elif offline_skipped:
        registry_badge = "Registry check skipped offline"
    elif retracted_by_registry:
        registry_badge = "Flagged as retracted in public registries — do not cite"
    elif two_of_three_confirmed:
        registry_badge = f"Confirmed in {' + '.join(confirmed_registries)}"
    elif len(confirmed_registries) == 1:
        registry_badge = f"Only found in {confirmed_registries[0]} — double-check this source"
    else:
        registry_badge = "Not confirmed in public registries — verify this source manually"

    if retracted:
        status = "retracted"
        if retracted_by_registry and "retracted" in registry_badge.casefold():
            badge = f"{registry_badge}; {local_clause}"
        else:
            badge = f"Retracted source — do not cite ({local_clause})"
    elif offline_skipped:
        status = "local_only_offline"
        badge = f"{local_clause} (offline registry check skipped)"
    elif two_of_three_confirmed:
        status = "verified_two_registries"
        badge = f"{registry_badge}; {local_clause}"
    elif len(confirmed_registries) == 1:
        status = "single_registry_warning"
        badge = f"{registry_badge}; {local_clause}"
    else:
        status = "unconfirmed_registry_warning"
        badge = f"{registry_badge}; {local_clause}"

    return {
        "source_id": record.source_id,
        "status": status,
        "badge": badge,
        "registry_badge": registry_badge,
        "local_verification": local_clause,
        "file_opened": file_opened,
        "is_pdf": is_pdf,
        "quote_verified": quote_verified,
        "printed_pages": pages,
        "checked_registries": checked_registries,
        "confirmed_registries": confirmed_registries,
        "two_of_three_confirmed": two_of_three_confirmed,
        "retracted": retracted,
        "retracted_by_registry": retracted_by_registry,
        "offline_skipped": offline_skipped,
    }
