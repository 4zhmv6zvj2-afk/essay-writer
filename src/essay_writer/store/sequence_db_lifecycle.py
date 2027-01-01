"""Roll-forward reset and JSON debug-snapshot export for ``SequenceStore``.

Operates on active SQLite connections provided by ``store.sequence_db`` so
``store/sequence_db.py`` remains the sole owner of ``sqlite3`` imports.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import replace as _replace_dc
from typing import Any, Final

import essay_writer.store.sequence_codecs as _codecs
import essay_writer.store.sequence_db_ops as _ops
from essay_writer.domain.ir import SCHEMA_VERSION, EvidenceCatalog, ManuscriptIR, canonical_json
from essay_writer.store.sequence_db_manual_citations import (
    prune_manual_citations_for_catalog_tx,
)
from essay_writer.workspace.paths import sequence_number

_PARTIAL_STAGING_DIR_RE: Final[re.Pattern[str]] = re.compile(r"^\.[1-9][0-9]*\.partial\Z")

_SINGLETON_SNAPSHOT_SQL: Final[dict[_ops.SingletonTable, tuple[str, str | None]]] = {
    "contracts": (
        "SELECT contract_sha256, payload_json, updated_at FROM contracts WHERE id = 1",
        "contract_sha256",
    ),
    "stylometric_profiles": (
        "SELECT payload_json, updated_at FROM stylometric_profiles WHERE id = 1",
        None,
    ),
    "evidence_catalogs": (
        "SELECT catalog_sha256, payload_json, updated_at FROM evidence_catalogs WHERE id = 1",
        "catalog_sha256",
    ),
    "claim_graphs": (
        "SELECT payload_json, updated_at FROM claim_graphs WHERE id = 1",
        None,
    ),
}


def _prune_child_manual_citations_tx(conn: Any) -> None:
    ev_cat = _ops.load_singleton_tx(conn, "evidence_catalogs", EvidenceCatalog.from_dict)
    prune_manual_citations_for_catalog_tx(
        conn, {rec.source_id for rec in ev_cat.records} if ev_cat is not None else set()
    )


def _snapshot_singleton(conn: Any, table: _ops.SingletonTable) -> dict[str, Any] | None:
    sql, sha_key = _SINGLETON_SNAPSHOT_SQL[table]
    row = conn.execute(sql).fetchone()
    if row is None:
        return None
    if sha_key is None:
        return {"payload": json.loads(row[0]), "updated_at": str(row[1])}
    return {sha_key: str(row[0]), "payload": json.loads(row[1]), "updated_at": str(row[2])}


def _reset_roll_forward_base_tx(conn: Any, child_id: str) -> None:
    _ops.set_meta_tx(conn, "sequence_id", child_id)
    _ops.delete_meta_tx(
        conn,
        _codecs.VERSION_ARCHIVED_META_KEY,
        _codecs.VERSION_ARCHIVED_AT_META_KEY,
        _codecs.VERSION_ARCHIVED_IR_META_KEY,
        _codecs.VERSION_ARCHIVED_REASON_META_KEY,
        _codecs.COMPILED_IR_META_KEY,
        _codecs.COMPILED_DELIVERABLES_META_KEY,
        _codecs.DRAFT_APPROVED_META_KEY,
        _codecs.DRAFT_APPROVED_MANUAL_DIGEST_KEY,
        _codecs.REVIEW_MANUAL_CITATIONS_DIGEST_KEY,
        _codecs.WORD_COUNT_ACK_META_KEY,
        "word_count_acknowledged",
        _codecs.TUTOR_COMMENTS_META_KEY,
    )
    _prune_child_manual_citations_tx(conn)
    conn.execute("DELETE FROM review_verdicts")
    conn.execute("DELETE FROM pending_tx")


class SequenceLifecycleMixin(_ops.StoreSessionBase):
    """Roll-forward staging reset and full JSON-serializable debug snapshots."""

    def reset_for_roll_forward(
        self,
        child_sequence_id: str,
        *,
        target_stage: int,
        imported_manuscript: ManuscriptIR | None = None,
        parent_id: str,
        imported_docx_sha256: str | None = None,
        tutor_comments: Sequence[Mapping[str, Any]] | None = None,
        fresh_start: bool = False,
    ) -> dict[str, Any]:
        """Atomically reset a cloned child ``sequence.db`` for a roll-forward target stage (1-4)."""
        if not isinstance(child_sequence_id, str) or not child_sequence_id.strip():
            raise ValueError("child_sequence_id must be a non-empty string.")
        if not isinstance(fresh_start, bool):
            raise TypeError(f"fresh_start must be bool, got {type(fresh_start).__name__}")
        if isinstance(target_stage, bool) or target_stage not in (1, 2, 3, 4):
            raise ValueError(f"target_stage must be 1, 2, 3, or 4; got {target_stage!r}")
        if not isinstance(parent_id, str) or not parent_id.strip():
            raise ValueError("parent_id must be a non-empty string.")
        if imported_manuscript is not None and not isinstance(imported_manuscript, ManuscriptIR):
            raise TypeError(
                f"imported_manuscript must be ManuscriptIR or None, got {type(imported_manuscript).__name__}"
            )
        if fresh_start:
            if target_stage not in (1, 2):
                raise ValueError(f"fresh_start requires target_stage 1 or 2; got {target_stage!r}")
            if imported_manuscript is not None:
                raise ValueError("fresh_start cannot be combined with imported_manuscript.")

        child_id = child_sequence_id.strip()
        parent_clean = parent_id.strip()
        if child_id == parent_clean:
            raise ValueError("child_sequence_id must differ from parent_id.")
        protected_ids = [parent_clean]
        if self._essay_id != child_id and self._essay_id not in protected_ids:
            protected_ids.append(self._essay_id)
        for protected_id in protected_ids:
            if sequence_number(protected_id) is None:
                raise ValueError(
                    f"{protected_id!r} is not a canonical version ID (for example MOD101-1)."
                )
            protected_db = _codecs.sequence_db_path(protected_id)
            try:
                targets_protected_db = self._db_path.resolve() == protected_db.resolve()
                if not targets_protected_db:
                    try:
                        targets_protected_db = os.path.samefile(self._db_path, protected_db)
                    except FileNotFoundError:
                        targets_protected_db = False
            except (OSError, RuntimeError) as exc:
                raise ValueError(
                    "Cannot reset parent sequence.db in place; clone into a new version first."
                ) from exc
            if targets_protected_db:
                raise ValueError(
                    "Cannot reset parent sequence.db in place; clone into a new version first."
                )
        if _PARTIAL_STAGING_DIR_RE.fullmatch(self._db_path.parent.name) is None:
            raise ValueError(
                "Cannot reset parent sequence.db in place; "
                "reset_for_roll_forward requires a .N.partial staging directory."
            )
        from_docx = imported_manuscript is not None
        normalized_comments = (
            _codecs.normalize_tutor_comments(tutor_comments) if tutor_comments is not None else []
        )
        now = _codecs.utc_now_iso()

        with self._write_tx(_allow_archived_reset=True) as conn:
            _reset_roll_forward_base_tx(conn, child_id)

            saved_ir_sha: str | None = None
            if fresh_start:
                if target_stage == 1:
                    _ops.set_meta_tx(conn, _codecs.CONTRACT_REOPEN_REQUIRED_META_KEY, "1")
                else:
                    _ops.delete_meta_tx(conn, _codecs.CONTRACT_REOPEN_REQUIRED_META_KEY)
                _ops.delete_meta_tx(
                    conn,
                    _codecs.PLAN_APPROVED_META_KEY,
                    _codecs.DRAFTING_REOPEN_REQUIRED_META_KEY,
                    _codecs.WRITING_SHEET_STATUS_META_KEY,
                    _codecs.WRITING_SHEET_GUIDES_META_KEY,
                )
                conn.execute("DELETE FROM claim_graphs")
                conn.execute("DELETE FROM manuscript_revisions")
                self._insert_provenance(
                    conn,
                    event_type="rolled_forward",
                    actor="student",
                    summary=(
                        f"Started {child_id} fresh from {parent_clean} at Stage {target_stage} "
                        "(kept brief, voice, research, and provenance)"
                    ),
                    details={
                        "parent_id": parent_clean,
                        "child_sequence_id": child_id,
                        "target_stage": target_stage,
                        "fresh_start": True,
                        "from_docx": False,
                        "imported_docx_sha256": None,
                        "ir_sha256": None,
                    },
                    created_at=now,
                )
            else:
                if target_stage == 1:
                    _ops.set_meta_tx(conn, _codecs.CONTRACT_REOPEN_REQUIRED_META_KEY, "1")
                    _ops.delete_meta_tx(
                        conn,
                        _codecs.PLAN_APPROVED_META_KEY,
                        _codecs.DRAFTING_REOPEN_REQUIRED_META_KEY,
                    )
                elif target_stage == 2:
                    _ops.delete_meta_tx(
                        conn,
                        _codecs.PLAN_APPROVED_META_KEY,
                        _codecs.CONTRACT_REOPEN_REQUIRED_META_KEY,
                        _codecs.DRAFTING_REOPEN_REQUIRED_META_KEY,
                    )
                elif target_stage == 3:
                    _ops.set_meta_tx(conn, _codecs.DRAFTING_REOPEN_REQUIRED_META_KEY, "1")
                    _ops.delete_meta_tx(conn, _codecs.CONTRACT_REOPEN_REQUIRED_META_KEY)
                else:
                    _ops.delete_meta_tx(
                        conn,
                        _codecs.CONTRACT_REOPEN_REQUIRED_META_KEY,
                        _codecs.DRAFTING_REOPEN_REQUIRED_META_KEY,
                    )

                source_ms = imported_manuscript or _ops.latest_manuscript_tx(conn)
                conn.execute("DELETE FROM manuscript_revisions")
                if source_ms is not None:
                    fresh_ms = _replace_dc(
                        source_ms, ir_sha256="", sequence_id=child_id, revision=1
                    )
                    _ops.write_manuscript_row_tx(conn, fresh_ms, now)
                    saved_ir_sha = fresh_ms.ir_sha256

                    if target_stage == 4:
                        ws_val = _ops.get_meta_tx(conn, _codecs.WRITING_SHEET_STATUS_META_KEY) or ""
                        if ws_val not in {"imported", "skipped"} and not fresh_ms.seed_notes:
                            _ops.set_meta_tx(conn, _codecs.WRITING_SHEET_STATUS_META_KEY, "skipped")

                if normalized_comments:
                    _ops.set_meta_tx(
                        conn, _codecs.TUTOR_COMMENTS_META_KEY, canonical_json(normalized_comments)
                    )
                    self._insert_provenance(
                        conn,
                        event_type="tutor_comments_imported",
                        actor="student",
                        summary=f"Imported {len(normalized_comments)} tutor comment(s)",
                        details={"comment_count": len(normalized_comments)},
                        created_at=now,
                    )

                actor = "student" if from_docx else "system"
                self._insert_provenance(
                    conn,
                    event_type="rolled_forward",
                    actor=actor,
                    summary=f"Created {child_id} from {parent_clean} at Stage {target_stage}",
                    details={
                        "parent_id": parent_clean,
                        "child_sequence_id": child_id,
                        "target_stage": target_stage,
                        "fresh_start": False,
                        "from_docx": from_docx,
                        "imported_docx_sha256": imported_docx_sha256,
                        "ir_sha256": saved_ir_sha,
                    },
                    created_at=now,
                )

        self._essay_id = child_id
        return {
            "child_sequence_id": child_id,
            "parent_id": parent_clean,
            "target_stage": target_stage,
            "fresh_start": fresh_start,
            "from_docx": from_docx,
            "imported_docx_sha256": imported_docx_sha256,
            "ir_sha256": saved_ir_sha,
        }

    def export_debug_snapshot(self) -> dict[str, Any]:
        """Return a pure JSON-serializable snapshot of all tables (unscrubbed; callers scrub)."""
        with self._read_conn() as conn:
            if conn is None:
                return {
                    "schema_version": SCHEMA_VERSION,
                    "sequence_id": self._essay_id,
                    "exists": False,
                    "meta": {},
                    "contract": None,
                    "stylometric_profile": None,
                    "evidence_catalog": None,
                    "claim_graph": None,
                    "manuscript_revisions": [],
                    "review_verdicts": [],
                    "pending_tx": [],
                    "provenance_events": [],
                    "gate_blocker_summary": _codecs.empty_gate_blocker_summary(),
                }

            meta_rows = conn.execute("SELECT key, value FROM meta ORDER BY key ASC").fetchall()
            meta = {str(k): str(v) for k, v in meta_rows}
            contract = _snapshot_singleton(conn, "contracts")
            stylometric_profile = _snapshot_singleton(conn, "stylometric_profiles")
            evidence_catalog = _snapshot_singleton(conn, "evidence_catalogs")
            claim_graph = _snapshot_singleton(conn, "claim_graphs")

            rev_rows = conn.execute(
                """
                SELECT revision, ir_sha256, payload_json, created_at
                FROM manuscript_revisions
                ORDER BY revision ASC
                """
            ).fetchall()
            manuscript_revisions = [
                {
                    "revision": int(rev),
                    "ir_sha256": str(sha),
                    "payload": json.loads(payload),
                    "created_at": str(ts),
                }
                for rev, sha, payload, ts in rev_rows
            ]

            verdict_rows = conn.execute(
                """
                SELECT id, ir_sha256, passed, payload_json, created_at
                FROM review_verdicts
                ORDER BY id ASC
                """
            ).fetchall()
            review_verdicts = [
                {
                    "id": int(vid),
                    "ir_sha256": str(sha),
                    "passed": bool(passed),
                    "payload": json.loads(payload),
                    "created_at": str(ts),
                }
                for vid, sha, passed, payload, ts in verdict_rows
            ]

            tx_rows = conn.execute(
                """
                SELECT tx_id, action, base_ir_sha256, payload_json, created_at
                FROM pending_tx
                ORDER BY created_at ASC, tx_id ASC
                """
            ).fetchall()
            pending_tx = [
                {
                    "tx_id": str(tx_id),
                    "action": str(act),
                    "base_ir_sha256": str(base_sha),
                    "payload": json.loads(payload),
                    "created_at": str(ts),
                }
                for tx_id, act, base_sha, payload, ts in tx_rows
            ]

            prov_rows = conn.execute(
                """
                SELECT id, event_type, actor, summary, details_json, created_at
                FROM provenance_events
                ORDER BY id ASC
                """
            ).fetchall()
            provenance_events = [
                {
                    "id": int(pid),
                    "event_type": str(ev_type),
                    "actor": str(actor),
                    "summary": str(summary),
                    "details": _codecs.safe_json_loads(details_json),
                    "created_at": str(ts),
                }
                for pid, ev_type, actor, summary, details_json, ts in prov_rows
            ]
            latest_revision = int(rev_rows[-1][0]) if rev_rows else None
            gate_blocker_summary = _codecs.summarize_gate_blocker_rows(
                [
                    details_json
                    for _pid, ev_type, _actor, _summary, details_json, _ts in prov_rows
                    if str(ev_type) == "gate_blockers"
                ],
                latest_revision=latest_revision,
            )

            return {
                "schema_version": SCHEMA_VERSION,
                "sequence_id": self._essay_id,
                "exists": True,
                "meta": meta,
                "contract": contract,
                "stylometric_profile": stylometric_profile,
                "evidence_catalog": evidence_catalog,
                "claim_graph": claim_graph,
                "manuscript_revisions": manuscript_revisions,
                "review_verdicts": review_verdicts,
                "pending_tx": pending_tx,
                "provenance_events": provenance_events,
                "gate_blocker_summary": gate_blocker_summary,
            }
