"""Disk-verified evidence opening and downloaded-PDF checks for essay-writer vNext.

Enforces the hard rule: if a source file is not downloaded and opened on disk
inside the essay folder, it cannot be saved as verified evidence or cited in a
compiled essay. Reuses ``citations/`` PDF and grounding modules for all PDF/text extraction
(zero duplicate PDF parsing) and stays strictly free of MCP/server imports.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import threading
from collections import OrderedDict
from collections.abc import Collection, Mapping, Sequence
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
from essay_writer.citations.pdf_gaps import GAPS_NAME, MAX_PAGE_IMAGE_PDF_BYTES, pdf_magic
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
    if target is None:
        return None
    if kind == "upload":
        return _confine_no_symlink(uploads_dir(essay_id), parts[2:], source_id=source_id)
    if kind == "kb1-file":
        if parts[0] == "kb1":
            return _confine_no_symlink(kb1_module_dir(essay_id), parts[2:], source_id=source_id)
        return _confine_no_symlink(essay_dir(essay_id) / "kb1", parts[3:], source_id=source_id)
    if kind == "brief":
        return _confine_no_symlink(essay_dir(essay_id), parts[2:], source_id=source_id)
    return None


def resolve_evidence_path(
    essay_id: str,
    locator: str,
    *,
    source_id: str | None,
    base_dir: Path | None = None,
) -> Path:
    subject = _subject_label(source_id)
    parts = validate_locator_parts(locator, source_id)
    default_work = work_dir(essay_id)
    root = Path(base_dir) if base_dir is not None else default_work

    candidate = _confine_no_symlink(root, parts, source_id=source_id)
    target = candidate
    if not candidate.exists() and parts[0] in {"uploads", "Essay-writer", "kb1"}:
        use_workspace_lookup = base_dir is None
        if not use_workspace_lookup:
            try:
                use_workspace_lookup = root.resolve() == default_work.resolve()
            except OSError:
                use_workspace_lookup = False
        if use_workspace_lookup:
            ws_target = _workspace_locator_target_no_symlink(
                essay_id, locator, parts, source_id=source_id
            )
            if ws_target is not None:
                target = ws_target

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


def _confine_verified_pdf_candidate(
    essay_id: str,
    locator: str,
    *,
    source_id: str | None = None,
    base_dir: Path | None = None,
) -> tuple[Path | None, bool]:
    """Confine ``locator`` to a non-symlink ``.pdf`` path without opening or parsing its contents."""
    try:
        parts = validate_locator_parts(locator, source_id)
        default_work = work_dir(essay_id)
        root = Path(base_dir) if base_dir is not None else default_work
        root_abs = root if root.is_absolute() else Path(os.path.abspath(root))
        refuse_absolute_symlink_chain(root_abs)

        if parts[0] in {"uploads", "Essay-writer", "kb1"}:
            direct_candidate = root_abs.joinpath(*parts)
            if not direct_candidate.exists() and not direct_candidate.is_symlink():
                use_workspace_lookup = base_dir is None
                if not use_workspace_lookup:
                    try:
                        use_workspace_lookup = root_abs.resolve() == default_work.resolve()
                    except OSError:
                        use_workspace_lookup = False
                if use_workspace_lookup:
                    kind, ws_target = locator_target(essay_id, locator)
                    if ws_target is not None:
                        if kind == "upload":
                            refuse_absolute_symlink_chain(uploads_dir(essay_id))
                        elif kind == "kb1-file":
                            kb_root = (
                                kb1_module_dir(essay_id)
                                if parts[0] == "kb1"
                                else essay_dir(essay_id) / "kb1"
                            )
                            refuse_absolute_symlink_chain(kb_root)
                        elif kind == "brief":
                            refuse_absolute_symlink_chain(essay_dir(essay_id))

        target = resolve_evidence_path(
            essay_id,
            locator,
            source_id=source_id,
            base_dir=base_dir,
        )
        if target.is_symlink() or not target.is_file():
            return None, True
        if target.stat().st_size <= 0:
            return None, True
        if target.suffix.lower() != ".pdf":
            return None, False
        return target.resolve(), False
    except (OSError, ValueError):
        return None, True


def _resolve_verified_pdf_path(
    essay_id: str,
    locator: str,
    *,
    source_id: str | None = None,
    base_dir: Path | None = None,
) -> tuple[Path | None, bool]:
    """Return ``(resolved_pdf_path, missing_on_disk)`` for a confined, non-symlink PDF locator."""
    target, missing = _confine_verified_pdf_candidate(
        essay_id,
        locator,
        source_id=source_id,
        base_dir=base_dir,
    )
    if target is None:
        return None, missing
    try:
        open_flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_CLOEXEC", 0)
        )
        fd = os.open(target, open_flags)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size <= 0:
                return None, True
            head = os.read(fd, 1024)
        finally:
            os.close(fd)
        if not pdf_magic(head):
            return None, True
        return target, False
    except OSError:
        return None, True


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
    target, missing = _resolve_verified_pdf_path(
        essay_id,
        locator,
        source_id=source_id,
        base_dir=base_dir,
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
) -> tuple[str, tuple[str, ...], bool, str]:
    """Open an already-confined file via ``cite_open`` and return ``(text, printed_pages, is_pdf, body_text)``."""
    subject = _subject_label(source_id)
    cite_essay_id: str | None = None
    try:
        if research_file(essay_id, str(target)) is not None:
            cite_essay_id = essay_id
    except ValueError:
        cite_essay_id = None

    if target.suffix.lower() == ".pdf":
        opened = open_for_citation(target, cite_essay_id, write_cache=not read_only)
        text = opened.text
        if not text.strip():
            raise ValueError(
                f"{subject} could not be verified because no readable text could be "
                f"extracted from the PDF ({locator})."
            )
        return text, opened.printed_pages, True, opened.body_text

    text = read_gathered_text(target, cite_essay_id)
    if not text.strip():
        raise ValueError(
            f"{subject} could not be verified because no readable text could be "
            f"extracted from the downloaded file ({locator})."
        )
    return text, (), False, ""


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
    ``file_sha256``, and ``_open_verified_file(..., read_only=True)`` so callers get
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
    actual_sha = file_sha256(target)
    text, printed_pages, is_pdf, _edge_stripped = _open_verified_file(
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
        actual_sha = file_sha256(target)
        if rec.file_sha256 and rec.file_sha256 != actual_sha:
            raise ValueError(
                f"Source @{rec.source_id} could not be verified because its downloaded file hash "
                f"does not match the file on disk ({rec.locator})."
            )

        text, extracted_pages, is_pdf, edge_stripped_text = _open_verified_file(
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
    """Capture lightweight ``os.stat`` metadata for each evidence file without opening PDFs."""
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
            st = os.stat(target)
        except (ValueError, OSError):
            entries.append((rec.source_id, locator, -1, -1))
            continue
        if not stat.S_ISREG(st.st_mode):
            entries.append((rec.source_id, locator, -1, -1))
            continue
        entries.append((rec.source_id, str(target), st.st_mtime_ns, st.st_size))
    return tuple(entries)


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
    gathered_list: list[str] = []
    blockers: list[GateFinding] = []

    for rec in evidence.records:
        if not rec.locator.strip():
            blockers.append(
                GateFinding(
                    code="citation-unopened-source",
                    severity="blocker",
                    gate_group="citation",
                    message=(
                        f"Source @{rec.source_id} ({rec.title}) has no downloaded file path on disk."
                    ),
                    remediation=(
                        "Download the full-text file into the essay folder and re-save verified evidence."
                    ),
                )
            )
            continue

        try:
            target = resolve_evidence_path(
                essay_id,
                rec.locator,
                source_id=rec.source_id,
                base_dir=base_dir,
            )
        except (ValueError, OSError) as exc:
            blockers.append(
                GateFinding(
                    code="citation-unopened-source",
                    severity="blocker",
                    gate_group="citation",
                    message=str(exc),
                    excerpt=rec.locator[:180],
                    remediation=(
                        "Download the full-text file into the essay folder and re-save verified evidence."
                    ),
                )
            )
            continue

        try:
            actual_sha = file_sha256(target)
        except OSError as exc:
            blockers.append(
                GateFinding(
                    code="citation-unopened-source",
                    severity="blocker",
                    gate_group="citation",
                    message=f"Source @{rec.source_id} could not be read on disk ({rec.locator}): {exc}",
                    excerpt=rec.locator[:180],
                    remediation="Check that the downloaded source file is readable and re-verify it.",
                )
            )
            continue

        if rec.file_sha256 and actual_sha != rec.file_sha256:
            blockers.append(
                GateFinding(
                    code="citation-source-changed",
                    severity="blocker",
                    gate_group="citation",
                    message=(
                        f"Downloaded file for source @{rec.source_id} ({rec.locator}) changed on disk "
                        "after verification."
                    ),
                    excerpt=rec.locator[:180],
                    remediation=(
                        "Re-run evidence verification after replacing or updating a downloaded source file."
                    ),
                )
            )
            continue

        try:
            text, _pages, _is_pdf, edge_stripped_text = _open_verified_file(
                target,
                essay_id,
                source_id=rec.source_id,
                locator=rec.locator,
                read_only=read_only,
            )
        except (ValueError, OSError) as exc:
            blockers.append(
                GateFinding(
                    code="citation-unopened-source",
                    severity="blocker",
                    gate_group="citation",
                    message=str(exc),
                    excerpt=rec.locator[:180],
                    remediation=(
                        "Replace the unreadable file with a text-readable downloaded PDF or document."
                    ),
                )
            )
            continue

        texts_map[rec.source_id] = text
        if edge_stripped_text:
            edge_stripped_map[rec.source_id] = edge_stripped_text
        gathered_list.append(text)

    return LoadedEvidenceTexts(
        gathered_texts=tuple(gathered_list),
        texts_by_source_id=MappingProxyType(texts_map),
        disk_blockers=tuple(blockers),
        edge_stripped_texts_by_source_id=MappingProxyType(edge_stripped_map),
    )


def load_verified_source_page_maps(
    essay_id: str,
    evidence: EvidenceCatalog | None,
    *,
    base_dir: Path | None = None,
    only_source_ids: Collection[str] | None = None,
) -> Mapping[str, Mapping[str, str]]:
    """Read-only printed-page text maps for verified non-retracted PDF sources."""
    if evidence is None or not evidence.records:
        return MappingProxyType({})
    wanted = set(only_source_ids) if only_source_ids is not None else None
    out: dict[str, Mapping[str, str]] = {}
    for rec in evidence.records:
        if rec.retracted:
            continue
        if wanted is not None and rec.source_id not in wanted:
            continue
        if not rec.locator.strip():
            continue
        try:
            target = resolve_evidence_path(
                essay_id,
                rec.locator,
                source_id=rec.source_id,
                base_dir=base_dir,
            )
            if target.suffix.lower() != ".pdf":
                continue
            actual_sha = file_sha256(target)
        except (ValueError, OSError):
            continue
        if rec.file_sha256 and actual_sha != rec.file_sha256:
            continue
        cite_essay_id: str | None = None
        try:
            if research_file(essay_id, str(target)) is not None:
                cite_essay_id = essay_id
        except ValueError:
            cite_essay_id = None
        page_map = extract_printed_page_map(target, essay_id=cite_essay_id)
        if page_map:
            out[rec.source_id] = MappingProxyType(page_map)
    return MappingProxyType(out)


def _pdf_gaps_stat_sig(target: Path) -> tuple[int, int]:
    gaps_path = target.parent / GAPS_NAME
    try:
        if not gaps_path.is_symlink() and gaps_path.is_file():
            st = gaps_path.stat()
            if stat.S_ISREG(st.st_mode):
                return (st.st_mtime_ns, st.st_size)
    except OSError:
        pass
    return (0, 0)


def _read_verified_pdf_stat_and_sha(target: Path) -> tuple[os.stat_result, str] | None:
    """Open ``target`` once via ``O_NOFOLLOW``, enforce PDF magic & size cap, and return ``(fstat, sha256)``."""
    open_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        fd = os.open(target, open_flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > MAX_PAGE_IMAGE_PDF_BYTES:
            return None
        hasher = hashlib.sha256()
        head = bytearray()
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_PAGE_IMAGE_PDF_BYTES:
                return None
            if len(head) < 1024:
                head.extend(chunk[: 1024 - len(head)])
            hasher.update(chunk)
        if total <= 0 or not pdf_magic(bytes(head)):
            return None
        return st, hasher.hexdigest()
    except OSError:
        return None
    finally:
        os.close(fd)


def _cached_pdf_page_index_and_total(
    target: Path,
    st: os.stat_result,
    actual_sha: str,
    *,
    essay_id: str,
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

    cite_essay_id: str | None = None
    try:
        if research_file(essay_id, str(target)) is not None:
            cite_essay_id = essay_id
    except ValueError:
        cite_essay_id = None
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
    if evidence is None or not evidence.records:
        return {}, {}, {}
    wanted = set(only_source_ids) if only_source_ids is not None else None
    pdf_paths: dict[str, Path] = {}
    index_maps: dict[str, dict[str, tuple[int, int]]] = {}
    total_pages_by_id: dict[str, int] = {}
    # Per-call deduplication by resolved target path: maps target -> (st, sha, extracted_or_none)
    # or None when the path failed PDF/size/regular-file verification.
    seen_targets: dict[
        Path,
        tuple[os.stat_result, str, tuple[Mapping[str, tuple[int, int]], int] | None] | None,
    ] = {}
    for rec in evidence.records:
        if rec.retracted:
            continue
        if wanted is not None and rec.source_id not in wanted:
            continue
        if not rec.locator.strip():
            continue
        target, _missing = _confine_verified_pdf_candidate(
            essay_id,
            rec.locator,
            source_id=rec.source_id,
            base_dir=base_dir,
        )
        if target is None:
            continue
        if target in seen_targets:
            seen_entry = seen_targets[target]
        else:
            stat_sha = _read_verified_pdf_stat_and_sha(target)
            if stat_sha is None:
                seen_targets[target] = None
                continue
            seen_entry = (stat_sha[0], stat_sha[1], None)
            seen_targets[target] = seen_entry
        if seen_entry is None:
            continue
        st, actual_sha, extracted = seen_entry
        if rec.file_sha256 and actual_sha != rec.file_sha256:
            continue
        if extracted is None:
            extracted = _cached_pdf_page_index_and_total(
                target,
                st,
                actual_sha,
                essay_id=essay_id,
            )
            seen_targets[target] = (st, actual_sha, extracted)
        page_index_map, total_pages = extracted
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
    if evidence is None or not evidence.records:
        return {}, {}
    wanted = set(only_source_ids) if only_source_ids is not None else None
    pdf_paths: dict[str, Path] = {}
    metrics_maps: dict[str, dict[str, tuple[int, int, float, bool]]] = {}
    for rec in evidence.records:
        if rec.retracted:
            continue
        if wanted is not None and rec.source_id not in wanted:
            continue
        if not rec.locator.strip():
            continue
        try:
            target = resolve_evidence_path(
                essay_id,
                rec.locator,
                source_id=rec.source_id,
                base_dir=base_dir,
            )
            if target.is_symlink() or target.suffix.lower() != ".pdf":
                continue
            actual_sha = file_sha256(target)
        except (ValueError, OSError):
            continue
        if rec.file_sha256 and actual_sha != rec.file_sha256:
            continue
        cite_essay_id: str | None = None
        try:
            if research_file(essay_id, str(target)) is not None:
                cite_essay_id = essay_id
        except ValueError:
            cite_essay_id = None
        page_metrics = extract_printed_page_visual_metrics(target, essay_id=cite_essay_id)
        if page_metrics:
            pdf_paths[rec.source_id] = target
            metrics_maps[rec.source_id] = page_metrics
    return pdf_paths, metrics_maps


def _is_valid_pdf_file(path: Path) -> bool:
    if path.is_symlink() or not path.is_file() or path.suffix.lower() != ".pdf":
        return False
    try:
        if path.stat().st_size <= 0:
            return False
        with path.open("rb") as handle:
            head = handle.read(1024)
    except OSError:
        return False
    return pdf_magic(head)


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
    if folder.is_symlink() or not folder.is_dir():
        return
    try:
        entries = sorted(folder.iterdir(), key=lambda p: p.name.casefold())
    except OSError:
        return
    for entry in entries:
        name = entry.name
        if name.startswith(".") or entry.is_symlink():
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
            if not _is_valid_pdf_file(entry):
                continue
            if is_upload_candidate and _NON_SOURCE_UPLOAD_PDF_RE.search(entry.name):
                continue
            if is_upload_candidate and skip_hashes:
                try:
                    if file_sha256(entry) in skip_hashes:
                        continue
                except OSError:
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
