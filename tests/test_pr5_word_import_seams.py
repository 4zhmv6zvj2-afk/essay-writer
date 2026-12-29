"""Direct unit, security, and round-trip tests for PR 5 word_import seams.

Covers:
- Deepened ``word/docx_primitives.py`` OOXML comment, reply, resolved-state, anchor,
  XXE/oversized-XML, and ZIP traversal/symlink guards.
- Unified ``citations/camp_cite_adapter.py`` author-date parsing and planned citation
  surface seams across ``harvard_ctr``, ``apa7``, and ``harvard_au``.
- End-to-end ``engine/word_import.py`` round-trips across all three supported styles.
"""

from __future__ import annotations

import io
import stat
import time
import warnings
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from lxml import etree

from essay_writer.citations.camp_cite_adapter import (
    clause_floor_before,
    iter_paren_spans,
    no_date_year_key,
    normalize_year_key,
    org_acronyms,
    parse_author_date_citations,
    plan_citation_surfaces,
    quote_spans,
    split_trailing_org_acronym,
    strip_possessive_suffix,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    RubricRow,
    WordBand,
)
from essay_writer.domain.manuscript_codec import manuscript_to_markdown
from essay_writer.engine.word_import import import_edited_word_manuscript
from essay_writer.word.docx_primitives import (
    MAX_COMMENTS_XML_BYTES,
    extract_docx_comments,
    extract_docx_comments_from_bytes,
    validate_docx_archive,
)
from essay_writer.word.tutor_comments import TutorComment

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
_W15_NS = "http://schemas.microsoft.com/office/word/2012/wordml"
_W = f"{{{_W_NS}}}"
_W14 = f"{{{_W14_NS}}}"
_W15 = f"{{{_W15_NS}}}"


def _build_base_docx(path: Path, headings_and_paras: list[tuple[str, str]]) -> Path:
    doc = Document()
    for heading, para in headings_and_paras:
        if heading:
            doc.add_heading(heading, level=1)
        if para:
            doc.add_paragraph(para)
    doc.save(str(path))
    return path


