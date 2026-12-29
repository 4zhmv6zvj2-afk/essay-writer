"""End-to-end Cite Them Right Section F naming traditions and messy metadata .docx tests."""

from __future__ import annotations

import json
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from lxml import etree
from openxml_audit import OpenXmlValidator

from camp_cite import (
    CitationCluster,
    CitationItem,
    Contributor,
    PartialDate,
    SourceCard,
    SourceType,
    check,
    get_style,
    mapping_to_source_card,
    source_card_to_mapping,
)
from camp_cite.styles._parse_common import is_plausible_author_phrase
from camp_cite.styles.harvard_ctr._lean_fields import join_initials_first_names
from essay_writer.word.docx_ooxml import W_NS, validate_docx_archive
from essay_writer.word.render import render_word

ALL_STYLES = ("harvard_ctr", "apa7", "harvard_au")
FIXTURE_PATH = (
    Path(__file__).resolve().parents[1] / "fixtures" / "camp_cite" / "section_f_and_realworld.json"
)


def _load_fixture_group(group: str) -> tuple[SourceCard, ...]:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    return tuple(mapping_to_source_card(item) for item in raw[group])


def _extract_docx_parts(docx_path: Path) -> tuple[list[str], list[str], list[str]]:
    with zipfile.ZipFile(docx_path, "r") as zf:
        root = etree.fromstring(zf.read("word/document.xml"))
    paragraphs: list[str] = []
    italic_runs: list[str] = []
    for para in root.findall(f".//{{{W_NS}}}p"):
        text = "".join(para.itertext()).strip()
        if text:
            paragraphs.append(text)
        for run in para.findall(f".//{{{W_NS}}}r"):
            rpr = run.find(f"{{{W_NS}}}rPr")
            if rpr is not None and rpr.find(f"{{{W_NS}}}i") is not None:
                run_text = "".join(run.itertext()).strip()
                if run_text:
                    italic_runs.append(run_text)
    ref_idx = next(idx for idx, line in enumerate(paragraphs) if line == "References")
    return paragraphs[:ref_idx], paragraphs[ref_idx + 1 :], italic_runs


def _render_and_validate_docx(
    tmp_path: Path,
    style_id: str,
    title: str,
    cards: tuple[SourceCard, ...],
    make_paragraphs: Callable[[dict[str, str]], list[str]],
) -> tuple[Path, list[str], list[str], list[str]]:
    short_ids: dict[str, str] = {}
    word_sources: list[dict[str, object]] = []
    for idx, card in enumerate(cards, start=1):
        sid = f"S{idx}"
        short_ids[card.source_id] = sid
        row = source_card_to_mapping(card)
        row["short_id"] = sid
        row["source_id"] = card.source_id
        word_sources.append(row)

    draft = {
        "title": title,
        "sections": [{"heading": "Analysis", "paragraphs": make_paragraphs(short_ids)}],
        "referencing_style": style_id,
    }
    requirements = {
        "module": "MOD4100",
        "question": "Evaluate cross-cultural infrastructure resilience evidence.",
        "referencing_style": style_id,
    }
    docx_bytes = render_word(draft, word_sources, requirements)
    docx_path = tmp_path / f"{style_id}-{title.lower().replace(' ', '_')[:24]}.docx"
    docx_path.write_bytes(docx_bytes)

    validate_docx_archive(docx_bytes)
    ooxml_result = OpenXmlValidator().validate(str(docx_path))
    assert ooxml_result.is_valid, tuple(str(err) for err in ooxml_result.errors)
    return docx_path, *_extract_docx_parts(docx_path)


def test_attached_non_dropping_particles_round_trip_and_prose_guards() -> None:
    arabic = Contributor(family="Mansoor", given="Tariq", non_dropping_particle="al-")
    apostrophe = Contributor(family="Angelo", given="Luca", non_dropping_particle="d'")
    already_prefixed = Contributor(family="al-Mansoor", given="Tariq", non_dropping_particle="al-")
    card = SourceCard(
        source_id="ndp1",
        source_type=SourceType.BOOK,
        authors=(arabic,),
        editors=(apostrophe,),
        published_date=PartialDate(year=2024),
        title="Arid basin hydrology",
        publisher="Northbridge Press",
    )
    mapped = source_card_to_mapping(card)
    assert mapped["authors"][0]["family"] == "al-Mansoor"
    assert mapped["editors"][0]["family"] == "d'Angelo"
    rt = mapping_to_source_card(mapped)
    assert (rt.authors[0].family, rt.authors[0].non_dropping_particle) == ("Mansoor", "al-")
    assert (rt.editors[0].family, rt.editors[0].non_dropping_particle) == ("Angelo", "d'")

    csl_card = mapping_to_source_card(
        {
            "source_id": "ndp2",
            "type": "book",
            "authors": [{"family": "al-Mansoor", "non_dropping_particle": "al-", "given": "Tariq"}],
            "year": "2024",
            "title": "Arid basin hydrology",
            "publisher": "Northbridge Press",
        }
    )
    assert (csl_card.authors[0].family, csl_card.authors[0].non_dropping_particle) == (
        "Mansoor",
        "al-",
    )
    assert join_initials_first_names((arabic, apostrophe)) == "T. al-Mansoor and L. d'Angelo"
    assert join_initials_first_names((already_prefixed,)) == "T. al-Mansoor"

    for valid in ("al-Mansoor", "el-Sayed", "d'Angelo", "l'Étranger"):
        assert is_plausible_author_phrase(valid), valid
    for non_author_prose in ("co-Author", "non-European", "al-ready", "re-Examined", "it's"):
        assert not is_plausible_author_phrase(non_author_prose), non_author_prose

    for style_id in ALL_STYLES:
        plugin = get_style(style_id)
        plan = plugin.plan_document((rt,))
        bib = plugin.render_bibliography(plan)[0].text
        cit = plugin.render_cluster(
            CitationCluster("c1", "parenthetical", (CitationItem("ndp1"),)), plan
        ).inline_text
        assert "al-Mansoor" in bib and "al- Mansoor" not in bib
        assert "al-Mansoor" in cit and "al- Mansoor" not in cit


