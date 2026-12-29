"""Direct unit tests for pure domain IR primitives and domain.ir re-export identity."""

from __future__ import annotations

import math
from types import MappingProxyType

import pytest

from essay_writer.domain import ir
from essay_writer.domain import ir_primitives as prim


def test_reexport_identity_on_domain_ir() -> None:
    """Every public primitive re-exported by domain.ir is the exact same object."""
    shared_names = (
        "SCHEMA_VERSION",
        "Genre",
        "ReferencingStyle",
        "VoiceMode",
        "RhetoricalMove",
        "SeedKind",
        "SentenceOrigin",
        "VisualKind",
        "ChartType",
        "RevisionActor",
        "GateSeverity",
        "GateGroup",
        "TicketStatus",
        "DEFAULT_REFERENCING_STYLE",
        "SOURCE_ID_RE",
        "MAX_CHARTS_PER_DOC",
        "MAX_CHART_SERIES",
        "MAX_CHART_ROWS",
        "MAX_CHART_TEXT_CHARS",
        "parse_chart_numeric_cell",
        "canonical_json",
        "content_sha256",
        "is_valid_source_id",
        "normalize_referencing_style",
        "normalize_title_casing",
        "TitleCasing",
        "VALID_TITLE_CASINGS",
        "DEFAULT_TITLE_CASING",
        "WordBand",
    )
    for name in shared_names:
        assert getattr(ir, name) is getattr(prim, name), name


def test_valid_enum_sets_match_literal_aliases() -> None:
    assert prim.VALID_GENRES == frozenset({"essay", "report", "reflective_diary"})
    assert prim.VALID_REFERENCING_STYLES == frozenset({"harvard_ctr", "apa7", "harvard_au"})
    assert prim.VALID_VOICE_MODES == frozenset(
        {"student_samples", "writing_sheet", "combined", "esl_plain", "standard"}
    )
    assert prim.VALID_RHETORICAL_MOVES == frozenset(
        {"argument", "counter_evidence", "method_critique", "case_analysis", "synthesis"}
    )
    assert prim.EVIDENCE_REQUIRED_MOVES < prim.VALID_RHETORICAL_MOVES
    assert "case_analysis" not in prim.EVIDENCE_REQUIRED_MOVES
    assert prim.VALID_SEED_KINDS == frozenset({"bullet", "rough_sentence", "complete_sentence"})
    assert prim.VALID_SENTENCE_ORIGINS == frozenset(
        {"student_complete", "student_repaired", "student_expanded", "quote", "assistant"}
    )
    assert prim.VALID_VISUAL_KINDS == frozenset({"table", "figure"})
    assert prim.VALID_CHART_TYPES == frozenset({"", "bar", "column", "line"})
    assert prim.VALID_ACTORS == frozenset({"student", "assistant", "system"})
    assert prim.VALID_SEVERITIES == frozenset({"blocker", "advisory"})
    assert prim.VALID_GATE_GROUPS == frozenset(
        {"citation", "contract", "preservation", "stylometry", "claim_graph"}
    )
    assert prim.VALID_TICKET_STATUSES == frozenset(
        {"open", "resolved", "accepted_as_is", "dismissed"}
    )


def test_canonical_json_and_content_sha256_are_deterministic() -> None:
    nested = MappingProxyType({"b": (1, 2), "a": {"z": True, "y": "café"}})
    out = prim.canonical_json(nested)
    assert out == '{"a":{"y":"café","z":true},"b":[1,2]}'
    assert out == prim.canonical_json({"a": {"y": "café", "z": True}, "b": [1, 2]})
    digest = prim.content_sha256(nested)
    assert prim.SHA256_RE.fullmatch(digest)
    assert digest == prim.content_sha256({"b": [1, 2], "a": {"z": True, "y": "café"}})

    with pytest.raises(ValueError, match="finite"):
        prim.freeze_json_value({"x": math.inf}, "payload")
    with pytest.raises(TypeError, match="keys must be str"):
        prim.freeze_json_value({1: "a"}, "payload")
    with pytest.raises(TypeError, match="non-JSON-serializable"):
        prim.freeze_json_value(object(), "payload")
    frozen = prim.freeze_json_value({"k": [1, {"m": "v"}]}, "payload")
    assert isinstance(frozen, MappingProxyType)
    assert frozen["k"] == (1, MappingProxyType({"m": "v"}))
    assert prim.unwrap_json(frozen) == {"k": [1, {"m": "v"}]}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("42", 42.0),
        ("1,234.5", 1234.5),
        (".75", 0.75),
        ("−12.5", -12.5),
        ("$1,000", 1000.0),
        ("£-45.2", -45.2),
        ("+€99", 99.0),
        ("12.5%", 12.5),
        ("-0.5 %", -0.5),
    ],
)
def test_parse_chart_numeric_cell_accepts_valid_inputs(raw: str, expected: float) -> None:
    assert prim.parse_chart_numeric_cell(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "N/A",
        "$10%",
        "12,34",
        "+",
        "$",
        "$+",
        "%",
        "1" * 65,
        "1e9999",
    ],
)
def test_parse_chart_numeric_cell_rejects_invalid_inputs(raw: str) -> None:
    assert prim.parse_chart_numeric_cell(raw) is None