def _inject_parts(
    source_docx: Path,
    dest_docx: Path,
    *,
    extra_parts: dict[str, bytes],
    replace_document_xml: bytes | None = None,
) -> Path:
    with zipfile.ZipFile(source_docx, "r") as zin:
        with zipfile.ZipFile(dest_docx, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if item.filename in extra_parts:
                    continue
                if replace_document_xml is not None and item.filename == "word/document.xml":
                    zout.writestr("word/document.xml", replace_document_xml)
                else:
                    zout.writestr(item, zin.read(item.filename))
            for name, payload in extra_parts.items():
                zout.writestr(name, payload)
    return dest_docx


def _make_comments_xml(entries: list[dict[str, Any]]) -> bytes:
    root = etree.Element(f"{_W}comments", nsmap={"w": _W_NS, "w14": _W14_NS})
    for entry in entries:
        attrs = {f"{_W}id": str(entry["id"])}
        if entry.get("author") is not None:
            attrs[f"{_W}author"] = str(entry["author"])
        if entry.get("date") is not None:
            attrs[f"{_W}date"] = str(entry["date"])
        c_el = etree.SubElement(root, f"{_W}comment", attrs)
        p_attrs: dict[str, str] = {}
        if entry.get("para_id"):
            p_attrs[f"{_W14}paraId"] = str(entry["para_id"])
        p_el = etree.SubElement(c_el, f"{_W}p", p_attrs)
        r_el = etree.SubElement(p_el, f"{_W}r")
        t_el = etree.SubElement(r_el, f"{_W}t")
        t_el.text = str(entry["text"])
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def _make_comments_extended_xml(entries: list[dict[str, Any]]) -> bytes:
    root = etree.Element(f"{_W15}commentsEx", nsmap={"w15": _W15_NS})
    for entry in entries:
        attrs = {f"{_W15}paraId": str(entry["para_id"])}
        if entry.get("parent_para_id"):
            attrs[f"{_W15}paraIdParent"] = str(entry["parent_para_id"])
        if entry.get("done") is not None:
            attrs[f"{_W15}done"] = "1" if entry["done"] else "0"
        etree.SubElement(root, f"{_W15}commentEx", attrs)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def _wrap_comment_range(
    p_el: Any, comment_id: str, prefix: str, anchored: str, suffix: str
) -> None:
    p_pr = p_el.find(f"{_W}pPr")
    for child in list(p_el):
        if child is not p_pr:
            p_el.remove(child)
    if prefix:
        r0 = etree.SubElement(p_el, f"{_W}r")
        t0 = etree.SubElement(r0, f"{_W}t")
        t0.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        t0.text = prefix
    etree.SubElement(p_el, f"{_W}commentRangeStart", {f"{_W}id": comment_id})
    r1 = etree.SubElement(p_el, f"{_W}r")
    t1 = etree.SubElement(r1, f"{_W}t")
    t1.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    t1.text = anchored
    etree.SubElement(p_el, f"{_W}commentRangeEnd", {f"{_W}id": comment_id})
    r_ref = etree.SubElement(p_el, f"{_W}r")
    etree.SubElement(r_ref, f"{_W}commentReference", {f"{_W}id": comment_id})
    if suffix:
        r2 = etree.SubElement(p_el, f"{_W}r")
        t2 = etree.SubElement(r2, f"{_W}t")
        t2.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        t2.text = suffix


# ---------------------------------------------------------------------------
# 1. Deepened word/docx_primitives.py comment/anchor/security seam tests
# ---------------------------------------------------------------------------


def test_docx_primitives_extracts_valid_comments_replies_and_resolved_state(
    tmp_path: Path,
) -> None:
    base = _build_base_docx(
        tmp_path / "base.docx",
        [
            ("Introduction", "Placeholder paragraph."),
            ("Discussion", "Second paragraph."),
        ],
    )
    loaded = Document(str(base))
    _wrap_comment_range(
        loaded.paragraphs[1]._p,
        comment_id="0",
        prefix="Evidence shows ",
        anchored="cordon pricing reduces congestion",
        suffix=" during rush hour.",
    )
    doc_xml = etree.tostring(loaded.element, xml_declaration=True, encoding="UTF-8")

    comments_xml = _make_comments_xml(
        [
            {
                "id": "0",
                "author": "Dr. Tutor",
                "date": "2026-04-01T09:15:00Z",
                "para_id": "11111111",
                "text": "Cite the exact percentage reduction here.",
            },
            {
                "id": "1",
                "author": "Student Reply",
                "date": "2026-04-02T11:00:00Z",
                "para_id": "22222222",
                "text": "Added the 18% figure from London data.",
            },
        ]
    )
    comments_ex_xml = _make_comments_extended_xml(
        [
            {"para_id": "11111111", "done": True},
            {"para_id": "22222222", "parent_para_id": "11111111", "done": True},
        ]
    )
    target = _inject_parts(
        base,
        tmp_path / "with_replies.docx",
        extra_parts={
            "word/comments.xml": comments_xml,
            "word/commentsExtended.xml": comments_ex_xml,
        },
        replace_document_xml=doc_xml,
    )

    comments = extract_docx_comments(target)
    assert len(comments) == 2
    assert all(isinstance(c, TutorComment) for c in comments)

    parent, reply = comments
    assert parent.author == "Dr. Tutor"
    assert parent.quoted_excerpt == "cordon pricing reduces congestion"
    assert parent.section_heading == "Introduction"
    assert parent.resolved is True

    # Reply inherits parent anchor excerpt and heading when unanchored directly in document.xml.
    assert reply.author == "Student Reply"
    assert reply.quoted_excerpt == "cordon pricing reduces congestion"
    assert reply.section_heading == "Introduction"
    assert reply.resolved is True

    # Direct bytes helper matches file helper.
    from_bytes = extract_docx_comments_from_bytes(target.read_bytes())
    assert from_bytes == comments


def test_docx_primitives_rejects_missing_malformed_xxe_oversized_traversal_and_symlinks(
    tmp_path: Path,
) -> None:
    base = _build_base_docx(tmp_path / "plain.docx", [("Introduction", "Body text.")])

    # Missing comments.xml -> empty tuple
    assert extract_docx_comments(base) == ()

    # Malformed comments.xml -> empty tuple
    bad_xml = _inject_parts(
        base,
        tmp_path / "malformed.docx",
        extra_parts={"word/comments.xml": b"<w:comments><w:comment w:id='0'><w:p>"},
    )
    assert extract_docx_comments(bad_xml) == ()

    # XXE (UTF-8 and UTF-16LE) -> refused at archive validation and empty at byte parser
    xxe_utf8 = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<!DOCTYPE foo [ <!ENTITY xxe SYSTEM "file:///etc/passwd"> ]>'
        b'<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b'<w:comment w:id="0"><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:comment>'
        b"</w:comments>"
    )
    xxe_docx = _inject_parts(
        base, tmp_path / "xxe.docx", extra_parts={"word/comments.xml": xxe_utf8}
    )
    with pytest.raises(ValueError, match="disallowed XML"):
        extract_docx_comments(xxe_docx)
    assert extract_docx_comments_from_bytes(xxe_docx.read_bytes()) == ()

    xxe_utf16 = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<!DOCTYPE foo [ <!ENTITY xxe SYSTEM "file:///etc/passwd"> ]>'
        '<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:comment w:id="0"><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:comment>'
        "</w:comments>"
    ).encode("utf-16le")
    xxe16_docx = _inject_parts(
        base, tmp_path / "xxe16.docx", extra_parts={"word/comments.xml": xxe_utf16}
    )
    with pytest.raises(ValueError, match="disallowed XML"):
        extract_docx_comments(xxe16_docx)
    assert extract_docx_comments_from_bytes(xxe16_docx.read_bytes()) == ()

    # Oversized comments.xml: deflated repetitive payload trips zip-bomb ratio guard;
    # stored payload tests MAX_COMMENTS_XML_BYTES bound directly.
    big_xml = _make_comments_xml(
        [{"id": "0", "author": "Tutor", "text": "X" * (MAX_COMMENTS_XML_BYTES + 1024)}]
    )
    big_docx = _inject_parts(
        base, tmp_path / "oversized.docx", extra_parts={"word/comments.xml": big_xml}
    )
    with pytest.raises(ValueError, match="compressed"):
        extract_docx_comments(big_docx)
    big_stored_buf = io.BytesIO()
    with (
        zipfile.ZipFile(base, "r") as zin,
        zipfile.ZipFile(big_stored_buf, "w", compression=zipfile.ZIP_STORED) as zout,
    ):
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        zout.writestr("word/comments.xml", big_xml)
    big_stored = tmp_path / "oversized-stored.docx"
    big_stored.write_bytes(big_stored_buf.getvalue())
    assert extract_docx_comments(big_stored) == ()

    # Filesystem symlink -> refused
    sym = tmp_path / "symlink.docx"
    sym.symlink_to(base)
    with pytest.raises(ValueError, match="symlink"):
        extract_docx_comments(sym)

    # ZIP path traversal member -> refused by validate_docx_archive & extract_docx_comments
    traversal_buf = io.BytesIO()
    with zipfile.ZipFile(base, "r") as zin:
        with zipfile.ZipFile(traversal_buf, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            zout.writestr("../escape.xml", b"<x/>")
    traversal_docx = tmp_path / "traversal.docx"
    traversal_docx.write_bytes(traversal_buf.getvalue())
    with pytest.raises(ValueError, match=r"traversal|unsafe"):
        validate_docx_archive(traversal_docx)
    with pytest.raises(ValueError, match=r"traversal|unsafe"):
        extract_docx_comments(traversal_docx)

    # ZIP symlink entry -> refused by validate_docx_archive & extract_docx_comments
    zip_symlink_buf = io.BytesIO()
    with zipfile.ZipFile(base, "r") as zin:
        with zipfile.ZipFile(zip_symlink_buf, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            link_info = zipfile.ZipInfo("word/comments.xml")
            link_info.create_system = 3
            link_info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zout.writestr(link_info, b"/etc/passwd")
    zip_symlink_docx = tmp_path / "zip_symlink.docx"
    zip_symlink_docx.write_bytes(zip_symlink_buf.getvalue())
    with pytest.raises(ValueError, match="symlink"):
        validate_docx_archive(zip_symlink_docx)
    with pytest.raises(ValueError, match="symlink"):
        extract_docx_comments(zip_symlink_docx)


# ---------------------------------------------------------------------------
# 2. Unified citations/camp_cite_adapter.py author-date parsing seam tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("style", ["harvard_ctr", "apa7", "harvard_au"])
def test_camp_cite_adapter_parses_author_date_spans_across_styles(style: str) -> None:
    prose = (
        'A direct quote "(Quoted, 1999)" is skipped, while Smith (2020) and '
        "earlier studies (Smith, 2020, p. 14; Jones & Lee, 2021, pp. 3-5) agree. "
        "Freud (1900, cited in Smith, 2020, p. 12) also applies."
    )
    cands = parse_author_date_citations(prose, referencing_style=style)
    raws = [c.raw_text for c in cands]
    assert "(Quoted, 1999)" not in raws
    assert "Smith (2020)" in raws
    assert "(Smith, 2020, p. 14; Jones & Lee, 2021, pp. 3-5)" in raws
    assert "Freud (1900, cited in Smith, 2020, p. 12)" in raws


def test_camp_cite_adapter_primitives_behaviour() -> None:
    assert quote_spans('He said "one" and \u201ctwo\u201d.') == [(8, 13), (18, 23)]
    assert [
        (s, e, inner) for s, e, inner in iter_paren_spans("A (Privacy Act 1988 (Cth)) end")
    ] == [(2, 26, "Privacy Act 1988 (Cth)")]
    assert strip_possessive_suffix("Smith's") == ("Smith", True)
    assert strip_possessive_suffix("Jones\u2019") == ("Jones", True)
    assert strip_possessive_suffix("Clark et al.'s") == ("Clark et al.", True)
    assert strip_possessive_suffix("Smith") == ("Smith", False)

    assert normalize_year_key("no date") == no_date_year_key()
    assert normalize_year_key("n.d.") == no_date_year_key()
    assert normalize_year_key("no date a") == normalize_year_key("n.d.-a")
    assert normalize_year_key("in press a") == normalize_year_key("in press-a")
    assert normalize_year_key("2020a") == "2020a"

    assert "WHO" in org_acronyms("World Health Organization")
    assert "DoH" in org_acronyms("Department of Health")
    assert "ONS" in org_acronyms("Office for National Statistics (ONS)")

    # Clause floor preserves initials and abbreviations before narrative year
    sample = "Prior sentence. Dr. J. Smith et al. (2020) argued this."
    p_start = sample.index("(2020)")
    floor = clause_floor_before(sample, p_start)
    assert sample[floor:p_start].strip() == "Dr. J. Smith et al."


@pytest.mark.parametrize("style", ["harvard_ctr", "apa7", "harvard_au"])
def test_camp_cite_adapter_plan_citation_surfaces_exposes_disambiguation_and_legislation(
    style: str,
) -> None:
    records = (
        EvidenceRecord(
            source_id="S1",
            title="Alpha Study",
            authors=("Smith, Alice",),
            year="2020",
        ),
        EvidenceRecord(
            source_id="S2",
            title="Beta Study",
            authors=("Smith, Alice",),
            year="2020",
        ),
        EvidenceRecord(
            source_id="S3",
            title="Undated Report",
            authors=("World Health Organization",),
            year="",
            organisation_abbreviation="WHO",
        ),
        EvidenceRecord(
            source_id="S4",
            title="Personal Data (Privacy) Ordinance",
            authors=(),
            year="",
            source_type="legislation",
            short_title="PDPO",
        ),
    )
    surfaces = plan_citation_surfaces(records, referencing_style=style)
    assert surfaces["S1"].year_suffix == "a"
    assert surfaces["S2"].year_suffix == "b"
    assert "2020a" in surfaces["S1"].rendered_years
    assert "2020b" in surfaces["S2"].rendered_years
    assert no_date_year_key() in {normalize_year_key(y) for y in surfaces["S3"].rendered_years}
    assert surfaces["S4"].is_legislation is True
    assert surfaces["S4"].title_only_surfaces


# ---------------------------------------------------------------------------
# 3. Round-trip word_import tests across harvard_ctr, apa7, and harvard_au
# ---------------------------------------------------------------------------


def _sample_evidence() -> EvidenceCatalog:
    return EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing",
                authors=("Smith, Jane",),
                year="2020",
            ),
            EvidenceRecord(
                source_id="S2",
                title="Transit Equity in Practice",
                authors=("Smith, Jane", "Jones, Paul"),
                year="2021",
            ),
            EvidenceRecord(
                source_id="S3",
                title="Global Air Quality Guidance",
                authors=("World Health Organization",),
                year="",
                organisation_abbreviation="WHO",
            ),
            EvidenceRecord(
                source_id="S4",
                title="Duplicate Author First",
                authors=("Patel, Ravi",),
                year="2022",
            ),
            EvidenceRecord(
                source_id="S5",
                title="Duplicate Author Second",
                authors=("Patel, Ravi",),
                year="2022",
            ),
        )
    )


