"""Regression tests for Camp Cite Lean bridge CJK author and CTR legal-year edge cases."""

from __future__ import annotations

import pytest

from camp_cite import (
    Contributor,
    PartialDate,
    SourceCard,
    SourceType,
    generate,
)
from camp_cite.styles.apa7._lean_fields import encode_apa_contributor
from camp_cite.styles.apa7._lean_wire import _apa_probe_sort_key
from camp_cite.styles.harvard_au._lean_fields import encode_harvard_au_contributor
from camp_cite.styles.harvard_au._lean_wire import _probe_sort_key as _au_probe_sort_key
from camp_cite.styles.harvard_ctr._lean_fields import encode_contributor_for_lean
from camp_cite.styles.harvard_ctr._lean_records import encode_record_for_lean
from camp_cite.styles.harvard_ctr._lean_wire import _probe_sort_key as _ctr_probe_sort_key

_STYLE_IDS: tuple[str, ...] = ("apa7", "harvard_au", "harvard_ctr")
_WIRE_ENCODERS = {
    "apa7": encode_apa_contributor,
    "harvard_au": encode_harvard_au_contributor,
    "harvard_ctr": encode_contributor_for_lean,
}


def _book_card(source_id: str, author: Contributor, title: str) -> SourceCard:
    return SourceCard(
        source_id=source_id,
        source_type=SourceType.BOOK,
        authors=(author,),
        published_date=PartialDate(year=2024),
        title=title,
        publisher="Northbridge Press",
        publisher_place="Beijing",
    )


@pytest.mark.parametrize("style_id", _STYLE_IDS)
def test_split_cjk_han_author_preserved_without_initial_truncation(style_id: str) -> None:
    contrib = Contributor(family="王", given="小明")
    card = _book_card("wang_xm", contrib, "Urban water governance")

    encoded = _WIRE_ENCODERS[style_id](contrib)
    assert encoded is not None
    assert encoded["kind"] == "person"
    assert encoded["surname"] == "王小明"
    assert encoded["initials"] == ""
    assert encoded.get("isMononym") is True
    assert not encoded.get("isStaticOrder", False)

    assert contrib.family == "王"
    assert contrib.given == "小明"
    assert contrib.is_mononym is False

    result = generate((card,), style_id=style_id)
    assert result.verdict == "ready", (style_id, result.diagnostics)
    assert len(result.entries) == 1
    assert len(result.citations) == 1

    expected_paren = "(王小明 2024)" if style_id == "harvard_au" else "(王小明, 2024)"
    expected_bib_prefix = {
        "apa7": "王小明. (2024).",
        "harvard_au": "王小明 2024,",
        "harvard_ctr": "王小明 (2024)",
    }[style_id]
    assert result.citations[0].parenthetical == expected_paren
    assert result.citations[0].narrative == "王小明 (2024)"
    assert result.entries[0].text.startswith(expected_bib_prefix), result.entries[0].text
    assert "王, 小" not in result.entries[0].text


@pytest.mark.parametrize("style_id", _STYLE_IDS)
def test_split_cjk_distinct_authors_do_not_collide_while_same_author_disambiguates(
    style_id: str,
) -> None:
    card_xm_1 = _book_card("wang_xm_1", Contributor(family="王", given="小明"), "Urban water")
    card_xm_2 = _book_card("wang_xm_2", Contributor(family="王", given="小明"), "Coastal transit")
    card_xh = _book_card("wang_xh", Contributor(family="王", given="小红"), "River basin")

    result = generate((card_xm_1, card_xm_2, card_xh), style_id=style_id)
    assert result.verdict == "ready", (style_id, result.diagnostics)
    cites = {c.source_id: c for c in result.citations}
    entries = {e.source_id: e for e in result.entries}

    sep = " " if style_id == "harvard_au" else ", "
    assert cites["wang_xh"].parenthetical == f"(王小红{sep}2024)"
    assert cites["wang_xh"].narrative == "王小红 (2024)"
    assert {cites["wang_xm_1"].parenthetical, cites["wang_xm_2"].parenthetical} == {
        f"(王小明{sep}2024a)",
        f"(王小明{sep}2024b)",
    }
    assert all("王, 小" not in entry.text for entry in entries.values())


