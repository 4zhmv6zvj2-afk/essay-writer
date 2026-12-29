"""SQLite ``meta`` sidecar persistence for manual citations on ``SequenceStore``."""

from __future__ import annotations

import json
from collections.abc import Set as AbstractSet
from dataclasses import replace as _replace_dc
from typing import Any

import essay_writer.store.sequence_codecs as _codecs
import essay_writer.store.sequence_db_ops as _ops
from essay_writer.domain.ir import EvidenceCatalog, canonical_json
from essay_writer.domain.ir_primitives import SOURCE_ID_RE, normalize_referencing_style
from essay_writer.domain.manual_citation_codec import (
    DRAFT_APPROVED_MANUAL_DIGEST_KEY,
    MANUAL_CITATIONS_INVALIDATED_SENTINEL,
    MANUAL_CITATIONS_META_KEY,
    REVIEW_MANUAL_CITATIONS_DIGEST_KEY,
    manual_citations_digest,
    normalize_manual_citation,
    normalize_manual_citations_map,
)


def load_manual_citations_tx(conn: Any) -> dict[str, dict[str, dict[str, str]]]:
    """Read and normalize ``manual_citations`` from ``meta`` on an open connection."""
    raw = _ops.get_meta_tx(conn, MANUAL_CITATIONS_META_KEY)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return normalize_manual_citations_map(parsed)


def manual_citations_digest_tx(conn: Any) -> str:
    """Compute the deterministic sidecar digest on an open connection (``''`` when empty)."""
    return manual_citations_digest(load_manual_citations_tx(conn))


def manual_digest_matches_tx(conn: Any, meta_key: str) -> bool:
    """Return True when the recorded sidecar digest matches the live sidecar (legacy-safe)."""
    live_digest = manual_citations_digest_tx(conn)
    stored = _ops.get_meta_tx(conn, meta_key)
    if stored is None:
        return live_digest == ""
    return stored == live_digest


def prune_manual_citations_for_catalog_tx(
    conn: Any,
    active_source_ids: AbstractSet[str],
) -> bool:
    """Drop manual citation entries for ``source_id``s absent from ``active_source_ids``."""
    current = load_manual_citations_tx(conn)
    if not current:
        return False
    kept = {sid: styles for sid, styles in current.items() if sid in active_source_ids}
    if len(kept) == len(current):
        return False
    if kept:
        _ops.set_meta_tx(conn, MANUAL_CITATIONS_META_KEY, canonical_json(kept))
    else:
        _ops.delete_meta_tx(conn, MANUAL_CITATIONS_META_KEY)
    return True


def _write_manual_citations_tx(
    conn: Any,
    updated: dict[str, dict[str, dict[str, str]]],
) -> None:
    if updated:
        _ops.set_meta_tx(conn, MANUAL_CITATIONS_META_KEY, canonical_json(updated))
    else:
        _ops.delete_meta_tx(conn, MANUAL_CITATIONS_META_KEY)


def _advance_manuscript_revision_for_manual_citation_tx(
    conn: Any,
    *,
    now: str,
    pruned_tx_ids: list[str],
) -> None:
    latest = _ops.latest_manuscript_tx(conn)
    if latest is None:
        return
    updated = _replace_dc(latest, ir_sha256="", revision=latest.revision + 1)
    _ops.write_manuscript_row_tx(conn, updated, now)
    pruned_tx_ids.extend(_ops.prune_stale_ir_state(conn, updated.ir_sha256))


