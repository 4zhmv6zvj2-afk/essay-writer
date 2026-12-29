"""Tests for Camp Cite standalone generate(), check(), and bounded lazy docx_io."""

from __future__ import annotations

import io
import os
import time
import warnings
import zipfile
from pathlib import Path

import pytest
from docx import Document

import camp_cite
from camp_cite import (
    CheckIssue,
    Contributor,
    DocxDocumentSnapshot,
    FieldProvenance,
    GenerateResult,
    Locator,
    PartialDate,
    SourceCard,
    SourceType,
    TextDraftInput,
    check,
    generate,
)
from camp_cite.docx_io import DocxRefusalError, read_docx, write_references_docx


def _journal_card(
    source_id: str = "S1",
    *,
    authors: tuple[Contributor, ...] = (
        Contributor(family="Smith", given="Ada"),
        Contributor(family="Jones", given="Ben"),
    ),
    year: int | None = 2023,
    title: str = "Urban Congestion Pricing in Practice",
    journal: str = "Transport Policy",
    volume: str = "128",
    issue: str = "2",
    pages: str = "12-28",
    doi: str = "10.1000/example.s1",
) -> SourceCard:
    return SourceCard(
        source_id=source_id,
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=authors,
        published_date=PartialDate(year=year) if year is not None else None,
        title=title,
        container_title=journal,
        volume=volume,
        issue=issue,
        pages=pages,
        doi=doi,
    )


def _book_card(
    source_id: str = "S2",
    *,
    authors: tuple[Contributor, ...] = (Contributor(family="Brown", given="Clara"),),
    year: int | None = 2021,
    title: str = "Cities and Public Transit",
    publisher: str = "Penguin",
    publisher_place: str = "London",
) -> SourceCard:
    return SourceCard(
        source_id=source_id,
        source_type=SourceType.BOOK,
        authors=authors,
        published_date=PartialDate(year=year) if year is not None else None,
        title=title,
        publisher=publisher,
        publisher_place=publisher_place,
    )


def _write_docx(
    path: Path,
    paragraphs: list[tuple[str, str, bool]],
    *,
    tables: list[list[list[str]]] | None = None,
) -> Path:
    """Create a .docx with (text, style_name, italic_journal_token) specs."""
    doc = Document()
    for text, style_name, make_italic in paragraphs:
        p = doc.add_paragraph()
        if style_name and style_name != "Normal":
            p.style = style_name
        if make_italic and "|" in text:
            # Split italic tokens delimited by |...|
            parts = text.split("|")
            for idx, part in enumerate(parts):
                if not part:
                    continue
                run = p.add_run(part)
                run.italic = idx % 2 == 1
        else:
            run = p.add_run(text)
            if make_italic:
                run.italic = True
    if tables:
        for tbl_rows in tables:
            tbl = doc.add_table(rows=len(tbl_rows), cols=len(tbl_rows[0]))
            for r_idx, row in enumerate(tbl_rows):
                for c_idx, cell_text in enumerate(row):
                    tbl.cell(r_idx, c_idx).text = cell_text
    doc.save(str(path))
    return path


def _inject_zip_entries(docx_path: Path, extra_members: dict[str, bytes]) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(docx_path, "r") as zin, zipfile.ZipFile(buf, "w") as zout:
        for item in zin.infolist():
            if item.filename not in extra_members:
                zout.writestr(item, zin.read(item.filename))
        for name, content in extra_members.items():
            zout.writestr(name, content)
    docx_path.write_bytes(buf.getvalue())


class _FakeResolver:
    def __init__(self) -> None:
        self.doi_calls: list[str] = []
        self.query_calls: list[tuple[str, str, int | None]] = []

    def resolve_doi(self, doi: str) -> SourceCard | None:
        self.doi_calls.append(doi)
        if doi == "10.1000/resolved":
            return SourceCard(
                source_id="resolved",
                source_type=SourceType.JOURNAL_ARTICLE,
                authors=(Contributor(family="Patel", given="Maya"),),
                published_date=PartialDate(year=2024),
                title="Resolved Energy Study",
                container_title="Energy Policy",
                volume="45",
                issue="1",
                pages="10-25",
                doi="10.1000/resolved",
                field_provenance={
                    "title": FieldProvenance.CROSSREF,
                    "authors": FieldProvenance.CROSSREF,
                    "published_date": FieldProvenance.CROSSREF,
                    "container_title": FieldProvenance.CROSSREF,
                },
            )
        return None

    def resolve_query(
        self,
        *,
        title: str = "",
        author: str = "",
        year: int | None = None,
    ) -> tuple[SourceCard, ...]:
        self.query_calls.append((title, author, year))
        if "electric bus" in title.casefold():
            return (
                SourceCard(
                    source_id="q1",
                    source_type=SourceType.JOURNAL_ARTICLE,
                    authors=(Contributor(family="Chen", given="Li"),),
                    published_date=PartialDate(year=2022),
                    title="Electric Bus Fleet Adoption",
                    container_title="Journal of Cleaner Production",
                    volume="310",
                    pages="100-112",
                    field_provenance={"container_title": FieldProvenance.OPENALEX},
                ),
            )
        return ()


class _FakeVerifier:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def verify_citation(
        self,
        card: SourceCard,
        locator: Locator | None = None,
        quote: str = "",
    ) -> tuple[CheckIssue, ...]:
        del quote
        loc_val = locator.value if locator else ""
        self.calls.append((card.source_id, loc_val))
        if loc_val == "999":
            return (
                CheckIssue(
                    code="pdf-page-not-found",
                    severity="error",
                    message=f"Page 999 was not found in {card.source_id}.",
                    source_id=card.source_id,
                    suggestion="Check the printed page number in the source PDF.",
                ),
            )
        return ()


# ---------------------------------------------------------------------------
# 1. generate() — Harvard CTR & APA 7th, offline default, opt-in resolver,
#    Before You Submit checklist (zero inline [missing ...]), .docx export
# ---------------------------------------------------------------------------


def test_generate_harvard_ctr_and_apa7_handbook_names_and_styled_runs() -> None:
    cards = (_journal_card(), _book_card())

    h_res = generate(cards, style_id="harvard")
    assert isinstance(h_res, GenerateResult)
    assert h_res.style_id == "harvard_ctr"
    assert h_res.style_display_name == "Harvard (Cite Them Right, UK)"
    assert h_res.used_online_lookup is False
    assert len(h_res.entries) == 2
    assert len(h_res.citations) == 2
    # Ordered alphabetically: Brown (2021) then Smith and Jones (2023)
    assert [c.source_id for c in h_res.citations] == ["S2", "S1"]
    assert h_res.citations[0].parenthetical == "(Brown, 2021)"
    assert h_res.citations[0].narrative == "Brown (2021)"
    assert h_res.citations[1].parenthetical == "(Smith and Jones, 2023)"
    assert h_res.citations[1].narrative == "Smith and Jones (2023)"
    assert any(r.italic and "Transport Policy" in r.text for r in h_res.entries[1].runs)
    assert all("[missing" not in e.text.casefold() for e in h_res.entries)

    a_res = generate(cards, style_id="apa 7th")
    assert a_res.style_id == "apa7"
    assert a_res.style_display_name == "APA 7th Edition"
    assert a_res.citations[1].parenthetical == "(Smith & Jones, 2023)"
    assert a_res.citations[1].narrative == "Smith and Jones (2023)"
    assert "https://doi.org/10.1000/example.s1" in a_res.entries[1].text
    assert any(r.italic and "Transport Policy" in r.text for r in a_res.entries[1].runs)
    assert any(r.italic and "128" in r.text for r in a_res.entries[1].runs)
    assert all("[missing" not in e.text.casefold() for e in a_res.entries)