def test_split_cjk_compound_surname_whitespace_and_extended_han_ranges() -> None:
    for family, given, expected in (
        ("欧阳", "小明", "欧阳小明"),
        ("王 ", " 小 明 ", "王小明"),
        ("\u3400", "\u4dbf", "\u3400\u4dbf"),
        ("\uf900", "\U00020000", "\u8c48\U00020000"),
        ("\ufa0e", "\U00020000", "\ufa0e\U00020000"),
    ):
        contrib = Contributor(family=family, given=given)
        for style_id in _STYLE_IDS:
            encoded = _WIRE_ENCODERS[style_id](contrib)
            assert encoded is not None
            assert encoded["surname"] == expected
            assert encoded["initials"] == ""
            assert encoded.get("isMononym") is True


def test_split_cjk_probe_sort_keys_align_with_full_name_across_styles() -> None:
    card_xm = _book_card("wang_xm", Contributor(family="王", given="小明"), "Shared title")
    card_xh = _book_card("wang_xh", Contributor(family="王", given="小红"), "Shared title")
    for sort_fn in (_apa_probe_sort_key, _au_probe_sort_key, _ctr_probe_sort_key):
        key_xm = sort_fn(card_xm)
        key_xh = sort_fn(card_xh)
        assert key_xm[0] == (("王小明", ""),)
        assert key_xh[0] == (("王小红", ""),)
        assert key_xm[0] != key_xh[0]


def test_ctr_split_cjk_translator_formats_full_name() -> None:
    card = SourceCard(
        source_id="ctr_cjk_trans",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Ada"),),
        translators=(Contributor(family="王", given="小明", role="translator"),),
        published_date=PartialDate(year=2024),
        title="Translated monograph",
        publisher="Northbridge Press",
        publisher_place="London",
    )
    result = generate((card,), style_id="harvard_ctr")
    assert result.verdict == "ready", result.diagnostics
    assert len(result.entries) == 1
    assert "Translated by 王小明." in result.entries[0].text
    assert "小. 王" not in result.entries[0].text


@pytest.mark.parametrize("style_id", _STYLE_IDS)
@pytest.mark.parametrize(
    ("family", "given", "expected_initial"),
    [
        ("Иванов", "Иван", "И."),
        ("Παπαδόπουλος", "Νίκος", "Ν."),
        ("المنصور", "طارق", "ط."),
        ("王", "Xiaoming", "X."),
    ],
)
def test_non_cjk_scripts_and_mixed_names_keep_standard_initials(
    style_id: str,
    family: str,
    given: str,
    expected_initial: str,
) -> None:
    contrib = Contributor(family=family, given=given)
    encoded = _WIRE_ENCODERS[style_id](contrib)
    assert encoded is not None
    assert encoded["surname"] == family
    assert encoded["initials"] == expected_initial
    assert not encoded.get("isMononym", False)


@pytest.mark.parametrize("style_id", _STYLE_IDS)
def test_split_cjk_guard_excludes_suffix_particles_org_mononym_and_static_order(
    style_id: str,
) -> None:
    encode = _WIRE_ENCODERS[style_id]

    with_suffix = encode(Contributor(family="王", given="小明", suffix="Jr."))
    assert with_suffix is not None
    assert with_suffix["surname"] == "王"
    assert with_suffix["initials"] == "小."
    assert not with_suffix.get("isMononym", False)

    with_ndp = encode(Contributor(family="王", given="小明", non_dropping_particle="大"))
    assert with_ndp is not None
    assert with_ndp["initials"] == "小."
    assert not with_ndp.get("isMononym", False)

    with_dp = encode(Contributor(family="王", given="小明", dropping_particle="大"))
    assert with_dp is not None
    assert with_dp["initials"] == "小."
    assert not with_dp.get("isMononym", False)

    org = encode(Contributor(family="王", given="小明", is_organisation=True))
    assert org is not None
    assert org["kind"] == "organisation"

    mononym = encode(Contributor(family="王", given="小明", is_mononym=True))
    assert mononym is not None
    assert mononym["surname"] == "王"
    assert mononym.get("isMononym") is True

    static_roman = encode(Contributor(family="Chen", given="Wei-Lin", static_ordering=True))
    assert static_roman is not None
    assert static_roman["surname"] == "Chen Wei-Lin"
    assert static_roman.get("isStaticOrder") is True
    assert not static_roman.get("isMononym", False)


