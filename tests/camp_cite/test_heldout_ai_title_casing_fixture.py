"""Schema and case-only integrity checks for the frozen AI title-casing fixture."""

from __future__ import annotations

import json
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "heldout_ai_title_casing_v1.json"

EXPECTED_CATEGORIES = frozenset(
    {
        "named_organizations",
        "ambiguous_proper_nouns",
        "clean_lowercase_controls",
        "prior_silent_miss_patterns",
        "non_ascii_and_validator_guards",
    }
)

REQUIRED_STRING_FIELDS = (
    "id",
    "category",
    "discipline",
    "raw_title",
    "expected_sentence_case",
    "expected_sentence_case_ctr",
    "rationale",
)

REQUIRED_BOOL_FIELDS = (
    "requires_change_apa7",
    "requires_change_ctr",
    "length_preserving",
    "after_colon_differs",
    "silent_miss_target",
)


def _load_fixture() -> dict[str, Any]:
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _assert_one_to_one_case_only(raw_title: str, expected: str, entry_id: str) -> None:
    assert len(raw_title) == len(expected), (
        f"{entry_id}: length mismatch raw={len(raw_title)} expected={len(expected)}"
    )
    for idx, (raw_ch, exp_ch) in enumerate(zip(raw_title, expected, strict=True)):
        if raw_ch == exp_ch:
            continue
        assert raw_ch.isalpha() and exp_ch.isalpha(), (
            f"{entry_id}[{idx}]: non-letter change {raw_ch!r} -> {exp_ch!r}"
        )
        assert len(raw_ch.lower()) == 1 and len(raw_ch.upper()) == 1, (
            f"{entry_id}[{idx}]: source char {raw_ch!r} lacks 1-to-1 case mapping"
        )
        assert len(exp_ch.lower()) == 1 and len(exp_ch.upper()) == 1, (
            f"{entry_id}[{idx}]: target char {exp_ch!r} lacks 1-to-1 case mapping"
        )
        assert raw_ch.lower() == exp_ch or raw_ch.upper() == exp_ch, (
            f"{entry_id}[{idx}]: not a case-only edit {raw_ch!r} -> {exp_ch!r}"
        )
        assert raw_ch.casefold() == exp_ch.casefold(), (
            f"{entry_id}[{idx}]: casefold mismatch {raw_ch!r} -> {exp_ch!r}"
        )


def test_fixture_structure_and_balanced_categories() -> None:
    fixture = _load_fixture()
    assert fixture["schema_version"] == 1
    titles = fixture["titles"]
    assert isinstance(titles, list)
    assert len(titles) == 60

    ids = [entry["id"] for entry in titles]
    assert len(set(ids)) == 60

    counts = Counter(entry["category"] for entry in titles)
    assert set(counts) == EXPECTED_CATEGORIES
    assert all(count == 12 for count in counts.values()), dict(counts)


def test_fixture_entries_preserve_fields_flags_and_case_only_equivalence() -> None:
    titles = _load_fixture()["titles"]
    assert titles
    for entry in titles:
        entry_id = entry["id"]
        for field in REQUIRED_STRING_FIELDS:
            value = entry[field]
            assert isinstance(value, str) and value.strip(), f"{entry_id}: bad {field}"
            assert unicodedata.is_normalized("NFC", value), f"{entry_id}: {field} not NFC"
        for field in REQUIRED_BOOL_FIELDS:
            assert isinstance(entry[field], bool), f"{entry_id}: {field} not bool"

        raw = entry["raw_title"]
        apa7 = entry["expected_sentence_case"]
        ctr = entry["expected_sentence_case_ctr"]

        assert entry["length_preserving"] is True, f"{entry_id}: length_preserving must be true"
        _assert_one_to_one_case_only(raw, apa7, f"{entry_id}:apa7")
        _assert_one_to_one_case_only(raw, ctr, f"{entry_id}:ctr")

        assert entry["requires_change_apa7"] is (raw != apa7), f"{entry_id}: requires_change_apa7"
        assert entry["requires_change_ctr"] is (raw != ctr), f"{entry_id}: requires_change_ctr"
        assert entry["after_colon_differs"] is (apa7 != ctr), f"{entry_id}: after_colon_differs"


def test_required_ambiguous_cases_controls_and_unicode_guards() -> None:
    titles = _load_fixture()["titles"]
    by_category: dict[str, list[dict[str, Any]]] = {cat: [] for cat in EXPECTED_CATEGORIES}
    for entry in titles:
        by_category[entry["category"]].append(entry)

    controls = by_category["clean_lowercase_controls"]
    for entry in controls:
        assert entry["requires_change_apa7"] is False, entry["id"]
        assert entry["requires_change_ctr"] is False, entry["id"]
        assert entry["after_colon_differs"] is False, entry["id"]
        assert entry["silent_miss_target"] is False, entry["id"]
        assert entry["raw_title"] == entry["expected_sentence_case"]
        assert entry["raw_title"] == entry["expected_sentence_case_ctr"]

    ambiguous = by_category["ambiguous_proper_nouns"]
    for phrase in ("North and the West", "Bell and Young"):
        matches = [
            entry
            for entry in ambiguous
            if phrase in entry["raw_title"]
            and phrase in entry["expected_sentence_case"]
            and phrase in entry["expected_sentence_case_ctr"]
        ]
        assert len(matches) == 1, f"expected 1 ambiguous entry for {phrase!r}, got {len(matches)}"
        assert matches[0]["silent_miss_target"] is True

    assert any(entry["silent_miss_target"] is True for entry in ambiguous)
    assert any(entry["silent_miss_target"] is False for entry in ambiguous)

    unicode_entries = by_category["non_ascii_and_validator_guards"]
    assert any(any(ord(ch) > 127 for ch in entry["raw_title"]) for entry in unicode_entries)
    assert any("ß" in entry["raw_title"] for entry in unicode_entries)