def test_generate_before_you_submit_checklist_zero_inline_placeholders() -> None:
    book_missing_city = _book_card(publisher_place="", year=None)

    # Harvard CTR (13th ed.) requires year & publisher (NOT city) -> year appears in before_you_submit, NEVER inline
    h_res = generate((book_missing_city,), style_id="harvard_ctr")
    assert len(h_res.entries) == 1
    assert "[missing" not in h_res.entries[0].text.casefold()
    checklist_text = "\n".join(h_res.before_you_submit).casefold()
    assert "city" not in checklist_text and "place" not in checklist_text
    assert "year" in checklist_text or "date" in checklist_text

    # Harvard AU still requires book city + year
    au_res = generate((book_missing_city,), style_id="harvard_au")
    au_checklist = "\n".join(au_res.before_you_submit).casefold()
    assert "city" in au_checklist or "place" in au_checklist
    assert "year" in au_checklist or "date" in au_checklist

    # APA 7th does NOT require book city, only flags missing year
    a_res = generate((book_missing_city,), style_id="apa7")
    assert "[missing" not in a_res.entries[0].text.casefold()
    apa_checklist = "\n".join(a_res.before_you_submit).casefold()
    assert "city" not in apa_checklist
    assert "year" in apa_checklist or "date" in apa_checklist


def test_generate_offline_by_default_vs_opt_in_resolver() -> None:
    # Offline: bare DOI string makes zero network calls and flags missing metadata
    offline = generate(("10.1000/resolved",), style_id="apa7")
    assert offline.used_online_lookup is False
    assert offline.before_you_submit
    assert all("[missing" not in e.text.casefold() for e in offline.entries)

    # Opt-in resolver: resolves DOI and title query and preserves provenance
    resolver = _FakeResolver()
    online = generate(
        ("10.1000/resolved", {"title": "Electric Bus Fleet Adoption"}),
        style_id="apa7",
        resolver=resolver,
    )
    assert online.used_online_lookup is True
    assert resolver.doi_calls == ["10.1000/resolved"]
    assert len(resolver.query_calls) == 1
    by_id = {c.source_id: c for c in online.citations}
    assert any("Patel" in c.parenthetical for c in online.citations)
    assert any("Chen" in c.parenthetical for c in online.citations)
    assert any(
        prov == FieldProvenance.CROSSREF.value
        for c in by_id.values()
        for prov in c.field_provenance.values()
    )


def test_generate_docx_export_roundtrip_runs_and_overwrite_safety(tmp_path: Path) -> None:
    out_path = tmp_path / "references.docx"
    res = generate((_journal_card(), _book_card()), style_id="apa7", output_docx=out_path)
    assert Path(res.output_docx) == out_path
    assert out_path.is_file()

    snap = read_docx(out_path)
    assert isinstance(snap, DocxDocumentSnapshot)
    assert snap.references_heading == "References"
    assert len(snap.reference_paragraphs) == 2
    # Styled italic runs preserved in round-trip
    assert any(
        any(r.italic and "Transport Policy" in r.text for r in p.runs)
        for p in snap.reference_paragraphs
    )

    # Refuses overwrite by default
    with pytest.raises(DocxRefusalError) as exc_info:
        write_references_docx(
            res.entries,
            out_path,
            layout=res.layout,
            style_display_name=res.style_display_name,
            overwrite=False,
        )
    assert exc_info.value.code == "file-exists"

    # Explicit overwrite=True succeeds
    write_references_docx(
        res.entries,
        out_path,
        layout=res.layout,
        style_display_name=res.style_display_name,
        overwrite=True,
    )


# ---------------------------------------------------------------------------
# 2. docx_io security & container bounds
# ---------------------------------------------------------------------------


def test_docx_security_refusals_legacy_encrypted_corrupt_symlink_zipbomb_xxe(
    tmp_path: Path,
) -> None:
    # Legacy .doc (OLE magic)
    legacy = tmp_path / "old.doc"
    legacy.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 128)
    rep_legacy = check(legacy, style_id="harvard_ctr")
    assert rep_legacy.verdict == "refused"
    assert rep_legacy.issues[0].code == "legacy-doc"
    assert ".docx" in rep_legacy.issues[0].suggestion

    # Encrypted OOXML (OLE wrapper containing EncryptionInfo)
    encrypted = tmp_path / "locked.docx"
    encrypted.write_bytes(
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + "EncryptionInfo".encode("utf-16le") + b"\x00" * 64
    )
    rep_enc = check(encrypted, style_id="apa7")
    assert rep_enc.verdict == "refused"
    assert rep_enc.issues[0].code == "encrypted-docx"
    assert "password" in rep_enc.issues[0].suggestion.casefold()

    # Corrupt ZIP
    corrupt = tmp_path / "broken.docx"
    corrupt.write_bytes(b"not a zip archive at all")
    rep_corrupt = check(corrupt, style_id="harvard_ctr")
    assert rep_corrupt.verdict == "refused"
    assert rep_corrupt.issues[0].code == "corrupt-docx"

    # Symlink refusal
    real_doc = _write_docx(
        tmp_path / "real.docx",
        [("Body paragraph.", "Normal", False)],
    )
    link_doc = tmp_path / "shortcut.docx"
    os.symlink(real_doc, link_doc)
    rep_link = check(link_doc, style_id="harvard_ctr")
    assert rep_link.verdict == "refused"
    assert rep_link.issues[0].code == "symlink-refused"

    # ZIP-bomb ratio refusal (> 512 KB decompressed compressing tiny)
    bomb = tmp_path / "bomb.docx"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"A" * (2 * 1024 * 1024))
    rep_bomb = check(bomb, style_id="harvard_ctr")
    assert rep_bomb.verdict == "refused"
    assert rep_bomb.issues[0].code == "zip-bounds-exceeded"

    # XML external entity (XXE) refusal (UTF-8 and UTF-16LE/BE)
    xxe_doc = _write_docx(tmp_path / "xxe.docx", [("Hello", "Normal", False)])
    xxe_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b"<w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>"
    )
    _inject_zip_entries(xxe_doc, {"word/document.xml": xxe_xml})
    rep_xxe = check(xxe_doc, style_id="apa7")
    assert rep_xxe.verdict == "refused"
    assert rep_xxe.issues[0].code == "unsafe-xml"

    xxe_utf16_str = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>"
    )
    for enc in ("utf-16", "utf-16-be"):
        xxe_u16_doc = _write_docx(tmp_path / f"xxe_{enc}.docx", [("Hello", "Normal", False)])
        _inject_zip_entries(xxe_u16_doc, {"word/document.xml": xxe_utf16_str.encode(enc)})
        rep_u16 = check(xxe_u16_doc, style_id="apa7")
        assert rep_u16.verdict == "refused", enc
        assert rep_u16.issues[0].code == "unsafe-xml", enc


# ---------------------------------------------------------------------------
# 3. check() — Harvard CTR & APA 7th clean ready vs defects vs containers
# ---------------------------------------------------------------------------