def _sample_contract(style: str) -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban congestion pricing policies.",
        word_band=WordBand(min_words=100, max_words=2000, target_words=1000),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction", "Discussion"),
        rubric_criteria=(
            RubricRow(
                criterion="Argument",
                weight_percent=100.0,
                top_band_description="Clear analysis.",
            ),
        ),
        gather_floor=5,
        referencing_style=style,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("style", "undated_tok", "pair_paren"),
    [
        ("harvard_ctr", "no date", "(Smith, 2020, p. 14; Smith and Jones, 2021, pp. 3-5)"),
        ("apa7", "n.d.", "(Smith, 2020, p. 14; Smith & Jones, 2021, pp. 3-5)"),
        ("harvard_au", "n.d.", "(Smith 2020, p. 14; Smith & Jones 2021, pp. 3-5)"),
    ],
)
def test_word_import_round_trip_across_all_three_styles(
    tmp_path: Path,
    style: str,
    undated_tok: str,
    pair_paren: str,
) -> None:
    docx_path = _build_base_docx(
        tmp_path / f"draft_{style}.docx",
        [
            (
                "Introduction",
                f"Smith (2020) shows early gains, and Smith's (2020) findings match {pair_paren}. "
                f"Smith and Jones (2021) also report strong equity outcomes, while WHO ({undated_tok}) "
                "sets baseline health thresholds.",
            ),
            (
                "Discussion",
                "Freud (1900, cited in Smith, 2020, p. 14) frames the historical view. "
                "However, ambiguous work (Patel, 2022) and unknown work (Unknown, 2019) stay raw.",
            ),
        ],
    )
    # Attach a tutor comment with resolved state as well.
    loaded = Document(str(docx_path))
    _wrap_comment_range(
        loaded.paragraphs[1]._p,
        comment_id="5",
        prefix="",
        anchored=loaded.paragraphs[1].text,
        suffix="",
    )
    doc_xml = etree.tostring(loaded.element, xml_declaration=True, encoding="UTF-8")
    comments_xml = _make_comments_xml(
        [
            {
                "id": "5",
                "author": "Dr. Reviewer",
                "date": "2026-04-03T12:00:00Z",
                "para_id": "AAAAAAAA",
                "text": "Strong synthesis across styles.",
            }
        ]
    )
    comments_ex = _make_comments_extended_xml([{"para_id": "AAAAAAAA", "done": False}])
    final_docx = _inject_parts(
        docx_path,
        tmp_path / f"draft_{style}_commented.docx",
        extra_parts={
            "word/comments.xml": comments_xml,
            "word/commentsExtended.xml": comments_ex,
        },
        replace_document_xml=doc_xml,
    )

    result = import_edited_word_manuscript(
        final_docx,
        sequence_id="seq-pr5-test",
        contract=_sample_contract(style),
        evidence=_sample_evidence(),
        parent_manuscript=None,
        referencing_style=style,
    )

    full_md = manuscript_to_markdown(result.manuscript)
    intro_text = "\n\n".join(
        " ".join(s.text for s in para) for para in result.manuscript.sections[0].paragraphs
    )
    disc_text = "\n\n".join(
        " ".join(s.text for s in para) for para in result.manuscript.sections[1].paragraphs
    )
    assert "## Introduction" in full_md
    assert "## Discussion" in full_md

    assert "@S1" in intro_text
    assert "Smith's [@S1]" in intro_text
    assert "[@S1, p. 14; @S2, pp. 3-5]" in intro_text
    assert "@S2" in intro_text
    assert "@S3" in intro_text
    assert "[Freud, 1900, cited in @S1, p. 14]" in disc_text
    # Ambiguous (Patel, 2022 has S4/S5) and unrecognized stay untouched and are reported!
    assert "(Patel, 2022)" in disc_text
    assert "(Unknown, 2019)" in disc_text
    assert "(Patel, 2022)" in result.unrecognized_citations
    assert "(Unknown, 2019)" in result.unrecognized_citations
    assert result.relinked_citations >= 6
    assert len(result.tutor_comments) == 1
    assert result.tutor_comments[0].author == "Dr. Reviewer"
    assert result.tutor_comments[0].resolved is False


