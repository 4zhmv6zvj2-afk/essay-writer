"""Contract tests for Core-owned client form schemas under ``contracts/``."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import camp_cite
from camp_cite.coerce import mapping_to_source_card, source_card_to_mapping
from camp_cite.model import PartialDate, SourceCard, SourceType
from essay_writer.citations.camp_cite_adapter import source_mapping_to_card

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]
CAMP_CITE_SCHEMA_PATH = REPO / "contracts" / "camp-cite-schema.json"

ALLOWED_FIELD_KINDS = frozenset({"text", "list", "url"})
FORBIDDEN_INTERNAL_FIELDS = frozenset(
    {
        "source_id",
        "raw_source_type",
        "field_provenance",
        "extra",
        "retracted",
        "retraction_doi",
    }
)
EXPECTED_TOP_LEVEL_KEYS = frozenset(
    {
        "schemaVersion",
        "styles",
        "sourceTypeKey",
        "sourceTypes",
        "fields",
        "sourceTypeFields",
    }
)
EXPECTED_STYLES = ["harvard_ctr", "harvard_au", "apa7"]
EXPECTED_SOURCE_TYPES = [
    "journal_article",
    "book",
    "book_chapter",
    "report",
    "thesis",
    "webpage",
    "news_article",
    "preprint",
    "conference_paper",
    "dataset",
    "software",
    "social_media",
    "legislation",
    "case_law",
    "standard",
    "audiovisual",
    "other",
]
EXPECTED_LIST_FIELDS = frozenset({"authors", "editors", "translators", "descriptors"})
EXPECTED_URL_FIELDS = frozenset({"url"})
EXPECTED_TEXT_FIELDS = frozenset(
    {
        "year",
        "title",
        "container_title",
        "volume",
        "issue",
        "pages",
        "edition",
        "publisher",
        "publisher_place",
        "institution",
        "genre",
        "report_number",
        "conference_name",
        "conference_location",
        "version",
        "archive",
        "archive_id",
        "handle",
        "jurisdiction",
        "court",
        "legal_citation",
        "doi",
        "accessed_date",
    }
)


def _load_camp_cite_schema() -> tuple[str, dict[str, Any]]:
    if not CAMP_CITE_SCHEMA_PATH.is_file():
        raise FileNotFoundError(f"missing {CAMP_CITE_SCHEMA_PATH}")
    raw = CAMP_CITE_SCHEMA_PATH.read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("camp-cite-schema.json root must be a JSON object")
    return raw, data


def _validate_camp_cite_schema(contract: dict[str, Any], *, raw_text: str | None = None) -> None:
    serialized = raw_text if raw_text is not None else json.dumps(contract, ensure_ascii=False)
    if "\u00b7" in serialized:
        raise ValueError("contract must not contain literal U+00B7 middle dots")

    if set(contract.keys()) != EXPECTED_TOP_LEVEL_KEYS:
        raise ValueError(f"unexpected top-level keys: {sorted(contract.keys())}")

    schema_version = contract["schemaVersion"]
    if isinstance(schema_version, bool) or schema_version != 1:
        raise ValueError(f"schemaVersion must be 1, got {schema_version!r}")

    source_type_key = contract["sourceTypeKey"]
    if source_type_key != "source_type":
        raise ValueError(f"sourceTypeKey must be 'source_type', got {source_type_key!r}")

    styles = contract["styles"]
    if not isinstance(styles, list) or not all(isinstance(s, str) and s for s in styles):
        raise ValueError("styles must be a list of non-empty strings")
    if len(set(styles)) != len(styles):
        raise ValueError("styles must not contain duplicates")
    runtime_styles = {s.style_id for s in camp_cite.list_styles()}
    if set(styles) != runtime_styles:
        raise ValueError(f"styles mismatch runtime {sorted(runtime_styles)}: {styles}")

    source_types = contract["sourceTypes"]
    if not isinstance(source_types, list) or not all(
        isinstance(st, str) and st for st in source_types
    ):
        raise ValueError("sourceTypes must be a list of non-empty strings")
    if len(set(source_types)) != len(source_types):
        raise ValueError("sourceTypes must not contain duplicates")
    runtime_types = {t.value for t in SourceType}
    if set(source_types) != runtime_types:
        raise ValueError(f"sourceTypes mismatch runtime {sorted(runtime_types)}: {source_types}")

    fields = contract["fields"]
    if not isinstance(fields, dict) or not fields:
        raise ValueError("fields must be a non-empty object")
    if source_type_key in fields:
        raise ValueError("sourceTypeKey must not be repeated inside fields")
    forbidden_in_fields = set(fields.keys()) & FORBIDDEN_INTERNAL_FIELDS
    if forbidden_in_fields:
        raise ValueError(f"forbidden internal fields exported: {sorted(forbidden_in_fields)}")
    for field_key, spec in fields.items():
        if not isinstance(field_key, str) or not field_key:
            raise ValueError(f"invalid field key: {field_key!r}")
        if not isinstance(spec, dict) or set(spec.keys()) != {"kind"}:
            raise ValueError(
                f"field {field_key!r} must have exact key set {{'kind'}}, got {spec!r}"
            )
        if spec["kind"] not in ALLOWED_FIELD_KINDS:
            raise ValueError(f"field {field_key!r} has invalid kind {spec['kind']!r}")

    source_type_fields = contract["sourceTypeFields"]
    if not isinstance(source_type_fields, dict):
        raise ValueError("sourceTypeFields must be an object")
    if set(source_type_fields.keys()) != set(source_types):
        raise ValueError("sourceTypeFields keys must match sourceTypes exactly")

    used_fields: set[str] = set()
    for st, st_fields in source_type_fields.items():
        if not isinstance(st_fields, list) or not st_fields:
            raise ValueError(f"sourceTypeFields[{st!r}] must be a non-empty list")
        if len(set(st_fields)) != len(st_fields):
            raise ValueError(f"sourceTypeFields[{st!r}] contains duplicate field keys")
        for key in st_fields:
            if not isinstance(key, str) or key not in fields:
                raise ValueError(f"sourceTypeFields[{st!r}] references undeclared field {key!r}")
            if key in FORBIDDEN_INTERNAL_FIELDS or key == source_type_key:
                raise ValueError(f"sourceTypeFields[{st!r}] includes forbidden key {key!r}")
            used_fields.add(key)

    unused_fields = set(fields.keys()) - used_fields
    if unused_fields:
        raise ValueError(f"unused field keys in fields: {sorted(unused_fields)}")


def _sample_field_value(field_key: str, kind: str) -> Any:
    if kind == "list":
        if field_key == "descriptors":
            return ["v1"]
        return ["Doe, J."]
    if kind == "url":
        return "https://example.org/item"
    overrides = {
        "year": "2024",
        "accessed_date": "2024-05-01",
        "doi": "10.1000/example",
        "handle": "@example",
        "jurisdiction": "UK",
        "edition": "2nd",
        "volume": "12",
        "issue": "3",
        "pages": "10-20",
        "version": "1.0",
    }
    return overrides.get(field_key, f"Sample {field_key.replace('_', ' ')}")


def test_camp_cite_schema_contract_integrity_and_runtime_parity() -> None:
    raw, contract = _load_camp_cite_schema()
    _validate_camp_cite_schema(contract, raw_text=raw)

    assert contract["styles"] == EXPECTED_STYLES
    assert contract["sourceTypes"] == EXPECTED_SOURCE_TYPES
    assert set(contract["sourceTypes"]) == {t.value for t in SourceType}
    assert set(contract["styles"]) == {s.style_id for s in camp_cite.list_styles()}

    fields = contract["fields"]
    assert len(fields) == 28
    assert {k for k, v in fields.items() if v["kind"] == "list"} == EXPECTED_LIST_FIELDS
    assert {k for k, v in fields.items() if v["kind"] == "url"} == EXPECTED_URL_FIELDS
    assert {k for k, v in fields.items() if v["kind"] == "text"} == EXPECTED_TEXT_FIELDS

    assert "source_type" not in fields
    for forbidden in FORBIDDEN_INTERNAL_FIELDS:
        assert forbidden not in fields
        for st, st_fields in contract["sourceTypeFields"].items():
            assert forbidden not in st_fields, f"{st} exported forbidden field {forbidden}"


def test_camp_cite_schema_coercion_and_generation_end_to_end() -> None:
    _raw, contract = _load_camp_cite_schema()
    fields = contract["fields"]
    source_type_key = contract["sourceTypeKey"]

    sample_payloads: list[dict[str, Any]] = []
    for st in contract["sourceTypes"]:
        st_fields = contract["sourceTypeFields"][st]
        payload: dict[str, Any] = {source_type_key: st}
        for key in st_fields:
            payload[key] = _sample_field_value(key, fields[key]["kind"])
        sample_payloads.append(payload)

        card = mapping_to_source_card(payload)
        assert isinstance(card, SourceCard)
        assert card.source_type == SourceType(st)
        assert source_mapping_to_card(payload) == card

        for key in st_fields:
            if key == "year":
                assert card.published_date == PartialDate(year=2024, status="published", raw="2024")
            elif key == "accessed_date":
                assert card.accessed_date == PartialDate(
                    year=2024, month=5, day=1, raw="2024-05-01"
                )
            else:
                assert getattr(card, key), f"{st}.{key} did not populate SourceCard.{key}"

        expected_extra = {"legacy_year": "2024"} if "year" in payload else {}
        assert dict(card.extra) == expected_extra, f"{st} unexpected extra: {dict(card.extra)}"
        assert "extra" not in source_card_to_mapping(card), st

        no_year_payload = {k: v for k, v in payload.items() if k != "year"}
        assert dict(mapping_to_source_card(no_year_payload).extra) == {}, st

    for style_id in contract["styles"]:
        result = camp_cite.generate(sample_payloads, style_id=style_id)
        assert result.style_id == style_id
        assert len(result.entries) == len(contract["sourceTypes"])
        assert all(entry.text.strip() for entry in result.entries)


def _add_field_to_other(contract: dict[str, Any], key: str, kind: str = "text") -> None:
    contract["fields"][key] = {"kind": kind}
    contract["sourceTypeFields"]["other"].append(key)


@pytest.mark.parametrize(
    ("mutator", "raw_override"),
    [
        pytest.param(
            lambda c: (
                c["sourceTypes"].append("blog_post"),
                c["sourceTypeFields"].__setitem__("blog_post", ["title"]),
            ),
            None,
            id="unknown_source_type",
        ),
        pytest.param(
            lambda c: (
                c["sourceTypes"].remove("other"),
                c["sourceTypeFields"].pop("other"),
            ),
            None,
            id="missing_source_type",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "field_provenance"),
            None,
            id="forbidden_field_provenance",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "extra"),
            None,
            id="forbidden_extra",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "source_id"),
            None,
            id="forbidden_source_id",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "raw_source_type"),
            None,
            id="forbidden_raw_source_type",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "retracted"),
            None,
            id="forbidden_retracted",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "retraction_doi"),
            None,
            id="forbidden_retraction_doi",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "source_type"),
            None,
            id="duplicate_source_type_in_fields",
        ),
        pytest.param(
            lambda c: c["fields"].__setitem__("title", {"kind": "number"}),
            None,
            id="unknown_field_kind",
        ),
        pytest.param(
            lambda c: c["fields"].__setitem__("title", {"kind": "text", "wide": True}),
            None,
            id="ui_layout_flag_in_field_spec",
        ),
        pytest.param(
            lambda c: c["fields"].__setitem__("isbn", {"kind": "text"}),
            None,
            id="unused_field_key",
        ),
        pytest.param(
            lambda c: c["sourceTypeFields"]["other"].append("not_declared"),
            None,
            id="undeclared_field_in_source_type",
        ),
        pytest.param(
            lambda c: c["sourceTypeFields"]["other"].append("title"),
            None,
            id="duplicate_field_in_source_type",
        ),
        pytest.param(
            lambda c: c["styles"].append("chicago17"),
            None,
            id="unknown_style_id",
        ),
        pytest.param(
            lambda c: c.__setitem__("schemaVersion", 2),
            None,
            id="wrong_schema_version",
        ),
        pytest.param(
            lambda _c: None,
            '{"schemaVersion": 1, "note": "a\u00b7b"}',
            id="middle_dot_in_raw_json",
        ),
    ],
)
def test_camp_cite_schema_validator_rejects_mutations(
    mutator: Callable[[dict[str, Any]], Any],
    raw_override: str | None,
) -> None:
    _raw, base_contract = _load_camp_cite_schema()
    candidate = copy.deepcopy(base_contract)
    _validate_camp_cite_schema(candidate)
    mutator(candidate)
    with pytest.raises(ValueError, match=r".+"):
        _validate_camp_cite_schema(candidate, raw_text=raw_override)