@pytest.mark.parametrize("style_id", ALL_STYLES)
def test_section_f_ten_naming_traditions_docx_all_styles(tmp_path: Path, style_id: str) -> None:
    cards = _load_fixture_group("section_f")
    docx_path, body_paras, ref_paras, italic_runs = _render_and_validate_docx(
        tmp_path,
        style_id,
        "Global Infrastructure Naming Traditions",
        cards,
        lambda sids: (
            [
                (
                    f"Earlier analysis by @{sids['sf_arabic']} documents desert aquifers."
                    if c.source_id == "sf_arabic"
                    else f"Comparative evidence documents regional infrastructure resilience [@{sids[c.source_id]}]."
                )
                for c in cards
            ]
            + [
                f"Follow-up hydrology findings confirm the earlier reserve model [@{sids['sf_arabic']}]."
            ]
        ),
    )
    body_text, refs_text = "\n".join(body_paras), "\n".join(ref_paras)
    assert len(ref_paras) == 10
    sep = " " if style_id == "harvard_au" else ", "
    assert "al-Mansoor (2023)" in body_text
    for name, yr, ref_author in (
        ("al-Mansoor", 2023, "al-Mansoor, T"),
        ("U Kyaw Zin", 2022, "U Kyaw Zin"),
        ("Chen Wei-Lin", 2024, "Chen Wei-Lin"),
        ("Subramanian", 2021, "Subramanian, K"),
        ("Takahashi", 2020, "Takahashi, H"),
        ("Faridah binti Osman", 2023, "Faridah binti Osman"),
        ("da Silva Ferreira", 2022, "da Silva Ferreira, A"),
        ("Mendoza Vargas", 2024, "Mendoza Vargas, C"),
        ("Somchai Wattanakul", 2021, "Somchai Wattanakul"),
        ("Tran Van Minh", 2023, "Tran Van Minh"),
    ):
        assert f"({name}{sep}{yr})" in body_text, (style_id, name)
        assert ref_author in refs_text, (style_id, ref_author)

    assert "al- Mansoor" not in body_text and "al- Mansoor" not in refs_text
    italic_joined = " | ".join(italic_runs)
    for title in (
        "Desert hydrology and municipal reservoirs",
        "Asian Transport Quarterly",
        "Water Policy Journal",
        "Coastal Ecology Review",
        "Mekong Environmental Studies",
    ):
        assert title in italic_joined, (style_id, title)

    report = check(docx_path, style_id=style_id)
    assert report.verdict == "ready", (style_id, report.verdict, report.issues)
    assert report.coverage.references_scanned == 10


