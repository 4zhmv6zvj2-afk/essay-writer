"""Manuscript revision persistence and Writing Sheet import/autosave operations.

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
from essay_writer.domain.ir import ManuscriptIR, StylometricProfile, canonical_json


def _next_manuscript_revision(max_rev: int | None, requested_rev: int) -> int:
    if max_rev is None:
        return requested_rev if requested_rev >= 1 else 1
    return max_rev + 1 if requested_rev <= max_rev else requested_rev


def _trailing_autosave_provenance_id(conn: Any) -> int | None:
    prov_row = conn.execute(
        "SELECT id, event_type, details_json FROM provenance_events ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if prov_row is None or str(prov_row[1]) != "writing_sheet_imported":
        return None
    try:
        details = json.loads(prov_row[2])
    except (TypeError, ValueError):
        return None
    if isinstance(details, dict) and details.get("autosave") is True:
        return int(prov_row[0])
    return None


class SequenceManuscriptsMixin(_ops.StoreSessionBase):
    """Manuscript revision queries, optimistic writes, and Writing Sheet pre-draft flows."""

    def _commit_manuscript_revision_tx(
        self,
        conn: Any,
        manuscript: ManuscriptIR,
        *,
        target_rev: int,
        actor: str,
        summary: str,
        now: str,
    ) -> tuple[ManuscriptIR, list[str]]:
        saved = (
            _replace_dc(manuscript, ir_sha256="", revision=target_rev)
            if target_rev != manuscript.revision
            else manuscript
        )
        _ops.write_manuscript_row_tx(conn, saved, now)
        pruned_tx_ids = _ops.prune_stale_ir_state(conn, saved.ir_sha256)
        _ops.delete_meta_tx(conn, _codecs.DRAFTING_REOPEN_REQUIRED_META_KEY)
        self._insert_provenance(
            conn,
            event_type="manuscript_saved",
            actor=actor,
            summary=summary or f"Saved manuscript revision {saved.revision}",
            details={
                "revision": saved.revision,
                "ir_sha256": saved.ir_sha256,
                "section_count": len(saved.sections),
            },
            created_at=now,
        )
        return saved, pruned_tx_ids

    def _record_pre_draft_provenance_tx(
        self,
        conn: Any,
        *,
        in_place: bool,
        event_type: str,
        actor: str,
        summary: str,
        details: Mapping[str, Any],
        now: str,
        update_identity: bool,
    ) -> None:
        if in_place:
            autosave_prov_id = _trailing_autosave_provenance_id(conn)
            if autosave_prov_id is not None:
                if update_identity:
                    conn.execute(
                        "UPDATE provenance_events "
                        "SET event_type = ?, actor = ?, summary = ?, details_json = ?, created_at = ? "
                        "WHERE id = ?",
                        (
                            event_type,
                            actor,
                            summary,
                            canonical_json(dict(details)),
                            now,
                            autosave_prov_id,
                        ),
                    )
                else:
                    conn.execute(
                        "UPDATE provenance_events "
                        "SET summary = ?, details_json = ?, created_at = ? WHERE id = ?",
                        (summary, canonical_json(dict(details)), now, autosave_prov_id),
                    )
                return
        self._insert_provenance(
            conn,
            event_type=event_type,
            actor=actor,
            summary=summary,
            details=details,
            created_at=now,
        )

    def save_manuscript(
        self,
        manuscript: ManuscriptIR,
        *,
        actor: str = "assistant",
        summary: str = "",
    ) -> ManuscriptIR:
        """Atomically persist a manuscript revision, prune stale pending_tx, and log provenance."""
        _ops.require_instance(manuscript, ManuscriptIR, "manuscript")
        now = _codecs.utc_now_iso()
        with self._write_tx() as conn:
            row = conn.execute("SELECT MAX(revision) FROM manuscript_revisions").fetchone()
            max_rev = int(row[0]) if row is not None and row[0] is not None else None
            target_rev = _next_manuscript_revision(max_rev, manuscript.revision)
            saved, pruned_tx_ids = self._commit_manuscript_revision_tx(
                conn, manuscript, target_rev=target_rev, actor=actor, summary=summary, now=now
            )
        _ops.clear_pruned_fallbacks(pruned_tx_ids)
        return saved

    def save_manuscript_if_hash_matches(
        self,
        manuscript: ManuscriptIR,
        *,
        expected_ir_sha256: str,
        actor: str = "student",
        summary: str = "",
    ) -> ManuscriptIR:
        """Atomically persist a manuscript revision only if the latest hash still matches.

        Inside a single write transaction this verifies the version is not archived,
        checks the latest stored ``ir_sha256`` equals ``expected_ir_sha256``, writes
        ``max_rev + 1``, clears stale approval/compile/reopen metadata tied to old
        hashes, and records a ``manuscript_saved`` provenance event.
        """
        _ops.require_instance(manuscript, ManuscriptIR, "manuscript")
        expected = expected_ir_sha256.strip().lower() if isinstance(expected_ir_sha256, str) else ""
        if not expected:
            raise _codecs.ManuscriptHashMismatchError("Expected draft version hash is required.")
        now = _codecs.utc_now_iso()
        try:
            with self._write_tx() as conn:
                _ops.refuse_archived_in_tx(conn, self._db_path)
                latest_row = conn.execute(
                    "SELECT revision, ir_sha256 FROM manuscript_revisions ORDER BY revision DESC LIMIT 1"
                ).fetchone()
                if latest_row is None:
                    raise _codecs.ManuscriptHashMismatchError("No saved draft exists yet.")
                if str(latest_row[1]).strip().lower() != expected:
                    raise _codecs.ManuscriptHashMismatchError(
                        "The draft was updated since you opened it. Refresh and try again."
                    )
                saved, pruned_tx_ids = self._commit_manuscript_revision_tx(
                    conn,
                    manuscript,
                    target_rev=int(latest_row[0]) + 1,
                    actor=actor,
                    summary=summary,
                    now=now,
                )
        except PermissionError as exc:
            if "archived" in str(exc).lower():
                raise _codecs.ArchivedSequenceError(str(exc)) from exc
            raise
        _ops.clear_pruned_fallbacks(pruned_tx_ids)
        return saved

    def save_writing_sheet_import(
        self,
        profile: StylometricProfile,
        manuscript: ManuscriptIR,
        *,
        actor: str = "student",
        summary: str = "",
        coalesce_pre_draft: bool = False,
    ) -> ManuscriptIR:
        """Atomically persist calibrated voice profile, Writing Sheet seed notes, and provenance."""
        _ops.require_instance(profile, StylometricProfile, "profile")
        _ops.require_instance(manuscript, ManuscriptIR, "manuscript")
        now = _codecs.utc_now_iso()
        profile_json = profile.canonical_json()
        with self._write_tx() as conn:
            latest_ms = _ops.latest_manuscript_tx(conn)
            autosave_sha = _ops.get_meta_tx(conn, _codecs.PRE_DRAFT_AUTOSAVE_SHA_KEY) or ""
            if (
                coalesce_pre_draft
                and latest_ms is not None
                and latest_ms.sections == ()
                and manuscript.sections == ()
            ):
                current_status = _ops.get_meta_tx(conn, _codecs.WRITING_SHEET_STATUS_META_KEY) or ""
                if latest_ms.seed_notes == manuscript.seed_notes and current_status == "imported":
                    return latest_ms

            in_place_pre_draft = bool(
                coalesce_pre_draft
                and latest_ms is not None
                and latest_ms.sections == ()
                and manuscript.sections == ()
                and autosave_sha
                and autosave_sha == latest_ms.ir_sha256
            )

            if not coalesce_pre_draft:
                conn.execute(
                    "INSERT OR REPLACE INTO stylometric_profiles (id, payload_json, updated_at) "
                    "VALUES (1, ?, ?)",
                    (profile_json, now),
                )
            max_rev = latest_ms.revision if latest_ms is not None else None
            target_rev = (
                latest_ms.revision
                if in_place_pre_draft and latest_ms is not None
                else _next_manuscript_revision(max_rev, manuscript.revision)
            )
            saved = (
                _replace_dc(manuscript, ir_sha256="", revision=target_rev)
                if target_rev != manuscript.revision
                else manuscript
            )
            _ops.write_manuscript_row_tx(conn, saved, now, in_place=in_place_pre_draft)
            pruned_tx_ids = _ops.prune_stale_ir_state(conn, saved.ir_sha256)
            _ops.set_meta_tx(conn, _codecs.WRITING_SHEET_STATUS_META_KEY, "imported")
            if coalesce_pre_draft:
                _ops.set_meta_tx(conn, _codecs.PRE_DRAFT_AUTOSAVE_SHA_KEY, saved.ir_sha256)
            else:
                _ops.delete_meta_tx(conn, _codecs.PRE_DRAFT_AUTOSAVE_SHA_KEY)
            _ops.delete_meta_tx(conn, _codecs.DRAFTING_REOPEN_REQUIRED_META_KEY)
            details: dict[str, Any] = {
                "revision": saved.revision,
                "ir_sha256": saved.ir_sha256,
                "seed_note_count": len(saved.seed_notes),
                "profile_mode": profile.mode,
            }
            if coalesce_pre_draft:
                details["autosave"] = True
            self._record_pre_draft_provenance_tx(
                conn,
                in_place=in_place_pre_draft,
                event_type="writing_sheet_imported",
                actor=actor,
                summary=summary or f"Imported {len(saved.seed_notes)} Micro Writing Sheet note(s)",
                details=details,
                now=now,
                update_identity=False,
            )
        _ops.clear_pruned_fallbacks(pruned_tx_ids)
        return saved

    def clear_pre_draft_writing_sheet_notes(self, *, actor: str = "student") -> None:
        """Clear saved seed notes on a pre-draft revision and reset status to 'pending'."""
        now = _codecs.utc_now_iso()
        with self._write_tx() as conn:
            latest_ms = _ops.latest_manuscript_tx(conn)
            if latest_ms is None or latest_ms.sections != ():
                return
            current_status = _ops.get_meta_tx(conn, _codecs.WRITING_SHEET_STATUS_META_KEY) or ""
            if latest_ms.seed_notes == () and current_status != "imported":
                return
            autosave_sha = _ops.get_meta_tx(conn, _codecs.PRE_DRAFT_AUTOSAVE_SHA_KEY) or ""
            in_place_pre_draft = bool(autosave_sha and autosave_sha == latest_ms.ir_sha256)
            target_rev = latest_ms.revision if in_place_pre_draft else latest_ms.revision + 1
            cleared = _replace_dc(
                latest_ms, ir_sha256="", revision=target_rev, sections=(), seed_notes=()
            )
            _ops.write_manuscript_row_tx(conn, cleared, now, in_place=in_place_pre_draft)
            pruned_tx_ids = _ops.prune_stale_ir_state(conn, cleared.ir_sha256)
            _ops.set_meta_tx(conn, _codecs.WRITING_SHEET_STATUS_META_KEY, "pending")
            _ops.delete_meta_tx(conn, _codecs.PRE_DRAFT_AUTOSAVE_SHA_KEY)
            self._record_pre_draft_provenance_tx(
                conn,
                in_place=in_place_pre_draft,
                event_type="writing_sheet_status_updated",
                actor=actor,
                summary="Cleared draft Micro Writing Sheet notes",
                details={
                    "revision": cleared.revision,
                    "ir_sha256": cleared.ir_sha256,
                    "seed_note_count": 0,
                    "writing_sheet_status": "pending",
                },
                now=now,
                update_identity=True,
            )
        _ops.clear_pruned_fallbacks(pruned_tx_ids)

    def load_latest_manuscript(self) -> ManuscriptIR | None:
        with self._read_conn() as conn:
            return _ops.latest_manuscript_tx(conn) if conn is not None else None

    def load_manuscript_revision(self, revision: int) -> ManuscriptIR | None:
        _ops.require_non_negative_int(revision, "revision")
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute(
                "SELECT payload_json FROM manuscript_revisions WHERE revision = ?",
                (revision,),
            ).fetchone()
            return ManuscriptIR.from_dict(json.loads(row[0])) if row is not None else None

    def list_manuscript_revisions(
        self,
        *,
        tail_limit: int | None = None,
    ) -> list[tuple[int, str, str]]:
        if tail_limit is not None:
            _ops.require_non_negative_int(tail_limit, "tail_limit")
        with self._read_conn() as conn:
            if conn is None:
                return []
            if tail_limit is not None:
                if tail_limit == 0:
                    return []
                rows = conn.execute(
                    "SELECT revision, ir_sha256, created_at FROM manuscript_revisions "
                    "ORDER BY revision DESC LIMIT ?",
                    (tail_limit,),
                ).fetchall()
                rows.reverse()
            else:
                rows = conn.execute(
                    "SELECT revision, ir_sha256, created_at FROM manuscript_revisions "
                    "ORDER BY revision ASC"
                ).fetchall()
            return [(int(rev), str(sha), str(ts)) for rev, sha, ts in rows]
