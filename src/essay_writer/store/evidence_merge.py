"""Pure evidence-catalog deduplication, merge, and monotonic S# allocation helpers.

Zero SQLite, filesystem, or research-layer imports so ``SequenceStore`` stays
thin and the ``store`` compartment boundary remains strictly ``{domain, workspace}``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from essay_writer.domain.ir import SOURCE_ID_RE, EvidenceCatalog, EvidenceRecord


@dataclass(frozen=True, slots=True)
class AppendEvidenceResult:
    """Outcome of atomically appending or deduplicating an ``EvidenceRecord``."""

    record: EvidenceRecord
    catalog: EvidenceCatalog
    catalog_sha256: str
    duplicate: bool
    seal_invalidated: bool
    ir_sha256: str | None


@dataclass(frozen=True, slots=True)
class EvidenceMergePlan:
    """Pure merge plan computed before mutating ``sequence.db``."""

    record: EvidenceRecord
    catalog: EvidenceCatalog
    duplicate: bool
    mutated: bool


def _norm_locator(raw: str) -> str:
    return raw.strip().replace("\\", "/").casefold()


def _default_mint_id(existing: Sequence[EvidenceRecord]) -> str:
    highest = 0
    for item in existing:
        if item.source_id.startswith("S") and item.source_id[1:].isdigit():
            highest = max(highest, int(item.source_id[1:]))
    return f"S{highest + 1}"


def _find_matching_record_index(
    existing_records: Sequence[EvidenceRecord],
    record: EvidenceRecord,
    same_source_fn: Callable[[EvidenceRecord, EvidenceRecord], bool] | None,
) -> int | None:
    if record.file_sha256:
        for idx, existing in enumerate(existing_records):
            if existing.file_sha256 and existing.file_sha256 == record.file_sha256:
                return idx
    if record.locator.strip():
        target_loc = _norm_locator(record.locator)
        for idx, existing in enumerate(existing_records):
            if existing.locator.strip() and _norm_locator(existing.locator) == target_loc:
                return idx
    if same_source_fn is not None:
        for idx, existing in enumerate(existing_records):
            if same_source_fn(existing, record):
                return idx
    return None


def merge_evidence_record(
    existing_catalog: EvidenceCatalog,
    record: EvidenceRecord,
    *,
    same_source_fn: Callable[[EvidenceRecord, EvidenceRecord], bool] | None = None,
    mint_id_fn: Callable[[Sequence[EvidenceRecord], EvidenceRecord], str] | None = None,
) -> EvidenceMergePlan:
    """Deduplicate or append ``record`` onto ``existing_catalog`` without mutating existing IDs."""
    existing_records = existing_catalog.records
    match_idx = _find_matching_record_index(existing_records, record, same_source_fn)

    if match_idx is not None:
        existing = existing_records[match_idx]
        same_locator = bool(
            existing.locator.strip()
            and record.locator.strip()
            and _norm_locator(existing.locator) == _norm_locator(record.locator)
        )
        same_sha = bool(
            existing.file_sha256
            and record.file_sha256
            and existing.file_sha256 == record.file_sha256
        )
        can_update_file_binding = (
            not existing.file_sha256 or not existing.locator.strip() or same_locator or same_sha
        )
        sha_covered = (
            not record.file_sha256
            or existing.file_sha256 == record.file_sha256
            or not can_update_file_binding
        )
        pages_covered = (
            not record.printed_pages or bool(existing.printed_pages) or not can_update_file_binding
        )
        retracted_covered = (not record.retracted) or existing.retracted
        if sha_covered and pages_covered and retracted_covered:
            return EvidenceMergePlan(
                record=existing,
                catalog=existing_catalog,
                duplicate=True,
                mutated=False,
            )
        if can_update_file_binding:
            final_record = replace(
                existing,
                file_sha256=record.file_sha256 or existing.file_sha256,
                locator=existing.locator or record.locator,
                printed_pages=existing.printed_pages or record.printed_pages,
                retracted=existing.retracted or record.retracted,
            )
        else:
            final_record = replace(
                existing,
                retracted=existing.retracted or record.retracted,
            )
        merged_records = tuple(
            final_record if idx == match_idx else item for idx, item in enumerate(existing_records)
        )
        return EvidenceMergePlan(
            record=final_record,
            catalog=EvidenceCatalog(records=merged_records),
            duplicate=False,
            mutated=True,
        )

    next_id = (
        mint_id_fn(existing_records, record)
        if mint_id_fn is not None
        else _default_mint_id(existing_records)
    )
    if not isinstance(next_id, str) or not SOURCE_ID_RE.match(next_id):
        raise ValueError(f"mint_id_fn must return a valid S# source ID, got {next_id!r}")
    existing_ids = {item.source_id for item in existing_records}
    if next_id in existing_ids:
        raise ValueError(f"mint_id_fn returned already-used source ID {next_id!r}")
    final_record = replace(record, source_id=next_id)
    merged_records = (*existing_records, final_record)
    return EvidenceMergePlan(
        record=final_record,
        catalog=EvidenceCatalog(records=merged_records),
        duplicate=False,
        mutated=True,
    )
