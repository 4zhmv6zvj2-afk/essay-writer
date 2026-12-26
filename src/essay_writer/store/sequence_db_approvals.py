"""Workflow metadata, approvals, tutor comments, deliverables, and archive sealing.

Operates on active SQLite connections provided by ``store.sequence_db`` so
``store/sequence_db.py`` remains the sole owner of ``sqlite3`` imports.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import essay_writer.store.sequence_codecs as _codecs
import essay_writer.store.sequence_db_ops as _ops
from essay_writer.domain.ir import AssignmentContract, ClaimGraph, canonical_json
from essay_writer.store.sequence_db_schema import (
    extract_compiled_deliverable_hashes,
    lookup_expected_deliverable_sha256,
    resolve_compiled_deliverable_path,
)
from essay_writer.workspace.paths import workspace_root


def expected_compiled_deliverable_sha256(conn: Any, filename: str) -> str | None:
    """Return the recorded SHA-256 hex digest for ``filename`` on an active read connection."""
    compiled_raw = _ops.get_meta_tx(conn, _codecs.COMPILED_IR_META_KEY)
    latest_ms_sha = _ops.latest_manuscript_sha_tx(conn)
    compiled_ir = compiled_raw.strip() if compiled_raw is not None else ""
    if not compiled_ir or (latest_ms_sha is not None and compiled_ir != latest_ms_sha.strip()):
        return None
    deliverables_raw = _ops.get_meta_tx(conn, _codecs.COMPILED_DELIVERABLES_META_KEY)
    if deliverables_raw is None:
        return None
    parsed = json.loads(deliverables_raw)
    if not isinstance(parsed, dict):
        return None
    ev_row = conn.execute(
        "SELECT details_json FROM provenance_events WHERE event_type = 'compiled' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    ev_json = ev_row[0] if ev_row is not None and isinstance(ev_row[0], str) else None
    return lookup_expected_deliverable_sha256(
        parsed,
        filename,
        latest_ir_sha256=compiled_ir,
        compiled_event_details_json=ev_json,
    )


class SequenceApprovalsMixin(_ops.StoreSessionBase):
    """Meta flags, tutor comments, approvals, compiled deliverables, and archive sealing."""

    def get_meta(self, key: str) -> str | None:
        with self._read_conn() as conn:
            return _ops.get_meta_tx(conn, key) if conn is not None else None

    def set_meta(self, key: str, value: str) -> None:
        with self._write_tx() as conn:
            _ops.set_meta_tx(conn, key, value)

    def _load_json_meta(self, key: str) -> Any | None:
        raw = self.get_meta(key)
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    def _is_meta_matching_ir(self, key: str, ir_sha256: str | None) -> bool:
        target_sha = ir_sha256.strip() if isinstance(ir_sha256, str) and ir_sha256.strip() else ""
        with self._read_conn() as conn:
            if conn is None:
                return False
            if not target_sha:
                latest = _ops.latest_manuscript_tx(conn)
                if latest is None:
                    return False
                target_sha = latest.ir_sha256
            stored = _ops.get_meta_tx(conn, key)
            return bool(stored and stored == target_sha)

    def save_tutor_comments(
        self,
        comments: Sequence[Mapping[str, Any]],
        *,
        actor: str = "student",
        summary: str = "",
    ) -> list[dict[str, Any]]:
        """Persist bounded tutor revision comments in ``meta`` and log count-only provenance."""
        normalized = _codecs.normalize_tutor_comments(comments)
        now = _codecs.utc_now_iso()
        with self._write_tx() as conn:
            _ops.set_meta_tx(conn, _codecs.TUTOR_COMMENTS_META_KEY, canonical_json(normalized))
            self._insert_provenance(
                conn,
                event_type="tutor_comments_imported",
                actor=actor,
                summary=summary or f"Imported {len(normalized)} tutor comment(s)",
                details={"comment_count": len(normalized)},
                created_at=now,
            )
        return normalized

    def load_tutor_comments(self) -> list[dict[str, Any]]:
        """Return persisted tutor revision comments for this version, or ``[]``."""
        parsed = self._load_json_meta(_codecs.TUTOR_COMMENTS_META_KEY)
        if not isinstance(parsed, list):
            return []
        return [dict(item) for item in parsed if isinstance(item, dict)]

    def acknowledge_word_count(
        self,
        ir_sha256: str | None = None,
        *,
        actor: str = "student",
    ) -> str:
        """Persist explicit word-count acknowledgement bound to a manuscript ``ir_sha256``.

        Survives sudden shutdowns and multi-day pauses for the acknowledged revision and
        automatically requires re-checking if a newer manuscript revision is saved.
        """
        explicit_sha = ir_sha256.strip() if isinstance(ir_sha256, str) and ir_sha256.strip() else ""
        now = _codecs.utc_now_iso()
        with self._write_tx() as conn:
            target_sha = explicit_sha or _ops.latest_manuscript_sha_tx(conn)
            if not target_sha:
                raise ValueError(
                    "Cannot acknowledge word count before a manuscript draft is saved."
                )
            _ops.set_meta_tx(conn, _codecs.WORD_COUNT_ACK_META_KEY, target_sha)
            self._insert_provenance(
                conn,
                event_type="word_count_acknowledged",
                actor=actor,
                summary="Student acknowledged current draft word count",
                details={"ir_sha256": target_sha},
                created_at=now,
            )
        return target_sha

    def is_word_count_acknowledged(self, ir_sha256: str | None = None) -> bool:
        """Return True when the given (or latest) manuscript revision has persisted acknowledgement."""
        return self._is_meta_matching_ir(_codecs.WORD_COUNT_ACK_META_KEY, ir_sha256)

    def current_plan_sha256(self) -> str | None:
        """Return the combined SHA-256 of the saved contract and claim graph, or None."""
        with self._read_conn() as conn:
            if conn is None:
                return None
            contract = _ops.load_singleton_tx(conn, "contracts", AssignmentContract.from_dict)
            claim_graph = _ops.load_singleton_tx(conn, "claim_graphs", ClaimGraph.from_dict)
            if contract is None or claim_graph is None:
                return None
            return _codecs.compute_plan_sha256(contract, claim_graph)

    def approve_plan(
        self,
        *,
        actor: str = "student",
        summary: str = "",
    ) -> str:
        """Bind explicit student Stop 1 approval to the current brief + argument plan."""
        now = _codecs.utc_now_iso()
        with self._write_tx() as conn:
            c_row = conn.execute(_ops.SINGLETON_PAYLOAD_SQL["contracts"]).fetchone()
            cg_row = conn.execute(_ops.SINGLETON_PAYLOAD_SQL["claim_graphs"]).fetchone()
            if c_row is None or cg_row is None:
                raise ValueError(
                    "Save both your assignment summary and section argument plan before approving the plan."
                )
            contract = AssignmentContract.from_dict(json.loads(c_row[0]))
            claim_graph = ClaimGraph.from_dict(json.loads(cg_row[0]))
            plan_sha = _codecs.compute_plan_sha256(contract, claim_graph)
            _ops.set_meta_tx(conn, _codecs.PLAN_APPROVED_META_KEY, plan_sha)
            self._insert_provenance(
                conn,
                event_type="plan_approved",
                actor=actor,
                summary=summary
                or "Student approved the assignment summary and section argument plan",
                details={
                    "plan_approved_sha256": plan_sha,
                    "contract_sha256": contract.content_sha256(),
                    "claim_graph_sha256": claim_graph.content_sha256(),
                },
                created_at=now,
            )
        return plan_sha

    def is_plan_approved(self) -> bool:
        """Return True when the current saved contract and claim graph are explicitly approved."""
        current_sha = self.current_plan_sha256()
        if current_sha is None:
            return False
        stored = self.get_meta(_codecs.PLAN_APPROVED_META_KEY)
        return bool(stored and stored == current_sha)

    def get_writing_sheet_status(self) -> _codecs.WritingSheetStatus:
        """Return persisted Stop 3 Micro Writing Sheet status ('pending', 'imported', or 'skipped')."""
        with self._read_conn() as conn:
            if conn is None:
                return "pending"
            stored = _ops.get_meta_tx(conn, _codecs.WRITING_SHEET_STATUS_META_KEY)
            if stored == "imported":
                return "imported"
            if stored == "skipped":
                return "skipped"
            latest = _ops.latest_manuscript_tx(conn)
            if latest is not None and latest.seed_notes:
                return "imported"
            return "pending"

    def set_writing_sheet_status(
        self,
        status: _codecs.WritingSheetStatus,
        *,
        actor: str = "student",
        summary: str = "",
    ) -> _codecs.WritingSheetStatus:
        """Persist Stop 3 Micro Writing Sheet status with provenance."""
        if status not in _codecs.VALID_WRITING_SHEET_STATUSES:
            raise ValueError(
                f"writing_sheet_status must be one of "
                f"{sorted(_codecs.VALID_WRITING_SHEET_STATUSES)}, got {status!r}"
            )
        now = _codecs.utc_now_iso()
        event_type = (
            "writing_sheet_skipped" if status == "skipped" else "writing_sheet_status_updated"
        )
        default_summary = (
            "Student explicitly skipped the Micro Writing Sheet"
            if status == "skipped"
            else f"Updated Micro Writing Sheet status to {status}"
        )
        with self._write_tx() as conn:
            _ops.set_meta_tx(conn, _codecs.WRITING_SHEET_STATUS_META_KEY, status)
            if status in {"imported", "skipped"}:
                _ops.delete_meta_tx(conn, _codecs.DRAFTING_REOPEN_REQUIRED_META_KEY)
            self._insert_provenance(
                conn,
                event_type=event_type,
                actor=actor,
                summary=summary or default_summary,
                details={"writing_sheet_status": status},
                created_at=now,
            )
        return status

    def approve_draft_for_compile(
        self,
        ir_sha256: str | None = None,
        *,
        actor: str = "student",
        summary: str = "",
    ) -> str:
        """Bind explicit student Stop 4 approval to the exact reviewed manuscript ``ir_sha256``."""
        explicit_sha = ir_sha256.strip() if isinstance(ir_sha256, str) and ir_sha256.strip() else ""
        now = _codecs.utc_now_iso()
        with self._write_tx() as conn:
            row = conn.execute(
                "SELECT revision, ir_sha256 FROM manuscript_revisions "
                "ORDER BY revision DESC LIMIT 1"
            ).fetchone()
            if row is None:
                raise ValueError(
                    "No saved draft exists yet. Draft and review your sections before approving for Word export."
                )
            latest_rev = int(row[0])
            latest_sha = str(row[1])
            target_sha = explicit_sha or latest_sha
            if target_sha != latest_sha:
                raise ValueError(
                    "Your draft changed since you checked it. Review the latest draft before approving."
                )
            _ops.set_meta_tx(conn, _codecs.DRAFT_APPROVED_META_KEY, target_sha)
            self._insert_provenance(
                conn,
                event_type="draft_approved_for_compile",
                actor=actor,
                summary=summary or "Student approved the reviewed draft for final Word export",
                details={"ir_sha256": target_sha, "revision": latest_rev},
                created_at=now,
            )
        return target_sha

    def is_draft_approved_for_compile(self, ir_sha256: str | None = None) -> bool:
        """Return True when the given (or latest) manuscript revision has explicit student compile approval."""
        return self._is_meta_matching_ir(_codecs.DRAFT_APPROVED_META_KEY, ir_sha256)

    def record_compiled(
        self,
        ir_sha256: str,
        *,
        deliverables: Mapping[str, str] | None = None,
        deliverable_hashes: Mapping[str, str] | None = None,
    ) -> str:
        """Persist compiled state bound to ``ir_sha256`` (auto-invalidated on later edits)."""
        if not isinstance(ir_sha256, str) or not ir_sha256.strip():
            raise ValueError("ir_sha256 must be a non-empty string.")
        target_sha = ir_sha256.strip()
        deliverables_clean = _ops.prepare_compiled_deliverables(deliverables, deliverable_hashes)
        with self._write_tx() as conn:
            _ops.write_compiled_meta(conn, target_sha, deliverables_clean)
        return target_sha

    def is_compiled_for(self, ir_sha256: str | None = None) -> bool:
        """Return True when the given (or latest) manuscript revision has been compiled."""
        return self._is_meta_matching_ir(_codecs.COMPILED_IR_META_KEY, ir_sha256)

    def load_compiled_deliverables(self, ir_sha256: str | None = None) -> dict[str, str]:
        """Return resolved deliverable paths for the compiled revision, or ``{}`` if not compiled."""
        if not self.is_compiled_for(ir_sha256):
            return {}
        parsed = self._load_json_meta(_codecs.COMPILED_DELIVERABLES_META_KEY)
        if not isinstance(parsed, dict):
            return {}
        resolved: dict[str, str] = {}
        for k, v in parsed.items():
            if (
                not isinstance(k, str)
                or k == "sha256"
                or k.endswith("_sha256")
                or not isinstance(v, str)
                or not v.strip()
            ):
                continue
            target = resolve_compiled_deliverable_path(
                v.strip(), db_dir=self._db_path.parent, ws_root=workspace_root()
            )
            if target is not None:
                resolved[k] = target
        return resolved

    def load_compiled_deliverable_hashes(self, ir_sha256: str | None = None) -> dict[str, str]:
        """Return recorded SHA-256 hex digests keyed by deliverable filename for the compiled revision."""
        if not self.is_compiled_for(ir_sha256):
            return {}
        target_sha = ir_sha256.strip() if isinstance(ir_sha256, str) and ir_sha256.strip() else ""
        with self._read_conn() as conn:
            if conn is None:
                return {}
            if not target_sha:
                latest = _ops.latest_manuscript_tx(conn)
                target_sha = latest.ir_sha256 if latest is not None else ""
            deliverables_raw = _ops.get_meta_tx(conn, _codecs.COMPILED_DELIVERABLES_META_KEY)
            ev_row = conn.execute(
                "SELECT details_json FROM provenance_events WHERE event_type = 'compiled' "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
            ev_json = ev_row[0] if ev_row is not None and isinstance(ev_row[0], str) else None
        return extract_compiled_deliverable_hashes(
            deliverables_raw,
            compiled_event_details_json=ev_json,
            target_sha=target_sha,
        )

    def is_version_archived(self) -> bool:
        """Return True when this specific version has been completed and archived read-only."""
        return self.get_meta(_codecs.VERSION_ARCHIVED_META_KEY) == "1"

    def version_archived_info(self) -> dict[str, Any]:
        """Return per-version archive status, UTC timestamp, and sealed IR digest."""
        with self._read_conn() as conn:
            if conn is None:
                return {"archived": False, "archived_at": None, "ir_sha256": None}
            rows = conn.execute(
                "SELECT key, value FROM meta WHERE key IN (?, ?, ?)",
                (
                    _codecs.VERSION_ARCHIVED_META_KEY,
                    _codecs.VERSION_ARCHIVED_AT_META_KEY,
                    _codecs.VERSION_ARCHIVED_IR_META_KEY,
                ),
            ).fetchall()
        found = {str(k): str(v) for k, v in rows}
        archived = found.get(_codecs.VERSION_ARCHIVED_META_KEY) == "1"
        return {
            "archived": archived,
            "archived_at": found.get(_codecs.VERSION_ARCHIVED_AT_META_KEY) if archived else None,
            "ir_sha256": found.get(_codecs.VERSION_ARCHIVED_IR_META_KEY) if archived else None,
        }

    def _write_archive_seal(
        self,
        conn: Any,
        target_sha: str,
        *,
        now: str,
        actor: str,
        compiled_provenance: tuple[str, Mapping[str, Any]] | None,
    ) -> list[str]:
        pruned_tx_ids = _ops.write_archive_meta_and_prune(conn, target_sha, now=now)
        self._insert_provenance(
            conn,
            event_type="version_archived",
            actor=actor,
            summary=f"Archived completed version {self._essay_id}",
            details={"ir_sha256": target_sha, "archived_at": now},
            created_at=now,
        )
        if compiled_provenance is not None:
            comp_summary, comp_details = compiled_provenance
            self._insert_provenance(
                conn,
                event_type="compiled",
                actor="system",
                summary=comp_summary,
                details=comp_details,
                created_at=now,
            )
        return pruned_tx_ids

    def mark_version_archived(
        self,
        ir_sha256: str,
        *,
        actor: str = "system",
        compiled_provenance: tuple[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Atomically mark this completed version archived (read-only) with provenance."""
        if not isinstance(ir_sha256, str) or not ir_sha256.strip():
            raise ValueError("ir_sha256 must be a non-empty string.")
        target_sha = ir_sha256.strip()
        now = _codecs.utc_now_iso()
        with self._write_tx() as conn:
            pruned_tx_ids = self._write_archive_seal(
                conn,
                target_sha,
                now=now,
                actor=actor,
                compiled_provenance=compiled_provenance,
            )
        _ops.clear_pruned_fallbacks(pruned_tx_ids)
        return {"archived": True, "archived_at": now, "ir_sha256": target_sha}

    def seal_compiled_and_archive(
        self,
        ir_sha256: str,
        *,
        deliverables: Mapping[str, str] | None = None,
        deliverable_hashes: Mapping[str, str] | None = None,
        actor: str = "system",
        compiled_provenance: tuple[str, Mapping[str, Any]] | None = None,
        before_commit: Callable[[list[dict[str, Any]]], None] | None = None,
    ) -> list[dict[str, Any]]:
        """Atomically record compiled deliverables, archive the version, and run ``before_commit``
        inside one SQLite transaction so a write failure rolls back the archive seal.
        """
        if not isinstance(ir_sha256, str) or not ir_sha256.strip():
            raise ValueError("ir_sha256 must be a non-empty string.")
        target_sha = ir_sha256.strip()
        deliverables_clean = _ops.prepare_compiled_deliverables(deliverables, deliverable_hashes)
        now = _codecs.utc_now_iso()
        with self._write_tx() as conn:
            _ops.write_compiled_meta(conn, target_sha, deliverables_clean)
            pruned_tx_ids = self._write_archive_seal(
                conn,
                target_sha,
                now=now,
                actor=actor,
                compiled_provenance=compiled_provenance,
            )
            events = _ops.fetch_all_provenance(conn)
            if before_commit is not None:
                before_commit(events)
        _ops.clear_pruned_fallbacks(pruned_tx_ids)
        return events

    def is_contract_reopen_required(self) -> bool:
        """Return True when a Stage 1 roll-forward requires re-confirming the contract."""
        return self.get_meta(_codecs.CONTRACT_REOPEN_REQUIRED_META_KEY) == "1"

    def is_drafting_reopen_required(self) -> bool:
        """Return True when a Stage 3 roll-forward requires revisiting drafting/writing sheet."""
        return self.get_meta(_codecs.DRAFTING_REOPEN_REQUIRED_META_KEY) == "1"