@pytest.mark.parametrize("explicit_date", [PartialDate(year=1992), None])
def test_ctr_g10_13b_mabo_deduplicates_leading_ascii_year(
    explicit_date: PartialDate | None,
) -> None:
    card = SourceCard(
        source_id="mabo",
        source_type=SourceType.CASE_LAW,
        title="Mabo v Queensland (No 2)",
        legal_citation="(1992) 175 CLR 1",
        published_date=explicit_date,
    )
    diagnostics = []
    wire_record = encode_record_for_lean(card, diagnostics)
    assert wire_record["section"] == "G10.13b"
    assert wire_record["identifier"] == "175 CLR 1"
    assert card.legal_citation == "(1992) 175 CLR 1"

    result = generate((card,), style_id="harvard_ctr")
    assert result.verdict == "ready", result.diagnostics
    assert len(result.entries) == 1
    assert result.entries[0].text == "'Mabo v Queensland (No 2)' (1992) 175 CLR 1."


@pytest.mark.parametrize("explicit_date", [PartialDate(year=1999), None])
def test_ctr_g10_13b_hkcfar_deduplicates_leading_ascii_year(
    explicit_date: PartialDate | None,
) -> None:
    card = SourceCard(
        source_id="hk_ng",
        source_type=SourceType.CASE_LAW,
        title="HKSAR v. Ng Kung Siu",
        legal_citation="(1999) 2 HKCFAR 442",
        published_date=explicit_date,
    )
    result = generate((card,), style_id="harvard_ctr")
    assert result.verdict == "ready", result.diagnostics
    assert len(result.entries) == 1
    assert result.entries[0].text == "'HKSAR v. Ng Kung Siu' (1999) 2 HKCFAR 442."


def test_ctr_g10_13b_negative_guards_preserve_brackets_mismatch_fullwidth_and_other_sections() -> (
    None
):
    uk_neutral = SourceCard(
        source_id="uk_neutral",
        source_type=SourceType.CASE_LAW,
        title="R (Miller) v Prime Minister",
        legal_citation="[2019] UKSC 41",
        published_date=PartialDate(year=2019),
    )
    mismatch_year = SourceCard(
        source_id="mismatch",
        source_type=SourceType.CASE_LAW,
        title="Example v State",
        legal_citation="(1993) 175 CLR 1",
        published_date=PartialDate(year=1992),
    )
    cn_fullwidth = SourceCard(
        source_id="cn_docket",
        source_type=SourceType.CASE_LAW,
        title="Zhang v. Li",
        legal_citation="（2021）最高法民终123号",
        published_date=PartialDate(year=2021),
    )
    bare_year_only = SourceCard(
        source_id="bare_year",
        source_type=SourceType.CASE_LAW,
        title="Bare Year Case",
        legal_citation="(1992)",
        published_date=PartialDate(year=1992),
    )
    g10_13a_case = SourceCard(
        source_id="pre2002_db",
        source_type=SourceType.CASE_LAW,
        title="Old Case v Crown",
        legal_citation="(1992) 175 CLR 1",
        container_title="BAILII",
        published_date=PartialDate(year=1992),
    )

    res = generate((uk_neutral, mismatch_year, cn_fullwidth), style_id="harvard_ctr")
    assert res.verdict == "ready", res.diagnostics
    by_id = {e.source_id: e.text for e in res.entries}
    assert by_id["uk_neutral"] == "'R (Miller) v Prime Minister' (2019) [2019] UKSC 41."
    assert by_id["mismatch"] == "'Example v State' (1992) (1993) 175 CLR 1."
    assert by_id["cn_docket"] == "'Zhang v. Li' (2021) （2021）最高法民终123号."

    bare_rec = encode_record_for_lean(bare_year_only, [])
    assert bare_rec["section"] == "G10.13b"
    assert bare_rec["identifier"] == "(1992)"

    g10_13a_rec = encode_record_for_lean(g10_13a_case, [])
    assert g10_13a_rec["section"] == "G10.13a"
    assert g10_13a_rec["identifier"] == "(1992) 175 CLR 1"
