"""Review verdicts, time-unlimited pending transactions, provenance, and gate summaries.

Operates on active SQLite connections provided by ``store.sequence_db`` so
``store/sequence_db.py`` remains the sole owner of ``sqlite3`` imports.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace as _replace_dc
from typing import Any

import essay_writer.store.sequence_codecs as _codecs
import essay_writer.store.sequence_db_ops as _ops
from essay_writer.domain.ir import PendingAction, ReviewVerdict
from essay_writer.store.sequence_db_manual_citations import (
    manual_citations_digest_tx,
    manual_digest_matches_tx,
)


class SequenceReviewsTxMixin(_ops.StoreSessionBase):
    """Review verdict persistence, pending_tx lifecycle, provenance queries, and blocker summaries."""

    def save_review_verdict(
        self,
        verdict: ReviewVerdict,
        *,
        actor: str = "reviewer",
        summary: str = "",
    ) -> int:
        _ops.require_instance(verdict, ReviewVerdict, "verdict")
        now = verdict.created_at or _codecs.utc_now_iso()
        stored = verdict if verdict.created_at else _replace_dc(verdict, created_at=now)
        pruned_tx_ids: list[str] = []
        with self._write_tx() as conn:
            cursor = conn.execute(
                "INSERT INTO review_verdicts (ir_sha256, passed, payload_json, created_at) "
                "VALUES (?, ?, ?, ?)",
                (stored.ir_sha256, 1 if stored.passed else 0, stored.canonical_json(), now),
            )
            row_id = int(cursor.lastrowid or 0)
            if stored.passed:
                _ops.set_meta_tx(
                    conn,
                    _codecs.REVIEW_MANUAL_CITATIONS_DIGEST_KEY,
                    manual_citations_digest_tx(conn),
                )
            else:
                pruned_tx_ids = _ops.invalidate_review_compile_tx(conn)
            self._insert_provenance(
                conn,
                event_type="review_verdict_saved",
                actor=actor,
                summary=summary
                or f"Recorded review verdict ({'PASS' if stored.passed else 'FAIL'})",
                details={
                    "verdict_id": row_id,
                    "ir_sha256": stored.ir_sha256,
                    "passed": stored.passed,
                    "craft_findings_count": len(stored.craft_findings),
                },
                created_at=now,
            )
        _ops.clear_pruned_fallbacks(pruned_tx_ids)
        return row_id

    def load_latest_review_verdict(self) -> ReviewVerdict | None:
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute(
                "SELECT payload_json FROM review_verdicts ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return ReviewVerdict.from_dict(json.loads(row[0])) if row is not None else None

    def list_review_verdicts(
        self,
        *,
        tail_limit: int | None = None,
    ) -> list[ReviewVerdict]:
        if tail_limit is not None:
            _ops.require_non_negative_int(tail_limit, "tail_limit")
        with self._read_conn() as conn:
            if conn is None:
                return []
            if tail_limit is not None:
                if tail_limit == 0:
                    return []
                rows = conn.execute(
                    "SELECT payload_json FROM review_verdicts ORDER BY id DESC LIMIT ?",
                    (tail_limit,),
                ).fetchall()
                rows.reverse()
            else:
                rows = conn.execute(
                    "SELECT payload_json FROM review_verdicts ORDER BY id ASC"
                ).fetchall()
            return [ReviewVerdict.from_dict(json.loads(row[0])) for row in rows]

    def load_passing_verdict_for(self, ir_sha256: str) -> ReviewVerdict | None:
        if not isinstance(ir_sha256, str) or not ir_sha256.strip():
            return None
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute(
                """
                SELECT passed, payload_json FROM review_verdicts
                WHERE ir_sha256 = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (ir_sha256,),
            ).fetchone()
            if row is None or int(row[0]) != 1:
                return None
            if not manual_digest_matches_tx(conn, _codecs.REVIEW_MANUAL_CITATIONS_DIGEST_KEY):
                return None
            verdict = ReviewVerdict.from_dict(json.loads(row[1]))
            return verdict if verdict.passed else None

    def save_pending_tx(self, action: PendingAction) -> None:
        """Persist an unconfirmed PendingAction with no time-based expiry."""
        _ops.require_instance(action, PendingAction, "action")
        with self._write_tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO pending_tx (tx_id, action, base_ir_sha256, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    action.tx_id,
                    action.action,
                    action.base_ir_sha256,
                    action.canonical_json(),
                    action.created_at,
                ),
            )
            self._insert_provenance(
                conn,
                event_type="pending_tx_saved",
                actor="system",
                summary=f"Saved pending preview {action.tx_id} ({action.action})",
                details={
                    "tx_id": action.tx_id,
                    "action": action.action,
                    "base_ir_sha256": action.base_ir_sha256,
                },
            )

    def load_pending_tx(self, tx_id: str) -> PendingAction | None:
        if not isinstance(tx_id, str) or not tx_id.strip():
            return None
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute(
                "SELECT payload_json FROM pending_tx WHERE tx_id = ?",
                (tx_id,),
            ).fetchone()
            if row is None:
                return None
            return PendingAction.from_dict(json.loads(row[0]))

    def list_pending_tx(self) -> list[PendingAction]:
        with self._read_conn() as conn:
            if conn is None:
                return []
            rows = conn.execute(
                """
                SELECT payload_json FROM pending_tx
                ORDER BY created_at ASC, tx_id ASC
                """
            ).fetchall()
            return [PendingAction.from_dict(json.loads(row[0])) for row in rows]

    def consume_pending_tx(self, tx_id: str) -> PendingAction | None:
        if not isinstance(tx_id, str) or not tx_id.strip():
            return None
        with self._write_tx() as conn:
            row = conn.execute(
                "SELECT payload_json FROM pending_tx WHERE tx_id = ?",
                (tx_id,),
            ).fetchone()
            if row is None:
                return None
            action = PendingAction.from_dict(json.loads(row[0]))
            conn.execute("DELETE FROM pending_tx WHERE tx_id = ?", (tx_id,))
            self._insert_provenance(
                conn,
                event_type="pending_tx_consumed",
                actor="student",
                summary=f"Confirmed pending action {action.tx_id} ({action.action})",
                details={"tx_id": action.tx_id, "action": action.action},
            )
            return action

    def discard_pending_tx(self, tx_id: str) -> bool:
        if not isinstance(tx_id, str) or not tx_id.strip():
            return False
        with self._write_tx() as conn:
            cursor = conn.execute("DELETE FROM pending_tx WHERE tx_id = ?", (tx_id,))
            deleted = cursor.rowcount > 0
            if deleted:
                self._insert_provenance(
                    conn,
                    event_type="pending_tx_discarded",
                    actor="student",
                    summary=f"Discarded pending preview {tx_id}",
                    details={"tx_id": tx_id},
                )
            return deleted

    def append_provenance(
        self,
        event_type: str,
        *,
        actor: str = "system",
        summary: str = "",
        details: Mapping[str, Any] | None = None,
    ) -> int:
        if not isinstance(event_type, str) or not event_type.strip():
            raise ValueError("event_type must be a non-empty string")
        with self._write_tx() as conn:
            return self._insert_provenance(
                conn,
                event_type=event_type.strip(),
                actor=actor,
                summary=summary,
                details=details,
            )

    def list_provenance(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        if limit is not None:
            _ops.require_non_negative_int(limit, "limit")
            if limit == 0:
                return []
        with self._read_conn() as conn:
            if conn is None:
                return []
            return _ops.fetch_all_provenance(conn, limit=limit)

    def list_provenance_tail(self, limit: int) -> list[dict[str, Any]]:
        """Return the last ``limit`` provenance events in ascending chronological order."""
        _ops.require_non_negative_int(limit, "limit")
        if limit == 0:
            return []
        with self._read_conn() as conn:
            if conn is None:
                return []
            rows = conn.execute(
                """
                SELECT id, event_type, actor, summary, details_json, created_at
                FROM provenance_events
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            rows.reverse()
            return _ops.map_provenance_rows(rows)

    def summarize_gate_blockers(self) -> dict[str, Any]:
        """Return a read-only, code-only summary of recorded ``gate_blockers`` provenance events.

        ``by_code`` is sorted alphabetically by blocker code for deterministic ordering.
        Safe on missing/empty databases and malformed ``details_json`` payloads.
        """
        with self._read_conn() as conn:
            if conn is None:
                return _codecs.empty_gate_blocker_summary()
            tables = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            if "provenance_events" not in tables:
                return _codecs.empty_gate_blocker_summary()
            latest_revision: int | None = None
            if "manuscript_revisions" in tables:
                rev_row = conn.execute("SELECT MAX(revision) FROM manuscript_revisions").fetchone()
                if rev_row is not None and rev_row[0] is not None:
                    latest_revision = int(rev_row[0])
            rows = conn.execute(
                """
                SELECT details_json
                FROM provenance_events
                WHERE event_type = 'gate_blockers'
                ORDER BY id ASC
                """
            ).fetchall()
            return _codecs.summarize_gate_blocker_rows(
                [row[0] for row in rows],
                latest_revision=latest_revision,
            )
