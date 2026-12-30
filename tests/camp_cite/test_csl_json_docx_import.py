"""Style-agnostic tests for hardened Zotero/Mendeley CSL-JSON .docx import and enrichment."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from openxml_audit import OpenXmlValidator

from camp_cite import (
    CitationCluster,
    CitationItem,
    Contributor,
    PartialDate,
    SourceCard,
    SourceType,
    TextRun,
    check,
    convert,
    get_style,
    list_styles,
    mapping_to_source_card,
    read_docx,
)
from camp_cite._docx_csl_json import (
    MAX_CSL_ITEMS_PER_DOC,
    MAX_CSL_JSON_BYTES,
    MAX_CSL_JSON_DEPTH,
    MAX_CSL_JSON_DOC_BYTES,
    MAX_CSL_JSON_NODES,
    _safe_decode_csl_object,
    enrich_card_from_csl_json,
    extract_csl_json_cards,
    resolve_unparsed_reference_from_csl_json,
)
from essay_writer.word.docx_ooxml import validate_docx_archive

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures/camp_cite/csl_json_docx_cases.json"
FIXTURE_DATA: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

ALL_STYLE_IDS: tuple[str, ...] = tuple(
    meta.style_id for meta in list_styles() if meta.capabilities.supports_convert
)
ALL_STYLE_PAIRS: tuple[tuple[str, str], ...] = tuple(
    (src, tgt) for src in ALL_STYLE_IDS for tgt in ALL_STYLE_IDS if src != tgt
)

_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def _assert_ooxml_valid(path: Path) -> None:
    validate_docx_archive(path.read_bytes())
    result = OpenXmlValidator().validate(str(path))
    assert result.is_valid, [str(err) for err in result.errors]


def _make_run(text: str, *, italic: bool = False) -> Any:
    r = OxmlElement("w:r")
    if italic:
        rpr = OxmlElement("w:rPr")
        rpr.append(OxmlElement("w:i"))
        r.append(rpr)
    t = OxmlElement("w:t")
    t.text = text
    if text and (text[0].isspace() or text[-1].isspace()):
        t.set(_XML_SPACE, "preserve")
    r.append(t)
    return r


def _append_complex_csl_field(
    p_el: Any,
    instr: str,
    visible_runs: Sequence[TextRun],
    *,
    instr_chunks: int = 4,
) -> None:
    r_begin = OxmlElement("w:r")
    fc_begin = OxmlElement("w:fldChar")
    fc_begin.set(qn("w:fldCharType"), "begin")
    r_begin.append(fc_begin)
    p_el.append(r_begin)

    step = max(1, (len(instr) + instr_chunks - 1) // instr_chunks)
    for start in range(0, len(instr), step):
        r_instr = OxmlElement("w:r")
        it = OxmlElement("w:instrText")
        it.set(_XML_SPACE, "preserve")
        it.text = instr[start : start + step]
        r_instr.append(it)
        p_el.append(r_instr)

    r_sep = OxmlElement("w:r")
    fc_sep = OxmlElement("w:fldChar")
    fc_sep.set(qn("w:fldCharType"), "separate")
    r_sep.append(fc_sep)
    p_el.append(r_sep)

    for run in visible_runs:
        p_el.append(_make_run(run.text, italic=run.italic))

    r_end = OxmlElement("w:r")
    fc_end = OxmlElement("w:fldChar")
    fc_end.set(qn("w:fldCharType"), "end")
    r_end.append(fc_end)
    p_el.append(r_end)


def _append_fld_simple(p_el: Any, instr: str, visible_runs: Sequence[TextRun]) -> None:
    fs = OxmlElement("w:fldSimple")
    fs.set(qn("w:instr"), instr)
    for run in visible_runs:
        fs.append(_make_run(run.text, italic=run.italic))
    p_el.append(fs)


def _csl_payload_json(item_data_list: Sequence[Mapping[str, Any]]) -> str:
    payload = {
        "citationID": "csl-test-1",
        "properties": {"formattedCitation": "(cite)"},
        "citationItems": [
            {"id": item.get("id", f"item-{idx}"), "itemData": dict(item)}
            for idx, item in enumerate(item_data_list)
        ],
    }
    return json.dumps(payload, separators=(",", ":"))


def _build_enriched_style_docx(
    path: Path,
    *,
    source_style: str,
    extra_instructions: Sequence[str] = (),
) -> Path:
    plugin = get_style(source_style)
    raw_sources = FIXTURE_DATA["enrichment_sources"]
    keys = ("smith2023", "clark2020", "patel2022", "who2023")
    visible_cards = [mapping_to_source_card(raw_sources[k]["visible_card"]) for k in keys]
    plan = plugin.plan_document(visible_cards)
    bib_entries = plugin.render_bibliography(plan)

    doc = Document()
    doc.add_heading("Policy Analysis", level=1)

    p1 = doc.add_paragraph()
    p1.add_run("Urban pricing reduces congestion ")
    c1 = plugin.render_cluster(
        CitationCluster("o1", "parenthetical", (CitationItem("R1"),), 0), plan
    )
    zotero_instr = (
        f" ADDIN ZOTERO_ITEM CSL_CITATION "
        f"{_csl_payload_json([raw_sources['smith2023']['csl_item_data']])} "
        f"RNDabc1234567 \\* MERGEFORMAT "
    )
    _append_complex_csl_field(p1._p, zotero_instr, c1.inline_runs, instr_chunks=5)
    p1.add_run(". Book synthesis confirms this ")
    c2 = plugin.render_cluster(
        CitationCluster("o2", "parenthetical", (CitationItem("R2"),), 1), plan
    )
    mendeley_instr = (
        f" ADDIN CSL_CITATION {_csl_payload_json([raw_sources['clark2020']['csl_item_data']])} "
    )
    _append_complex_csl_field(p1._p, mendeley_instr, c2.inline_runs, instr_chunks=3)
    p1.add_run(".")

    p2 = doc.add_paragraph()
    p2.add_run("Resilience frameworks agree ")
    c3 = plugin.render_cluster(
        CitationCluster("o3", "parenthetical", (CitationItem("R3"),), 2), plan
    )
    mendeley_labeled_instr = (
        f" ADDIN CSL_CITATION MENDELEY "
        f"{_csl_payload_json([raw_sources['patel2022']['csl_item_data']])} "
    )
    _append_complex_csl_field(p2._p, mendeley_labeled_instr, c3.inline_runs, instr_chunks=3)
    p2.add_run(". Guidance updates follow ")
    c4 = plugin.render_cluster(
        CitationCluster("o4", "parenthetical", (CitationItem("R4"),), 3), plan
    )
    who_instr = (
        f" ADDIN ZOTERO_ITEM CSL_CITATION "
        f"{_csl_payload_json([raw_sources['who2023']['csl_item_data']])} "
    )
    _append_fld_simple(p2._p, who_instr, c4.inline_runs)
    p2.add_run(".")

    for extra_idx, extra_instr in enumerate(extra_instructions):
        pe = doc.add_paragraph()
        pe.add_run(f"Supplementary note {extra_idx + 1} ")
        _append_complex_csl_field(pe._p, extra_instr, (TextRun(""),), instr_chunks=2)
        pe.add_run("remains unchanged.")

    doc.add_heading("References", level=1)
    for entry in bib_entries:
        rp = doc.add_paragraph()
        for run in entry.runs:
            r = rp.add_run(run.text)
            r.italic = run.italic
            r.bold = run.bold

    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


def test_extract_csl_json_cards_preserves_all_rich_source_card_fields() -> None:
    rich_item = FIXTURE_DATA["rich_csl_item"]
    zotero_instr = f" ADDIN ZOTERO_ITEM CSL_CITATION {_csl_payload_json([rich_item])} RND998877 \\* MERGEFORMAT"
    mendeley_instr = f" ADDIN CSL_CITATION {_csl_payload_json([rich_item])} "
    mendeley_alt = f" ADDIN MENDELEY_CITATION {_csl_payload_json([rich_item])} "

    for instr in (zotero_instr, mendeley_instr, mendeley_alt):
        cards = extract_csl_json_cards([instr])
        assert len(cards) == 1
        card = cards[0]
        assert card.source_type == SourceType.BOOK_CHAPTER
        assert len(card.authors) == 1
        author = card.authors[0]
        assert author.family == "Berg"
        assert author.given == "Hendrik"
        assert author.non_dropping_particle == "van der"
        assert author.dropping_particle == "de"
        assert author.suffix == "Jr."
        assert author.is_organisation is False
        assert len(card.editors) == 1
        assert card.editors[0].family == "Patel"
        assert len(card.translators) == 1
        assert card.translators[0].family == "Moreau"
        assert card.published_date == PartialDate(year=2021, month=9, day=15)
        assert card.accessed_date == PartialDate(year=2024, month=3, day=20)
        assert card.title == "Transit equity in European cities"
        assert card.short_title == "Transit equity"
        assert card.container_title == "Handbook of Urban Transport"
        assert card.container_title_short == "Handb. Urban Transp."
        assert card.collection_title == "Mobility Series"
        assert card.volume == "4"
        assert card.issue == "1"
        assert card.pages == "45-62"
        assert card.edition == "3rd"
        assert card.publisher == "Cambridge University Press"
        assert card.publisher_place == "Cambridge"
        assert card.report_number == "TR-42"
        assert card.version == "1.2"
        assert card.genre == "Research Monograph"
        assert card.archive == "arXiv"
        assert card.doi == "10.1017/9781009000001.004"
        assert card.url == "https://example.org/handbook-transit"
        assert card.isbn == "9781108492003"
        assert card.issn == "2044-8201"
        assert card.pmid == "34567890"
        assert card.pmcid == "PMC9876543"
        assert card.arxiv_id == "2401.12345"


def test_extract_csl_json_cards_handles_org_authors_and_literal_raw_dates() -> None:
    items = [
        {
            "id": "org-lit-1",
            "type": "report",
            "author": [{"literal": "World Health Organization"}],
            "issued": {"literal": "2023"},
            "accessed": {"raw": "2024-05-14"},
            "title": "Global Air Report",
        },
        {
            "id": "raw-nd-2",
            "type": "webpage",
            "author": [{"family": "Adams", "given": "Clara"}],
            "issued": {"raw": "n.d."},
            "title": "Transit Notes",
            "URL": "https://example.org/transit",
        },
    ]
    cards = extract_csl_json_cards([f"ADDIN CSL_CITATION {_csl_payload_json(items)}"])
    assert len(cards) == 2
    assert cards[0].authors[0].is_organisation is True
    assert cards[0].authors[0].literal == "World Health Organization"
    assert cards[0].published_date is not None
    assert cards[0].published_date.year == 2023
    assert cards[0].accessed_date is not None
    assert (
        cards[0].accessed_date.year,
        cards[0].accessed_date.month,
        cards[0].accessed_date.day,
    ) == (
        2024,
        5,
        14,
    )
    assert cards[1].published_date is not None
    assert cards[1].published_date.status == "no_date"


def test_enrich_card_strict_identity_non_destructive_and_zero_bleed() -> None:
    embedded = (
        SourceCard(
            source_id="csl-1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Smith", given="Alice"),),
            published_date=PartialDate(year=2023, month=5, day=14),
            title="Urban congestion pricing",
            container_title="Transport Policy",
            volume="128",
            issue="2",
            pages="12-28",
            doi="10.1016/j.tranpol.2023.01.001",
            publisher="Elsevier",
            publisher_place="Amsterdam",
            url="https://example.org/smith-2023",
        ),
        SourceCard(
            source_id="csl-2",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Other", given="Author"),),
            published_date=PartialDate(year=2019),
            title="Unrelated manual",
            edition="5th",
            publisher="Wrong Press",
            publisher_place="Nowhere",
            doi="10.1000/unrelated.999",
        ),
    )

    parsed_without_doi = SourceCard(
        source_id="R1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Smith", given="A."),),
        published_date=PartialDate(year=2023),
        title="Urban congestion pricing",
        container_title="Original Journal",
        pages="12-28",
    )
    enriched = enrich_card_from_csl_json(parsed_without_doi, embedded)
    assert enriched.doi == "10.1016/j.tranpol.2023.01.001"
    assert enriched.volume == "128"
    assert enriched.issue == "2"
    assert enriched.url == "https://example.org/smith-2023"
    assert enriched.container_title == "Original Journal"
    assert enriched.authors == parsed_without_doi.authors

    conflicting_doi_card = SourceCard(
        source_id="R2",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Smith", given="A."),),
        published_date=PartialDate(year=2023),
        title="Urban congestion pricing",
        doi="10.1000/different.doi",
    )
    unchanged_conflict = enrich_card_from_csl_json(conflicting_doi_card, embedded)
    assert unchanged_conflict == conflicting_doi_card

    different_year_card = SourceCard(
        source_id="R3",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Smith", given="A."),),
        published_date=PartialDate(year=2021),
        title="Urban congestion pricing",
    )
    assert enrich_card_from_csl_json(different_year_card, embedded) == different_year_card

    different_title_card = SourceCard(
        source_id="R4",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Smith", given="A."),),
        published_date=PartialDate(year=2023),
        title="Rural highway maintenance",
    )
    assert enrich_card_from_csl_json(different_title_card, embedded) == different_title_card


def test_resolve_unparsed_reference_from_csl_json_matches_strong_and_rejects_weak() -> None:
    embedded = (
        SourceCard(
            source_id="csl-1",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Clark", given="Elena"),),
            published_date=PartialDate(year=2020),
            title="Urban economics",
            edition="2nd",
            publisher="Routledge",
            publisher_place="London",
        ),
    )
    recovered = resolve_unparsed_reference_from_csl_json(
        "Clark, Elena — 2020 — Urban economics [unformatted note]",
        embedded,
        source_id="R9",
    )
    assert recovered is not None
    card, year_norm = recovered
    assert card.source_id == "R9"
    assert card.edition == "2nd"
    assert card.publisher_place == "London"
    assert year_norm == "2020"

    weak = resolve_unparsed_reference_from_csl_json(
        "Completely unrelated bibliography note 1999",
        embedded,
        source_id="R10",
    )
    assert weak is None

    doi_embedded = (
        SourceCard(
            source_id="csl-doi",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Smith", given="Alice"),),
            published_date=PartialDate(year=2023),
            title="Short DOI Paper",
            doi="10.1000/abc",
        ),
    )
    assert (
        resolve_unparsed_reference_from_csl_json(
            "Unformatted reference with longer DOI https://doi.org/10.1000/abcdef",
            doi_embedded,
            source_id="R11",
        )
        is None
    )
    exact_doi = resolve_unparsed_reference_from_csl_json(
        "Unformatted reference with exact DOI <https://doi.org/10.1000/abc>.",
        doi_embedded,
        source_id="R12",
    )
    assert exact_doi is not None
    assert exact_doi[0].doi == "10.1000/abc"


def test_enrich_card_authorless_requires_exact_normalized_title() -> None:
    embedded = (
        SourceCard(
            source_id="csl-anon",
            source_type=SourceType.BOOK,
            published_date=PartialDate(year=2020),
            title="Urban economics revised",
            edition="2nd",
            publisher="Routledge",
            publisher_place="London",
        ),
    )
    partial_parsed = SourceCard(
        source_id="R1",
        source_type=SourceType.BOOK,
        published_date=PartialDate(year=2020),
        title="Urban economics",
    )
    assert enrich_card_from_csl_json(partial_parsed, embedded) == partial_parsed

    exact_parsed = SourceCard(
        source_id="R2",
        source_type=SourceType.BOOK,
        published_date=PartialDate(year=2020),
        title="Urban Economics Revised",
    )
    enriched = enrich_card_from_csl_json(exact_parsed, embedded)
    assert enriched.edition == "2nd"
    assert enriched.publisher_place == "London"


def test_security_malformed_prototype_pollution_types_urls_ids_and_bidi() -> None:
    vectors = FIXTURE_DATA["security_vectors"]
    for bad_instr in vectors["malformed_instructions"]:
        assert extract_csl_json_cards([bad_instr]) == ()

    proto_payload = {
        "__proto__": {"polluted": True},
        "constructor": {"polluted": True},
        "prototype": {"polluted": True},
        "citationItems": [
            {
                "__proto__": {"evil": "yes"},
                "itemData": {
                    "__proto__": {"title": "Hijacked"},
                    "constructor": {"publisher": "Hijacked"},
                    "prototype": {"edition": "99th"},
                    "id": "proto-1",
                    "type": "book",
                    "author": [{"family": "Safe", "given": "Alex"}],
                    "issued": {"date-parts": [[2022]]},
                    "title": "Clean\u202eTitle\u200b\x7f\x9b",
                    "publisher": "Clean\u061cPress\u0000",
                    "publisher-place": "Lon\u202edon",
                },
            }
        ],
    }
    proto_json = json.dumps(proto_payload, separators=(",", ":"))
    decoded_proto = _safe_decode_csl_object(proto_json)
    assert decoded_proto is not None
    for banned in ("__proto__", "constructor", "prototype"):
        assert banned not in decoded_proto
        assert banned not in decoded_proto["citationItems"][0]
        assert banned not in decoded_proto["citationItems"][0]["itemData"]

    dunder_decoded = _safe_decode_csl_object(
        '{"__dunder__":1,"nested":{"__secret__":2,"ok":3},"ok":4}'
    )
    assert dunder_decoded == {"nested": {"ok": 3}, "ok": 4}

    proto_cards = extract_csl_json_cards([f"ADDIN CSL_CITATION {proto_json}"])
    assert len(proto_cards) == 1
    assert proto_cards[0].title == "CleanTitle"
    assert proto_cards[0].publisher == "CleanPress"
    assert proto_cards[0].publisher_place == "London"
    for forbidden in ("\u202e", "\u200b", "\x7f", "\x9b", "\u061c", "\x00"):
        assert forbidden not in proto_cards[0].title
        assert forbidden not in proto_cards[0].publisher
        assert forbidden not in proto_cards[0].publisher_place

    wrong_types_item = {
        "id": "bad-types",
        "type": True,
        "author": [{"family": 123, "given": False}],
        "issued": {"date-parts": [[True]]},
        "title": 99999,
        "container-title": False,
        "publisher": True,
        "publisher-place": 42,
        "edition": True,
        "volume": False,
        "issue": 3.14,
        "DOI": 12345,
        "URL": True,
        "ISBN": 9780367123451,
        "ISSN": True,
        "PMID": True,
        "PMCID": 123,
    }
    assert (
        extract_csl_json_cards([f"ADDIN CSL_CITATION {_csl_payload_json([wrong_types_item])}"])
        == ()
    )

    for bad_url in vectors["hostile_urls"]:
        item = {
            "id": "u1",
            "type": "webpage",
            "author": [{"family": "Tester", "given": "A."}],
            "issued": {"date-parts": [[2023]]},
            "title": "URL check",
            "URL": bad_url,
        }
        cards = extract_csl_json_cards([f"ADDIN CSL_CITATION {_csl_payload_json([item])}"])
        assert len(cards) == 1
        assert cards[0].url == "", bad_url

    invalid_ids = vectors["invalid_identifiers"]
    for field_key, bad_values in invalid_ids.items():
        for bad_val in bad_values:
            item = {
                "id": "id1",
                "type": "article-journal",
                "author": [{"family": "Tester", "given": "A."}],
                "issued": {"date-parts": [[2023]]},
                "title": "ID check",
                field_key: bad_val,
            }
            cards = extract_csl_json_cards([f"ADDIN CSL_CITATION {_csl_payload_json([item])}"])
            assert len(cards) == 1
            card = cards[0]
            assert card.doi == ""
            assert card.isbn == ""
            assert card.issn == ""
            assert card.pmid == ""
            assert card.pmcid == ""
            assert card.arxiv_id == ""

    for non_finite in ("NaN", "Infinity", "-Infinity"):
        non_finite_instr = (
            'ADDIN CSL_CITATION {"citationItems":[{"id":"nf","itemData":'
            '{"id":"nf","type":"article-journal",'
            '"author":[{"family":"Smith","given":"Alice"}],'
            '"issued":{"date-parts":[[2023]]},'
            '"title":"Valid Title","DOI":"10.1000/valid.1",'
            f'"score":{non_finite}'
            "}}]}"
        )
        assert extract_csl_json_cards([non_finite_instr]) == (), non_finite

    for cf_char in ("\u00ad", "\u034f", "\u180e", "\u2061", "\u206a"):
        item = {
            "id": "cf-doi",
            "type": "article-journal",
            "author": [{"family": "Tester", "given": "A."}],
            "issued": {"date-parts": [[2023]]},
            "title": "Format char DOI check",
            "DOI": f"10.1000/abc{cf_char}def",
        }
        cards = extract_csl_json_cards([f"ADDIN CSL_CITATION {_csl_payload_json([item])}"])
        assert len(cards) == 1
        assert cards[0].doi == "", repr(cf_char)


def test_security_unicode_superscript_digits_and_huge_int_strings_fail_closed() -> None:
    unicode_digit_items = [
        {
            "id": "ud-1",
            "type": "book",
            "author": [{"family": "Tester", "given": "A."}],
            "issued": {"date-parts": [["\u00b2"]]},
            "title": "Superscript year",
        },
        {
            "id": "ud-2",
            "type": "book",
            "author": [{"family": "Tester", "given": "A."}],
            "issued": {"date-parts": [["9" * 4301]]},
            "title": "Huge year string",
        },
        {
            "id": "ud-3",
            "type": "article-journal",
            "author": [{"family": "Tester", "given": "A."}],
            "issued": {"date-parts": [[2023]]},
            "title": "Superscript IDs",
            "PMID": "\u00b2",
            "ISSN": "\u00b2" * 8,
            "ISBN": "\u00b2" * 10,
        },
        {
            "id": "ud-4",
            "type": "book",
            "author": [{"family": "Tester", "given": "A."}],
            "issued": {"date-parts": [[2023]]},
            "title": "Superscript ISBN13",
            "ISBN": "978" + ("\u00b2" * 10),
        },
    ]
    ud_cards = extract_csl_json_cards(
        [f"ADDIN CSL_CITATION {_csl_payload_json(unicode_digit_items)}"]
    )
    assert len(ud_cards) == 4
    assert ud_cards[0].published_date is None
    assert ud_cards[1].published_date is None
    assert ud_cards[2].pmid == ""
    assert ud_cards[2].issn == ""
    assert ud_cards[2].isbn == ""
    assert ud_cards[3].isbn == ""


def test_security_resource_caps_and_linear_cpu_bounds() -> None:
    valid_item_data = {
        "id": "valid-guard",
        "type": "article-journal",
        "author": [{"family": "Smith", "given": "Alice"}],
        "issued": {"date-parts": [[2023]]},
        "title": "Valid Guarded Paper",
        "DOI": "10.1000/guard.1",
    }

    multibyte_note = "\u00e9" * (MAX_CSL_JSON_BYTES // 2 + 1024)
    multibyte_payload = {
        "citationItems": [{"id": "mb-1", "itemData": valid_item_data}],
        "note": multibyte_note,
    }
    multibyte_json = json.dumps(multibyte_payload, ensure_ascii=False, separators=(",", ":"))
    assert len(multibyte_json) < MAX_CSL_JSON_BYTES
    assert len(multibyte_json.encode("utf-8")) > MAX_CSL_JSON_BYTES
    t0 = time.process_time()
    assert extract_csl_json_cards([f"ADDIN CSL_CITATION {multibyte_json}"]) == ()
    assert time.process_time() - t0 < 2.0

    deep_branch = '{"a":' * (MAX_CSL_JSON_DEPTH + 2) + "1" + "}" * (MAX_CSL_JSON_DEPTH + 2)
    valid_items_json = json.dumps(
        [{"id": "d1", "itemData": valid_item_data}], separators=(",", ":")
    )
    over_deep = f'ADDIN CSL_CITATION {{"citationItems":{valid_items_json},"deep":{deep_branch}}}'
    extreme_deep = "ADDIN CSL_CITATION " + ("[" * 5000) + "1" + ("]" * 5000)
    t1 = time.process_time()
    assert extract_csl_json_cards([over_deep]) == ()
    assert extract_csl_json_cards([extreme_deep]) == ()
    assert time.process_time() - t1 < 2.0

    many_nodes = (
        f'ADDIN CSL_CITATION {{"citationItems":{valid_items_json},"pad":['
        + ",".join("1" for _ in range(MAX_CSL_JSON_NODES + 500))
        + "]}"
    )
    t2 = time.process_time()
    assert extract_csl_json_cards([many_nodes]) == ()
    assert time.process_time() - t2 < 2.0

    chunk_payload = "B" * 40_000
    many_fields = [
        f"ADDIN CSL_CITATION "
        f"{_csl_payload_json([{'id': f'd{i}', 'type': 'book', 'author': [{'family': f'Author{i}', 'given': 'A.'}], 'issued': {'date-parts': [[2020]]}, 'title': f'Title {i}', 'note': chunk_payload}])}"
        for i in range((MAX_CSL_JSON_DOC_BYTES // 40_000) + 10)
    ]
    t3 = time.process_time()
    doc_capped_cards = extract_csl_json_cards(many_fields)
    assert time.process_time() - t3 < 2.0
    assert 0 < len(doc_capped_cards) <= MAX_CSL_JSON_DOC_BYTES // 40_000 + 1

    many_items = [
        f"ADDIN CSL_CITATION "
        f"{_csl_payload_json([{'id': f'item-{i}', 'type': 'book', 'author': [{'family': f'Author{i}', 'given': 'A.'}], 'issued': {'date-parts': [[2020]]}, 'title': f'Unique Book Title {i}'}])}"
        for i in range(MAX_CSL_ITEMS_PER_DOC + 50)
    ]
    t4 = time.process_time()
    item_capped_cards = extract_csl_json_cards(many_items)
    assert time.process_time() - t4 < 2.0
    assert len(item_capped_cards) == MAX_CSL_ITEMS_PER_DOC


@pytest.mark.parametrize(("source_style", "target_style"), ALL_STYLE_PAIRS)
def test_docx_convert_preserves_embedded_csl_metadata_all_style_pairs(
    tmp_path: Path,
    source_style: str,
    target_style: str,
) -> None:
    src_docx = _build_enriched_style_docx(
        tmp_path / f"src_{source_style}.docx",
        source_style=source_style,
    )
    orig_bytes = src_docx.read_bytes()

    snap = read_docx(src_docx)
    assert len(snap.embedded_csl_cards) == 4
    by_title = {c.title: c for c in snap.embedded_csl_cards}
    assert by_title["Urban congestion pricing"].doi == "10.1016/j.tranpol.2023.01.001"
    assert by_title["Urban economics"].isbn == "9780367123451"
    assert by_title["Urban economics"].publisher_place == "London"
    assert by_title["Civic resilience"].publisher == "Oxford University Press"
    assert by_title["Air quality guidelines"].url == "https://example.org/air-quality-2023"

    refused_out = tmp_path / f"refused_{source_style}_to_{target_style}.docx"
    refused = convert(
        src_docx,
        target_style=target_style,
        source_style=source_style,
        output_docx=refused_out,
        allow_flatten_fields=False,
    )
    assert refused.verdict == "refused"
    assert refused.issues[0].code == "citation-manager-fields-refused"
    assert not refused_out.exists()

    out_docx = tmp_path / f"out_{source_style}_to_{target_style}.docx"
    report = convert(
        src_docx,
        target_style=target_style,
        source_style=source_style,
        output_docx=out_docx,
        allow_flatten_fields=True,
    )
    assert src_docx.read_bytes() == orig_bytes
    assert report.verdict != "refused", (source_style, target_style, report.issues)
    assert report.prose_words_changed == 0
    assert report.references_converted == 4
    assert report.citations_converted == 4
    assert out_docx.exists()

    _assert_ooxml_valid(out_docx)

    out_snap = read_docx(out_docx)
    assert out_snap.third_party_citation_fields == ()
    refs_text = "\n".join(p.text for p in out_snap.reference_paragraphs)
    for key in ("smith2023", "clark2020", "patel2022", "who2023"):
        exp_map = FIXTURE_DATA["enrichment_sources"][key]["expected_in_output"]
        for token in exp_map.get("all", ()):
            assert token in refs_text, (source_style, target_style, key, token, refs_text)
        for token in exp_map.get(target_style, ()):
            assert token in refs_text, (source_style, target_style, key, token, refs_text)

    recheck = check(out_docx, style_id=target_style)
    assert recheck.verdict != "refused", (source_style, target_style, recheck.issues)
    assert recheck.coverage.references_scanned == 4


@pytest.mark.parametrize(("source_style", "target_style"), ALL_STYLE_PAIRS)
def test_docx_convert_hostile_and_mismatched_csl_json_fails_closed_all_pairs(
    tmp_path: Path,
    source_style: str,
    target_style: str,
) -> None:
    unrelated_item = {
        "id": "bleed-1",
        "type": "book",
        "author": [{"family": "Clark", "given": "Elena"}],
        "issued": {"date-parts": [[2020]]},
        "title": "Completely Different Book",
        "edition": "9th",
        "publisher": "Bleed Press",
        "publisher-place": "Bleed City",
        "DOI": "10.1000/bleed.999",
        "URL": "https://bleed.example/wrong",
    }
    hostile_item = {
        "id": "hostile-1",
        "type": "webpage",
        "author": [{"literal": "World Health Organization"}],
        "issued": {"date-parts": [[2023]]},
        "title": "Air quality\u202e guidelines",
        "URL": "javascript:alert(1)",
    }
    deep_bomb = "ADDIN CSL_CITATION " + ('{"x":' * 200) + "1" + ("}" * 200)
    broken = 'ADDIN ZOTERO_ITEM CSL_CITATION {"citationItems":[{"itemData":{"title":"trunc'

    plugin = get_style(source_style)
    raw_sources = FIXTURE_DATA["enrichment_sources"]
    clark_card = mapping_to_source_card(raw_sources["clark2020"]["visible_card"])
    who_card = mapping_to_source_card(raw_sources["who2023"]["visible_card"])
    plan = plugin.plan_document([clark_card, who_card])
    bib_entries = plugin.render_bibliography(plan)

    doc = Document()
    doc.add_heading("Hostile Field Test", level=1)
    p = doc.add_paragraph()
    p.add_run("Evidence ")
    c_clark = plugin.render_cluster(
        CitationCluster("h1", "parenthetical", (CitationItem("R2"),), 0), plan
    )
    _append_complex_csl_field(
        p._p,
        f" ADDIN CSL_CITATION {_csl_payload_json([unrelated_item])} ",
        c_clark.inline_runs,
    )
    p.add_run(" and ")
    c_who = plugin.render_cluster(
        CitationCluster("h2", "parenthetical", (CitationItem("R4"),), 1), plan
    )
    _append_complex_csl_field(
        p._p,
        f" ADDIN ZOTERO_ITEM CSL_CITATION {_csl_payload_json([hostile_item])} ",
        c_who.inline_runs,
    )
    p.add_run(".")

    p_bad = doc.add_paragraph()
    p_bad.add_run("Malformed fields stay harmless ")
    _append_complex_csl_field(p_bad._p, deep_bomb, (TextRun(""),))
    _append_complex_csl_field(p_bad._p, broken, (TextRun(""),))
    p_bad.add_run("in prose.")

    doc.add_heading("References", level=1)
    for entry in bib_entries:
        rp = doc.add_paragraph()
        for run in entry.runs:
            r = rp.add_run(run.text)
            r.italic = run.italic

    src_docx = tmp_path / f"hostile_{source_style}.docx"
    doc.save(str(src_docx))

    out_docx = tmp_path / f"hostile_out_{source_style}_to_{target_style}.docx"
    report = convert(
        src_docx,
        target_style=target_style,
        source_style=source_style,
        output_docx=out_docx,
        allow_flatten_fields=True,
    )
    assert report.verdict != "refused", (source_style, target_style, report.issues)
    assert report.prose_words_changed == 0
    _assert_ooxml_valid(out_docx)

    out_snap = read_docx(out_docx)
    refs_text = "\n".join(p.text for p in out_snap.reference_paragraphs)
    assert "Bleed Press" not in refs_text
    assert "Bleed City" not in refs_text
    assert "9th" not in refs_text
    assert "10.1000/bleed.999" not in refs_text
    assert "javascript:" not in refs_text.casefold()
    assert "\u202e" not in refs_text


class _SpyResolver:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def resolve_doi(self, doi: str) -> SourceCard | None:
        self.calls.append(f"doi:{doi}")
        return None

    def resolve_query(
        self,
        *,
        title: str = "",
        author: str = "",
        year: int | None = None,
    ) -> tuple[SourceCard, ...]:
        self.calls.append(f"query:{title}|{author}|{year}")
        return ()


def test_docx_convert_csl_enrichment_preempts_online_lookup_resolver(tmp_path: Path) -> None:
    src_docx = _build_enriched_style_docx(
        tmp_path / "src_apa7_preempt.docx",
        source_style="apa7",
    )
    spy = _SpyResolver()
    out_docx = tmp_path / "out_harvard_au_preempt.docx"
    report = convert(
        src_docx,
        target_style="harvard_au",
        source_style="apa7",
        output_docx=out_docx,
        resolver=spy,
        allow_flatten_fields=True,
    )
    assert report.verdict == "needs_input" or report.verdict == "ready"
    assert report.used_online_lookup is False
    assert report.fields_enriched_online == 0
    assert spy.calls == []
    _assert_ooxml_valid(out_docx)


def test_docx_convert_recovers_unparsed_reference_and_table_csl_field(tmp_path: Path) -> None:
    clark_item = FIXTURE_DATA["enrichment_sources"]["clark2020"]["csl_item_data"]
    doc = Document()
    doc.add_heading("Table and Unparsed Reference Recovery", level=1)
    tbl = doc.add_table(rows=1, cols=1)
    cell_p = tbl.cell(0, 0).paragraphs[0]
    cell_p.add_run("Key monograph ")
    _append_complex_csl_field(
        cell_p._p,
        f" ADDIN ZOTERO_ITEM CSL_CITATION {_csl_payload_json([clark_item])} ",
        (TextRun("(Clark, 2020)"),),
        instr_chunks=3,
    )
    cell_p.add_run(" frames the model.")
    doc.add_heading("References", level=1)
    doc.add_paragraph("Clark, Elena — 2020 — Urban economics [unformatted draft entry]")

    src_docx = tmp_path / "table_unparsed.docx"
    doc.save(str(src_docx))
    out_docx = tmp_path / "table_unparsed_harvard_au.docx"

    report = convert(
        src_docx,
        target_style="harvard_au",
        source_style="apa7",
        output_docx=out_docx,
        allow_flatten_fields=True,
    )
    assert report.verdict != "refused", report.issues
    assert report.prose_words_changed == 0
    assert report.references_converted == 1
    assert report.references_unchanged_for_review == 0
    _assert_ooxml_valid(out_docx)

    out_snap = read_docx(out_docx)
    refs_text = "\n".join(p.text for p in out_snap.reference_paragraphs)
    assert "2nd edn" in refs_text
    assert "Routledge" in refs_text
    assert "London" in refs_text