def test_clause_floor_and_relinking_stay_linear_on_adversarial_paragraphs(
    tmp_path: Path,
) -> None:
    """Adversarial whitespace, repeated parentheticals, and author qualifiers stay strictly linear."""
    evidence = EvidenceCatalog(
        records=(
            *_sample_evidence().records,
            EvidenceRecord(
                source_id="S6",
                title="Edited Urban Reader",
                authors=("Brown, Alice (ed.)",),
                year="2018",
            ),
            EvidenceRecord(
                source_id="S7",
                title="Global Standards",
                authors=("World Health Organization (WHO)",),
                year="2023",
            ),
            EvidenceRecord(
                source_id="S8",
                title="Generational Suffix Study",
                authors=("King, Martin Jr.",),
                year="2017",
            ),
            EvidenceRecord(
                source_id="S9",
                title="Whitespace-Padded Author Source",
                authors=((" " * 2_000) + "Taylor" + (" " * 2_000),),
                year="2016",
            ),
        )
    )

    for payload in (". (2020) " * 2_000, "a (2020) " * 2_000):
        t0 = time.process_time()
        pos = payload.find("(2020)")
        while pos != -1:
            floor = clause_floor_before(payload, pos)
            assert pos - floor <= 512
            pos = payload.find("(2020)", pos + 6)
        assert (time.process_time() - t0) < 1.5

    adversarial_docx = _build_base_docx(
        tmp_path / "adversarial.docx",
        [
            ("Introduction", (" " * 5_000) + "Lead text. " + (". (2020) " * 2_000)),
            ("Discussion", "a (2020) " * 2_000),
        ],
    )
    t0 = time.process_time()
    adv_res = import_edited_word_manuscript(
        adversarial_docx,
        sequence_id="seq-pr5-adv",
        contract=_sample_contract("harvard_ctr"),
        evidence=evidence,
        parent_manuscript=None,
        referencing_style="harvard_ctr",
    )
    elapsed = time.process_time() - t0
    assert elapsed < 2.5, f"Non-linear runtime on adversarial .docx: {elapsed:.3f}s"
    assert adv_res.relinked_citations == 0

    # Whitespace-only organisation input must not backtrack.
    t0 = time.process_time()
    assert org_acronyms(" " * 50_000) == set()
    assert split_trailing_org_acronym(" " * 50_000) == ("", "")
    assert (time.process_time() - t0) < 0.5

    # Abbreviations (et al., Dr., U.S.) remain intact across clause_floor_before.
    for sample, expected_prefix in (
        ("Earlier note. Dr. Smith (2020) argued this.", "Dr. Smith"),
        ("Earlier note. Smith et al. (2020) argued this.", "Smith et al."),
        (
            "Earlier note. U.S. Department of Health (2020) argued this.",
            "U.S. Department of Health",
        ),
    ):
        p_start = sample.index("(2020)")
        floor = clause_floor_before(sample, p_start)
        assert sample[floor:p_start].strip() == expected_prefix

    # Normal narrative, editorial, org-acronym, and generational-suffix citations still re-link cleanly.
    qual_docx = _build_base_docx(
        tmp_path / "qualifiers.docx",
        [
            (
                "Introduction",
                "Background. Dr. Smith (2020) and Smith and Jones (2021) confirmed the trend. "
                "Further analysis (Brown, 2018; WHO, 2023; King, 2017) aligns with Brown (2018) "
                "and King Jr. (2017).",
            ),
            ("Discussion", "Closing synthesis (Smith, 2020)."),
        ],
    )
    qual_res = import_edited_word_manuscript(
        qual_docx,
        sequence_id="seq-pr5-qual",
        contract=_sample_contract("harvard_ctr"),
        evidence=evidence,
        parent_manuscript=None,
        referencing_style="harvard_ctr",
    )
    intro_out = "\n\n".join(
        " ".join(s.text for s in para) for para in qual_res.manuscript.sections[0].paragraphs
    )
    assert "@S1" in intro_out
    assert "@S2" in intro_out
    assert "[@S6; @S7; @S8]" in intro_out
    assert "@S6" in intro_out
    assert "@S8" in intro_out