def test_check_clean_docx_ready_harvard_and_apa7(tmp_path: Path) -> None:
    harvard_doc = _write_docx(
        tmp_path / "clean_harvard.docx",
        [
            ("Introduction", "Heading 1", False),
            (
                "Urban congestion pricing cuts peak car volumes (Smith and Jones, 2023). "
                "Brown (2021) notes parallel transit benefits.",
                "Normal",
                False,
            ),
            ("References", "Heading 1", False),
            ("Brown, C. (2021) |Cities and Public Transit|. Penguin.", "Normal", True),
            (
                "Smith, A. and Jones, B. (2023) 'Urban congestion pricing', "
                "|Transport Policy|, 128(2), pp. 12\u201328. Available at: https://doi.org/10.1000/example.s1",
                "Normal",
                True,
            ),
            ("Appendix A", "Normal", False),
            ("Raw interview transcript notes from participant 12 (2024).", "Normal", False),
        ],
    )
    rep_h = check(harvard_doc, style_id="harvard_ctr")
    assert rep_h.verdict == "ready", rep_h.issues
    assert rep_h.coverage.body_paragraphs_scanned >= 1
    assert rep_h.coverage.references_scanned == 2
    assert rep_h.coverage.pdf_page_checks_run is False
    assert any("not verified" in n.casefold() for n in rep_h.coverage.notes)
    assert any("appendix" in n.casefold() for n in rep_h.coverage.notes)

    apa_doc = _write_docx(
        tmp_path / "clean_apa.docx",
        [
            ("Introduction", "Heading 1", False),
            (
                "Congestion pricing reduces emissions (Smith & Jones, 2023). "
                "As Smith and Jones (2023) report, bus speeds rise rapidly.",
                "Normal",
                False,
            ),
            ("References", "Heading 1", False),
            (
                "Smith, A., & Jones, B. (2023). Urban congestion pricing. "
                "|Transport Policy|, |128|(2), 12\u201328. https://doi.org/10.1000/example.s1",
                "Normal",
                True,
            ),
        ],
    )
    rep_a = check(apa_doc, style_id="apa7")
    assert rep_a.verdict == "ready", rep_a.issues


def test_check_detects_formatting_italics_order_orphan_and_uncited_defects(
    tmp_path: Path,
) -> None:
    # APA doc packed with deliberate defects
    bad_apa = _write_docx(
        tmp_path / "bad_apa.docx",
        [
            (
                "Multiple errors appear here (Smith and Jones, 2023) and "
                "Smith & Jones (2023) and (Alpha, Beta, & Gamma, 2022) and "
                "(Old, 1990, cited in Smith and Jones, 2023) and (NoAuthor, no date) "
                "and (Orphan, 2019).",
                "Normal",
                False,
            ),
            ("References", "Heading 1", False),
            # Out of alphabetical order (Zebra before Smith) + missing italics + Available at + city + trailing period on URL
            (
                "Zebra, Z. (2020). Unused source. London: Penguin. Available at: https://example.org/z. (Accessed: 1 May 2024).",
                "Normal",
                False,
            ),
            (
                "Smith, A. and Jones, B. (2023). Urban study. Transport Policy, 12(1), 1-10. https://doi.org/10.1000/s1.",
                "Normal",
                False,
            ),
        ],
    )
    rep = check(bad_apa, style_id="apa7")
    assert rep.verdict == "needs_input"
    codes = {issue.code for issue in rep.issues}
    assert "intext-and-in-apa-parenthetical" in codes
    assert "intext-ampersand-in-apa-narrative" in codes
    assert "intext-et-al-cutoff-apa" in codes
    assert "intext-secondary-connector-apa" in codes
    assert "intext-nodate-format-apa" in codes
    assert "ref-available-at-in-apa" in codes
    assert "ref-accessed-in-apa" in codes
    assert "ref-url-trailing-period-apa" in codes
    assert "ref-missing-italics" in codes
    assert "ref-alphabetical-order" in codes
    assert "orphan-citation" in codes
    assert "uncited-reference" in codes


def test_check_harvard_defects_and_optional_source_verifier() -> None:
    draft = TextDraftInput(
        body=(
            "Policy shifts occur rapidly (Smith & Jones, 2023, p. 999). "
            "Others agree (Alpha, Beta, Gamma and Delta, 2020) and "
            "(Old, 1980, as cited in Smith & Jones, 2023) and (Taylor, n.d.)."
        ),
        references=(
            "Smith, A. & Jones, B. (2023) 'Policy shifts', Policy Review, 10(1), pp. 1-10.\n"
            "Taylor, R. (n.d.) 'Undated brief', Retrieved May 1, 2024, from https://example.org/t"
        ),
    )
    verifier = _FakeVerifier()
    rep = check(
        draft,
        style_id="harvard_ctr",
        sources=(_journal_card(),),
        source_verifier=verifier,
    )
    assert rep.verdict == "needs_input"
    assert rep.coverage.pdf_page_checks_run is True
    codes = {i.code for i in rep.issues}
    assert "intext-ampersand-in-harvard" in codes
    assert "intext-et-al-cutoff-harvard" in codes
    assert "intext-secondary-connector-harvard" in codes
    assert "intext-nodate-format-harvard" in codes
    assert "ref-ampersand-in-harvard" in codes
    assert "ref-nodate-format-harvard" in codes
    assert "ref-retrieved-from-in-harvard" in codes
    assert "pdf-page-not-found" in codes


def test_check_containers_zotero_endnote_comments_track_changes_footnotes_and_honest_coverage(
    tmp_path: Path,
) -> None:
    doc_path = _write_docx(
        tmp_path / "containers.docx",
        [
            ("Body cites one work (Smith, 2023).", "Normal", False),
            ("References", "Heading 1", False),
            ("Brown, C. (2021) |Cities and Transit|. London: Penguin.", "Normal", True),
            ("Smith, A. (2023) |Urban Policy|. London: Routledge.", "Normal", True),
        ],
    )
    # Inject footnotes, comments, tracked changes, text box, and Zotero/EndNote/Word fields
    with zipfile.ZipFile(doc_path, "r") as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8")

    extra_para = (
        '<w:p><w:ins w:id="1" w:author="Editor"><w:r><w:t>Edited line. </w:t></w:r></w:ins>'
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        "<w:r><w:instrText> ADDIN ZOTERO_ITEM CSL_CITATION {} </w:instrText></w:r>"
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        "<w:r><w:t>(Smith, 2023)</w:t></w:r>"
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        "<w:r><w:instrText> ADDIN EN.CITE &lt;EndNote/&gt; </w:instrText></w:r>"
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        "<w:r><w:t>(Brown, 2021)</w:t></w:r>"
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        '<w:fldSimple w:instr=" CITATION Jones2020 "><w:r><w:t>(Jones, 2020)</w:t></w:r></w:fldSimple>'
        "<w:txbxContent><w:p><w:r><w:t>Box text</w:t></w:r></w:p></w:txbxContent>"
        "</w:p>"
    )
    doc_xml = doc_xml.replace("</w:body>", extra_para + "</w:body>")
    footnotes_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b'<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:t>---</w:t></w:r></w:p></w:footnote>'
        b'<w:footnote w:id="1"><w:p><w:r><w:t>See Brown (2021) for details.</w:t></w:r></w:p></w:footnote>'
        b"</w:footnotes>"
    )
    comments_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b'<w:comment w:id="1" w:author="Tutor"><w:p><w:r><w:t>Check this claim.</w:t></w:r></w:p></w:comment>'
        b"</w:comments>"
    )
    _inject_zip_entries(
        doc_path,
        {
            "word/document.xml": doc_xml.encode("utf-8"),
            "word/footnotes.xml": footnotes_xml,
            "word/comments.xml": comments_xml,
        },
    )

    snap = read_docx(doc_path)
    assert snap.has_footnotes is True
    assert snap.footnote_count == 1
    assert snap.has_comments is True
    assert snap.has_tracked_changes is True
    assert snap.has_text_boxes is True
    assert "Zotero" in snap.third_party_citation_fields
    assert "EndNote" in snap.third_party_citation_fields
    assert snap.native_word_citation_fields == 1

    # Uncited reference when unread containers (footnotes/text boxes) exist is downgraded to advisory ("info")
    doc_unread = _write_docx(
        tmp_path / "unread_honesty.docx",
        [
            ("Only one source cited in body (Smith, 2023).", "Normal", False),
            ("References", "Heading 1", False),
            ("Brown, C. (2021) |Cities and Transit|. London: Penguin.", "Normal", True),
            ("Smith, A. (2023) |Urban Policy|. London: Routledge.", "Normal", True),
        ],
    )
    _inject_zip_entries(doc_unread, {"word/footnotes.xml": footnotes_xml})
    rep_unread = check(doc_unread, style_id="harvard_ctr")
    uncited = [i for i in rep_unread.issues if i.code == "uncited-reference"]
    assert uncited
    assert all(i.severity == "info" for i in uncited)
    assert any("footnote" in i.message.casefold() for i in uncited)


