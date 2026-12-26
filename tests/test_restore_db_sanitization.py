"""Regression tests for restore_db_bytes sanitization and escaped SQLite LIKE matching."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from helpers import open_sequence

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    ManuscriptIR,
    RubricRow,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.domain.stylometry import compute_stylometric_profile
from essay_writer.store.sequence_codecs import (
    FORGED_IMPORT_META_KEYS,
    WRITING_SHEET_STATUS_META_KEY,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.store.sequence_db_recovery import (
    sanitize_imported_db_conn,
    validate_sqlite_schema,
)


def _configure_write(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA trusted_schema = OFF")
    conn.execute("PRAGMA journal_mode = DELETE")
    conn.execute("PRAGMA synchronous = FULL")
    conn.execute("PRAGMA foreign_keys = ON")


def _seed_full_essay_state(store: SequenceStore, seq_id: str) -> tuple[str, str]:
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="How do cordon tolls affect weekday peak traffic?",
        word_band=WordBand(min_words=40, max_words=2500, target_words=1500),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(("Module", "MOD1004AA"), ("Title", "Urban Congestion Pricing")),
        ),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow("Critical synthesis", 100.0, "Integrates empirical studies clearly."),
        ),
        gather_floor=1,
    )
    store.save_contract(contract)
    store.save_profile(
        compute_stylometric_profile(
            [
                "Urban transport policy shapes daily commuting patterns across metropolitan areas. "
                "When cordon charges are paired with reliable bus corridors, peak congestion eases."
            ]
        )
    )
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Cordon Toll Impacts",
                authors=("Smith, J.",),
                year="2023",
                doi="10.1000/test-s1",
                locator="sources/smith-2023.pdf",
                printed_pages=("12",),
                quotes=("Peak queues fell by 18 percent after cordon pricing.",),
                key_findings=("Peak queues fell after cordon pricing.",),
                journal="Urban Studies",
                volume="60",
                issue="1",
                pages="12-14",
            ),
        )
    )
    store.save_evidence(evidence)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Cordon tolls cut peak queues.",
            nodes=(
                ClaimNode(
                    claim_id="n1",
                    section_id="sec-1",
                    claim_text="Cordon tolls cut peak queues.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
            ),
        )
    )
    ms = ManuscriptIR(
        sequence_id=seq_id,
        revision=1,
        contract_sha256=contract.content_sha256(),
        evidence_sha256=evidence.content_sha256(),
        title="Urban Congestion Pricing",
        sections=(
            parse_section_markdown(
                "sec-1",
                "Introduction",
                "Peak queues fell after cordon pricing [@S1, p. 12].",
            ),
        ),
    )
    saved_ms = store.save_manuscript(ms)
    store.append_provenance("draft_saved", actor="student", summary="Initial draft saved")
    return saved_ms.ir_sha256, contract.content_sha256()


def test_restore_db_bytes_strips_forged_state_preserves_content_and_records_provenance(
    workspace: Path,
) -> None:
    seq_id = open_sequence()
    store = SequenceStore(seq_id)
    store.initialize()
    ir_sha, contract_sha = _seed_full_essay_state(store, seq_id)

    # Seed pending_tx, review_verdicts, every FORGED_IMPORT_META_KEYS entry,
    # a prefixed plan_approved_* key, and a non-forged plan_approvedX key + student meta.
    raw_conn = sqlite3.connect(str(store.db_path), timeout=5.0, isolation_level=None)
    try:
        _configure_write(raw_conn)
        raw_conn.execute(
            "INSERT INTO pending_tx (tx_id, action, base_ir_sha256, payload_json, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                "tx-forged-1",
                "approve_draft",
                ir_sha,
                json.dumps({"ok": True}),
                "2026-01-01T00:00:00+00:00",
            ),
        )
        raw_conn.execute(
            "INSERT INTO review_verdicts (ir_sha256, passed, payload_json, created_at) "
            "VALUES (?, ?, ?, ?)",
            (
                ir_sha,
                1,
                json.dumps({"ir_sha256": ir_sha, "passed": True}),
                "2026-01-01T00:00:00+00:00",
            ),
        )
        for key in FORGED_IMPORT_META_KEYS:
            raw_conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (key, "1" if key != WRITING_SHEET_STATUS_META_KEY else "skipped"),
            )
        raw_conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("plan_approved_legacy_hash", "forged"),
        )
        raw_conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("plan_approvedXcustom", "keep-me"),
        )
        raw_conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("student_note_marker", "preserved"),
        )
    finally:
        raw_conn.close()

    backup_bytes = store.read_db_bytes()
    assert backup_bytes is not None

    # Restore onto a separate clean writable store (an archived live DB refuses overwrites).
    target_store = SequenceStore(seq_id, db_path=workspace / "restore-target" / "sequence.db")
    target_store.initialize()
    target_store.restore_db_bytes(backup_bytes)
    store = target_store

    # Forged approvals, verdicts, pending_tx, and prefixed plan_approved_* are stripped.
    assert store.list_pending_tx() == []
    assert store.load_latest_review_verdict() is None
    assert store.load_passing_verdict_for(ir_sha) is None
    assert store.is_plan_approved() is False
    assert store.is_draft_approved_for_compile(ir_sha) is False
    assert store.get_writing_sheet_status() == "pending"
    for key in FORGED_IMPORT_META_KEYS:
        assert store.get_meta(key) is None, f"Expected forged meta key {key!r} to be stripped"
    assert store.get_meta("plan_approved_legacy_hash") is None

    # Unrelated meta keys (including underscore-lookalike plan_approvedXcustom) survive.
    assert store.get_meta("plan_approvedXcustom") == "keep-me"
    assert store.get_meta("student_note_marker") == "preserved"

    # Student content is preserved verbatim.
    restored_contract = store.load_contract()
    assert restored_contract is not None and restored_contract.content_sha256() == contract_sha
    assert store.load_evidence() is not None
    assert store.load_claim_graph() is not None
    assert store.load_profile() is not None
    restored_ms = store.load_latest_manuscript()
    assert restored_ms is not None and restored_ms.ir_sha256 == ir_sha

    # Prior provenance is preserved and a backup_restored event is appended.
    events = store.list_provenance_tail(20)
    event_types = [ev["event_type"] for ev in events]
    assert "draft_saved" in event_types
    assert event_types[-1] == "backup_restored"
    assert events[-1]["actor"] == "system"
    assert events[-1]["details"]["sanitized"] is True


@pytest.mark.parametrize(
    "dropped_tables",
    [
        ("pending_tx",),
        ("review_verdicts",),
        ("provenance_events",),
        ("meta",),
        ("pending_tx", "review_verdicts", "provenance_events", "meta"),
    ],
)
def test_restore_db_bytes_handles_older_schema_missing_optional_tables(
    workspace: Path,
    dropped_tables: tuple[str, ...],
) -> None:
    seq_id = open_sequence()
    store = SequenceStore(seq_id)
    store.initialize()
    store.set_meta("marker", "older-schema")

    # Build an older-schema backup DB missing one or more optional tables.
    older_path = workspace / f"older-{'-'.join(dropped_tables)}.db"
    src_bytes = store.read_db_bytes()
    assert src_bytes is not None
    older_path.write_bytes(src_bytes)
    raw_conn = sqlite3.connect(str(older_path), timeout=5.0, isolation_level=None)
    try:
        _configure_write(raw_conn)
        for tbl in dropped_tables:
            raw_conn.execute(f"DROP TABLE IF EXISTS {tbl}")
    finally:
        raw_conn.close()

    older_bytes = older_path.read_bytes()
    # Must succeed cleanly without raising OperationalError: no such table.
    store.restore_db_bytes(older_bytes)

    check_conn = sqlite3.connect(str(store.db_path), timeout=5.0, isolation_level=None)
    try:
        tables = {
            str(r[0])
            for r in check_conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        for tbl in dropped_tables:
            assert tbl not in tables
        if "meta" not in dropped_tables:
            row = check_conn.execute("SELECT value FROM meta WHERE key = 'marker'").fetchone()
            assert row == ("older-schema",)
        if "provenance_events" not in dropped_tables:
            ev = check_conn.execute(
                "SELECT event_type FROM provenance_events ORDER BY id DESC LIMIT 1"
            ).fetchone()
            assert ev == ("backup_restored",)
    finally:
        check_conn.close()


def test_sqlite_like_escape_skips_sqlite_sequence_but_rejects_sqliteXcustom(
    tmp_path: Path,
) -> None:
    # 1. Internal sqlite_sequence table (created by AUTOINCREMENT) is allowed/skipped.
    seq_db = tmp_path / "with_internal.db"
    conn = sqlite3.connect(str(seq_db), timeout=5.0, isolation_level=None)
    try:
        _configure_write(conn)
        conn.execute(
            "CREATE TABLE provenance_events (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "event_type TEXT NOT NULL, actor TEXT NOT NULL, summary TEXT NOT NULL, "
            "details_json TEXT NOT NULL, created_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO provenance_events (event_type, actor, summary, details_json, created_at) "
            "VALUES ('seed', 'system', 's', '{}', '2026-01-01T00:00:00+00:00')"
        )
        internal = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
        ).fetchall()
        assert internal == [("sqlite_sequence",)]
        validate_sqlite_schema(conn, db_error_cls=sqlite3.DatabaseError)
    finally:
        conn.close()

    # sanitize_imported_db_conn also accepts sqlite_sequence without error.
    sanitize_imported_db_conn(
        seq_db,
        "MOD1004AA-1",
        remapped=False,
        forged_meta_keys=FORGED_IMPORT_META_KEYS,
        sqlite_mod=sqlite3,
        configure_write=_configure_write,
    )

    # 2. A lookalike user table named sqliteXcustom must NOT be skipped as internal.
    custom_db = tmp_path / "with_lookalike.db"
    conn = sqlite3.connect(str(custom_db), timeout=5.0, isolation_level=None)
    try:
        _configure_write(conn)
        conn.execute("CREATE TABLE sqliteXcustom (id INTEGER PRIMARY KEY, val TEXT)")
        with pytest.raises(sqlite3.DatabaseError, match="sqliteXcustom"):
            validate_sqlite_schema(conn, db_error_cls=sqlite3.DatabaseError)
    finally:
        conn.close()

    with pytest.raises(ValueError, match="sqliteXcustom"):
        sanitize_imported_db_conn(
            custom_db,
            "MOD1004AA-1",
            remapped=False,
            forged_meta_keys=FORGED_IMPORT_META_KEYS,
            sqlite_mod=sqlite3,
            configure_write=_configure_write,
        )


def test_sanitize_imported_db_conn_escapes_plan_approved_underscore(tmp_path: Path) -> None:
    db_path = tmp_path / "import_meta.db"
    conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    try:
        _configure_write(conn)
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [
                ("plan_approved_old", "drop-me"),
                ("plan_approvedXkeep", "keep-me"),
            ],
        )
    finally:
        conn.close()

    sanitize_imported_db_conn(
        db_path,
        "MOD1004AA-1",
        remapped=False,
        forged_meta_keys=FORGED_IMPORT_META_KEYS,
        sqlite_mod=sqlite3,
        configure_write=_configure_write,
    )

    conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    try:
        rows = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    finally:
        conn.close()
    assert "plan_approved_old" not in rows
    assert rows["plan_approvedXkeep"] == "keep-me"