def test_archive_security_hardening_symlink_ancestor_doctype_dups_and_ratio(
    tmp_path: Path,
) -> None:
    from essay_writer.word.docx_primitives import open_docx_safe, read_docx_bytes_bounded

    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    base = _build_base_docx(real_dir / "essay.docx", [("Introduction", "Body prose.")])

    # Symlinked ancestor directory refused (matching execute_roll_forward_payload).
    sym_dir = tmp_path / "sym_dir"
    sym_dir.symlink_to(real_dir)
    with pytest.raises(ValueError, match="symlink"):
        read_docx_bytes_bounded(sym_dir / "essay.docx")
    with pytest.raises(ValueError, match="symlink"):
        import_edited_word_manuscript(
            sym_dir / "essay.docx",
            sequence_id="seq-sym-anc",
            contract=_sample_contract("harvard_ctr"),
            evidence=_sample_evidence(),
            parent_manuscript=None,
        )

    # <!DOCTYPE / <!ENTITY in word/document.xml rejected across UTF-8, UTF-16LE/BE, UTF-32LE/BE.
    for enc in ("utf-8", "utf-16le", "utf-16be", "utf-32le", "utf-32be"):
        doc_xml = (
            '<?xml version="1.0"?>'
            '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            f'<w:document xmlns:w="{_W_NS}"><w:body/></w:document>'
        ).encode(enc)
        bad_doc = _inject_parts(
            base,
            tmp_path / f"doctype-{enc}.docx",
            extra_parts={"word/document.xml": doc_xml},
        )
        with pytest.raises(ValueError, match="disallowed XML"):
            validate_docx_archive(bad_doc)
        with pytest.raises(ValueError, match="disallowed XML"):
            open_docx_safe(bad_doc)

    # Duplicate ZIP member names (exact, case-variant, and normalized path tricks) rejected.
    for dup_name in (
        "word/comments.xml",
        "WORD/COMMENTS.XML",
        "word/./comments.xml",
        "word//comments.xml",
        "word/comments.xml/",
    ):
        dup_buf = io.BytesIO()
        with zipfile.ZipFile(base, "r") as zin, zipfile.ZipFile(dup_buf, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            zout.writestr("word/comments.xml", b"<w:comments/>")
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="Duplicate name:", category=UserWarning)
                zout.writestr(dup_name, b"<w:comments/>")
        dup_docx = tmp_path / f"dup-{dup_name.replace('/', '_').replace('.', '_')}.docx"
        dup_docx.write_bytes(dup_buf.getvalue())
        with pytest.raises(ValueError, match=r"duplicate|unsafe"):
            validate_docx_archive(dup_docx)

    # Trailing-space .xml, .vml, and trailing-slash XML/rels entries carrying DOCTYPE/ENTITY are rejected,
    # while a genuine directory entry like word/ remains accepted.
    for part_name in (
        "word/document.xml ",
        "word/drawings/vmlDrawing1.vml",
        "word/comments.xml/",
        "word/extra.xml/",
        "word/extra.xml/ ",
    ):
        bad_part_buf = io.BytesIO()
        with zipfile.ZipFile(base, "r") as zin, zipfile.ZipFile(bad_part_buf, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            zout.writestr(
                part_name,
                b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY x "y">]><root/>',
            )
        with pytest.raises(ValueError, match=r"disallowed XML|unsafe"):
            validate_docx_archive(bad_part_buf.getvalue())

    dir_ok_buf = io.BytesIO()
    with zipfile.ZipFile(base, "r") as zin, zipfile.ZipFile(dir_ok_buf, "w") as zout:
        zout.writestr("word/", b"")
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
    validate_docx_archive(dir_ok_buf.getvalue())

    # Spoofed oversized compress_size in central directory header rejected.
    spoof_buf = io.BytesIO()
    with zipfile.ZipFile(base, "r") as zin, zipfile.ZipFile(spoof_buf, "w") as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
    spoof_bytes = bytearray(spoof_buf.getvalue())
    cd_idx = spoof_bytes.find(b"PK\x01\x02")
    assert cd_idx != -1
    # Patch compressed size (offset 20 in central directory header) to exceed archive length.
    spoof_bytes[cd_idx + 20 : cd_idx + 24] = (len(spoof_bytes) + 10_000).to_bytes(4, "little")
    with pytest.raises(ValueError, match="compression header"):
        validate_docx_archive(bytes(spoof_bytes))

    # Multi-member sub-1 MiB split bomb rejected by archive-level ratio check.
    split_buf = io.BytesIO()
    with (
        zipfile.ZipFile(base, "r") as zin,
        zipfile.ZipFile(split_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        chunk_xml = b"<x>" + (b"A" * 500_000) + b"</x>"
        for i in range(10):
            zout.writestr(f"word/customXml/item{i}.xml", chunk_xml)
    with pytest.raises(ValueError, match="compressed"):
        validate_docx_archive(split_buf.getvalue())

    # Relative path under symlinked cwd ancestor directory refused.
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(real_dir)
        mp.setattr(Path, "cwd", classmethod(lambda cls: sym_dir))
        with pytest.raises(ValueError, match="symlink"):
            read_docx_bytes_bounded(Path("essay.docx"))

    # Extreme compression ratio (> 100x once uncompressed > 1 MB) rejected; small parts pass.
    bomb_buf = io.BytesIO()
    with (
        zipfile.ZipFile(base, "r") as zin,
        zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            if item.filename == "word/document.xml":
                payload = (
                    f'<w:document xmlns:w="{_W_NS}"><w:body>'
                    + ("<w:p><w:r><w:t>" + ("A" * 1000) + "</w:t></w:r></w:p>") * 1500
                    + "</w:body></w:document>"
                ).encode()
                zout.writestr(item, payload)
            else:
                zout.writestr(item, zin.read(item.filename))
    bomb_docx = tmp_path / "ratio-bomb.docx"
    bomb_docx.write_bytes(bomb_buf.getvalue())
    with pytest.raises(ValueError, match="compressed"):
        validate_docx_archive(bomb_docx)

    # Small (< 1 MB) repetitive legitimate XML part still passes.
    small_buf = io.BytesIO()
    with (
        zipfile.ZipFile(base, "r") as zin,
        zipfile.ZipFile(small_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            if item.filename == "word/document.xml":
                payload = (
                    f'<w:document xmlns:w="{_W_NS}"><w:body>'
                    + ("<w:p><w:r><w:t>" + ("A" * 500) + "</w:t></w:r></w:p>") * 50
                    + "</w:body></w:document>"
                ).encode()
                zout.writestr(item, payload)
            else:
                zout.writestr(item, zin.read(item.filename))
    validate_docx_archive(small_buf.getvalue())


def test_word_import_tables_notes_smarttags_unicode_locators_and_cover_guards(
    tmp_path: Path,
) -> None:
    from essay_writer.word.docx_primitives import is_page_break_paragraph

    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Transport equity",
                authors=("O'Connor, M.",),
                year="2020",
            ),
            EvidenceRecord(
                source_id="S2",
                title="Transit pricing",
                authors=("Smith, J.",),
                year="2020",
            ),
            EvidenceRecord(
                source_id="S3",
                title="Urban corridors",
                authors=("Smith, K.",),
                year="2020",
            ),
            EvidenceRecord(
                source_id="S4",
                title="Apostrophe negative check",
                authors=("Connor, R.",),
                year="2021",
            ),
        )
    )
    contract = _sample_contract("harvard_au")

    # Deleted page break does NOT count as a page break paragraph; active one does.
    del_pb = etree.fromstring(
        f'<w:p xmlns:w="{_W_NS}"><w:del><w:r><w:br w:type="page"/></w:r></w:del></w:p>'
    )
    live_pb = etree.fromstring(f'<w:p xmlns:w="{_W_NS}"><w:r><w:br w:type="page"/></w:r></w:p>')
    assert is_page_break_paragraph(del_pb) is False
    assert is_page_break_paragraph(live_pb) is True

    # Build a rich .docx testing:
    # - opening body prose with citation before first heading (must NOT be stripped as cover)
    # - smartTag + noBreakHyphen
    # - table cell with citation
    # - zero-width char inside citation
    # - em-dash before narrative author + negative non-author after em-dash + apostrophe guard
    # - colon Roman range + discontinuous comma pages + negative invalid colon tail
    # - CITATION field colon page (positive + negative edited) + narrative field with page
    # - footnote & endnote citations + ignored separator notes
    doc_xml = etree.tostring(
        etree.fromstring(
            f'<w:document xmlns:w="{_W_NS}">'
            "<w:body>"
            "<w:p><w:r><w:t>According to O\u2019Connor (2020) policy varies across districts</w:t></w:r></w:p>"
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Analysis</w:t></w:r></w:p>'
            "<w:p>"
            "<w:r><w:t>Smart </w:t></w:r>"
            '<w:smartTag w:element="cite"><w:r><w:t>O\u2019Connor (2020)</w:t></w:r></w:smartTag>'
            "<w:r><w:t> pages 12</w:t></w:r><w:r><w:noBreakHyphen/></w:r><w:r><w:t>14.</w:t></w:r>"
            "</w:p>"
            "<w:p><w:r><w:t>ZW (O\u2019Connor, 2020\u200b) and Contrast\u2014O\u2019Connor (2020)\u2014shows "
            "and Contrast\u2014Results (2020)\u2014unchanged and O\u2019Connor (2021) stays unlinked.</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>Locators (O\u2019Connor 2020: iv\u2013vi) and (O\u2019Connor, 2020, pp. 12, 15) "
            "and (O\u2019Connor, 2020, pp. 12\u201314, 18) and (O\u2019Connor, 2020, pp. iv, vi) "
            "and bad (O\u2019Connor 2020: invalid) and bad2 (O\u2019Connor, 2020, pp. 12, apple).</w:t></w:r></w:p>"
            "<w:p>"
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> CITATION S2 \\p "14" </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            "<w:r><w:t>(Smith 2020: 14)</w:t></w:r>"
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
            "<w:r><w:t> </w:t></w:r>"
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> CITATION S2 \\p "14" </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            "<w:r><w:t>(Smith 2020: 15)</w:t></w:r>"
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
            "<w:r><w:t> </w:t></w:r>"
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> CITATION S1 \\p "9" </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            "<w:r><w:t>O\u2019Connor (2020, p. 9)</w:t></w:r>"
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
            "</w:p>"
            "<w:tbl><w:tr>"
            "<w:tc><w:p><w:r><w:t>Metric</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>Evidence (O\u2019Connor, 2020, p. 8)</w:t></w:r></w:p></w:tc>"
            "</w:tr></w:tbl>"
            "<w:sectPr/></w:body></w:document>"
        ),
        xml_declaration=True,
        encoding="UTF-8",
    )
    footnotes_xml = etree.tostring(
        etree.fromstring(
            f'<w:footnotes xmlns:w="{_W_NS}">'
            '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:t>SEP_IGNORE</w:t></w:r></w:p></w:footnote>'
            '<w:footnote w:id="1"><w:p><w:r><w:t>Footnote cite (O\u2019Connor, 2020).</w:t></w:r></w:p></w:footnote>'
            "</w:footnotes>"
        ),
        xml_declaration=True,
        encoding="UTF-8",
    )
    endnotes_xml = etree.tostring(
        etree.fromstring(
            f'<w:endnotes xmlns:w="{_W_NS}">'
            '<w:endnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:t>CONT_IGNORE</w:t></w:r></w:p></w:endnote>'
            '<w:endnote w:id="1"><w:p><w:r><w:t>Endnote cite (O\u2019Connor, 2020).</w:t></w:r></w:p></w:endnote>'
            "</w:endnotes>"
        ),
        xml_declaration=True,
        encoding="UTF-8",
    )
    base = _build_base_docx(tmp_path / "rich-base.docx", [("Analysis", "Placeholder.")])
    rich_docx = _inject_parts(
        base,
        tmp_path / "rich-import.docx",
        extra_parts={
            "word/document.xml": doc_xml,
            "word/footnotes.xml": footnotes_xml,
            "word/endnotes.xml": endnotes_xml,
        },
    )

    res = import_edited_word_manuscript(
        rich_docx,
        sequence_id="seq-rich-edge",
        contract=contract,
        evidence=evidence,
        parent_manuscript=None,
        referencing_style="harvard_au",
    )
    assert res.stripped_cover_lines == 0
    full_text = "\n".join(
        " ".join(u.text for u in para) for sec in res.manuscript.sections for para in sec.paragraphs
    )
    assert "According to @S1 policy varies across districts" in full_text
    assert "Smart @S1 pages 12-14." in full_text
    assert "ZW [@S1]" in full_text
    assert "Contrast—@S1—shows" in full_text
    assert "Contrast—Results (2020)—unchanged" in full_text
    assert "O’Connor (2021) stays unlinked." in full_text
    assert "@S4" not in full_text
    assert "[@S1, pp. iv-vi]" in full_text
    assert "[@S1, p. 12; @S1, p. 15]" in full_text
    assert "[@S1, pp. 12-14; @S1, p. 18]" in full_text
    assert "[@S1, p. iv; @S1, p. vi]" in full_text
    assert "(O’Connor 2020: invalid)" in full_text
    assert "(O’Connor, 2020, pp. 12, apple)" in full_text
    from essay_writer.citations.writer_markers import parse_markers

    for expected_marker in (
        "[@S1, p. 12; @S1, p. 15]",
        "[@S1, pp. 12-14; @S1, p. 18]",
        "[@S1, p. iv; @S1, p. vi]",
    ):
        parsed = parse_markers(expected_marker)
        assert parsed.broken == ()
        assert len(parsed.spans) == 1
    assert "[@S2, p. 14]" in full_text
    assert "(Smith 2020: 15)" in full_text
    assert "O’Connor [@S1, p. 9]" in full_text
    assert "Metric | Evidence [@S1, p. 8]" in full_text
    assert "Footnote cite [@S1]." in full_text
    assert "Endnote cite [@S1]." in full_text
    assert "SEP_IGNORE" not in full_text
    assert "CONT_IGNORE" not in full_text


def test_word_import_lookup_subsystem_identity_variants_and_ambiguity() -> None:
    from essay_writer.engine import word_import, word_import_lookup

    assert word_import_lookup.build_citation_lookup is word_import._build_citation_lookup

    assert word_import_lookup.is_corporate_author("World Health Organisation") is True
    assert word_import_lookup.is_corporate_author("WHO") is True
    assert word_import_lookup.is_corporate_author("O\u2019Connor, Liam") is False
    assert {
        v.casefold() for v in word_import_lookup.org_spelling_variants("World Health Organisation")
    } == {"world health organisation", "world health organization"}
    assert word_import_lookup.split_person_entry("Smith, Jean-Luc Jr.") == ("Smith", "Jean-Luc")
    dotted, bare = word_import_lookup.given_initial_forms("Jean-Luc")
    assert "J.-L." in dotted and "JL" in bare

    primary, forms = word_import_lookup.single_author_forms("Smith, Jean-Luc")
    assert primary == "Smith"
    assert "J.-L. Smith" in forms and "Smith, JL" in forms

    corp_record = EvidenceRecord(
        source_id="S1",
        title="Global Health Report",
        authors=["World Health Organisation"],
        year="2023",
        organisation_abbreviation="WHO",
    )
    corp_variants = word_import_lookup.author_variants_for_record(corp_record, "WHO")
    assert "world health organization" in {v.casefold() for v in corp_variants}
    assert "WHO" in corp_variants

    ambig_a = EvidenceRecord(
        source_id="S2",
        title="Urban Transit A",
        authors=["Patel, Asha"],
        year="2022",
    )
    ambig_b = EvidenceRecord(
        source_id="S3",
        title="Urban Transit B",
        authors=["Patel, Dev"],
        year="2022",
    )
    unique_rec = EvidenceRecord(
        source_id="S4",
        title="Local Government Act 2020",
        authors=[],
        year="2020",
        source_type="legislation",
        short_title="Local Gov Act",
        handle="civic_desk",
        other_contributors=[("Lee, Sam", "executive_producer"), ("Chan, Mei", "host")],
    )
    ev = EvidenceCatalog(records=[corp_record, ambig_a, ambig_b, unique_rec])
    lookup = word_import_lookup.build_citation_lookup(ev, referencing_style="harvard_ctr")

    assert lookup.resolve("World Health Organization", "2023") == "S1"
    assert lookup.resolve("WHO", "2023") == "S1"
    assert lookup.resolve("Patel", "2022") is None
    assert lookup.resolve("A. Patel", "2022") == "S2"
    assert lookup.resolve("D. Patel", "2022") == "S3"
    assert lookup.resolve("@civic_desk", "2020") == "S4"
    assert lookup.resolve("Chan", "2020") == "S4"
    assert lookup.resolve("Lee", "2020") is None
    assert lookup.resolve("Jr.", "2022") is None
    assert lookup.resolve_title_only("Local Government Act 2020") == "S4"
    assert lookup.resolve_title_only("Missing Act") is None

    rows = word_import_lookup.evidence_to_harvard_sources([corp_record])
    assert rows == [
        {
            "short_id": "S1",
            "id": "S1",
            "source_id": "S1",
            "title": "Global Health Report",
            "author": "World Health Organisation",
            "year": "2023",
        }
    ]


def test_text_norm_uppercase_thorn_and_turkish_maltese_folding() -> None:
    from essay_writer.domain.text_norm import transliterate_unicode
    from essay_writer.engine.word_import_lookup import fold_diacritics, given_initial_forms

    assert fold_diacritics("ÞÓR") == "THOR"
    assert transliterate_unicode("ÞÓR") == "thor"
    dotted, bare = given_initial_forms("ÞÓR")
    assert "T. H. O. R." in dotted
    assert "THOR" in bare

    assert fold_diacritics("Karcıoğlu").casefold() == "karcioglu"
    assert transliterate_unicode("Karcıoğlu") == "karcioglu"
    assert fold_diacritics("Ħasan").casefold() == "hasan"
    assert transliterate_unicode("Ħasan") == "hasan"


def _make_simple_contract(
    *, required_headings: tuple[str, ...] = ("Introduction",)
) -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban transport policy.",
        word_band=WordBand(500, 3000, 1500),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=required_headings,
        rubric_criteria=(),
        gather_floor=2,
        referencing_style="harvard_ctr",
    )


def _replace_docx_body_xml(body_inner_xml: str) -> bytes:
    from docx.oxml.ns import nsdecls

    doc = Document()
    buf = io.BytesIO()
    doc.save(buf)
    with zipfile.ZipFile(io.BytesIO(buf.getvalue()), "r") as zin:
        members = {name: zin.read(name) for name in zin.namelist()}
    members["word/document.xml"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<w:document {nsdecls('w', 'w14', 'r')}><w:body>{body_inner_xml}</w:body></w:document>"
    ).encode()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for name, data in members.items():
            zout.writestr(name, data)
    return out.getvalue()


def test_word_import_preserves_edited_paren_narrative_and_secondary_fields(
    tmp_path: Path,
) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    from essay_writer.word.render import render_word

    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Transit Shifts",
                authors=("Jane Smith",),
                year="2020",
                printed_pages=("12", "19"),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Bus Priority Corridors",
                authors=("Alex Jones", "Maria Lee"),
                year="2021",
            ),
        )
    )
    sources = [
        {"id": "S1", "author": "Smith, J.", "year": "2020", "title": "Urban Transit Shifts"},
        {"id": "S2", "author": "Jones, A.; Lee, M.", "year": "2021", "title": "Bus Corridors"},
    ]
    contract = _make_simple_contract()

    # 1. Edited parenthetical CITATION field (same year, unknown author) must not revert to @S1.
    raw = render_word(
        {
            "title": "Policy",
            "sections": [{"heading": "Introduction", "paragraphs": ["Claim [@S1]."]}],
        },
        sources,
        {"module": "TR101"},
    )
    doc = Document(io.BytesIO(raw))
    for p in doc.paragraphs:
        for t in p._p.iter(qn("w:t")):
            if t.text and "Smith, 2020" in t.text:
                t.text = "(Unknown, 2020)"
    p1 = tmp_path / "edited_paren.docx"
    doc.save(str(p1))
    r1 = import_edited_word_manuscript(
        p1, sequence_id="TR101-1", contract=contract, evidence=evidence, parent_manuscript=None
    )
    md1 = manuscript_to_markdown(r1.manuscript)
    assert "(Unknown, 2020)" in md1
    assert "@S1" not in md1

    # 2. Edited narrative CITATION fields must be preserved rather than reverting to @S1.
    doc2 = Document()
    doc2.add_heading("Introduction", level=1)
    for instr, visible, tail in (
        (' CITATION "S1" \\p "" ', "Unknown (2025)", " argued this point."),
        (' CITATION "S1" \\p "19" ', "Morales (2024, p. 19)", " noted the same."),
        (' CITATION "S1" \\p "" ', "Smith (2020)", " confirmed it."),
    ):
        para = doc2.add_paragraph()
        for kind, val in (("begin", None), (None, instr), ("separate", None)):
            run = para.add_run()
            el = OxmlElement("w:fldChar" if kind else "w:instrText")
            el.set(qn("w:fldCharType" if kind else "xml:space"), kind or "preserve")
            if val:
                el.text = val
            run._r.append(el)
        para.add_run(visible)
        end_run = para.add_run()
        end_el = OxmlElement("w:fldChar")
        end_el.set(qn("w:fldCharType"), "end")
        end_run._r.append(end_el)
        para.add_run(tail)
    p2 = tmp_path / "edited_narr.docx"
    doc2.save(str(p2))
    r2 = import_edited_word_manuscript(
        p2, sequence_id="TR101-1", contract=contract, evidence=evidence, parent_manuscript=None
    )
    md2 = manuscript_to_markdown(r2.manuscript)
    assert "Unknown (2025)" in md2
    assert "Morales (2024, p. 19)" in md2
    assert "@S1 confirmed it." in md2

    # 3. Secondary CITATION fields edited to 'quoted in' or 'as quoted in' preserve primary source.
    raw3 = render_word(
        {
            "title": "Policy",
            "sections": [
                {
                    "heading": "Introduction",
                    "paragraphs": [
                        "First [Primary, 2015, cited in @S1].",
                        "Second [Origin, 2012, cited in @S1].",
                    ],
                }
            ],
        },
        sources,
        {"module": "TR101"},
    )
    doc3 = Document(io.BytesIO(raw3))
    for p in doc3.paragraphs:
        for t in p._p.iter(qn("w:t")):
            if t.text and "Primary, 2015" in t.text:
                t.text = t.text.replace("cited in", "quoted in")
            elif t.text and "Origin, 2012" in t.text:
                t.text = "(Origin, 2012, as quoted in Unknown, 2020)"
    p3 = tmp_path / "edited_secondary.docx"
    doc3.save(str(p3))
    r3 = import_edited_word_manuscript(
        p3, sequence_id="TR101-1", contract=contract, evidence=evidence, parent_manuscript=None
    )
    md3 = manuscript_to_markdown(r3.manuscript)
    assert "Primary, 2015" in md3 and "@S1" in md3
    assert "(Origin, 2012, as quoted in Unknown, 2020)" in md3