def test_check_negative_context_prose_and_adversarial_linear_regex(tmp_path: Path) -> None:
    ordinary_prose = TextDraftInput(
        body=(
            "Between 2018 and 2022 (around 2020), city spending rose sharply (see Figure 1, 2020). "
            "The Budget (2020) and Survey (2021) confirmed that GDP rose 15% (in 2020 alone). "
            "Results (2021) show a rise in transit use. "
            "The Conclusion (2020) summarises the argument. "
            "Introduction (2019), Abstract (2020), Findings (2021), and Summary (2022) frame the paper. "
            "Background (2018), Framework (2020), Evidence (2021), Discussion (2022), and Methodology (2020) outline key limits. "
            "References to public parks increased in Section 3 (2022) and Appendix A (2023). "
            "Case (2020) argues that public rail lowers emissions. "
            "As Smith (2023) notes, targeted funding helps."
        ),
        references=(
            "Case, A. (2020) Public rail policy. Policy Press.\n"
            "Smith, A. (2023) Targeted funding. Policy Press."
        ),
    )
    rep = check(ordinary_prose, style_id="harvard_ctr")
    assert rep.verdict == "ready", rep.issues
    assert "uncited-reference" not in {i.code for i in rep.issues}

    # Plain str looking like a .docx path is NEVER opened from disk (only Path reads files)
    corrupt_on_disk = tmp_path / "secret.docx"
    corrupt_on_disk.write_bytes(b"not a valid zip")
    rep_str_path = check(str(corrupt_on_disk), style_id="apa7")
    assert rep_str_path.verdict == "ready", rep_str_path.issues
    assert rep_str_path.coverage.body_paragraphs_scanned == 1
    assert rep_str_path.coverage.references_scanned == 0

    # Adversarial long inputs complete in linear time (<0.2s)
    adversarial = TextDraftInput(
        body=(
            "("
            + "Smith, " * 80
            + "2020) "
            + "and " * 200
            + "("
            + "a " * 150
            + "no date) "
            + "https://example.org/"
            + "a" * 300
        ),
        references="Smith, "
        + "A., " * 100
        + "(2020). "
        + "Title " * 80
        + "https://doi.org/10.1000/x.",
    )
    started = time.process_time()
    check(adversarial, style_id="apa7")
    elapsed = time.process_time() - started
    assert elapsed < 0.5, f"check() took {elapsed:.3f}s on adversarial payload"


def test_camp_cite_top_level_exports() -> None:
    assert camp_cite.generate is generate
    assert camp_cite.check is check
    assert camp_cite.GenerateResult is GenerateResult
    assert camp_cite.DocxDocumentSnapshot is DocxDocumentSnapshot


def test_check_alphabetical_sorting_apa_dates_and_harvard_particles() -> None:
    # APA 7th: same author must order n.d. < dated < in press
    apa_ok = TextDraftInput(
        body="Works include (Smith, n.d.; Smith, 2020; Smith, in press).",
        references=(
            "Smith, A. (n.d.). Undated guide. Academic Press.\n"
            "Smith, A. (2020). Dated study. Academic Press.\n"
            "Smith, A. (in press). Forthcoming book. Academic Press."
        ),
    )
    assert check(apa_ok, style_id="apa7").verdict == "ready"

    apa_wrong = TextDraftInput(
        body="Works include (Smith, n.d.; Smith, 2020; Smith, in press).",
        references=(
            "Smith, A. (2020). Dated study. Academic Press.\n"
            "Smith, A. (n.d.). Undated guide. Academic Press.\n"
            "Smith, A. (in press). Forthcoming book. Academic Press."
        ),
    )
    rep_wrong = check(apa_wrong, style_id="apa7")
    assert rep_wrong.verdict == "needs_input"
    assert "ref-alphabetical-order" in {i.code for i in rep_wrong.issues}

    harv_ok = TextDraftInput(
        body="Studies agree (de Vries, 2022; Müller, 2020; Smith, 2021).",
        references=(
            "de Vries, J. (2022) Cycle corridors. Press.\n"
            "Müller, K. (2020) Alpine transit. Press.\n"
            "Smith, A. (2021) Urban bus policy. Press."
        ),
    )
    assert check(harv_ok, style_id="harvard_ctr").verdict == "ready"


def test_check_duplicates_ambiguous_years_double_punct_and_title_colon_guard() -> None:
    # Title colon must NOT falsely trigger ref-publisher-city-in-apa
    apa_subtitle = TextDraftInput(
        body="A study explains this (Smith, 2023).",
        references="Smith, A. (2023). Urban transit: Lessons from Europe. Academic Press.",
    )
    rep_sub = check(apa_subtitle, style_id="apa7")
    assert "ref-publisher-city-in-apa" not in {i.code for i in rep_sub.issues}
    assert rep_sub.verdict == "ready"

    # Duplicate + ambiguous year + double punctuation
    dup_draft = TextDraftInput(
        body="Evidence agrees (Smith,, 2020) and (Jones, 2021).",
        references=(
            "Jones, B. (2021). First book. Academic Press.\n"
            "Jones, B. (2021). Second book. Academic Press.\n"
            "Smith, A. (2020). Alpha study. Academic Press.\n"
            "Smith, A. (2020). Alpha study. Academic Press."
        ),
    )
    rep_dup = check(dup_draft, style_id="apa7")
    codes = {i.code for i in rep_dup.issues}
    assert "double-punctuation" in codes
    assert "ref-ambiguous-year" in codes
    assert "ref-duplicate" in codes


