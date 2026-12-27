"""Direct unit tests for pure helpers and constants in ``store.sequence_codecs``."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from helpers import setup_workspace

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceSpanRef,
    RubricRow,
    WordBand,
)
from essay_writer.store import sequence_codecs, sequence_db
from essay_writer.store.sequence_codecs import (
    COMPILED_DELIVERABLES_META_KEY,
    COMPILED_IR_META_KEY,
    DRAFT_APPROVED_META_KEY,
    FORGED_IMPORT_META_KEYS,
    MAX_TUTOR_AUTHOR_CHARS,
    MAX_TUTOR_COMMENT_CHARS,
    MAX_TUTOR_COMMENTS,
    MAX_TUTOR_DATE_CHARS,
    MAX_TUTOR_EXCERPT_CHARS,
    MAX_TUTOR_HEADING_CHARS,
    PLAN_APPROVED_META_KEY,
    PRE_DRAFT_AUTOSAVE_SHA_KEY,
    SCHEMA_SQL,
    VERSION_ARCHIVED_AT_META_KEY,
    VERSION_ARCHIVED_IR_META_KEY,
    VERSION_ARCHIVED_META_KEY,
    VERSION_ARCHIVED_REASON_META_KEY,
    WORD_COUNT_ACK_META_KEY,
    WRITING_SHEET_STATUS_META_KEY,
    ArchivedSequenceError,
    ManuscriptHashMismatchError,
    compute_plan_sha256,
    empty_gate_blocker_summary,
    normalize_tutor_comments,
    safe_json_loads,
    sequence_db_path,
    summarize_gate_blocker_rows,
    utc_now_iso,
)
from essay_writer.store.sequence_db_recovery import SEQUENCE_DB_NAME
from essay_writer.workspace.paths import work_dir


def _sample_contract(*, question: str = "Does pricing reduce traffic?") -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question=question,
        word_band=WordBand(min_words=100, max_words=500, target_words=300),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(("Module", "URB7010"), ("Title", "Pricing")),
        ),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(
                criterion="Analysis",
                weight_percent=100.0,
                top_band_description="Strong synthesis.",
            ),
        ),
        gather_floor=2,
    )


def _sample_claim_graph(*, thesis: str = "Pricing cuts peak traffic.") -> ClaimGraph:
    return ClaimGraph(
        thesis_or_purpose=thesis,
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Charges lower inner-zone flow.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
        ),
    )


def test_exception_hierarchy_and_default_code() -> None:
    assert issubclass(ManuscriptHashMismatchError, ValueError)
    assert issubclass(ArchivedSequenceError, ValueError)
    err = ArchivedSequenceError("sealed")
    assert str(err) == "sealed"
    assert err.code == "version-archived-readonly"
    custom = ArchivedSequenceError("locked", code="custom-code")
    assert custom.code == "custom-code"


def test_utc_now_iso_is_utc_without_microseconds() -> None:
    stamp = utc_now_iso()
    parsed = datetime.fromisoformat(stamp)
    assert parsed.utcoffset() is not None
    assert parsed.utcoffset().total_seconds() == 0
    assert parsed.microsecond == 0


def test_empty_gate_blocker_summary_returns_fresh_dicts() -> None:
    first = empty_gate_blocker_summary()
    second = empty_gate_blocker_summary()
    assert first == {
        "blocked_commits": 0,
        "total_blockers": 0,
        "by_code": {},
        "latest_revision_codes": [],
    }
    first["by_code"]["x"] = 1
    first["latest_revision_codes"].append("x")
    assert second["by_code"] == {}
    assert second["latest_revision_codes"] == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('{"a": 1, "b": "ok"}', {"a": 1, "b": "ok"}),
        ("[1, 2]", [1, 2]),
        ('"scalar"', "scalar"),
        ("42", 42),
        ("{bad json", {}),
        ("", {}),
        (None, {}),
        (123, {}),
        (b'{"a": 1}', {}),
    ],
)
def test_safe_json_loads(raw: object, expected: object) -> None:
    assert safe_json_loads(raw) == expected


def test_summarize_gate_blocker_rows_empty() -> None:
    assert summarize_gate_blocker_rows([], latest_revision=3) == empty_gate_blocker_summary()


def test_summarize_gate_blocker_rows_counts_sorting_and_latest_revision() -> None:
    rows = [
        json.dumps(
            {
                "revision": 1,
                "blocker_code_counts": {
                    " z-code ": 2,
                    "a-code": 1,
                    "": 5,
                    "bool-val": True,
                    "neg-val": -1,
                    "zero-val": 0,
                    "str-val": "2",
                },
            }
        ),
        {
            "revision": 2,
            "blocker_code_counts": {"a-code": 3, "m-code": 1},
            "blocker_codes": ["m-code", "m-code", " ", "a-code", 7],
        },
        json.dumps({"revision": True, "blocker_count": 4}),
        json.dumps({"revision": 3, "blocker_code_counts": {}, "blocker_count": 2}),
        json.dumps({"revision": 4, "blocker_count": False}),
        "not-json",
        json.dumps([1, 2, 3]),
        12345,
    ]
    summary = summarize_gate_blocker_rows(rows, latest_revision=2)
    assert summary["blocked_commits"] == 8
    assert summary["total_blockers"] == 13
    assert list(summary["by_code"].items()) == [("a-code", 4), ("m-code", 1), ("z-code", 2)]
    assert summary["latest_revision_codes"] == ["m-code", "a-code"]


def test_summarize_gate_blocker_rows_latest_revision_falls_back_to_counts_keys() -> None:
    rows = [{"revision": 5, "blocker_code_counts": {"b": 1, "a": 2}}]
    summary = summarize_gate_blocker_rows(rows, latest_revision=5)
    assert summary["latest_revision_codes"] == ["b", "a"]


def test_summarize_gate_blocker_rows_ignores_latest_when_none() -> None:
    rows = [{"revision": 1, "blocker_code_counts": {"b": 1}, "blocker_codes": ["b"]}]
    assert summarize_gate_blocker_rows(rows, latest_revision=None)["latest_revision_codes"] == []


def test_normalize_tutor_comments_validation_and_truncation() -> None:
    with pytest.raises(TypeError):
        normalize_tutor_comments("not-a-list")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        normalize_tutor_comments(b"bytes")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        normalize_tutor_comments(["bad-entry"])  # type: ignore[list-item]

    normalized = normalize_tutor_comments(
        [
            {"comment_text": "   "},
            {
                "comment_id": "  ",
                "author": "   ",
                "date": "   ",
                "comment_text": "x" * (MAX_TUTOR_COMMENT_CHARS + 50),
                "quoted_excerpt": "q" * (MAX_TUTOR_EXCERPT_CHARS + 20),
                "section_heading": "h" * (MAX_TUTOR_HEADING_CHARS + 20),
            },
            {
                "comment_id": "c" * 100,
                "author": "a" * (MAX_TUTOR_AUTHOR_CHARS + 10),
                "date": "d" * (MAX_TUTOR_DATE_CHARS + 10),
                "comment_text": "Tighten claim.",
                "quoted_excerpt": "Some quote",
                "section_heading": "Intro",
                "resolved": 1,
            },
        ]
    )
    assert len(normalized) == 2
    assert normalized[0] == {
        "comment_id": "tutor-comment-1",
        "author": "Tutor",
        "date": None,
        "comment_text": "x" * MAX_TUTOR_COMMENT_CHARS,
        "quoted_excerpt": "q" * MAX_TUTOR_EXCERPT_CHARS,
        "section_heading": "h" * MAX_TUTOR_HEADING_CHARS,
        "resolved": False,
    }
    assert normalized[1]["comment_id"] == "c" * 64
    assert normalized[1]["author"] == "a" * MAX_TUTOR_AUTHOR_CHARS
    assert normalized[1]["date"] == "d" * MAX_TUTOR_DATE_CHARS
    assert normalized[1]["resolved"] is True


def test_normalize_tutor_comments_caps_count() -> None:
    entries = [{"comment_text": f"Note {i}"} for i in range(MAX_TUTOR_COMMENTS + 25)]
    normalized = normalize_tutor_comments(entries)
    assert len(normalized) == MAX_TUTOR_COMMENTS
    assert normalized[0]["comment_id"] == "tutor-comment-1"
    assert normalized[-1]["comment_id"] == f"tutor-comment-{MAX_TUTOR_COMMENTS}"


def test_normalize_tutor_comments_strips_control_and_bidi_chars() -> None:
    import ast

    controls = "".join(chr(c) for c in range(0x00, 0x20) if c not in (0x09, 0x0A, 0x0D))
    bidi = "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\U000e0041"
    unsafe = controls + "\x7f\x85" + bidi

    normalized = normalize_tutor_comments(
        [
            {"comment_text": f"{unsafe} \t\r\n  "},
            {
                "comment_id": f"id{unsafe}\t\r\n1",
                "author": f"Dr.{unsafe}\t\nSmith",
                "date": f"2026-03-14{unsafe}\r\n",
                "comment_text": ("\u202e" * 500) + f"Clarify{unsafe}\t claim.\r\n\r\nSecond line.",
                "quoted_excerpt": f"Some{unsafe}\t\r\nquote",
                "section_heading": f"Intro{unsafe}\t\nSection",
            },
        ]
    )
    assert len(normalized) == 1
    entry = normalized[0]
    assert entry == {
        "comment_id": "id 1",
        "author": "Dr. Smith",
        "date": "2026-03-14",
        "comment_text": "Clarify claim.\nSecond line.",
        "quoted_excerpt": "Some quote",
        "section_heading": "Intro Section",
        "resolved": False,
    }
    for ch in unsafe + "\t\r":
        for value in entry.values():
            if isinstance(value, str):
                assert ch not in value

    codec_ast = ast.parse(Path(sequence_codecs.__file__).read_text(encoding="utf-8"))
    imported_names = {
        alias.name
        for node in ast.walk(codec_ast)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {node.module or "" for node in ast.walk(codec_ast) if isinstance(node, ast.ImportFrom)}
    assert "sqlite3" not in imported_names


def test_compute_plan_sha256_is_deterministic_and_sensitive() -> None:
    c1 = _sample_contract(question="Q1?")
    c2 = _sample_contract(question="Q2?")
    g1 = _sample_claim_graph(thesis="T1.")
    g2 = _sample_claim_graph(thesis="T2.")
    digest = compute_plan_sha256(c1, g1)
    assert len(digest) == 64
    assert digest == compute_plan_sha256(c1, g1)
    assert digest != compute_plan_sha256(c2, g1)
    assert digest != compute_plan_sha256(c1, g2)


def test_sequence_db_path_matches_work_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    setup_workspace(tmp_path, monkeypatch)
    assert sequence_db_path("URB7010-1") == work_dir("URB7010-1") / SEQUENCE_DB_NAME


def test_schema_sql_and_forged_meta_keys_constants() -> None:
    assert isinstance(SCHEMA_SQL, tuple)
    assert len(SCHEMA_SQL) == 10
    assert FORGED_IMPORT_META_KEYS == (
        DRAFT_APPROVED_META_KEY,
        PLAN_APPROVED_META_KEY,
        WORD_COUNT_ACK_META_KEY,
        "word_count_acknowledged",
        COMPILED_IR_META_KEY,
        COMPILED_DELIVERABLES_META_KEY,
        VERSION_ARCHIVED_META_KEY,
        VERSION_ARCHIVED_AT_META_KEY,
        VERSION_ARCHIVED_IR_META_KEY,
        VERSION_ARCHIVED_REASON_META_KEY,
        PRE_DRAFT_AUTOSAVE_SHA_KEY,
        WRITING_SHEET_STATUS_META_KEY,
    )


def test_sequence_db_reexport_identity() -> None:
    assert sequence_db.ManuscriptHashMismatchError is ManuscriptHashMismatchError
    assert sequence_db.ArchivedSequenceError is ArchivedSequenceError
    assert sequence_db.sequence_db_path is sequence_db_path
    assert sequence_db._utc_now_iso is sequence_codecs.utc_now_iso
    assert sequence_db._empty_gate_blocker_summary is sequence_codecs.empty_gate_blocker_summary
    assert sequence_db._safe_json_loads is sequence_codecs.safe_json_loads
    assert sequence_db._summarize_gate_blocker_rows is sequence_codecs.summarize_gate_blocker_rows
    assert sequence_db._normalize_tutor_comments is sequence_codecs.normalize_tutor_comments
    assert sequence_db._compute_plan_sha256 is sequence_codecs.compute_plan_sha256
    assert sequence_db._SCHEMA_SQL is sequence_codecs.SCHEMA_SQL
    assert sequence_db._FORGED_IMPORT_META_KEYS is sequence_codecs.FORGED_IMPORT_META_KEYS
    assert sequence_db._PLAN_APPROVED_META_KEY is PLAN_APPROVED_META_KEY
    assert sequence_db._PRE_DRAFT_AUTOSAVE_SHA_KEY is PRE_DRAFT_AUTOSAVE_SHA_KEY
    assert sequence_db._DRAFT_APPROVED_META_KEY is DRAFT_APPROVED_META_KEY
    assert sequence_db._COMPILED_IR_META_KEY is COMPILED_IR_META_KEY
    assert sequence_db._COMPILED_DELIVERABLES_META_KEY is COMPILED_DELIVERABLES_META_KEY
    assert sequence_db._WORD_COUNT_ACK_META_KEY is WORD_COUNT_ACK_META_KEY
    assert sequence_db._VERSION_ARCHIVED_META_KEY is VERSION_ARCHIVED_META_KEY
    assert sequence_db._VERSION_ARCHIVED_AT_META_KEY is VERSION_ARCHIVED_AT_META_KEY
    assert sequence_db._VERSION_ARCHIVED_IR_META_KEY is VERSION_ARCHIVED_IR_META_KEY
