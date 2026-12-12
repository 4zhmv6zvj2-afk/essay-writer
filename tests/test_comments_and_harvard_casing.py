"""Regression tests for structured *-comments.docx formatting and Harvard ALL-CAPS surname casing."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from helpers import ESSAY, open_sequence, write_upload

from essay_writer.citations.cite_open import (
    apply_opened_citation,
    compound_author,
    in_text_page_issues,
)
from essay_writer.citations.harvard import HarvardCatalog, format_reference
from essay_writer.citations.not_in_sources import gather_source
from essay_writer.stages.late_chain import _write_comments
from essay_writer.stages.stage7 import save_stage7
from essay_writer.word.docx_primitives import (
    docx_style_names,
    hanging_paragraph,
    paragraph_style_name,
    style_document,
)
from essay_writer.workspace.state import load_state, save_state


def in_text(markers: list[dict], sources: list[dict], cited_ids: list[str] | None = None) -> str:
    return HarvardCatalog.from_sources(sources, cited_ids=cited_ids).cite(markers)


def reference_list(cited_ids: list[str], sources: list[dict]) -> list[str]:
    return [
        entry.text
        for entry in HarvardCatalog.from_sources(sources, cited_ids=cited_ids).reference_entries()
    ]


def reference_line(source: dict) -> str:
    return format_reference(source).text


def reference_parts(source: dict, *, apply_opened: bool = False) -> list[tuple[str, bool]]:
    row = apply_opened_citation(source) if apply_opened else source
    return list(format_reference(row).runs)


def compliance_misses(path: Path, sources: list[dict]) -> list[dict[str, str]]:
    prepared = [apply_opened_citation(dict(src)) for src in sources]
    return HarvardCatalog.from_sources(prepared).verify(path).miss_dicts()


def _minimal_pdf(pages: list[str]) -> bytes:
    """Build a small readable single- or multi-page PDF with plain literal text."""
    objects: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
    ]
    kids: list[str] = []
    next_id = 3
    page_objs: list[bytes] = []
    for text in pages:
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        kids.append(f"{page_id} 0 R")
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        lines = "\n".join(f"({line}) Tj" for line in escaped.splitlines())
        stream = f"BT\n{lines}\nET\n".encode("latin-1", errors="ignore")
        page_objs.append(
            f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /Contents {content_id} 0 R >>\nendobj\n".encode(
                "ascii"
            )
        )
        page_objs.append(
            f"{content_id} 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream\nendobj\n"
        )
    objects.append(
        f"2 0 obj\n<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>\nendobj\n".encode(
            "ascii"
        )
    )
    objects.extend(page_objs)
    return b"%PDF-1.4\n" + b"".join(objects) + b"%%EOF\n"


def _save_reference_docx(path: Path, body_line: str, sources: list[dict[str, object]]) -> None:
    document = Document()
    style_document(document)
    document.add_paragraph(body_line)
    document.add_heading("References", level=1)
    for source in sources:
        para = hanging_paragraph(document)
        for piece, italic in reference_parts(dict(source), apply_opened=True):
            run = para.add_run(piece)
            run.italic = italic
    document.save(str(path))


def test_write_comments_renders_structured_headings_paragraphs_and_bullets(
    workspace: Path, tmp_path: Path
) -> None:
    seq = open_sequence()
    findings = "\n".join(
        [
            "Overall judgement",
            "The argument answers the brief with clear critical synthesis.",
            "",
            "# Summary",
            "## Detailed review",
            "### Follow-up",
            "",
            "Claim checks",
            "Every cited figure matches the opened PDF.",
            "- Verified port throughput statistics on page 4.",
            "* Verified methodology limitation in section 3.",
            "",
            "Top band",
            "Argument: Top band.",
            "Evidence: Top band.",
            "",
            "Editing notes",
            "Tightened the transition into the conclusion.",
        ]
    )
    state = load_state(seq)
    state["eqr"] = {
        "9": {
            "verdict": "PASS",
            "seat": "reviewer",
            "word_opened": True,
            "findings": findings,
        }
    }
    save_state(seq, state)
    save_stage7(
        seq,
        {
            "asked": True,
            "edited": True,
            "questions": [
                "Does the structure still match the brief?",
                "Which claims should be checked for currency?",
            ],
            "answers": "Structure fits the brief and all figures are current.",
            "delta": [
                "Expanded the discussion of resilience limits.",
            ],
            "comments": "",
        },
    )

    out = tmp_path / f"{ESSAY}-comments.docx"
    _write_comments(seq, out)
    assert out.is_file()

    document = Document(str(out))
    style_names = docx_style_names(document)
    styled = [
        (paragraph.text, paragraph_style_name(paragraph, style_names))
        for paragraph in document.paragraphs
    ]

    # Must not dump review and notes into two monolithic multi-line paragraphs.
    assert len(styled) >= 12
    assert all(text.strip() for text, _style in styled)
    assert all("\n" not in text for text, _style in styled)

    by_text = dict(styled)
    assert by_text["Overall judgement"] == "Heading 2"
    assert by_text["Summary"] == "Heading 1"
    assert by_text["Detailed review"] == "Heading 2"
    assert by_text["Follow-up"] == "Heading 3"
    assert by_text["Claim checks"] == "Heading 2"
    assert by_text["Top band"] == "Heading 2"
    assert by_text["Editing notes"] == "Heading 2"
    assert by_text["Questions"] == "Heading 2"
    assert by_text["Answers"] == "Heading 2"
    assert by_text["Sentences whose claim or limit changed"] == "Heading 2"

    assert by_text["Verified port throughput statistics on page 4."] == "List Bullet"
    assert by_text["Verified methodology limitation in section 3."] == "List Bullet"
    assert by_text["Does the structure still match the brief?"] == "List Bullet"
    assert by_text["Which claims should be checked for currency?"] == "List Bullet"
    assert by_text["Expanded the discussion of resilience limits."] == "List Bullet"

    assert by_text["The argument answers the brief with clear critical synthesis."] == "Normal"
    assert by_text["Every cited figure matches the opened PDF."] == "Normal"
    assert by_text["Structure fits the brief and all figures are current."] == "Normal"
    assert by_text["Tightened the transition into the conclusion."] == "Normal"

    # Preserve style_document and document_title invariants.
    assert document.styles["Normal"].font.name == "Arial"
    assert document.core_properties.author == ""
    assert document.core_properties.title == out.stem
    footer_xml = document.sections[0].footer.paragraphs[0]._p.xml
    assert "PAGE" in footer_xml
    assert document.sections[0].footer.paragraphs[0]._p.findall(f".//{qn('w:instrText')}")
    assert workspace is not None


def test_harvard_normalizes_all_caps_personal_surnames_including_unicode_hyphens_and_apostrophes() -> (
    None
):
    cases = [
        ("YILMAZ, D.", "Yilmaz, D.", "(Yilmaz, 2024)"),
        ("SMITH, J.", "Smith, J.", "(Smith, 2024)"),
        ("LI, M.", "Li, M.", "(Li, 2024)"),
        ("GARCÍA, M.", "García, M.", "(García, 2024)"),
        ("GARCIA-LOPEZ, A.", "Garcia-Lopez, A.", "(Garcia-Lopez, 2024)"),
        ("O'CONNOR, P.", "O'Connor, P.", "(O'Connor, 2024)"),
        ("O’CONNOR, P.", "O’Connor, P.", "(O’Connor, 2024)"),
        ("İSTANBULLU, Ö.", "İstanbullu, Ö.", "(İstanbullu, 2024)"),
        ("ÖZTÜRK, Ç.", "Öztürk, Ç.", "(Öztürk, 2024)"),
        ("ÜNAL, Ş.", "Ünal, Ş.", "(Ünal, 2024)"),
        ("ÉTIENNE, C.", "Étienne, C.", "(Étienne, 2024)"),
        ("ÇELİK, A.", "Çelik, A.", "(Çelik, 2024)"),
        ("FOSSO WAMBA, S.", "Fosso Wamba, S.", "(Fosso Wamba, 2024)"),
        ("SMITH III, J.", "Smith III, J.", "(Smith III, 2024)"),
        ("YILMAZ, D. et al.", "Yilmaz, D. et al.", "(Yilmaz et al., 2024)"),
        ("van der BERG, J.", "van der Berg, J.", "(van der Berg, 2024)"),
        ("YILMAZ, D. and SMITH, J.", "Yilmaz, D. and Smith, J.", "(Yilmaz and Smith, 2024)"),
        (
            "YILMAZ, D., GARCÍA, M. and O'CONNOR, P.",
            "Yilmaz, D., García, M. and O'Connor, P.",
            "(Yilmaz, García and O'Connor, 2024)",
        ),
        (
            "GARCIA-LOPEZ, A.; ÇELİK, A.",
            "Garcia-Lopez, A.; Çelik, A.",
            "(Garcia-Lopez and Çelik, 2024)",
        ),
    ]
    for raw_author, expected_author, expected_cite in cases:
        source = {
            "source_id": "s1",
            "author": raw_author,
            "year": "2024",
            "title": "Coastal resilience",
            "container": "Marine Policy",
        }
        line = reference_line(source)
        assert line == f"{expected_author} (2024) 'Coastal resilience', Marine Policy.", raw_author
        assert "\u0307" not in line, f"unexpected combining dot in {line!r}"
        assert in_text([{"source_id": "s1"}], [source]) == expected_cite, raw_author
        assert reference_list(["s1"], [source]) == [line], raw_author


def test_harvard_normalizes_structured_and_natural_order_personal_authors_but_preserves_mixed_case() -> (
    None
):
    structured = {
        "source_id": "s1",
        "authors": [
            {"family": "YILMAZ", "given": "Deniz"},
            {"family": "GARCIA-LOPEZ", "given": "Ana"},
            {"family": "O'CONNOR", "given": "Patrick"},
        ],
        "year": "2023",
        "title": "Port governance",
        "container": "Transport Policy",
    }
    assert reference_list(["s1"], [structured]) == [
        "Yilmaz, D., Garcia-Lopez, A. and O'Connor, P. (2023) 'Port governance', Transport Policy."
    ]
    assert in_text([{"source_id": "s1"}], [structured]) == (
        "(Yilmaz, Garcia-Lopez and O'Connor, 2023)"
    )

    natural = {
        "source_id": "s2",
        "author": "Reşat Karcıoğlu and Seyhan ÖZTÜRK",
        "year": "2022",
        "title": "Sustainable cost management",
    }
    assert reference_line(natural) == (
        "Karcıoğlu, R. and Öztürk, S. (2022) Sustainable cost management."
    )
    assert in_text([{"source_id": "s2"}], [natural]) == "(Karcıoğlu and Öztürk, 2022)"

    mixed = {
        "source_id": "s3",
        "author": "McDonald, R. and MacLeod, K.",
        "year": "2021",
        "title": "Highland ecology",
    }
    assert reference_line(mixed) == "McDonald, R. and MacLeod, K. (2021) Highland ecology."
    assert in_text([{"source_id": "s3"}], [mixed]) == "(McDonald and MacLeod, 2021)"

    same_year_sources = [
        {"source_id": "a", "author": "ÇELİK, A.", "year": "2023", "title": "Alpha study"},
        {"source_id": "b", "author": "Çelik, A.", "year": "2023", "title": "Beta study"},
    ]
    assert in_text([{"source_id": "a"}], same_year_sources, ["a", "b"]) == "(Çelik, 2023a)"
    assert in_text([{"source_id": "b"}], same_year_sources, ["a", "b"]) == "(Çelik, 2023b)"


def test_harvard_preserves_institutional_acronyms_and_organisation_names() -> None:
    acronyms = [
        "WHO",
        "IPCC",
        "OECD",
        "UNESCO",
        "UNEP",
        "FAO",
        "NASA",
        "NHS",
        "UN-Habitat",
        "UK Government",
        "UK DEFRA",
        "IPCC WGI",
        "OECD and FAO",
        "World Health Organization (WHO)",
    ]
    for org in acronyms:
        plain_source = {
            "source_id": "org-1",
            "author": org,
            "year": "2023",
            "title": "Global assessment",
        }
        assert reference_line(plain_source) == f"{org} (2023) Global assessment.", org
        assert reference_list(["org-1"], [plain_source]) == [f"{org} (2023) Global assessment."], (
            org
        )
        flagged_source = {**plain_source, "organisation": True}
        assert in_text([{"source_id": "org-1"}], [flagged_source]) == f"({org}, 2023)", org
        if org not in {
            "OECD and FAO",
            "World Health Organization (WHO)",
            "UK Government",
            "UK DEFRA",
            "IPCC WGI",
        }:
            assert in_text([{"source_id": "org-1"}], [plain_source]) == f"({org}, 2023)", org

    structured_org = {
        "source_id": "org-2",
        "authors": [{"organisation": "UNESCO"}],
        "year": "2022",
        "title": "Education review",
    }
    assert reference_list(["org-2"], [structured_org]) == ["UNESCO (2022) Education review."]
    assert in_text([{"source_id": "org-2"}], [structured_org]) == "(UNESCO, 2022)"

    single_family_org = {
        "source_id": "org-3",
        "authors": [{"family": "WHO"}],
        "year": "2022",
        "title": "Health guidance",
    }
    assert reference_list(["org-3"], [single_family_org]) == ["WHO (2022) Health guidance."]
    assert in_text([{"source_id": "org-3"}], [single_family_org]) == "(WHO, 2022)"


def test_citation_verification_matches_normalized_surnames_and_stays_strict(
    workspace: Path, tmp_path: Path
) -> None:
    sources: list[dict[str, object]] = [
        {
            "id": "src-yilmaz",
            "author": "YILMAZ, D.",
            "year": "2024",
            "title": "Port resilience",
            "container": "Transport Policy",
            "volume": "14",
            "issue": "2",
            "pages": "10-20",
            "doi": "10.1000/yilmaz",
        },
        {
            "id": "src-garcia",
            "author": "GARCÍA, M. and GARCIA-LOPEZ, A.",
            "year": "2023",
            "title": "Coastal floods",
            "container": "Nature Climate",
            "volume": "9",
            "pages": "1-8",
            "doi": "10.1000/garcia",
        },
        {
            "id": "src-oconnor",
            "author": "O'CONNOR, P.",
            "year": "2022",
            "title": "Maritime corridors",
            "container": "Maritime Studies",
            "volume": "5",
            "pages": "4-12",
            "doi": "10.1000/oconnor",
        },
        {
            "id": "src-celik",
            "author": "ÇELİK, A.",
            "year": "2023",
            "title": "Urban heat",
            "container": "Cities",
            "volume": "18",
            "pages": "30-45",
            "doi": "10.1000/celik",
        },
        {
            "id": "src-who",
            "author": "WHO",
            "organisation": True,
            "year": "2023",
            "title": "Global health report",
            "publisher": "WHO Press",
        },
    ]

    valid_docx = tmp_path / "valid.docx"
    _save_reference_docx(
        valid_docx,
        "Evidence comes from Yilmaz (2024), García and Garcia-Lopez (2023), O'Connor (2022), Çelik (2023), and WHO (2023).",
        sources,
    )
    assert compliance_misses(valid_docx, sources) == []

    # Strictness check: a surname-only stub must still be refused.
    stub_docx = tmp_path / "stub.docx"
    stub_doc = Document()
    style_document(stub_doc)
    stub_doc.add_paragraph("Yilmaz (2024) notes port resilience.")
    stub_doc.add_heading("References", level=1)
    para = hanging_paragraph(stub_doc)
    para.add_run("Yilmaz (2024) 'Port resilience', ")
    italic_run = para.add_run("Transport Policy")
    italic_run.italic = True
    para.add_run(", 14(2), pp. 10-20. Available at: doi:10.1000/yilmaz.")
    stub_doc.save(str(stub_docx))
    stub_codes = {item["code"] for item in compliance_misses(stub_docx, [sources[0]])}
    assert "author" in stub_codes

    # PDF compound author and page verification with raw ALL-CAPS metadata.
    assert (
        compound_author(
            "Please cite this article as: WAMBA, S.F. (2020) Logistics\nFOSSO WAMBA, Samuel\n"
        )
        == "Fosso Wamba, S."
    )

    seq = open_sequence()
    pdf_path = workspace / "uploads" / ESSAY / "yilmaz.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(
        _minimal_pdf(
            [
                "YILMAZ, D. (2024) Port resilience.\n4\nThroughput rose by 12 percent.",
            ]
        )
    )
    pdf_source = {
        "id": "src-pdf",
        "origin": "upload",
        "locator": f"uploads/{ESSAY}/yilmaz.pdf",
        "author": "YILMAZ, D.",
        "year": "2024",
    }
    kept, issues = gather_source(seq, pdf_source, 0)
    assert issues == []
    assert kept is not None

    kept_norm, issues_norm = gather_source(seq, {**pdf_source, "author": "Yilmaz, D."}, 0)
    assert issues_norm == []
    assert kept_norm is not None

    _bad, bad_issues = gather_source(seq, {**pdf_source, "author": "Invented, X."}, 0)
    assert bad_issues

    opened_norm = apply_opened_citation(pdf_source, seq)
    assert opened_norm["author"] == "Yilmaz, D."

    assert (
        in_text_page_issues(
            [{"body": "Port throughput rose (Yilmaz, 2024, p. 4)."}],
            [pdf_source],
        )
        == []
    )
    assert in_text_page_issues(
        [{"body": "Port throughput rose (Yilmaz, 2024, p. 99)."}],
        [pdf_source],
    )

    # Also verify text upload with Unicode ALL-CAPS author.
    write_upload(
        workspace,
        ESSAY,
        "garcia.md",
        "GARCÍA, M. (2023) Coastal floods.\nO'CONNOR, P. (2022) Maritime corridors.\n",
    )
    kept_garcia, garcia_issues = gather_source(
        seq,
        {
            "id": "src-g",
            "origin": "upload",
            "locator": f"uploads/{ESSAY}/garcia.md",
            "author": "García, M.",
            "year": "2023",
        },
        0,
    )
    assert garcia_issues == []
    assert kept_garcia is not None