@pytest.mark.parametrize("style_id", ALL_STYLES)
def test_messy_realworld_metadata_docx_all_styles(tmp_path: Path, style_id: str) -> None:
    many_card = SourceCard(
        source_id="m_22",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=tuple(
            Contributor(family=f"Author{i:02d}", given=f"Given{i:02d}") for i in range(1, 23)
        ),
        published_date=PartialDate(year=2024),
        title="Multicentre water quality monitoring across twenty catchments",
        container_title="Environmental Systems Review",
        volume="9",
        issue="1",
        pages="12-28",
        doi="10.5555/example.many2024",
    )
    cards = (*_load_fixture_group("messy_metadata"), many_card)
    docx_path, body_paras, ref_paras, italic_runs = _render_and_validate_docx(
        tmp_path,
        style_id,
        "Messy Metadata Stress Review",
        cards,
        lambda sids: [
            (
                f"Initial guidance [@{sids[c.source_id]}] is reinforced in later audits [@{sids[c.source_id]}]."
                if c.source_id == "m_org"
                else f"Empirical observations from {c.source_id} confirm policy patterns [@{sids[c.source_id]}]."
            )
            for c in cards
        ],
    )
    body_text, refs_text = "\n".join(body_paras), "\n".join(ref_paras)
    assert len(ref_paras) == len(cards)
    assert "Urban flood resilience and NATO infrastructure policy in 2024" in refs_text
    assert "URBAN FLOOD RESILIENCE" not in refs_text

    if style_id == "harvard_ctr":
        assert "(Bramwell, no date)" in body_text
        assert "(Maritime Safety Authority (MSA), 2023)" in body_text and "(MSA, 2023)" in body_text
        assert "(Author01 et al., 2024)" in body_text and "et al." in italic_runs
        assert "Author20, G." in refs_text and "Author22, G." in refs_text
        assert 'Why "smart" grids fail? A field review: lessons from 2022.' in refs_text
        assert "(Delgado, 2023a)" in body_text and "(Delgado, 2023b)" in body_text
    elif style_id == "apa7":
        assert "(Bramwell, n.d.)" in body_text
        assert "(Maritime Safety Authority [MSA], 2023)" in body_text and "(MSA, 2023)" in body_text
        assert "(Author01 et al., 2024)" in body_text
        assert "Author19, G., ... Author22, G." in refs_text and "Author20, G." not in refs_text
        assert 'Why "smart" grids fail? A field review: Lessons from 2022.' in refs_text
        assert "(Delgado, 2023a)" in body_text and "(Delgado, 2023b)" in body_text
    else:
        assert "(Bramwell n.d.)" in body_text
        assert "(Maritime Safety Authority 2023)" in body_text and "(MSA 2023)" in body_text
        assert "(Author01 et al. 2024)" in body_text
        assert "Author20, G" in refs_text and "& Author22, G" in refs_text
        assert 'Why "smart" grids fail? A field review: lessons from 2022,' in refs_text
        assert "(Delgado 2023a)" in body_text and "(Delgado 2023b)" in body_text

    assert "Handbook of municipal archive standards" in refs_text
    assert "2023a" in refs_text and "2023b" in refs_text
    report = check(docx_path, style_id=style_id)
    assert report.verdict == "ready", (style_id, report.verdict, report.issues)
    assert report.coverage.references_scanned == len(cards)


def test_v050_australian_legal_agps_and_unsw_ai_docx(tmp_path: Path) -> None:
    cards = _load_fixture_group("au_legal_agps")
    docx_path, body_paras, ref_paras, italic_runs = _render_and_validate_docx(
        tmp_path,
        "harvard_au",
        "Australian Legal and AGPS Review",
        cards,
        lambda sids: [
            f"Coastal protections operate under Commonwealth law [@{sids['au_cth']}, s. 14] and state law [@{sids['au_nsw']}, s. 9].",
            f"Appellate courts clarified liability [@{sids['au_clr']}; @{sids['au_hca']}].",
            f"Compliance uses national standards [@{sids['au_std']}], microdata [@{sids['au_dataset']}], and AI guidance [@{sids['au_ai']}].",
        ],
    )
    body_text, refs_text, italic_joined = (
        "\n".join(body_paras),
        "\n".join(ref_paras),
        " | ".join(italic_runs),
    )
    for cite in (
        "(Coastal Protection Act 2019 (Cth), s. 14)",
        "(Water Management Act 2000 (NSW), s. 9)",
        "Northbridge Council v Riverfront Holdings 2021",
        "Harbour Authority v Coastal Energy 2023",
    ):
        assert cite in body_text, cite

    for ref in (
        "Coastal Protection Act 2019 (Cth).",
        "Water Management Act 2000 (NSW).",
        "Northbridge Council v Riverfront Holdings (2021) 270 CLR 145.",
        "Harbour Authority v Coastal Energy [2023] HCA 12.",
        "Standards Australia 2022, Urban stormwater drainage design, AS/NZS 3500.3:2022, Standards Australia, Sydney.",
        "Australian Bureau of Statistics 2024, Coastal rainfall monitoring series, version 2.0, Cat. no. 4610.0, dataset, ABS DataLab, DOI:10.5555/example.abs4610.",
        "OpenAI. 2025, ChatGPT [Large language model], Retrieved February 27, 2025, from https://example.org/chatgpt/.",
    ):
        assert ref in refs_text, ref

    for italic in (
        "Coastal Protection Act 2019",
        "Water Management Act 2000",
        "Northbridge Council v Riverfront Holdings",
        "Harbour Authority v Coastal Energy",
        "Urban stormwater drainage design",
        "ChatGPT",
    ):
        assert italic in italic_joined, italic

    report = check(docx_path, style_id="harvard_au")
    assert report.verdict == "ready", (report.verdict, report.issues)
    assert report.coverage.references_scanned == len(cards)