def test_check_table_citations_field_mismatches_endnotes_and_appendix_stop_variants(
    tmp_path: Path,
) -> None:
    # Table citation matches References; unstyled "Supplementary Material" stops References
    doc_path = _write_docx(
        tmp_path / "tables_and_supp.docx",
        [
            ("Summary text without inline citation.", "Normal", False),
            ("References", "Heading 1", False),
            ("Smith, A. (2023) |Urban Transit|. Penguin.", "Normal", True),
            ("Supplementary Material", "Normal", False),
            ("Extra survey tables not part of References.", "Normal", False),
        ],
        tables=[[["Metric", "Source"], ["Ridership +12%", "(Smith, 2023)"]]],
    )
    rep_tbl = check(doc_path, style_id="harvard_ctr")
    assert rep_tbl.verdict == "ready", rep_tbl.issues
    assert rep_tbl.coverage.tables_scanned == 1
    assert rep_tbl.coverage.references_scanned == 1

    # Broken Word field + endnotes detection
    broken_field_doc = _write_docx(
        tmp_path / "broken_field.docx",
        [
            ("Body paragraph.", "Normal", False),
            ("References", "Heading 1", False),
            ("Smith, A. (2023) |Urban Transit|. Penguin.", "Normal", True),
        ],
    )
    with zipfile.ZipFile(broken_field_doc, "r") as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8")
    bad_field_p = (
        '<w:p><w:fldSimple w:instr=" CITATION Smith2023 ">'
        "<w:r><w:t>Error! Reference source not found.</w:t></w:r>"
        "</w:fldSimple>"
        '<w:fldSimple w:instr=" CITATION Smith2023 \\l 2057 ">'
        "<w:r><w:t>(Smith, 2020)</w:t></w:r>"
        "</w:fldSimple>"
        '<w:fldSimple w:instr=" CITATION Smith2023 \\l 2057 ">'
        "<w:r><w:t>(Smith, 2023)</w:t></w:r>"
        "</w:fldSimple></w:p>"
    )
    endnotes_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<w:endnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b'<w:endnote w:id="1"><w:p><w:r><w:t>Endnote reference.</w:t></w:r></w:p></w:endnote>'
        b"</w:endnotes>"
    )
    _inject_zip_entries(
        broken_field_doc,
        {
            "word/document.xml": doc_xml.replace("</w:body>", bad_field_p + "</w:body>").encode(
                "utf-8"
            ),
            "word/endnotes.xml": endnotes_xml,
        },
    )
    snap = read_docx(broken_field_doc)
    assert snap.has_endnotes is True
    assert snap.endnote_count == 1
    assert len(snap.field_visible_mismatches) == 2
    assert any(m.visible_text == "(Smith, 2020)" for m in snap.field_visible_mismatches)
    rep_bad = check(broken_field_doc, style_id="harvard_ctr")
    assert rep_bad.verdict == "needs_input"
    assert "citation-field-mismatch" in {i.code for i in rep_bad.issues}


def test_generate_retracted_warning_and_harvard_webpage_accessed_checklist() -> None:
    retracted_web = SourceCard(
        source_id="W1",
        source_type=SourceType.WEBPAGE,
        authors=(Contributor(literal="Transport Agency", is_organisation=True),),
        published_date=PartialDate(year=2024),
        title="Annual Transit Dashboard",
        url="https://example.org/dashboard",
        retracted=True,
        retraction_doi="10.1000/retract.1",
    )
    res = generate((retracted_web,), style_id="harvard_ctr")
    assert res.warnings
    assert any("retract" in w.casefold() for w in res.warnings)
    checklist_joined = "\n".join(res.before_you_submit).casefold()
    assert "retract" in checklist_joined
    assert "accessed" in checklist_joined


def test_generate_rejects_spoofed_doi_substring_url_as_non_doi() -> None:
    from camp_cite.engine import _card_from_input, _looks_like_doi_string

    spoofed = "https://evil.example/doi.org/10.1000/xyz"
    assert _looks_like_doi_string(spoofed) is False
    assert _looks_like_doi_string("https://doi.org.evil.example/10.1000/xyz") is False
    assert _looks_like_doi_string("https://doi.org@example.invalid/10.1000/xyz") is False
    assert _looks_like_doi_string("evil.example/doi.org/10.1000/xyz") is False

    assert _looks_like_doi_string("https://doi.org/10.1000/resolved") is True
    assert _looks_like_doi_string("http://dx.doi.org/10.1000/resolved") is True
    assert _looks_like_doi_string("doi.org/10.1000/resolved") is True

    card, _ = _card_from_input(spoofed, 0)
    assert card.source_type == SourceType.WEBPAGE
    assert card.doi == ""
    assert card.url == spoofed

    resolver = _FakeResolver()
    res = generate(
        (spoofed, "https://doi.org/10.1000/resolved"), style_id="apa7", resolver=resolver
    )
    assert resolver.doi_calls == ["10.1000/resolved"]
    assert any(spoofed in entry.text for entry in res.entries)


def test_generate_preserves_date_ranges_original_fields_and_structured_contributors() -> None:
    # Public camp_cite.generate() preserves slash/en-dash date ranges, rejects invalid months,
    # and preserves original_date, original_title, and structured contributor fields.
    sources = (
        {
            "source_id": "M1",
            "source_type": "magazine",
            "authors": [
                {
                    "family": "Gogh",
                    "given": "Vincent",
                    "non_dropping_particle": "van",
                    "suffix": "Jr.",
                },
                {"family": "Beethoven", "given": "Ludwig", "dropping_particle": "van"},
            ],
            "published_date": "2024-05/2024-06",
            "title": "Estuary storm surge preparedness",
            "container_title": "Coastal Monthly",
        },
        {
            "source_id": "M2",
            "source_type": "newspaper",
            "authors": [{"family": "Novak", "given": "Clara"}],
            "published_date": "2024-05-14/2024-05-16",
            "title": "Tidal barrier audit",
            "container_title": "Coastal Chronicle",
        },
        {
            "source_id": "M3",
            "source_type": "magazine",
            "authors": [{"family": "Park", "given": "David"}],
            "published_date": "2024-05\u201306",
            "title": "Harbour sediment survey",
            "container_title": "Coastal Monthly",
        },
        {
            "source_id": "M4",
            "source_type": "newspaper",
            "authors": [{"family": "Patel", "given": "Rina"}],
            "published_date": "2024-05-14\u201316",
            "title": "Port resilience review",
            "container_title": "Coastal Chronicle",
        },
        {
            "source_id": "BAD1",
            "source_type": "magazine",
            "authors": [{"family": "Lee", "given": "Sam"}],
            "published_date": "2024-13",
            "title": "Invalid month guard",
            "container_title": "Coastal Monthly",
        },
        {
            "source_id": "BAD2",
            "source_type": "magazine",
            "authors": [{"family": "Kim", "given": "Min"}],
            "published_date": "2024-13/2024-14",
            "title": "Invalid month range guard",
            "container_title": "Coastal Monthly",
        },
        {
            "source_id": "O1",
            "source_type": "report",
            "authors": [
                {
                    "literal": "National Institute of Mental Health",
                    "is_organisation": True,
                    "organisation_abbreviation": "NIMH",
                    "parent_organisation": "U.S. Department of Health and Human Services",
                }
            ],
            "year": "2022",
            "title": "Community stress brief",
        },
        {
            "source_id": "C1",
            "source_type": "book",
            "authors": [{"literal": "Plato", "is_mononym": True}],
            "year": "2021",
            "original_date": "1908",
            "original_title": "Politeia",
            "title": "The Republic",
            "publisher": "Classic Press",
        },
        {
            "source_id": "ST1",
            "source_type": "book",
            "authors": [{"literal": "Mao Zedong", "static_ordering": True, "role": "author"}],
            "year": "2020",
            "title": "Selected essays",
            "publisher": "Archive Press",
        },
    )

    res = generate(sources, style_id="apa7")
    entries_by_id = {e.source_id: e.text for e in res.entries}
    cites_by_id = {c.source_id: c.parenthetical for c in res.citations}

    # Date ranges render with month/day en-dashes; invalid months never become year ranges
    assert "van Gogh, V., Jr., & Beethoven, L. van." in entries_by_id["M1"]
    assert "(2024, May\u2013June)." in entries_by_id["M1"]
    assert "(2024, May 14\u201316)." in entries_by_id["M2"]
    assert "(2024, May\u2013June)." in entries_by_id["M3"]
    assert "(2024, May 14\u201316)." in entries_by_id["M4"]
    assert "(2024)." in entries_by_id["BAD1"]
    assert "2024\u201313" not in entries_by_id["BAD1"]
    assert "(2024)." in entries_by_id["BAD2"]
    assert "2024\u201314" not in entries_by_id["BAD2"]

    # Structured org parent, abbreviation, mononym, static_ordering, and original_date/title
    assert "U.S. Department of Health and Human Services." in entries_by_id["O1"]
    assert cites_by_id["O1"] == "(National Institute of Mental Health [NIMH], 2022)"
    assert cites_by_id["C1"] == "(Plato, 1908/2021)"
    assert "1908" in entries_by_id["C1"]
    assert "Politeia" in entries_by_id["C1"]
    assert entries_by_id["ST1"].startswith("Mao Zedong. (2020).")