def test_word_import_strips_dotted_long_table_and_inline_pagebreak_covers(
    tmp_path: Path,
) -> None:
    from essay_writer.word.render import render_word

    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(source_id="S1", title="Transit", authors=("Jane Smith",), year="2020"),
        )
    )
    sources = [{"id": "S1", "author": "Smith, J.", "year": "2020", "title": "Transit"}]
    contract = _make_simple_contract()

    # 1. Cover title with trailing period, interior sentence break, and >25 words.
    long_title = (
        "Urban transport reform requires sustained public investment across metropolitan regions. "
        "Critically evaluate how dedicated bus priority corridors and integrated ticketing "
        "structures reshape commuter mode choice in densely populated cities."
    )
    raw = render_word(
        {
            "title": long_title,
            "sections": [{"heading": "Introduction", "paragraphs": ["Buses help [@S1]."]}],
        },
        sources,
        {"module": "TR101", "programme": "MSc Transport"},
    )
    p1 = tmp_path / "dotted_long_cover.docx"
    p1.write_bytes(raw)
    r1 = import_edited_word_manuscript(
        p1, sequence_id="TR101-1", contract=contract, evidence=evidence, parent_manuscript=None
    )
    body1 = "\n".join(
        f"{sec.heading}: " + " ".join(u.text for p in sec.paragraphs for u in p)
        for sec in r1.manuscript.sections
    )
    assert len(r1.manuscript.sections) == 1
    assert "MSc Transport" not in body1
    assert "Critically evaluate" not in body1
    assert "Buses help [@S1]." in body1

    # 2. Two-column university cover metadata table is recognized and stripped.
    doc2 = Document()
    doc2.add_paragraph("Urban Transport Essay")
    tbl = doc2.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Student Name"
    tbl.cell(0, 1).text = "Alice Example"
    tbl.cell(1, 0).text = "Word Count"
    tbl.cell(1, 1).text = "1500"
    doc2.add_page_break()
    doc2.add_heading("Introduction", level=1)
    doc2.add_paragraph("Transit reduces congestion (Smith, 2020).")
    p2 = tmp_path / "cover_table.docx"
    doc2.save(str(p2))
    r2 = import_edited_word_manuscript(
        p2, sequence_id="TR101-1", contract=contract, evidence=evidence, parent_manuscript=None
    )
    body2 = "\n".join(
        f"{sec.heading}: " + " ".join(u.text for p in sec.paragraphs for u in p)
        for sec in r2.manuscript.sections
    )
    assert r2.manuscript.title == "Urban Transport Essay"
    assert "Alice Example" not in body2
    assert "Urban Transport Essay" not in body2
    assert "Transit reduces congestion [@S1]." in body2

    # 3. Inline <w:br w:type='page'/> on final cover line in an unheaded essay.
    raw3 = _replace_docx_body_xml(
        "<w:p><w:r><w:t>Regional Bus Policy Review</w:t></w:r></w:p>"
        '<w:p><w:r><w:t>Word count: 1200</w:t><w:br w:type="page"/></w:r></w:p>'
        "<w:p><w:r><w:t>Analytical prose citing evidence (Smith, 2020).</w:t></w:r></w:p>"
    )
    p3 = tmp_path / "inline_pb_cover.docx"
    p3.write_bytes(raw3)
    r3 = import_edited_word_manuscript(
        p3,
        sequence_id="TR101-1",
        contract=_make_simple_contract(required_headings=()),
        evidence=evidence,
        parent_manuscript=None,
    )
    body3 = "\n".join(
        f"{sec.heading}: " + " ".join(u.text for p in sec.paragraphs for u in p)
        for sec in r3.manuscript.sections
    )
    assert r3.manuscript.title == "Regional Bus Policy Review"
    assert "Regional Bus Policy Review" not in body3
    assert "Word count" not in body3
    assert "Analytical prose citing evidence [@S1]." in body3


