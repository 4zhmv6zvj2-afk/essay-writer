"""Atomic mid-draft PDF verification and append engine for essay-writer vNext.

Allows students and companion UIs to drop a local PDF during Phases 2, 3, or 4,
verify it on disk without touching existing ``S1..SN`` records or Stop 1 plan
approval, flag retractions via public registries or search cards, and cleanly
invalidate stale Phase 4 review seals and draft compile approvals.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from essay_writer.citations.camp_cite_adapter import (
    format_reference_for_style,
    format_short_citation_for_style,
)
from essay_writer.citations.cite_open import open_for_citation
from essay_writer.citations.pdf_io import (
    PdfReadError,
    read_regular_pdf,
)
from essay_writer.domain.ir import (
    DEFAULT_REFERENCING_STYLE,
    EvidenceCatalog,
    EvidenceRecord,
)
from essay_writer.domain.progress import report_progress
from essay_writer.engine.add_pdf_fields import (
    MAX_AUTHOR_CHARS as _MAX_AUTHOR_CHARS,
)
from essay_writer.engine.add_pdf_fields import (
    MAX_META_CHARS as _MAX_META_CHARS,
)
from essay_writer.engine.add_pdf_fields import (
    MAX_SHORT_META_CHARS as _MAX_SHORT_META_CHARS,
)
from essay_writer.engine.add_pdf_fields import (
    MAX_TITLE_CHARS as _MAX_TITLE_CHARS,
)
from essay_writer.engine.add_pdf_fields import (
    MAX_YEAR_CHARS as _MAX_YEAR_CHARS,
)
from essay_writer.engine.add_pdf_fields import (
    build_pdf_evidence_record,
    normalize_confirmed_pdf_fields,
)
from essay_writer.engine.add_pdf_fields import (
    extract_author_from_filename as _extract_author_from_filename,
)
from essay_writer.engine.add_pdf_fields import (
    extract_doi_from_text as _extract_doi_from_text,
)
from essay_writer.engine.add_pdf_fields import (
    extract_title_from_text as _extract_title_from_text,
)
from essay_writer.engine.add_pdf_fields import (
    extract_year_from_filename as _extract_year_from_filename,
)
from essay_writer.engine.add_pdf_fields import (
    humanize_filename_title as _humanize_filename_title,
)
from essay_writer.engine.add_pdf_fields import (
    sanitize_metadata_text as _sanitize_metadata_text,
)
from essay_writer.engine.evidence_verify import (
    check_locator_symlink_chain,
    cite_essay_id_for_target,
    resolve_evidence_path,
    validate_locator_parts,
)
from essay_writer.engine.fsm import compute_phase
from essay_writer.engine.research_ops import ResearchProviders, default_research_providers
from essay_writer.research.search_state import (
    is_retracted_in_index,
    retracted_dois_in_search_card,
    retracted_titles_in_search_card,
)
from essay_writer.research.sources import (
    assign_short_ids,
    canonical_doi,
    mint_source_id,
    same_source,
)
from essay_writer.store.sequence_db import ArchivedSequenceError, SequenceStore
from essay_writer.workspace.durable import file_lock, is_link, refuse_repo_write, replace_bytes
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    MAX_UPLOAD_FILE_BYTES,
    has_symlink_ancestor,
    is_archived,
    module_code,
    refuse_absolute_symlink_chain,
    resolve_upload_source_path,
    validate_windows_safe_segment,
)
from essay_writer.workspace.system_paths import refuse_system_source_path

_UNSAFE_STEM_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9._-]+")
_MULTI_HYPHEN_RE: Final[re.Pattern[str]] = re.compile(r"-{2,}")
_MAX_STEM_CHARS: Final[int] = 96
_ADD_PDF_LOCK_NAME: Final[str] = ".add-pdf.lock"


@dataclass(frozen=True, slots=True)
class AddPdfResult:
    """Structured result returned after atomically verifying and appending a local PDF."""

    source_id: str
    locator: str
    duplicate: bool
    retracted: bool
    needs_metadata: bool
    short_citation: str
    formatted_reference: str
    printed_pages: tuple[str, ...]
    pdf_page_index_map: dict[str, int]
    pdf_total_pages: int
    catalog_sha256: str
    source_count: int
    seal_invalidated: bool
    ir_sha256: str | None
    phase: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "locator": self.locator,
            "duplicate": self.duplicate,
            "retracted": self.retracted,
            "needs_metadata": self.needs_metadata,
            "short_citation": self.short_citation,
            "formatted_reference": self.formatted_reference,
            "printed_pages": list(self.printed_pages),
            "pdf_page_index_map": dict(self.pdf_page_index_map),
            "pdf_total_pages": self.pdf_total_pages,
            "catalog_sha256": self.catalog_sha256,
            "source_count": self.source_count,
            "seal_invalidated": self.seal_invalidated,
            "ir_sha256": self.ir_sha256,
            "phase": self.phase,
        }


def _refuse_archived_before_write(store: SequenceStore, seq_dir: Path) -> None:
    if store.read_only:
        raise PermissionError("Cannot add a PDF using a read-only essay store.")
    if store.exists() and store.is_version_archived():
        raise ArchivedSequenceError(
            "This completed essay version is archived and read-only.",
            code="version-archived-readonly",
        )
    archive_dirs = [seq_dir]
    if seq_dir.parent.name == "versions":
        archive_dirs.append(seq_dir.parent.parent)
    for candidate_dir in archive_dirs:
        marker = candidate_dir / ARCHIVED_NAME
        if is_link(marker) or marker.exists():
            raise ArchivedSequenceError(
                "This module is archived and read-only.",
                code="module-archived",
            )
    try:
        mod = module_code(store.essay_id)
    except ValueError:
        mod = ""
    if mod and is_archived(mod):
        raise ArchivedSequenceError(
            f"Module {mod} is archived and read-only.",
            code="module-archived",
        )


def _read_pdf_for_add(
    path: Path, *, max_bytes: int, return_bytes: bool
) -> tuple[bytes | None, str]:
    """Read/hash a regular non-symlink PDF via ``pdf_io`` and map validation errors cleanly."""
    try:
        result = read_regular_pdf(
            path,
            max_bytes=max_bytes,
            require_nonempty=True,
            require_pdf_magic=True,
            compute_sha256=True,
            return_bytes=return_bytes,
        )
    except PdfReadError as exc:
        if exc.reason == "symlink":
            raise
        if exc.reason == "not-regular":
            raise ValueError("The selected path does not point to a regular PDF file.") from exc
        if exc.reason == "empty":
            raise ValueError("That PDF file is empty.") from exc
        if exc.reason == "too-large":
            limit_mb = max(1, max_bytes // (1024 * 1024))
            raise ValueError(f"That PDF file is too large (maximum {limit_mb} MB).") from exc
        if exc.reason == "invalid-magic":
            raise ValueError(
                "That file is not a valid PDF document (missing %PDF- header)."
            ) from exc
        raise
    if result.sha256 is None:
        raise OSError(f"{path.name} could not be hashed.")
    return result.data, result.sha256


def _sanitize_pdf_stem(raw_stem: str) -> str:
    cleaned = _UNSAFE_STEM_RE.sub("-", raw_stem.strip())
    cleaned = _MULTI_HYPHEN_RE.sub("-", cleaned).strip(".-_ ")
    if not cleaned:
        cleaned = "source"
    if len(cleaned) > _MAX_STEM_CHARS:
        cleaned = cleaned[:_MAX_STEM_CHARS].rstrip(".-_ ") or "source"
    try:
        validate_windows_safe_segment(f"{cleaned}.pdf")
    except ValueError:
        cleaned = "source"
    return cleaned


def _existing_pdf_with_sha(
    store: SequenceStore,
    seq_dir: Path,
    sources_dir: Path,
    target_sha: str,
    *,
    max_bytes: int,
) -> tuple[Path, str] | None:
    existing_catalog = store.load_evidence() if store.exists() else None
    if existing_catalog is not None:
        for rec in existing_catalog.records:
            if rec.file_sha256 == target_sha and rec.locator.strip():
                try:
                    rec_parts = validate_locator_parts(rec.locator, source_id=rec.source_id)
                    check_locator_symlink_chain(store.essay_id, rec_parts, seq_dir)
                    existing_target = resolve_evidence_path(
                        store.essay_id,
                        rec.locator,
                        source_id=rec.source_id,
                        base_dir=seq_dir,
                    )
                    if not has_symlink_ancestor(existing_target):
                        _raw, actual_sha = _read_pdf_for_add(
                            existing_target, max_bytes=max_bytes, return_bytes=False
                        )
                        if actual_sha == target_sha:
                            return existing_target, rec.locator.strip().replace("\\", "/")
                except (OSError, ValueError):
                    continue

    if sources_dir.is_dir() and not is_link(sources_dir):
        try:
            entries = sorted(sources_dir.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            entries = []
        for entry in entries:
            if is_link(entry) or not entry.is_file() or entry.suffix.lower() != ".pdf":
                continue
            try:
                _raw, actual_sha = _read_pdf_for_add(entry, max_bytes=max_bytes, return_bytes=False)
            except (OSError, ValueError):
                continue
            if actual_sha == target_sha:
                return entry, f"sources/{entry.name}"
    return None


def _refuse_lexical_unc_or_system_path(source_raw: str) -> None:
    """Reject UNC, mixed-slash UNC/device, and OS system prefixes lexically before any FS syscall."""
    if "\x00" in source_raw or "\n" in source_raw or "\r" in source_raw:
        raise ValueError("That file path is not valid.")
    stripped = source_raw.strip()
    norm_slashes = stripped.replace("\\", "/")
    if norm_slashes.startswith("//"):
        raise ValueError("Cannot upload files from network or device paths.")
    is_drive = (
        len(stripped) >= 2
        and stripped[0].isascii()
        and stripped[0].isalpha()
        and stripped[1] == ":"
    )
    if norm_slashes.startswith("/") or is_drive:
        refuse_system_source_path(Path(stripped))


def _stage_external_pdf(
    source_raw: str,
    *,
    store: SequenceStore,
    seq_dir: Path,
    max_bytes: int,
) -> tuple[Path, str, str, bool]:
    _refuse_lexical_unc_or_system_path(source_raw)
    src = resolve_upload_source_path(
        source_path=source_raw,
        active_essay_id=store.essay_id,
        allowed_suffixes=(".pdf",),
        invalid_suffix_message="Only PDF (.pdf) files can be added with add_pdf.",
        missing_source_message="Please provide a local PDF file path (source_path).",
        max_bytes=max_bytes,
    )
    refuse_system_source_path(src)
    refuse_absolute_symlink_chain(src)
    pdf_bytes, pdf_sha = _read_pdf_for_add(src, max_bytes=max_bytes, return_bytes=True)
    if pdf_bytes is None:
        raise ValueError("That PDF file is empty.")

    seq_abs = seq_dir if seq_dir.is_absolute() else Path(os.path.abspath(seq_dir))
    refuse_absolute_symlink_chain(seq_abs)
    if is_link(seq_dir):
        raise OSError("The essay folder cannot be a symlink.")
    sources_dir = seq_dir / "sources"
    if has_symlink_ancestor(sources_dir) or is_link(sources_dir):
        raise OSError("The essay sources folder cannot use a symlink.")

    lock_path = seq_dir / _ADD_PDF_LOCK_NAME
    refuse_repo_write(lock_path)
    seq_dir.mkdir(parents=True, exist_ok=True)
    with file_lock(lock_path):
        if has_symlink_ancestor(sources_dir) or is_link(sources_dir):
            raise OSError("The essay sources folder cannot use a symlink.")
        reused = _existing_pdf_with_sha(
            store,
            seq_dir,
            sources_dir,
            pdf_sha,
            max_bytes=max_bytes,
        )
        if reused is not None:
            return reused[0], reused[1], pdf_sha, False

        stem = _sanitize_pdf_stem(src.stem)
        dest: Path | None = None
        for idx in range(1, 1000):
            candidate_name = f"{stem}.pdf" if idx == 1 else f"{stem}-{idx}.pdf"
            validate_windows_safe_segment(candidate_name)
            candidate = sources_dir / candidate_name
            if is_link(candidate):
                continue
            if not candidate.exists():
                dest = candidate
                break
            try:
                _existing_bytes, existing_sha = _read_pdf_for_add(
                    candidate, max_bytes=max_bytes, return_bytes=False
                )
            except (OSError, ValueError):
                continue
            if existing_sha == pdf_sha:
                return candidate, f"sources/{candidate.name}", pdf_sha, False

        if dest is None:
            raise ValueError("Could not allocate a unique filename in sources/ for this PDF.")

        refuse_repo_write(dest)
        if has_symlink_ancestor(dest):
            raise OSError("Destination path cannot traverse a symlink.")
        sources_dir.mkdir(parents=True, exist_ok=True)
        replace_bytes(dest, pdf_bytes)
        return dest, f"sources/{dest.name}", pdf_sha, True


def _resolve_existing_locator_pdf(
    locator_raw: str,
    *,
    store: SequenceStore,
    seq_dir: Path,
    max_bytes: int,
) -> tuple[Path, str, str]:
    parts = validate_locator_parts(locator_raw, source_id=None)
    check_locator_symlink_chain(store.essay_id, parts, seq_dir)

    target = resolve_evidence_path(
        store.essay_id,
        locator_raw,
        source_id=None,
        base_dir=seq_dir,
    )
    if has_symlink_ancestor(target) or is_link(target):
        raise OSError(f"{target.name} cannot be a symlink.")
    if target.suffix.lower() != ".pdf":
        raise ValueError("Only PDF (.pdf) files can be added with add_pdf.")
    _pdf_bytes, pdf_sha = _read_pdf_for_add(target, max_bytes=max_bytes, return_bytes=False)
    canonical_locator = "/".join(parts)
    return target, canonical_locator, pdf_sha


def _record_identity_dict(rec: EvidenceRecord) -> dict[str, Any]:
    return {
        "title": rec.title,
        "authors": list(rec.authors),
        "year": rec.year,
        "doi": rec.doi or "",
        "locator": rec.locator,
    }


def _same_evidence_source(existing: EvidenceRecord, incoming: EvidenceRecord) -> bool:
    left = _record_identity_dict(existing)
    right = _record_identity_dict(incoming)
    if same_source(left, right):
        return True
    left_doi = canonical_doi(existing.doi)
    right_doi = canonical_doi(incoming.doi)
    if left_doi and right_doi and left_doi != right_doi:
        return False
    left_loc = existing.locator.strip().replace("\\", "/").casefold()
    right_loc = incoming.locator.strip().replace("\\", "/").casefold()
    if left_loc and right_loc and left_loc != right_loc:
        return False
    left_mint = mint_source_id(left)
    right_mint = mint_source_id(right)
    return bool(left_mint and right_mint and left_mint == right_mint)


def _mint_next_short_id(existing: Sequence[EvidenceRecord], _incoming: EvidenceRecord) -> str:
    entries: list[dict[str, Any]] = [{"short_id": rec.source_id} for rec in existing]
    entries.append({})
    assigned, _high = assign_short_ids(entries)
    return str(assigned[-1]["short_id"])


def add_verified_pdf_source(
    store: SequenceStore,
    *,
    source_path: str | None = None,
    locator: str | None = None,
    author: str | Sequence[str] | None = None,
    year: str | int | None = None,
    title: str | None = None,
    doi: str | None = None,
    source_type: str | None = None,
    publisher: str | None = None,
    container_title: str | None = None,
    extra_fields: Mapping[str, Any] | None = None,
    providers: ResearchProviders | None = None,
    base_dir: Path | None = None,
) -> AddPdfResult:
    """Verify a local PDF on disk and atomically append it to ``store`` without resetting Stop 1."""
    seq_dir = Path(base_dir) if base_dir is not None else store.db_path.parent
    _refuse_archived_before_write(store, seq_dir)

    source_raw = (
        source_path.strip() if isinstance(source_path, str) and source_path.strip() else None
    )
    locator_raw = locator.strip() if isinstance(locator, str) and locator.strip() else None
    if not source_raw and not locator_raw:
        raise ValueError(
            "Please provide either a local PDF file path (source_path) or an existing PDF locator."
        )
    if source_raw and locator_raw:
        raise ValueError("Provide either source_path or locator, not both.")

    confirmed = normalize_confirmed_pdf_fields(
        author=author,
        year=year,
        title=title,
        doi=doi,
        source_type=source_type,
        publisher=publisher,
        container_title=container_title,
        extra_fields=extra_fields,
    )

    report_progress(1, 4, "Checking PDF file")

    max_bytes = MAX_UPLOAD_FILE_BYTES
    copied_new_file = False
    if source_raw is not None:
        target, canonical_locator, pdf_sha, copied_new_file = _stage_external_pdf(
            source_raw,
            store=store,
            seq_dir=seq_dir,
            max_bytes=max_bytes,
        )
    elif locator_raw is not None:
        target, canonical_locator, pdf_sha = _resolve_existing_locator_pdf(
            locator_raw,
            store=store,
            seq_dir=seq_dir,
            max_bytes=max_bytes,
        )
    else:
        raise ValueError(
            "Please provide either a local PDF file path (source_path) or an existing PDF locator."
        )

    def _cleanup_new_file() -> None:
        if copied_new_file:
            try:
                if not is_link(target):
                    target.unlink(missing_ok=True)
            except OSError:
                pass

    try:
        report_progress(2, 4, "Reading PDF pages")
        cite_essay_id = cite_essay_id_for_target(store.essay_id, target)

        opened = open_for_citation(target, cite_essay_id, write_cache=False)
        if not opened.text.strip():
            raise ValueError(
                f"The PDF ({canonical_locator}) could not be verified because no readable text "
                "could be extracted from it."
            )

        raw_index_map = opened.page_index_map
        pdf_total_pages = opened.total_pages
        if pdf_total_pages <= 0:
            pdf_total_pages = max(1, len(opened.printed_pages))

        pdf_page_index_map: dict[str, int] = {}
        for label, (page_idx_0, _chars) in raw_index_map.items():
            phys = page_idx_0 + 1
            if 1 <= phys <= pdf_total_pages:
                pdf_page_index_map[label] = phys

        stem = target.stem
        extracted_author = (
            _sanitize_metadata_text(opened.author, max_chars=_MAX_AUTHOR_CHARS)
            if opened.author
            else ""
        )
        if confirmed.authors:
            resolved_authors = confirmed.authors
            author_reliable = True
        elif extracted_author:
            resolved_authors = (extracted_author,)
            author_reliable = True
        else:
            resolved_authors = tuple(
                cleaned
                for item in _extract_author_from_filename(stem)
                if (cleaned := _sanitize_metadata_text(item, max_chars=_MAX_AUTHOR_CHARS))
            )
            author_reliable = False

        extracted_year = (
            _sanitize_metadata_text(opened.year, max_chars=_MAX_YEAR_CHARS) if opened.year else ""
        )
        if confirmed.year:
            resolved_year = confirmed.year
            year_reliable = True
        elif extracted_year:
            resolved_year = extracted_year
            year_reliable = True
        else:
            resolved_year = _sanitize_metadata_text(
                _extract_year_from_filename(stem), max_chars=_MAX_YEAR_CHARS
            )
            year_reliable = False

        raw_title = (
            confirmed.title
            or _extract_title_from_text(opened.text)
            or _humanize_filename_title(stem)
        )
        resolved_title = (
            _sanitize_metadata_text(raw_title, max_chars=_MAX_TITLE_CHARS) or "Untitled PDF Source"
        )
        raw_doi = confirmed.doi or _extract_doi_from_text(opened.text)
        resolved_doi = (
            _sanitize_metadata_text(raw_doi, max_chars=_MAX_META_CHARS) or None if raw_doi else None
        )
        clean_printed_pages = tuple(
            cleaned
            for tok in opened.printed_pages
            if (cleaned := _sanitize_metadata_text(tok, max_chars=_MAX_YEAR_CHARS))
        )
        clean_article_number = _sanitize_metadata_text(
            opened.article_number or "", max_chars=_MAX_SHORT_META_CHARS
        )

        candidate_record = build_pdf_evidence_record(
            confirmed=confirmed,
            resolved_title=resolved_title,
            resolved_authors=resolved_authors,
            resolved_year=resolved_year,
            resolved_doi=resolved_doi,
            canonical_locator=canonical_locator,
            printed_pages=clean_printed_pages,
            file_sha256=pdf_sha,
            extracted_article_number=clean_article_number,
        )

        report_progress(3, 4, "Checking public source registries")
        active_providers = providers or default_research_providers()
        card_retracted_dois = retracted_dois_in_search_card(store.essay_id)
        card_retracted_titles = retracted_titles_in_search_card(store.essay_id)
        registry_check: Mapping[str, Any] | None = None
        try:
            registry_check = active_providers.check_two_registry_existence(
                doi=candidate_record.doi,
                title=candidate_record.title,
                year=candidate_record.year,
            )
        except Exception:
            registry_check = None

        retracted_in_card = is_retracted_in_index(
            {
                "doi": candidate_record.doi,
                "title": candidate_record.title,
                "retracted": candidate_record.retracted,
            },
            card_retracted_dois,
            card_retracted_titles,
        )
        retracted_in_registry = (
            isinstance(registry_check, Mapping)
            and registry_check.get("retracted_by_registry") is True
        )
        if retracted_in_registry or retracted_in_card:
            candidate_record = replace(candidate_record, retracted=True)

        report_progress(4, 4, "Saving verified source")
        appended = store.append_evidence_record(
            candidate_record,
            same_source_fn=_same_evidence_source,
            mint_id_fn=_mint_next_short_id,
            actor="student",
        )
    except BaseException:
        _cleanup_new_file()
        raise

    final_record = appended.record
    if copied_new_file and final_record.locator != canonical_locator:
        _cleanup_new_file()

    if appended.duplicate:
        needs_metadata = not (bool(final_record.authors) and bool(final_record.year.strip()))
    else:
        needs_metadata = not (author_reliable and year_reliable)

    saved_contract = store.load_contract() if store.exists() else None
    referencing_style = (
        saved_contract.referencing_style
        if saved_contract is not None
        else DEFAULT_REFERENCING_STYLE
    )
    short_citation = format_short_citation_for_style(
        final_record,
        catalog_records=appended.catalog.records,
        referencing_style=referencing_style,
    )
    try:
        formatted_ref_text, _runs = format_reference_for_style(
            final_record.to_dict(),
            referencing_style=referencing_style,
        )
        formatted_reference = formatted_ref_text.strip()
    except (ValueError, TypeError, KeyError, AttributeError):
        formatted_reference = ""

    phase = compute_phase(store).value
    return AddPdfResult(
        source_id=final_record.source_id,
        locator=final_record.locator,
        duplicate=appended.duplicate,
        retracted=final_record.retracted,
        needs_metadata=needs_metadata,
        short_citation=short_citation,
        formatted_reference=formatted_reference,
        printed_pages=final_record.printed_pages,
        pdf_page_index_map=pdf_page_index_map,
        pdf_total_pages=pdf_total_pages,
        catalog_sha256=appended.catalog_sha256,
        source_count=len(appended.catalog.records),
        seal_invalidated=appended.seal_invalidated,
        ir_sha256=appended.ir_sha256,
        phase=phase,
    )


__all__ = [
    "AddPdfResult",
    "EvidenceCatalog",
    "add_verified_pdf_source",
]