def test_check_cross_style_lints_missing_year_and_honest_summary(tmp_path: Path) -> None:
    # 1. APA 7 draft with Harvard CTR reference -> flagged (never ready)
    apa_with_ctr = TextDraftInput(
        body="Urban policy works (Smith, 2023).",
        references="Smith, A. (2023) 'Urban policy', Policy Journal, 12(3), pp. 10-20.",
    )
    rep_apa_ctr = check(apa_with_ctr, style_id="apa7")
    assert rep_apa_ctr.verdict == "needs_input"
    apa_ctr_codes = {i.code for i in rep_apa_ctr.issues}
    assert "ref-missing-period-after-year-apa" in apa_ctr_codes
    assert "ref-single-quoted-title-in-apa" in apa_ctr_codes
    assert "ref-journal-page-prefix-in-apa" in apa_ctr_codes

    # 2. APA 7 draft with UNSW Harvard reference -> flagged
    apa_with_unsw = TextDraftInput(
        body="Urban policy works (Smith 2023).",
        references="Smith, A 2023, 'Urban policy', Policy Journal, vol. 12, no. 3, pp. 10-20.",
    )
    rep_apa_unsw = check(apa_with_unsw, style_id="apa7")
    assert rep_apa_unsw.verdict == "needs_input"
    apa_unsw_codes = {i.code for i in rep_apa_unsw.issues}
    assert "ref-unparenthesized-year-in-apa" in apa_unsw_codes
    assert "ref-vol-label-in-apa" in apa_unsw_codes

    # 3. APA book chapter with (pp. 10-20) and title starting with quoted word must NOT false-positive
    apa_valid_edge = TextDraftInput(
        body="Care matters (Brown, 2022; Green, 2023).",
        references=(
            "Brown, B. (2022). Care work. In C. Editor (Ed.), Handbook (pp. 10\u201320). Academic Press.\n"
            "Green, G. (2023). 'Good enough' parenting in practice. Oxford University Press."
        ),
    )
    rep_apa_edge = check(apa_valid_edge, style_id="apa7")
    assert rep_apa_edge.verdict == "ready", rep_apa_edge.issues

    # 4. Cite Them Right draft with APA-formatted reference -> flagged
    ctr_with_apa = TextDraftInput(
        body="Urban policy works (Smith, 2023).",
        references="Smith, A. (2023). Urban policy. Policy Journal, 12(3), 10\u201320. https://doi.org/10.1000/x",
    )
    rep_ctr_apa = check(ctr_with_apa, style_id="harvard_ctr")
    assert rep_ctr_apa.verdict == "needs_input"
    ctr_apa_codes = {i.code for i in rep_ctr_apa.issues}
    assert "ref-period-after-year-in-harvard" in ctr_apa_codes
    assert "ref-bare-url-without-available-at-harvard" in ctr_apa_codes

    # 5. Valid anonymous CTR book with period after year does NOT trigger ref-period-after-year-in-harvard
    ctr_anon_book = TextDraftInput(
        body="Guidance applies (The Oxford guide, 2020).",
        references="The Oxford guide (2020). London: Oxford University Press.",
    )
    rep_ctr_anon = check(ctr_anon_book, style_id="harvard_ctr")
    assert "ref-period-after-year-in-harvard" not in {i.code for i in rep_ctr_anon.issues}

    # 6. Missing year in APA, CTR, and UNSW does NOT silently match dated citations and flags ref-missing-year
    for sid in ("apa7", "harvard_ctr", "harvard_au"):
        body_cite = "(Smith 2023)" if sid == "harvard_au" else "(Smith, 2023)"
        no_year = TextDraftInput(
            body=f"Urban policy works {body_cite}.",
            references="Smith, A. Urban policy. Academic Press.",
        )
        rep_no_yr = check(no_year, style_id=sid)
        assert rep_no_yr.verdict == "needs_input"
        no_yr_codes = {i.code for i in rep_no_yr.issues}
        assert "ref-missing-year" in no_yr_codes
        assert "orphan-citation" in no_yr_codes
        assert "uncited-reference" in no_yr_codes

    # 7. Undated legal statute still passes cleanly without ref-missing-year
    statute_draft = TextDraftInput(
        body="Privacy rules apply (Personal Data (Privacy) Ordinance).",
        references="Personal Data (Privacy) Ordinance (Cap. 486).",
    )
    rep_statute = check(statute_draft, style_id="harvard_ctr")
    assert rep_statute.verdict == "ready", rep_statute.issues
    assert "ref-missing-year" not in {i.code for i in rep_statute.issues}

    # 8. Honest summary copy (never claims "Ready to submit") and plain-text italics note
    clean_txt = TextDraftInput(
        body="Urban policy works (Smith, 2023).",
        references="Smith, A. (2023). Urban policy. Academic Press.",
    )
    rep_txt = check(clean_txt, style_id="apa7")
    assert rep_txt.verdict == "ready"
    assert "Ready to submit" not in rep_txt.summary
    assert "No issues found in automated checks" in rep_txt.summary
    assert "plain-text italics" in rep_txt.summary
    assert any("italics" in note.casefold() for note in rep_txt.coverage.notes)

    clean_docx = _write_docx(
        tmp_path / "clean_apa.docx",
        [
            ("Urban policy works (Smith, 2023).", "Normal", False),
            ("References", "Heading 1", False),
            ("Smith, A. (2023). |Urban policy|. Academic Press.", "Normal", True),
        ],
    )
    rep_docx = check(clean_docx, style_id="apa7")
    assert rep_docx.verdict == "ready", rep_docx.issues
    assert "Ready to submit" not in rep_docx.summary
    assert "No issues found in automated checks" in rep_docx.summary
    assert "plain-text italics" not in rep_docx.summary
    assert not any("plain-text" in note.casefold() for note in rep_docx.coverage.notes)