class SequenceManualCitationsMixin(_ops.StoreSessionBase):
    """Sidecar ``manual_citations`` storage with strict seal invalidation."""

    def load_manual_citations(self) -> dict[str, dict[str, dict[str, str]]]:
        """Return persisted manual citations keyed by ``source_id -> style_id``."""
        with self._read_conn() as conn:
            if conn is None:
                return {}
            return load_manual_citations_tx(conn)

    def manual_citations_sha256(self) -> str:
        """Return the canonical SHA-256 digest of ``manual_citations`` (``''`` when empty)."""
        with self._read_conn() as conn:
            if conn is None:
                return ""
            return manual_citations_digest_tx(conn)

    def set_manual_citation(
        self,
        source_id: str,
        style_id: str,
        *,
        in_text: str = "",
        reference_text: str = "",
        clear: bool = False,
        actor: str = "student",
    ) -> dict[str, dict[str, dict[str, str]]]:
        """Atomically save or clear a manual citation sidecar entry and invalidate review/compile seals."""
        if not isinstance(source_id, str) or not SOURCE_ID_RE.fullmatch(source_id.strip()):
            raise ValueError("Use a valid source ID such as S1.")
        clean_sid = source_id.strip()
        canon_style = normalize_referencing_style(style_id)
        normalized_pair = normalize_manual_citation(in_text, reference_text, clear=clear)
        now = _codecs.utc_now_iso()
        pruned_tx_ids: list[str] = []

        try:
            with self._write_tx() as conn:
                _ops.refuse_archived_in_tx(conn, self._db_path)
                ev_row = conn.execute(_ops.SINGLETON_PAYLOAD_SQL["evidence_catalogs"]).fetchone()
                if ev_row is None:
                    raise KeyError(clean_sid)
                catalog = EvidenceCatalog.from_dict(json.loads(ev_row[0]))
                if catalog.get(clean_sid) is None:
                    raise KeyError(clean_sid)

                current = load_manual_citations_tx(conn)
                existing_for_source = dict(current.get(clean_sid, {}))
                existing_entry = existing_for_source.get(canon_style)

                if normalized_pair is None:
                    if existing_entry is None:
                        conn.execute("ROLLBACK")
                        return current
                    existing_for_source.pop(canon_style, None)
                    if existing_for_source:
                        current[clean_sid] = dict(sorted(existing_for_source.items()))
                    else:
                        current.pop(clean_sid, None)
                    updated = dict(sorted(current.items()))
                    _write_manual_citations_tx(conn, updated)
                    pruned_tx_ids.extend(_ops.invalidate_review_compile_tx(conn))
                    _advance_manuscript_revision_for_manual_citation_tx(
                        conn, now=now, pruned_tx_ids=pruned_tx_ids
                    )
                    _ops.delete_meta_tx(conn, DRAFT_APPROVED_MANUAL_DIGEST_KEY)
                    _ops.set_meta_tx(
                        conn,
                        REVIEW_MANUAL_CITATIONS_DIGEST_KEY,
                        MANUAL_CITATIONS_INVALIDATED_SENTINEL,
                    )
                    self._insert_provenance(
                        conn,
                        event_type="manual_citation_cleared",
                        actor=actor,
                        summary=f"Cleared manual citation for {clean_sid} ({canon_style})",
                        details={"source_id": clean_sid, "style_id": canon_style},
                        created_at=now,
                    )
                else:
                    new_entry = {
                        "in_text": normalized_pair[0],
                        "reference_text": normalized_pair[1],
                    }
                    if existing_entry == new_entry:
                        conn.execute("ROLLBACK")
                        return current
                    existing_for_source[canon_style] = new_entry
                    current[clean_sid] = dict(sorted(existing_for_source.items()))
                    updated = dict(sorted(current.items()))
                    _write_manual_citations_tx(conn, updated)
                    pruned_tx_ids.extend(_ops.invalidate_review_compile_tx(conn))
                    _advance_manuscript_revision_for_manual_citation_tx(
                        conn, now=now, pruned_tx_ids=pruned_tx_ids
                    )
                    _ops.delete_meta_tx(conn, DRAFT_APPROVED_MANUAL_DIGEST_KEY)
                    _ops.set_meta_tx(
                        conn,
                        REVIEW_MANUAL_CITATIONS_DIGEST_KEY,
                        MANUAL_CITATIONS_INVALIDATED_SENTINEL,
                    )
                    self._insert_provenance(
                        conn,
                        event_type="manual_citation_saved",
                        actor=actor,
                        summary=f"Saved manual citation for {clean_sid} ({canon_style})",
                        details={"source_id": clean_sid, "style_id": canon_style},
                        created_at=now,
                    )
        except PermissionError as exc:
            if "archived" in str(exc).lower():
                raise _codecs.ArchivedSequenceError(
                    str(exc), code="version-archived-readonly"
                ) from exc
            raise
        _ops.clear_pruned_fallbacks(pruned_tx_ids)
        return updated