def test_parse_chart_numeric_cell_rejects_non_str() -> None:
    assert prim.parse_chart_numeric_cell(42) is None  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("harvard", "harvard_ctr"),
        ("Cite Them Right (Harvard)", "harvard_ctr"),
        ("Australian Harvard", "harvard_au"),
        ("UNSW Harvard", "harvard_au"),
        ("APA 7th edition", "apa7"),
        ("apa-7", "apa7"),
    ],
)
def test_normalize_referencing_style_aliases(raw: str, expected: str) -> None:
    assert prim.normalize_referencing_style(raw) == expected


def test_normalize_referencing_style_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="referencing_style must be one of"):
        prim.normalize_referencing_style("chicago_17")
    with pytest.raises(TypeError, match="must be str"):
        prim.normalize_referencing_style(123)


def test_is_valid_source_id_and_primitive_validators() -> None:
    assert prim.is_valid_source_id("S1") is True
    assert prim.is_valid_source_id("S42") is True
    assert prim.is_valid_source_id("S0") is False
    assert prim.is_valid_source_id("s1") is False

    assert prim.require_str("ok", "field") == "ok"
    assert prim.require_str("", "field", allow_empty=True) == ""
    with pytest.raises(ValueError, match="non-empty"):
        prim.require_str("   ", "field")
    with pytest.raises(TypeError, match="must be str"):
        prim.require_str(1, "field")

    assert prim.require_optional_str(None, "opt") is None
    assert prim.require_optional_str("x", "opt") == "x"

    assert prim.require_bool(True, "flag") is True
    with pytest.raises(TypeError, match="must be bool"):
        prim.require_bool(1, "flag")

    assert prim.require_int(3, "n", min_value=1) == 3
    with pytest.raises(TypeError, match="must be int"):
        prim.require_int(True, "n")
    with pytest.raises(ValueError, match=">= 5"):
        prim.require_int(3, "n", min_value=5)

    assert prim.require_float(2, "f", min_value=0.0, max_value=3.0) == 2.0
    with pytest.raises(TypeError, match="must be float"):
        prim.require_float(False, "f")
    with pytest.raises(ValueError, match="finite"):
        prim.require_float(math.nan, "f")
    with pytest.raises(ValueError, match=r">= 1\.0"):
        prim.require_float(0.5, "f", min_value=1.0)
    with pytest.raises(ValueError, match=r"<= 1\.0"):
        prim.require_float(1.5, "f", max_value=1.0)

    assert prim.require_enum("essay", prim.VALID_GENRES, "genre") == "essay"
    with pytest.raises(ValueError, match="genre must be one of"):
        prim.require_enum("novel", prim.VALID_GENRES, "genre")

    assert prim.require_source_id("S3") == "S3"
    with pytest.raises(ValueError, match="source_id must match"):
        prim.require_source_id("S0")

    assert prim.require_sequence(["a"], "items") == ["a"]
    with pytest.raises(TypeError, match="items must be a sequence"):
        prim.require_sequence("abc", "items")

    assert prim.require_str_tuple(["a", "b"], "items") == ("a", "b")
    with pytest.raises(TypeError, match="sequence of str"):
        prim.require_str_tuple("ab", "items")

    assert prim.require_typed_tuple([1, 2], int, "nums") == (1, 2)
    with pytest.raises(TypeError, match="nums\\[1\\] must be int"):
        prim.require_typed_tuple([1, "x"], int, "nums")
    with pytest.raises(TypeError, match="sequence of int"):
        prim.require_typed_tuple("12", int, "nums")

    mapping = prim.require_mapping({"a": 1}, "Model")
    assert prim.require_key(mapping, "a", "Model") == 1
    with pytest.raises(TypeError, match="must be a mapping"):
        prim.require_mapping([], "Model")
    with pytest.raises(ValueError, match="missing required field 'b'"):
        prim.require_key(mapping, "b", "Model")