def test_word_import_relinks_caseless_scripts_sdt_tables_and_nested_tables(
    tmp_path: Path,
) -> None:
    from essay_writer.word.docx_primitives import extract_docx_text

    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1", title="城市公共交通研究", authors=("王伟",), year="2020"
            ),
            EvidenceRecord(
                source_id="S2", title="دراسة النقل العام", authors=("أحمد المنصور",), year="2021"
            ),
        )
    )
    contract = _make_simple_contract()

    # 1. CJK and Arabic caseless-script citations relink in parenthetical and narrative forms.
    doc = Document()
    doc.add_heading("Introduction", level=1)
    doc.add_paragraph("研究表明公共交通非常重要 (王伟, 2020)。")
    doc.add_paragraph("تشير الدراسة إلى تحسين النقل (أحمد المنصور, 2021).")
    doc.add_paragraph("王伟 (2020) 指出公交优先的重要性。")
    p1 = tmp_path / "caseless.docx"
    doc.save(str(p1))
    r1 = import_edited_word_manuscript(
        p1, sequence_id="TR101-1", contract=contract, evidence=evidence, parent_manuscript=None
    )
    md1 = manuscript_to_markdown(r1.manuscript)
    assert "[@S1]" in md1
    assert "[@S2]" in md1
    assert "@S1 指出" in md1

    # 2. <w:sdt>-wrapped table rows and nested tables inside <w:tc>.
    raw2 = _replace_docx_body_xml(
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Introduction</w:t></w:r></w:p>'
        "<w:tbl><w:sdt><w:sdtContent>"
        "<w:tr><w:tc>"
        "<w:p><w:r><w:t>SDT_OUTER_ROW (王伟, 2020)</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>NESTED_CELL_TOKEN</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "</w:tc></w:tr>"
        "</w:sdtContent></w:sdt></w:tbl>"
    )
    p2 = tmp_path / "sdt_nested_tbl.docx"
    p2.write_bytes(raw2)
    r2 = import_edited_word_manuscript(
        p2, sequence_id="TR101-1", contract=contract, evidence=evidence, parent_manuscript=None
    )
    md2 = manuscript_to_markdown(r2.manuscript)
    assert "SDT_OUTER_ROW [@S1]" in md2
    assert "NESTED_CELL_TOKEN" in md2
    extracted_txt = extract_docx_text(p2)
    assert "SDT_OUTER_ROW" in extracted_txt
    assert "NESTED_CELL_TOKEN" in extracted_txt
