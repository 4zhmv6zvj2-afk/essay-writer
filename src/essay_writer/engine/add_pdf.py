"""Atomic mid-draft PDF verification and append engine for essay-writer vNext.

Allows students and companion UIs to drop a local PDF during Phases 2, 3, or 4,
verify it on disk without touching existing ``S1..SN`` records or Stop 1 plan
approval, flag retractions via public registries or search cards, and cleanly
invalidate stale Phase 4 review seals and draft compile approvals.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from essay_writer.citations.camp_cite_adapter import (
    format_reference_for_style,
    format_short_citation_for_style,
)
from essay_writer.citations.cite_open import (
    extract_printed_page_index_map_and_total,
    open_for_citation,
)
from essay_writer.citations.pdf_gaps import MAX_PAGE_IMAGE_PDF_BYTES, pdf_magic
from essay_writer.domain.ir import (
    DEFAULT_REFERENCING_STYLE,
    EvidenceCatalog,
    EvidenceRecord,
)
from essay_writer.domain.progress import report_progress
from essay_writer.engine.evidence_verify import (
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
    parse_calendar_year,
    same_source,
    valid_doi,
)
from essay_writer.store.sequence_db import ArchivedSequenceError, SequenceStore
from essay_writer.workspace.durable import file_lock, is_link, refuse_repo_write, replace_bytes
from essay_writer.workspace.known_paths import research_file
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    essay_dir,
    has_symlink_ancestor,
    is_archived,
    kb1_module_dir,
    module_code,
    refuse_absolute_symlink_chain,
    refuse_system_source_path,
    resolve_upload_source_path,
    uploads_dir,
    validate_windows_safe_segment,
    work_dir,
)

_UNSAFE_STEM_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9._-]+")
_MULTI_HYPHEN_RE: Final[re.Pattern[str]] = re.compile(r"-{2,}")
_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"\b(19\d{2}|20\d{2})\b")
_DOI_IN_TEXT_RE: Final[re.Pattern[str]] = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>\]\)]+)")
_PAGE_NUMBER_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:p{1,2}\.?\s*)?(?:\d{1,5}|[ivxlcdm]{1,8})(?:\s+of\s+\d{1,5})?$",
    re.IGNORECASE,
)
_BOILERPLATE_TITLE_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:please\s+cite|to\s+cite|doi\s*:|https?://|www\.|abstract\b|keywords\b|"
    r"open\s+access\b|research\s+article\b|original\s+article\b|review\s+article\b|"
    r"downloaded\b|received\b|accepted\b|published\b|copyright\b|©)",
    re.IGNORECASE,
)
_GENERIC_FILENAME_STEMS: Final[frozenset[str]] = frozenset(
    {
        "article",
        "doc",
        "document",
        "download",
        "draft",
        "file",
        "notes",
        "paper",
        "pdf",
        "reading",
        "scan",
        "source",
        "untitled",
    }
)
_MAX_STEM_CHARS: Final[int] = 96
_READ_CHUNK_BYTES: Final[int] = 65536
_ADD_PDF_LOCK_NAME: Final[str] = ".add-pdf.lock"
_MAX_TITLE_CHARS: Final[int] = 300
_MAX_AUTHOR_CHARS: Final[int] = 150
_MAX_META_CHARS: Final[int] = 200
_MAX_SHORT_META_CHARS: Final[int] = 64
_MAX_YEAR_CHARS: Final[int] = 32


def _sanitize_metadata_text(value: str, *, max_chars: int = _MAX_META_CHARS) -> str:
    """Strip C0/C1/DEL control chars and Unicode Cf format/BiDi chars, normalize spaces, and cap length."""
    cleaned_chars: list[str] = []
    for ch in value:
        code = ord(ch)
        if code <= 0x1F or 0x7F <= code <= 0x9F:
            if ch in ("\t", "\n", "\r"):
                cleaned_chars.append(" ")
            continue
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf"):
            continue
        cleaned_chars.append(ch)
    collapsed = " ".join("".join(cleaned_chars).split()).strip()
    if len(collapsed) > max_chars:
        collapsed = collapsed[:max_chars].rstrip()
    return collapsed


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
        if marker.is_symlink() or marker.exists():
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


def _read_pdf_bytes_nofollow(path: Path, *, max_bytes: int) -> tuple[bytes, str]:
    """Open ``path`` via single-fd ``O_NOFOLLOW``, verify regular file, size cap, and ``%PDF-`` magic."""
    if is_link(path):
        raise OSError(f"{path.name} cannot be a symlink.")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("The selected path does not point to a regular PDF file.")
        if st.st_size <= 0:
            raise ValueError("That PDF file is empty.")
        if st.st_size > max_bytes:
            limit_mb = max(1, max_bytes // (1024 * 1024))
            raise ValueError(f"That PDF file is too large (maximum {limit_mb} MB).")
        buf = bytearray()
        hasher = hashlib.sha256()
        while True:
            chunk = os.read(fd, _READ_CHUNK_BYTES)
            if not chunk:
                break
            if len(buf) + len(chunk) > max_bytes:
                limit_mb = max(1, max_bytes // (1024 * 1024))
                raise ValueError(f"That PDF file is too large (maximum {limit_mb} MB).")
            buf.extend(chunk)
            hasher.update(chunk)
        if not buf:
            raise ValueError("That PDF file is empty.")
        if not pdf_magic(bytes(buf[:1024])):
            raise ValueError("That file is not a valid PDF document (missing %PDF- header).")
        return bytes(buf), hasher.hexdigest()
    finally:
        os.close(fd)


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


def _check_locator_symlink_chain(
    essay_id: str,
    parts: Sequence[str],
    seq_dir: Path,
) -> None:
    """Verify ``seq_dir``, relative sub-parts, and any workspace fallback roots are symlink/junction-free."""
    seq_abs = seq_dir if seq_dir.is_absolute() else Path(os.path.abspath(seq_dir))
    refuse_absolute_symlink_chain(seq_abs)
    if is_link(seq_dir):
        raise OSError("The essay folder cannot be a symlink.")
    cur = seq_dir
    for part in parts:
        cur = cur / part
        if is_link(cur):
            raise OSError(f"{part} cannot be a symlink.")

    if parts[0] not in {"uploads", "Essay-writer", "kb1"}:
        return
    direct_candidate = seq_dir.joinpath(*parts)
    if direct_candidate.exists() or is_link(direct_candidate):
        return
    default_work = work_dir(essay_id)
    try:
        use_workspace_lookup = seq_abs.resolve() == default_work.resolve()
    except OSError:
        use_workspace_lookup = False
    if not use_workspace_lookup:
        return

    fb_root: Path | None = None
    fb_rel_parts: Sequence[str] = ()
    if parts[0] == "uploads" and len(parts) >= 3:
        fb_root = uploads_dir(essay_id)
        fb_rel_parts = parts[2:]
    elif parts[0] == "kb1" and len(parts) >= 3:
        fb_root = kb1_module_dir(essay_id)
        fb_rel_parts = parts[2:]
    elif parts[0] == "Essay-writer" and len(parts) >= 4 and parts[2] == "kb1":
        fb_root = essay_dir(essay_id) / "kb1"
        fb_rel_parts = parts[3:]
    elif parts[0] == "Essay-writer" and len(parts) == 3:
        fb_root = essay_dir(essay_id)
        fb_rel_parts = parts[2:]

    if fb_root is None:
        return
    fb_abs = fb_root if fb_root.is_absolute() else Path(os.path.abspath(fb_root))
    refuse_absolute_symlink_chain(fb_abs)
    if is_link(fb_root):
        raise OSError(f"{fb_root.name} cannot be a symlink.")
    fb_cur = fb_root
    for part in fb_rel_parts:
        fb_cur = fb_cur / part
        if is_link(fb_cur):
            raise OSError(f"{part} cannot be a symlink.")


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
                    _check_locator_symlink_chain(store.essay_id, rec_parts, seq_dir)
                    existing_target = resolve_evidence_path(
                        store.essay_id,
                        rec.locator,
                        source_id=rec.source_id,
                        base_dir=seq_dir,
                    )
                    if not has_symlink_ancestor(existing_target):
                        _raw, actual_sha = _read_pdf_bytes_nofollow(
                            existing_target, max_bytes=max_bytes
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
                _raw, actual_sha = _read_pdf_bytes_nofollow(entry, max_bytes=max_bytes)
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
    pdf_bytes, pdf_sha = _read_pdf_bytes_nofollow(src, max_bytes=max_bytes)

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
                _existing_bytes, existing_sha = _read_pdf_bytes_nofollow(
                    candidate, max_bytes=max_bytes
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
    _check_locator_symlink_chain(store.essay_id, parts, seq_dir)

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
    _pdf_bytes, pdf_sha = _read_pdf_bytes_nofollow(target, max_bytes=max_bytes)
    canonical_locator = "/".join(parts)
    return target, canonical_locator, pdf_sha


def _normalize_authors_arg(author: str | Sequence[str] | None) -> tuple[str, ...]:
    raw_val: object = author
    if raw_val is None:
        return ()
    if isinstance(raw_val, str):
        raw = _sanitize_metadata_text(raw_val, max_chars=_MAX_AUTHOR_CHARS * 4)
        if not raw:
            return ()
        if ";" in raw:
            parts = tuple(
                cleaned
                for piece in raw.split(";")
                if (cleaned := _sanitize_metadata_text(piece, max_chars=_MAX_AUTHOR_CHARS))
            )
            return parts
        single = _sanitize_metadata_text(raw, max_chars=_MAX_AUTHOR_CHARS)
        return (single,) if single else ()
    if isinstance(raw_val, Sequence) and not isinstance(raw_val, (bytes, bytearray)):
        out: list[str] = []
        for item in raw_val:
            if not isinstance(item, str):
                raise ValueError("author entries must be strings.")
            cleaned = _sanitize_metadata_text(item, max_chars=_MAX_AUTHOR_CHARS)
            if cleaned:
                out.append(cleaned)
        return tuple(out)
    raise ValueError("author must be a string or list of author strings.")


def _normalize_year_arg(year: str | int | None) -> str:
    if year is None:
        return ""
    if isinstance(year, bool):
        raise ValueError("year cannot be a boolean; provide a 4-digit publication year.")
    if isinstance(year, int):
        if not (1000 <= year <= 2100):
            raise ValueError(f"year must be a 4-digit year (1000-2100), got {year}.")
        return str(year)
    if isinstance(year, str):
        cleaned = _sanitize_metadata_text(year, max_chars=_MAX_YEAR_CHARS)
        if not cleaned:
            return ""
        parsed = parse_calendar_year(cleaned)
        return parsed or cleaned
    raise ValueError("year must be a 4-digit year string or integer.")


def _normalize_optional_text(
    value: str | None,
    field_name: str,
    *,
    max_chars: int = _MAX_META_CHARS,
) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    cleaned = _sanitize_metadata_text(value, max_chars=max_chars)
    return cleaned or None


def _extract_doi_from_text(text: str) -> str | None:
    head = text[:3000]
    for match in _DOI_IN_TEXT_RE.finditer(head):
        candidate = match.group(1).rstrip(".,;:)")
        validated = valid_doi(candidate)
        if validated:
            return validated
    return None


def _extract_title_from_text(text: str) -> str:
    for raw_line in text.splitlines()[:30]:
        line = " ".join(raw_line.split()).strip()
        if len(line) < 4 or len(line) > 220:
            continue
        if _PAGE_NUMBER_LINE_RE.fullmatch(line):
            continue
        if _BOILERPLATE_TITLE_LINE_RE.match(line):
            continue
        alpha_count = sum(1 for ch in line if ch.isalpha())
        if alpha_count < 4:
            continue
        return line
    return ""


def _humanize_filename_title(stem: str) -> str:
    cleaned = re.sub(r"[-_]+", " ", stem).strip()
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return "Untitled PDF Source"
    return cleaned.title()


def _extract_author_from_filename(stem: str) -> tuple[str, ...]:
    tokens = [tok for tok in re.split(r"[-_\s]+", stem) if tok]
    if not tokens:
        return ()
    first = tokens[0]
    if not first.isalpha() or len(first) < 2:
        return ()
    if first.casefold() in _GENERIC_FILENAME_STEMS:
        return ()
    if len(tokens) >= 2 and _YEAR_RE.fullmatch(tokens[1]):
        return (first.capitalize(),)
    return ()


def _extract_year_from_filename(stem: str) -> str:
    match = _YEAR_RE.search(stem)
    return match.group(1) if match is not None else ""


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

    supplied_authors = _normalize_authors_arg(author)
    supplied_year = _normalize_year_arg(year)
    supplied_title = _normalize_optional_text(title, "title", max_chars=_MAX_TITLE_CHARS)
    supplied_doi_raw = _normalize_optional_text(doi, "doi", max_chars=_MAX_META_CHARS)
    supplied_doi = canonical_doi(supplied_doi_raw) or supplied_doi_raw
    supplied_source_type = _normalize_optional_text(
        source_type, "source_type", max_chars=_MAX_SHORT_META_CHARS
    )
    supplied_publisher = _normalize_optional_text(publisher, "publisher", max_chars=_MAX_META_CHARS)
    supplied_container = _normalize_optional_text(
        container_title, "container_title", max_chars=_MAX_META_CHARS
    )

    report_progress(1, 4, "Checking PDF file")

    max_bytes = MAX_PAGE_IMAGE_PDF_BYTES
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
        cite_essay_id: str | None = None
        try:
            if research_file(store.essay_id, str(target)) is not None:
                cite_essay_id = store.essay_id
        except ValueError:
            cite_essay_id = None

        opened = open_for_citation(target, cite_essay_id, write_cache=False)
        if not opened.text.strip():
            raise ValueError(
                f"The PDF ({canonical_locator}) could not be verified because no readable text "
                "could be extracted from it."
            )

        raw_index_map, pdf_total_pages = extract_printed_page_index_map_and_total(
            target, essay_id=cite_essay_id
        )
        if pdf_total_pages <= 0:
            raise ValueError(
                f"The PDF ({canonical_locator}) could not be verified because its pages could "
                "not be read."
            )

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
        if supplied_authors:
            resolved_authors = supplied_authors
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
        if supplied_year:
            resolved_year = supplied_year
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
            supplied_title
            or _extract_title_from_text(opened.text)
            or _humanize_filename_title(stem)
        )
        resolved_title = (
            _sanitize_metadata_text(raw_title, max_chars=_MAX_TITLE_CHARS) or "Untitled PDF Source"
        )
        raw_doi = supplied_doi or _extract_doi_from_text(opened.text)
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

        candidate_record = EvidenceRecord(
            source_id="S1",  # Placeholder replaced atomically by _mint_next_short_id
            title=resolved_title,
            authors=resolved_authors,
            year=resolved_year,
            doi=resolved_doi,
            locator=canonical_locator,
            printed_pages=clean_printed_pages,
            file_sha256=pdf_sha,
            journal=supplied_container,
            publisher=supplied_publisher,
            source_type=supplied_source_type,
            article_number=clean_article_number,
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
