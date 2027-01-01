"""Singleton IR persistence and evidence-catalog append operations for ``SequenceStore``.

Operates on active SQLite connections provided by ``store.sequence_db`` so
``store/sequence_db.py`` remains the sole owner of ``sqlite3`` imports.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

import essay_writer.store.sequence_codecs as _codecs
import essay_writer.store.sequence_db_ops as _ops
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    EvidenceRecord,
    StylometricProfile,
    normalize_title_casing,
)
from essay_writer.domain.stylometry_clarity import refresh_legacy_standard_profile
from essay_writer.store.evidence_merge import AppendEvidenceResult, merge_evidence_record
from essay_writer.store.sequence_db_manual_citations import (
    prune_manual_citations_for_catalog_tx,
)
from essay_writer.store.sequence_db_writing_sheet_guides import (
    prune_writing_sheet_guides_for_sections_tx,
)


def _has_active_review_or_compile_seal(conn: Any, prev_ir_sha256: str | None) -> tuple[bool, bool]:
    had_meta_or_pending_seal = (
        conn.execute(
            "SELECT 1 FROM meta WHERE key IN (?, ?) LIMIT 1",
            (_codecs.DRAFT_APPROVED_META_KEY, _codecs.COMPILED_IR_META_KEY),
        ).fetchone()
        is not None
        or conn.execute(
            "SELECT 1 FROM pending_tx WHERE action = 'approve_draft' LIMIT 1"
        ).fetchone()
        is not None
    )
    had_passing_verdict = False
    if prev_ir_sha256:
        verdict_row = conn.execute(
            """
            SELECT passed FROM review_verdicts
            WHERE ir_sha256 = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (prev_ir_sha256,),
        ).fetchone()
        had_passing_verdict = verdict_row is not None and int(verdict_row[0]) == 1
    return had_meta_or_pending_seal, had_passing_verdict