def test_docx_security_relative_tmp_symlink_duplicates_and_xml_parts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from camp_cite.docx_io import reject_symlink_chain

    # 1. Relative ./tmp symlink must NEVER inherit macOS /tmp root exemption
    outside = tmp_path / "outside"
    outside.mkdir()
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    (workdir / "tmp").symlink_to(outside)
    monkeypatch.chdir(workdir)
    with pytest.raises(DocxRefusalError) as sym_exc:
        reject_symlink_chain(Path("tmp/rel_out.docx"))
    assert sym_exc.value.code == "symlink-refused"

    # Genuine macOS-style root path remains usable (smoke test via tmp_path file)
    clean_docx = _write_docx(
        outside / "clean.docx",
        [("See (Rowan, 2022).", "Normal", False), ("References", "Heading 1", False)],
    )
    assert read_docx(clean_docx).body_paragraphs

    # 2. Unsafe zip member names & duplicates refused
    def _rewrite_zip(
        dest: Path, extra: tuple[str, bytes], *, replace_existing: bool = False
    ) -> Path:
        with zipfile.ZipFile(clean_docx, "r") as zin, zipfile.ZipFile(dest, "w") as zout:
            for info in zin.infolist():
                if replace_existing and info.filename == extra[0]:
                    continue
                zout.writestr(info, zin.read(info.filename))
            zinfo = zipfile.ZipInfo("placeholder")
            zinfo.filename = extra[0]
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="Duplicate name:", category=UserWarning)
                zout.writestr(zinfo, extra[1])
        return dest

    for bad_name in (
        "../../evil.xml",
        "./word/document.xml",
        "word//document.xml",
        "word/document.xml/",
        "word/document.xml ",
        "word/extra.xml/ ",
        "word/extra.xml ",
        "word/extra.xml.",
        "word\\document.xml",
        "/word/document.xml",
        "C:evil.xml",
    ):
        bad_zip = _rewrite_zip(outside / f"bad_{abs(hash(bad_name))}.docx", (bad_name, b"<x/>"))
        with pytest.raises(DocxRefusalError):
            read_docx(bad_zip)

    from camp_cite._docx_security import is_xml_part_name

    assert is_xml_part_name("word/extra.xml/ ") is True
    assert is_xml_part_name("word/extra.xml.") is True

    # Genuine directory entry like word/ stays allowed
    dir_zip = _rewrite_zip(outside / "with_dir.docx", ("word/", b""))
    assert read_docx(dir_zip).body_paragraphs

    # Duplicate word/document.xml masking XXE refused
    dup_zip = outside / "dup_xxe.docx"
    with zipfile.ZipFile(clean_docx, "r") as zin, zipfile.ZipFile(dup_zip, "w") as zout:
        clean_doc = zin.read("word/document.xml")
        for info in zin.infolist():
            if info.filename == "word/document.xml":
                zout.writestr(info, b'<!DOCTYPE foo [<!ENTITY x "y">]><x/>')
            else:
                zout.writestr(info, zin.read(info.filename))
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Duplicate name:", category=UserWarning)
            zout.writestr("word/document.xml", clean_doc)
    with pytest.raises(DocxRefusalError):
        read_docx(dup_zip)

    # 3. XXE inside word/settings.xml refused consistently by read_docx
    settings_xxe = _rewrite_zip(
        outside / "settings_xxe.docx",
        ("word/settings.xml", b'<?xml version="1.0"?><!DOCTYPE s [<!ENTITY e "1">]><s/>'),
        replace_existing=True,
    )
    with pytest.raises(DocxRefusalError) as xxe_exc:
        read_docx(settings_xxe)
    assert xxe_exc.value.code == "unsafe-xml"

    # 4. UTF-32LE/BE DOCTYPE tokens refused
    for enc in ("utf-32le", "utf-32be"):
        u32_xxe = _rewrite_zip(
            outside / f"u32_{enc}.docx",
            ("word/settings.xml", "<!DOCTYPE s><s/>".encode(enc)),
            replace_existing=True,
        )
        with pytest.raises(DocxRefusalError) as u32_exc:
            read_docx(u32_xxe)
        assert u32_exc.value.code == "unsafe-xml"