def test_word_band_round_trip_and_validation() -> None:
    wb = prim.WordBand(min_words=900, max_words=1100, target_words=1000)
    data = wb.to_dict()
    assert prim.WordBand.from_dict(data) == wb
    assert wb.canonical_json() == prim.canonical_json(data)
    assert wb.content_sha256() == prim.content_sha256(data)

    with pytest.raises(ValueError, match="min_words <= target_words <= max_words"):
        prim.WordBand(min_words=1200, max_words=1100, target_words=1000)
    with pytest.raises(TypeError, match="WordBand must be a mapping"):
        prim.WordBand.from_dict("bad")  # type: ignore[arg-type]


def test_normalize_field_values_mapping_sequence_and_errors() -> None:
    assert prim.normalize_field_values(None) == ()
    assert prim.normalize_field_values({"b": "2", "a": ""}) == (("a", ""), ("b", "2"))
    assert prim.normalize_field_values([("z", "9"), ("a", "1")]) == (("a", "1"), ("z", "9"))
    with pytest.raises(TypeError, match="mapping or sequence"):
        prim.normalize_field_values("a=1")
    with pytest.raises(TypeError, match="pair of strings"):
        prim.normalize_field_values([("only_one",)])


def test_title_casing_normalization_and_evidence_record_hash_preservation() -> None:
    assert prim.DEFAULT_TITLE_CASING == "raw"
    assert prim.VALID_TITLE_CASINGS == frozenset({"raw", "sentence", "title"})
    assert prim.normalize_title_casing(None) == "raw"
    assert prim.normalize_title_casing("") == "raw"
    assert prim.normalize_title_casing("   ") == "raw"
    assert prim.normalize_title_casing("raw") == "raw"
    assert prim.normalize_title_casing(" sentence ") == "sentence"
    assert prim.normalize_title_casing("title") == "title"
    with pytest.raises(ValueError, match="title_casing"):
        prim.normalize_title_casing("upper")
    with pytest.raises(TypeError, match="title_casing"):
        prim.normalize_title_casing(123)

    legacy_dict = {
        "source_id": "S1",
        "title": "The African Union and Climate Policy",
        "authors": ["Smith, J."],
        "year": "2024",
        "doi": None,
        "locator": "",
        "printed_pages": [],
        "quotes": [],
        "key_findings": [],
        "retracted": False,
        "file_sha256": "",
        "journal": "African Affairs",
        "volume": None,
        "issue": None,
        "pages": None,
        "publisher": None,
        "place": None,
        "edition": None,
        "url": None,
        "accessed": None,
        "source_type": "journal_article",
    }
    legacy_hash = prim.content_sha256({"records": [legacy_dict]})
    legacy_catalog = ir.EvidenceCatalog.from_dict(
        {"records": [legacy_dict], "catalog_sha256": legacy_hash}
    )
    rec = legacy_catalog.by_id("S1")
    assert rec.title_casing == "raw"
    assert "title_casing" not in rec.to_dict()
    assert legacy_catalog.catalog_sha256 == legacy_hash

    blank_rec = ir.EvidenceRecord.from_dict({**legacy_dict, "title_casing": "   "})
    assert blank_rec.title_casing == "raw"
    assert "title_casing" not in blank_rec.to_dict()

    none_rec = ir.EvidenceRecord.from_dict({**legacy_dict, "title_casing": None})
    assert none_rec.title_casing == "raw"

    sentence_rec = ir.EvidenceRecord.from_dict({**legacy_dict, "title_casing": "sentence"})
    assert sentence_rec.title_casing == "sentence"
    assert sentence_rec.to_dict()["title_casing"] == "sentence"
    sentence_catalog = ir.EvidenceCatalog(records=(sentence_rec,))
    assert sentence_catalog.catalog_sha256 != legacy_hash
    assert (
        ir.EvidenceCatalog.from_dict(sentence_catalog.to_dict()).by_id("S1").title_casing
        == "sentence"
    )

    title_rec = ir.EvidenceRecord.from_dict({**legacy_dict, "title_casing": "title"})
    assert title_rec.to_dict()["title_casing"] == "title"

    with pytest.raises(ValueError, match="title_casing"):
        ir.EvidenceRecord.from_dict({**legacy_dict, "title_casing": "upper"})