class SequenceArtifactsMixin(_ops.StoreSessionBase):
    """Contract, stylometric profile, evidence catalog, and claim graph persistence."""

    def _load_singleton[T](
        self,
        table: _ops.SingletonTable,
        from_dict: Callable[[dict[str, Any]], T],
    ) -> T | None:
        with self._read_conn() as conn:
            if conn is None:
                return None
            return _ops.load_singleton_tx(conn, table, from_dict)

    def save_contract(
        self,
        contract: AssignmentContract,
        *,
        actor: str = "system",
        summary: str = "",
    ) -> str:
        _ops.require_instance(contract, AssignmentContract, "contract")
        digest = contract.content_sha256()
        payload = contract.canonical_json()
        now = _codecs.utc_now_iso()
        pruned_tx_ids: list[str] = []
        with self._write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO contracts (id, contract_sha256, payload_json, updated_at) "
                "VALUES (1, ?, ?, ?)",
                (digest, payload, now),
            )
            pruned_tx_ids.extend(
                _ops.invalidate_review_compile_tx(
                    conn,
                    extra_keys=(
                        _codecs.PLAN_APPROVED_META_KEY,
                        _codecs.CONTRACT_REOPEN_REQUIRED_META_KEY,
                        _codecs.WORD_COUNT_ACK_META_KEY,
                    ),
                )
            )
            _ops.sync_latest_manuscript_binding(
                conn, contract_sha256=digest, now=now, pruned_tx_ids=pruned_tx_ids
            )
            self._insert_provenance(
                conn,
                event_type="contract_saved",
                actor=actor,
                summary=summary or "Saved assignment contract",
                details={"contract_sha256": digest, "genre": contract.genre},
                created_at=now,
            )
        _ops.clear_pruned_fallbacks(pruned_tx_ids)
        return digest

    def load_contract(self) -> AssignmentContract | None:
        return self._load_singleton("contracts", AssignmentContract.from_dict)

    def save_profile(
        self,
        profile: StylometricProfile,
        *,
        actor: str = "system",
        summary: str = "",
    ) -> None:
        _ops.require_instance(profile, StylometricProfile, "profile")
        payload = profile.canonical_json()
        now = _codecs.utc_now_iso()
        with self._write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO stylometric_profiles (id, payload_json, updated_at) "
                "VALUES (1, ?, ?)",
                (payload, now),
            )
            self._insert_provenance(
                conn,
                event_type="profile_saved",
                actor=actor,
                summary=summary or f"Saved stylometric profile ({profile.mode})",
                details={"mode": profile.mode},
                created_at=now,
            )

    def load_profile(self) -> StylometricProfile | None:
        profile = self._load_singleton("stylometric_profiles", StylometricProfile.from_dict)
        if profile is None:
            return None
        return refresh_legacy_standard_profile(profile)

    def clear_profile(
        self,
        *,
        actor: str = "student",
        summary: str = "",
    ) -> bool:
        now = _codecs.utc_now_iso()
        try:
            with self._write_tx() as conn:
                _ops.refuse_archived_in_tx(conn, self._db_path)
                cur = conn.execute("DELETE FROM stylometric_profiles WHERE id = 1")
                cleared = bool(cur.rowcount)
                if cleared:
                    self._insert_provenance(
                        conn,
                        event_type="profile_cleared",
                        actor=actor,
                        summary=summary or "Cleared stylometric profile",
                        details={},
                        created_at=now,
                    )
        except PermissionError as exc:
            if "archived" in str(exc).lower():
                raise _codecs.ArchivedSequenceError(
                    str(exc), code="version-archived-readonly"
                ) from exc
            raise
        return cleared

    def save_evidence(
        self,
        catalog: EvidenceCatalog,
        *,
        actor: str = "system",
        summary: str = "",
    ) -> str:
        _ops.require_instance(catalog, EvidenceCatalog, "catalog")
        digest = catalog.catalog_sha256
        payload = catalog.canonical_json()
        now = _codecs.utc_now_iso()
        pruned_tx_ids: list[str] = []
        with self._write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO evidence_catalogs "
                "(id, catalog_sha256, payload_json, updated_at) VALUES (1, ?, ?, ?)",
                (digest, payload, now),
            )
            prune_manual_citations_for_catalog_tx(conn, {rec.source_id for rec in catalog.records})
            pruned_tx_ids.extend(_ops.invalidate_review_compile_tx(conn))
            _ops.sync_latest_manuscript_binding(
                conn, evidence_sha256=digest, now=now, pruned_tx_ids=pruned_tx_ids
            )
            self._insert_provenance(
                conn,
                event_type="evidence_saved",
                actor=actor,
                summary=summary or f"Saved evidence catalog ({len(catalog.records)} sources)",
                details={"catalog_sha256": digest, "source_count": len(catalog.records)},
                created_at=now,
            )
        _ops.clear_pruned_fallbacks(pruned_tx_ids)
        return digest

    def load_evidence(self) -> EvidenceCatalog | None:
        return self._load_singleton("evidence_catalogs", EvidenceCatalog.from_dict)

    def set_evidence_title_casing(
        self,
        source_id: str,
        title_casing: str,
        *,
        actor: str = "student",
    ) -> EvidenceCatalog:
        """Atomically update one source's ``title_casing`` without altering any other field."""
        norm_casing = normalize_title_casing(title_casing)
        now = _codecs.utc_now_iso()
        pruned_tx_ids: list[str] = []
        try:
            with self._write_tx() as conn:
                _ops.refuse_archived_in_tx(conn, self._db_path)
                ev_row = conn.execute(_ops.SINGLETON_PAYLOAD_SQL["evidence_catalogs"]).fetchone()
                if ev_row is None:
                    raise KeyError(source_id)
                catalog = EvidenceCatalog.from_dict(json.loads(ev_row[0]))
                existing = catalog.get(source_id)
                if existing is None:
                    raise KeyError(source_id)
                if existing.title_casing == norm_casing:
                    conn.execute("ROLLBACK")
                    return catalog
                updated_records = tuple(
                    replace(rec, title_casing=norm_casing) if rec.source_id == source_id else rec
                    for rec in catalog.records
                )
                updated_catalog = EvidenceCatalog(records=updated_records)
                digest = updated_catalog.catalog_sha256
                conn.execute(
                    "INSERT OR REPLACE INTO evidence_catalogs "
                    "(id, catalog_sha256, payload_json, updated_at) VALUES (1, ?, ?, ?)",
                    (digest, updated_catalog.canonical_json(), now),
                )
                pruned_tx_ids.extend(_ops.invalidate_review_compile_tx(conn))
                _ops.sync_latest_manuscript_binding(
                    conn, evidence_sha256=digest, now=now, pruned_tx_ids=pruned_tx_ids
                )
                self._insert_provenance(
                    conn,
                    event_type="evidence_saved",
                    actor=actor,
                    summary=f"Set title casing for {source_id} to {norm_casing}",
                    details={
                        "source_id": source_id,
                        "title_casing": norm_casing,
                        "catalog_sha256": digest,
                    },
                    created_at=now,
                )
        except PermissionError as exc:
            if "archived" in str(exc).lower():
                raise _codecs.ArchivedSequenceError(
                    str(exc), code="version-archived-readonly"
                ) from exc
            raise
        _ops.clear_pruned_fallbacks(pruned_tx_ids)
        return updated_catalog

    def append_evidence_record(
        self,
        record: EvidenceRecord,
        *,
        same_source_fn: Callable[[EvidenceRecord, EvidenceRecord], bool] | None = None,
        mint_id_fn: Callable[[Sequence[EvidenceRecord], EvidenceRecord], str] | None = None,
        actor: str = "assistant",
        summary: str = "",
    ) -> AppendEvidenceResult:
        """Atomically append or deduplicate one ``EvidenceRecord`` without touching ``ClaimGraph`` or Stop 1 approval."""
        _ops.require_instance(record, EvidenceRecord, "record")
        now = _codecs.utc_now_iso()
        pruned_tx_ids: list[str] = []
        try:
            with self._write_tx() as conn:
                _ops.refuse_archived_in_tx(conn, self._db_path)
                ev_row = conn.execute(_ops.SINGLETON_PAYLOAD_SQL["evidence_catalogs"]).fetchone()
                existing_catalog = (
                    EvidenceCatalog.from_dict(json.loads(ev_row[0]))
                    if ev_row is not None
                    else EvidenceCatalog(records=())
                )
                prev_ir_sha256 = _ops.latest_manuscript_sha_tx(conn)

                plan = merge_evidence_record(
                    existing_catalog,
                    record,
                    same_source_fn=same_source_fn,
                    mint_id_fn=mint_id_fn,
                )
                if not plan.mutated:
                    conn.execute("ROLLBACK")
                    return AppendEvidenceResult(
                        record=plan.record,
                        catalog=plan.catalog,
                        catalog_sha256=plan.catalog.catalog_sha256,
                        duplicate=True,
                        seal_invalidated=False,
                        ir_sha256=prev_ir_sha256,
                    )

                had_meta_or_pending_seal, had_passing_verdict = _has_active_review_or_compile_seal(
                    conn, prev_ir_sha256
                )
                digest = plan.catalog.catalog_sha256
                conn.execute(
                    "INSERT OR REPLACE INTO evidence_catalogs "
                    "(id, catalog_sha256, payload_json, updated_at) VALUES (1, ?, ?, ?)",
                    (digest, plan.catalog.canonical_json(), now),
                )
                pruned_tx_ids.extend(_ops.invalidate_review_compile_tx(conn))
                updated_ms = _ops.sync_latest_manuscript_binding(
                    conn,
                    evidence_sha256=digest,
                    now=now,
                    pruned_tx_ids=pruned_tx_ids,
                )
                result_ir_sha256 = (
                    updated_ms.ir_sha256 if updated_ms is not None else prev_ir_sha256
                )
                seal_invalidated = bool(
                    had_meta_or_pending_seal or (updated_ms is not None and had_passing_verdict)
                )
                self._insert_provenance(
                    conn,
                    event_type="evidence_saved",
                    actor=actor,
                    summary=summary
                    or f"Added verified source {plan.record.source_id} ({len(plan.catalog.records)} sources)",
                    details={
                        "added_source_id": plan.record.source_id,
                        "catalog_sha256": digest,
                        "source_count": len(plan.catalog.records),
                    },
                    created_at=now,
                )
        except PermissionError as exc:
            if "archived" in str(exc).lower():
                raise _codecs.ArchivedSequenceError(
                    str(exc), code="version-archived-readonly"
                ) from exc
            raise
        _ops.clear_pruned_fallbacks(pruned_tx_ids)
        return AppendEvidenceResult(
            record=plan.record,
            catalog=plan.catalog,
            catalog_sha256=digest,
            duplicate=False,
            seal_invalidated=seal_invalidated,
            ir_sha256=result_ir_sha256,
        )

    def save_claim_graph(
        self,
        graph: ClaimGraph,
        *,
        actor: str = "system",
        summary: str = "",
    ) -> None:
        _ops.require_instance(graph, ClaimGraph, "graph")
        payload = graph.canonical_json()
        now = _codecs.utc_now_iso()
        pruned_tx_ids: list[str] = []
        with self._write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO claim_graphs (id, payload_json, updated_at) "
                "VALUES (1, ?, ?)",
                (payload, now),
            )
            prune_writing_sheet_guides_for_sections_tx(
                conn, {node.section_id for node in graph.nodes if node.section_id}
            )
            pruned_tx_ids = _ops.invalidate_review_compile_tx(
                conn,
                extra_keys=(
                    _codecs.PLAN_APPROVED_META_KEY,
                    _codecs.CONTRACT_REOPEN_REQUIRED_META_KEY,
                ),
            )
            self._insert_provenance(
                conn,
                event_type="claim_graph_saved",
                actor=actor,
                summary=summary or f"Saved claim graph ({len(graph.nodes)} nodes)",
                details={"node_count": len(graph.nodes)},
                created_at=now,
            )
        _ops.clear_pruned_fallbacks(pruned_tx_ids)

    def load_claim_graph(self) -> ClaimGraph | None:
        return self._load_singleton("claim_graphs", ClaimGraph.from_dict)