def test_strict_lint_precision_and_recall_paired_cases(tmp_path: Path) -> None:
    from docx import Document

    # APA7 abbreviated title NOT flagged as publisher city; real single-sentence city IS flagged
    ok_abbrev = check(
        TextDraftInput(
            body="Historical context matters (Rowan, 2020).",
            references="Rowan, L. (2020). U.S. coastal policy: Field lessons. Harbour Press.",
        ),
        style_id="apa7",
    )
    assert ok_abbrev.verdict == "ready", ok_abbrev.issues
    for city_ref in (
        "Rowan, L. (2020). Coastal design. London: Harbour Press.",
        "Rowan, L. (2020). Coastal design. New York, NY: Harbour Press.",
    ):
        bad_city = check(
            TextDraftInput(body="Context matters (Rowan, 2020).", references=city_ref),
            style_id="apa7",
        )
        assert "ref-publisher-city-in-apa" in {i.code for i in bad_city.issues}

    # Corporate/firm authors with commas + and/& NOT flagged; genuine multi-author errors ARE flagged
    ok_apa_corp = check(
        TextDraftInput(
            body="Report confirms (National Academies of Sciences, Engineering, and Medicine, 2022).",
            references="National Academies of Sciences, Engineering, and Medicine. (2022). Climate report. National Academies Press.",
        ),
        style_id="apa7",
    )
    assert ok_apa_corp.verdict == "ready", ok_apa_corp.issues
    bad_apa_multi = check(
        TextDraftInput(
            body="Report confirms (Blake and Turner, 2022).",
            references="Blake, A., & Turner, B. (2022). Climate report. Press.",
        ),
        style_id="apa7",
    )
    assert "intext-and-in-apa-parenthetical" in {i.code for i in bad_apa_multi.issues}

    ok_ctr_firm = check(
        TextDraftInput(
            body="Guidance (Blake, Turner & Co., 2020).",
            references="Blake, Turner & Co. (2020) Annual review. Blake, Turner & Co.",
        ),
        style_id="harvard_ctr",
    )
    assert ok_ctr_firm.verdict == "ready", ok_ctr_firm.issues
    bad_ctr_multi = check(
        TextDraftInput(
            body="Guidance (Blake & Turner, 2020).",
            references="Blake, A. and Turner, B. (2020) Annual review. Harbour Press.",
        ),
        style_id="harvard_ctr",
    )
    assert "intext-ampersand-in-harvard" in {i.code for i in bad_ctr_multi.issues}

    # CTR colon-branded publisher imprint NOT flagged; genuine city IS flagged
    ok_imprint = check(
        TextDraftInput(
            body="Theory holds (Rowan, 2023).",
            references="Rowan, T. (2023) Coastal design. Routledge: Taylor & Francis.",
        ),
        style_id="harvard_ctr",
    )
    assert ok_imprint.verdict == "ready", ok_imprint.issues
    for city_ref in (
        "Rowan, T. (2023) Coastal design. London: Routledge.",
        "Rowan, T. (2023) Coastal design. Oxford: OUP.",
        "Rowan, T. (2023) Coastal design. London: Thames & Hudson.",
        "Rowan, T. (2023) Coastal design. New York: John Wiley & Sons.",
    ):
        bad_ctr_city = check(
            TextDraftInput(body="Theory holds (Rowan, 2023).", references=city_ref),
            style_id="harvard_ctr",
        )
        assert "ref-publisher-city-in-harvard" in {i.code for i in bad_ctr_city.issues}

    # Premature et al. on 3-author works flagged in CTR and AU (4-author allowed)
    bad_ctr_3 = check(
        TextDraftInput(
            body="Claims hold (Alden et al., 2021).",
            references="Alden, P., Brooks, R. and Clark, S. (2021) Flood reform. Harbour Press.",
        ),
        style_id="harvard_ctr",
    )
    assert "intext-et-al-cutoff-harvard" in {i.code for i in bad_ctr_3.issues}
    bad_au_3 = check(
        TextDraftInput(
            body="Claims hold (Alden et al. 2021).",
            references="Alden, P, Brooks, R & Clark, S 2021, Flood reform, Harbour Press, Sydney.",
        ),
        style_id="harvard_au",
    )
    assert "intext-et-al-cutoff-harvard-au" in {i.code for i in bad_au_3.issues}

    # Collision regression: 4-author and 2-author refs sharing (lead_key, year) must NOT falsely flag et al.
    colliding_ctr = check(
        TextDraftInput(
            body="Claims hold (Alden et al., 2021).",
            references=(
                "Alden, P., Brooks, R., Clark, S. and Drew, T. (2021) First study. Harbour Press.\n"
                "Alden, P. and Brooks, R. (2021) Second study. Harbour Press."
            ),
        ),
        style_id="harvard_ctr",
    )
    assert "intext-et-al-cutoff-harvard" not in {i.code for i in colliding_ctr.issues}

    # APA7 missing terminal period on book without DOI/URL; exempt when ending in URL or original-work note
    bad_period = check(
        TextDraftInput(
            body="Claims hold (Rowan, 2023).",
            references="Rowan, T. (2023). Coastal design. Harbour Press",
        ),
        style_id="apa7",
    )
    assert "ref-missing-terminal-period-apa" in {i.code for i in bad_period.issues}
    ok_url = check(
        TextDraftInput(
            body="Claims hold (Rowan, 2023).",
            references="Rowan, T. (2023). Coastal design. https://example.org/book",
        ),
        style_id="apa7",
    )
    assert "ref-missing-terminal-period-apa" not in {i.code for i in ok_url.issues}
    ok_orig_work = check(
        TextDraftInput(
            body="Classic work holds (Freud, 1908/2010).",
            references="Freud, S. (2010). Collected essays. Basic Books. (Original work published 1908)",
        ),
        style_id="apa7",
    )
    assert "ref-missing-terminal-period-apa" not in {i.code for i in ok_orig_work.issues}

    # Harvard AU flags CTR-style 8(3) volume/issue format; allows vol. 8, no. 3
    bad_au_vol = check(
        TextDraftInput(
            body="Claims hold (Rowan 2023).",
            references="Rowan, T 2023, 'Coastal design', Marine Policy, 8(3), pp. 10-20.",
        ),
        style_id="harvard_au",
    )
    assert "ref-vol-format-harvard-au" in {i.code for i in bad_au_vol.issues}
    ok_au_vol = check(
        TextDraftInput(
            body="Claims hold (Rowan 2023).",
            references="Rowan, T 2023, 'Coastal design', Marine Policy, vol. 8, no. 3, pp. 10-20.",
        ),
        style_id="harvard_au",
    )
    assert "ref-vol-format-harvard-au" not in {i.code for i in ok_au_vol.issues}

    # Tier 2: run-level et al. italics (CTR roman et al., APA7 italic et al., APA7 plain title + italic et al.)
    d_ctr = Document()
    d_ctr.add_paragraph("Study agrees (Alden et al., 2022).")
    d_ctr.add_heading("References", level=1)
    pr_ctr = d_ctr.add_paragraph()
    pr_ctr.add_run("Alden, P., Brooks, R., Clark, S. and Drew, T. (2022) ")
    pr_ctr.add_run("Coastal policy").italic = True
    pr_ctr.add_run(". Harbour Press.")
    p_ctr = tmp_path / "ctr_roman_etal.docx"
    d_ctr.save(str(p_ctr))
    assert "intext-etal-not-italic-harvard" in {
        i.code for i in check(p_ctr, style_id="harvard_ctr").issues
    }

    d_apa = Document()
    pa = d_apa.add_paragraph()
    pa.add_run("Study agrees (Alden ")
    pa.add_run("et al.").italic = True
    pa.add_run(", 2022).")
    d_apa.add_heading("References", level=1)
    pr_apa = d_apa.add_paragraph()
    pr_apa.add_run("Alden, P., ")
    pr_apa.add_run("et al.").italic = True
    pr_apa.add_run(" (2022). Coastal policy. Harbour Press.")
    p_apa = tmp_path / "apa_italic_etal.docx"
    d_apa.save(str(p_apa))
    apa_codes = {i.code for i in check(p_apa, style_id="apa7").issues}
    assert "intext-etal-italic-apa" in apa_codes
    assert "ref-missing-italics" in apa_codes


def test_check_and_base_plugin_sanitize_diagnostics() -> None:
    from typing import Any

    from camp_cite.registry import get_style
    from camp_cite.styles.base import BaseStylePlugin

    class _DummyBasePlugin(BaseStylePlugin):
        @property
        def metadata(self) -> Any:
            return get_style("harvard_ctr").metadata

    social = SourceCard(
        source_id="soc\x9b\u034f\u200b1",
        source_type=SourceType.SOCIAL_MEDIA,
        authors=(Contributor("Author", "A."),),
        published_date=PartialDate(year=2024),
        title="Post",
    )
    report = check(
        TextDraftInput(
            body="Claim (Orphan\x9b\u034f\U000e0100, 2024).",
            references="Ghost\x9b\u034f\u200b, A. (2023) 'Title'. Press.",
        ),
        style_id="harvard_ctr",
        sources=(social,),
    )
    social_issue = next(i for i in report.issues if i.code == "social-media-ephemeral-no-url")
    orphan_issue = next(i for i in report.issues if i.code == "orphan-citation")
    uncited_issue = next(i for i in report.issues if i.code == "uncited-reference")
    assert social_issue.source_id == "soc1"
    for text in (
        social_issue.message,
        social_issue.source_id,
        orphan_issue.message,
        uncited_issue.message,
    ):
        for bad in ("\x9b", "\u034f", "\u200b", "\U000e0100"):
            assert bad not in text

    dummy = _DummyBasePlugin()
    dirty_card = SourceCard(
        source_id="id\x9b\u034f1",
        source_type=SourceType.BOOK,
        retracted=True,
        retraction_doi="10.5555/ret\x9b\u034f",
        original_date=PartialDate(raw="1901\x9b\u034f"),
    )
    _, checklist = dummy.check_missing_fields(dirty_card)
    assert any("10.5555/ret" in note for note in checklist)
    for note in checklist:
        for bad in ("\x9b", "\u034f"):
            assert bad not in note
    msg = dummy.format_ambiguous_et_al_message(
        "(Smith\x9b\u034f et al., 2024)",
        location="Body\x9b 1",
        target_style=get_style("apa7").metadata,
    )
    conv_issues, conv_notes = dummy.check_conversion_warnings(
        dirty_card,
        source_style=get_style("harvard_ctr").metadata,
        has_elided_authors=True,
    )
    for text in (
        msg,
        *conv_notes,
        *(i.message for i in conv_issues),
        *(i.source_id for i in conv_issues),
        *(i.location for i in conv_issues),
    ):
        for bad in ("\x9b", "\u034f"):
            assert bad not in text
