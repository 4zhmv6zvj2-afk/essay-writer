"""Regression tests for multi-line PDF titles, multi-author PDF verification, and trailing et al. Harvard handling."""

from __future__ import annotations

import io
from pathlib import Path

from docx import Document
from helpers import ESSAY, open_sequence

from essay_writer.citations.harvard import HarvardCatalog, format_reference
from essay_writer.citations.not_in_sources import gather_source
from essay_writer.research.sources import short_form, stored_authors, structured_authors
from essay_writer.word.render import render_word


def in_text(markers: list[dict], sources: list[dict]) -> str:
    return HarvardCatalog.from_sources(sources).cite(markers)


def reference_list(cited_ids: list[str], sources: list[dict]) -> list[str]:
    return [
        entry.text
        for entry in HarvardCatalog.from_sources(sources, cited_ids=cited_ids).reference_entries()
    ]


def reference_line(source: dict) -> str:
    return format_reference(source).text


def reference_parts(source: dict) -> list[tuple[str, bool]]:
    return list(format_reference(source).runs)


def compliance_misses(path: Path, sources: list[dict]) -> list[dict[str, str]]:
    return HarvardCatalog.from_sources(sources).verify(path).miss_dicts()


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


def _write_pdf(workspace: Path, name: str, pages: list[str]) -> str:
    target = workspace / "uploads" / ESSAY / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(_minimal_pdf(pages))
    return f"uploads/{ESSAY}/{name}"


def _write_docx_from_reference_parts(
    path: Path, body: str, sources: list[dict[str, object]]
) -> None:
    document = Document()
    document.add_paragraph(body)
    document.add_heading("References", level=1)
    for source in sources:
        para = document.add_paragraph()
        for piece, italic in reference_parts(dict(source)):
            run = para.add_run(piece)
            run.italic = italic
    document.save(str(path))


def test_multiline_pdf_title_matches_clean_single_line_and_refuses_altered_words(
    workspace: Path,
) -> None:
    seq = open_sequence()
    locator = _write_pdf(
        workspace,
        "street-trees.pdf",
        [
            (
                "Building and Environment 210 (2022)\n"
                "How do street trees affect urban temperatures and radiation \n"
                "exchange? Observations in Munich\n"
                "Ricard Segura\n"
                "Street trees lower daytime radiant load across narrow canyons.\n"
            )
        ],
    )
    clean_title = (
        "How do street trees affect urban temperatures and radiation exchange? "
        "Observations in Munich"
    )
    kept, issues = gather_source(
        seq,
        {
            "id": "src-trees",
            "origin": "upload",
            "locator": locator,
            "author": "Ricard Segura",
            "year": "2022",
            "title": clean_title,
        },
        0,
    )
    assert issues == []
    assert kept is not None
    assert kept["title"] == clean_title
    assert "\n" not in kept["title"]
    assert kept["field_sources"]["title"] == "file"

    # A title submitted with raw newlines/extra spaces is also normalized to single spaces.
    wrapped_kept, wrapped_issues = gather_source(
        seq,
        {
            "id": "src-trees-wrapped",
            "origin": "upload",
            "locator": locator,
            "author": "Ricard Segura",
            "year": "2022",
            "title": (
                "How do street trees affect urban temperatures and radiation  \n"
                "exchange?   Observations in Munich"
            ),
        },
        0,
    )
    assert wrapped_issues == []
    assert wrapped_kept is not None
    assert wrapped_kept["title"] == clean_title
    assert "\n" not in wrapped_kept["title"]

    # Any altered or invented word in the title stays strictly refused.
    altered_kept, altered_issues = gather_source(
        seq,
        {
            "id": "src-trees-bad",
            "origin": "upload",
            "locator": locator,
            "author": "Ricard Segura",
            "year": "2022",
            "title": (
                "How do street trees affect rural temperatures and radiation exchange? "
                "Observations in Munich"
            ),
        },
        0,
    )
    assert altered_kept is None
    assert altered_issues
    assert altered_issues[0]["code"] == "not-in-sources"
    assert "title" in altered_issues[0]["reason"]


def test_multi_author_pdf_matching_accepts_real_bylines_and_refuses_invented_or_misspelled_authors(
    workspace: Path,
) -> None:
    seq = open_sequence()
    elsevier_locator = _write_pdf(
        workspace,
        "segura-elsevier.pdf",
        [
            (
                "Urban Climate 44 (2022)\n"
                "Urban canopy radiation modelling\n"
                "Ricard Segura a, E. Scott Krayenhoff b, Alberto Martilli c, "
                "Alba Badia a, Carme Estruch a\n"
                ", Sergi Ventura a, Gara Villalba a,d,*\n"
                "Abstract: Canopy shading reduces urban heat islands.\n"
            )
        ],
    )
    accepted_forms = [
        (
            "Ricard Segura, E. Scott Krayenhoff, Alberto Martilli, Alba Badia, "
            "Carme Estruch, Sergi Ventura, Gara Villalba"
        ),
        (
            "Ricard Segura, E. Scott Krayenhoff, Alberto Martilli, Alba Badia, "
            "Carme Estruch, Sergi Ventura, and Gara Villalba"
        ),
        (
            "Ricard Segura and E. Scott Krayenhoff and Alberto Martilli and Alba Badia "
            "and Carme Estruch and Sergi Ventura and Gara Villalba"
        ),
        "Ricard Segura & E. Scott Krayenhoff",
        "Ricard Segura; E. Scott Krayenhoff; Alberto Martilli; Gara Villalba",
        (
            "Segura, R., Krayenhoff, E. S., Martilli, A., Badia, A., "
            "Estruch, C., Ventura, S. and Villalba, G."
        ),
        "R. Segura, E. S. Krayenhoff, A. Martilli",
    ]
    for idx, author_claim in enumerate(accepted_forms):
        kept, issues = gather_source(
            seq,
            {
                "id": f"src-segura-{idx}",
                "origin": "upload",
                "locator": elsevier_locator,
                "author": author_claim,
                "year": "2022",
                "title": "Urban canopy radiation modelling",
            },
            0,
        )
        assert issues == [], f"{author_claim!r} unexpectedly refused: {issues}"
        assert kept is not None
        assert kept["field_sources"]["author"] == "file"

    # Springer/Nature/MDPI glued digit superscripts on co-authors.
    springer_locator = _write_pdf(
        workspace,
        "segura-springer.pdf",
        [
            (
                "Nature Cities 2022\n"
                "Urban canopy radiation modelling\n"
                "Ricard Segura1,*, E. Scott Krayenhoff2, Alberto Martilli3\n"
                ", Gara Villalba1,4\n"
            )
        ],
    )
    kept_sp, issues_sp = gather_source(
        seq,
        {
            "id": "src-springer",
            "origin": "upload",
            "locator": springer_locator,
            "author": "Ricard Segura, E. Scott Krayenhoff, Alberto Martilli, and Gara Villalba",
            "year": "2022",
            "title": "Urban canopy radiation modelling",
        },
        0,
    )
    assert issues_sp == []
    assert kept_sp is not None

    # Strict refusals: even one missing, invented, misspelled, or mismatched author must fail.
    refused_forms = [
        "Ricard Segura, E. Scott Krayenhoff, Fake Author",
        "Ricard Segura, E. Scott Krayenhof, Alberto Martilli",
        "Ricard Segura and Robert Martilli",
        "Segura, R., Krayenhoff, E. M., Martilli, A.",
        "Ricard Krayenhoff and Alberto Martilli",
    ]
    for idx, bad_author in enumerate(refused_forms):
        kept_bad, bad_issues = gather_source(
            seq,
            {
                "id": f"src-bad-{idx}",
                "origin": "upload",
                "locator": elsevier_locator,
                "author": bad_author,
                "year": "2022",
                "title": "Urban canopy radiation modelling",
            },
            0,
        )
        assert kept_bad is None, f"{bad_author!r} should have been refused"
        assert bad_issues
        assert bad_issues[0]["code"] == "not-in-sources"
        assert "author" in bad_issues[0]["reason"]

    # Zero-fabrication: initials-only PDF must refuse invented full given names.
    initials_locator = _write_pdf(
        workspace,
        "initials-only.pdf",
        [("Urban Climate (2022)\nR. Segura a, A. Martilli b\nAn author wrote a fake summary.\n")],
    )
    kept_inv_given, inv_given_issues = gather_source(
        seq,
        {
            "id": "src-inv-given",
            "origin": "upload",
            "locator": initials_locator,
            "author": "Robert Segura and Alberto Martilli",
            "year": "2022",
        },
        0,
    )
    assert kept_inv_given is None
    assert inv_given_issues

    # Lowercase prose ("An author ... a fake") must not satisfy initial+surname claims.
    kept_prose, prose_issues = gather_source(
        seq,
        {
            "id": "src-prose",
            "origin": "upload",
            "locator": initials_locator,
            "author": "A. Author and A. Fake",
            "year": "2022",
        },
        0,
    )
    assert kept_prose is None
    assert prose_issues


def test_trailing_et_al_parsing_formatting_rendering_and_step9_verification(
    tmp_path: Path,
) -> None:
    cases = [
        ("R. Segura et al.", "Segura", "R.", "Segura, R. et al.", "2022", "(Segura et al., 2022)"),
        (
            "A. Dimoudi et al.",
            "Dimoudi",
            "A.",
            "Dimoudi, A. et al.",
            "2013",
            "(Dimoudi et al., 2013)",
        ),
        (
            "E Scott Krayenhoff et al",
            "Krayenhoff",
            "E Scott",
            "Krayenhoff, E.S. et al.",
            "2021",
            "(Krayenhoff et al., 2021)",
        ),
        (
            "Mukul Tewari et al",
            "Tewari",
            "Mukul",
            "Tewari, M. et al.",
            "2019",
            "(Tewari et al., 2019)",
        ),
        ("Segura, R. et al.", "Segura", "R.", "Segura, R. et al.", "2022", "(Segura et al., 2022)"),
        (
            "Segura, R., et al.",
            "Segura",
            "R.",
            "Segura, R. et al.",
            "2022",
            "(Segura et al., 2022)",
        ),
        (
            "Krayenhoff, E.S. et al",
            "Krayenhoff",
            "E.S.",
            "Krayenhoff, E.S. et al.",
            "2021",
            "(Krayenhoff et al., 2021)",
        ),
    ]

    for (
        raw_author,
        expected_family,
        expected_given,
        expected_ref_author,
        year,
        expected_cite,
    ) in cases:
        parsed = structured_authors(raw_author)
        assert len(parsed) == 1, raw_author
        assert parsed[0]["family"] == expected_family, raw_author
        assert parsed[0]["given"] == expected_given, raw_author
        assert parsed[0].get("et_al") is True, raw_author
        assert parsed[0]["family"].casefold() not in {"al", "al."}, raw_author
        assert stored_authors({"authors": parsed}, None) == parsed, raw_author

        assert short_form({"author": raw_author, "year": year}) == expected_cite, raw_author
        assert short_form({"authors": parsed, "year": year}) == expected_cite, raw_author

        raw_src: dict[str, object] = {
            "source_id": f"raw-{expected_family.lower()}-{year}",
            "author": raw_author,
            "year": year,
            "title": f"Urban cooling study by {expected_family}",
            "container": "Building and Environment",
            "volume": "210",
            "pages": "10-22",
            "doi": f"10.1000/{expected_family.lower()}.{year}",
        }
        structured_src: dict[str, object] = {
            **raw_src,
            "source_id": f"struct-{expected_family.lower()}-{year}",
            "authors": parsed,
        }

        assert in_text([{"source_id": raw_src["source_id"]}], [raw_src]) == expected_cite, (
            raw_author
        )
        assert (
            in_text([{"source_id": structured_src["source_id"]}], [structured_src]) == expected_cite
        ), raw_author
        assert (
            in_text(
                [{"source_id": structured_src["source_id"], "form": "narrative"}],
                [structured_src],
            )
            == f"{expected_family} et al. ({year})"
        ), raw_author
        assert "(al." not in in_text([{"source_id": structured_src["source_id"]}], [structured_src])
        assert "(al," not in in_text([{"source_id": structured_src["source_id"]}], [structured_src])

        expected_prefix = f"{expected_ref_author} ({year}) "
        assert reference_line(raw_src).startswith(expected_prefix), raw_author
        assert reference_list([str(raw_src["source_id"])], [raw_src])[0].startswith(
            expected_prefix
        ), raw_author
        assert reference_list([str(structured_src["source_id"])], [structured_src])[0].startswith(
            expected_prefix
        ), raw_author
        assert expected_family in expected_cite, raw_author

    # End-to-end Word rendering + Step 9 harvard_ref_check verification.
    four_sources: list[dict[str, object]] = [
        {
            "source_id": "doi:10.1000/segura.2022",
            "short_id": "S1",
            "author": "R. Segura et al.",
            "authors": structured_authors("R. Segura et al."),
            "year": "2022",
            "title": "Urban canopy radiation exchange",
            "container": "Urban Climate",
            "volume": "44",
            "pages": "1-14",
            "doi": "10.1000/segura.2022",
        },
        {
            "source_id": "doi:10.1000/dimoudi.2013",
            "short_id": "S2",
            "author": "A. Dimoudi et al.",
            "authors": structured_authors("A. Dimoudi et al."),
            "year": "2013",
            "title": "Urban heat island intensity in a medium-sized city",
            "container": "Building and Environment",
            "volume": "64",
            "pages": "1-9",
            "doi": "10.1000/dimoudi.2013",
        },
        {
            "source_id": "doi:10.1000/krayenhoff.2021",
            "short_id": "S3",
            "author": "E Scott Krayenhoff et al",
            "authors": structured_authors("E Scott Krayenhoff et al"),
            "year": "2021",
            "title": "Cooling hot cities with street trees",
            "container": "Environmental Research Letters",
            "volume": "16",
            "issue": "5",
            "pages": "12-25",
            "doi": "10.1000/krayenhoff.2021",
        },
        {
            "source_id": "doi:10.1000/tewari.2019",
            "short_id": "S4",
            "author": "Mukul Tewari et al",
            "authors": structured_authors("Mukul Tewari et al"),
            "year": "2019",
            "title": "Interaction of urban heat islands and heat waves",
            "container": "Environmental Research Letters",
            "volume": "14",
            "pages": "50-62",
            "doi": "10.1000/tewari.2019",
        },
    ]

    # Alphabetical reference_list ordering must sort by Dimoudi, Krayenhoff, Segura, Tewari (never al.).
    ordered_lines = reference_list([str(s["source_id"]) for s in four_sources], four_sources)
    assert ordered_lines[0].startswith("Dimoudi, A. et al. (2013)")
    assert ordered_lines[1].startswith("Krayenhoff, E.S. et al. (2021)")
    assert ordered_lines[2].startswith("Segura, R. et al. (2022)")
    assert ordered_lines[3].startswith("Tewari, M. et al. (2019)")

    draft = {
        "title": "Urban Cooling Evidence",
        "sections": [
            {
                "heading": "Analysis",
                "paragraphs": [
                    "Tree shading mitigates daytime heat [@S1] [@S2] [@S3] [@S4].",
                ],
            }
        ],
    }
    docx_bytes = render_word(draft, four_sources, {"module_code": ESSAY})
    word_path = tmp_path / "et-al-valid.docx"
    word_path.write_bytes(docx_bytes)

    doc = Document(io.BytesIO(docx_bytes))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    for expected_cite in (
        "(Segura et al., 2022)",
        "(Dimoudi et al., 2013)",
        "(Krayenhoff et al., 2021)",
        "(Tewari et al., 2019)",
    ):
        assert expected_cite in full_text
    assert "(al." not in full_text
    assert "(al," not in full_text
    assert all("\n" not in p.text for p in doc.paragraphs)

    # Step 9 verification passes for both structured and raw-author source dicts.
    assert compliance_misses(word_path, four_sources) == []
    raw_only_sources = [{k: v for k, v in s.items() if k != "authors"} for s in four_sources]
    assert compliance_misses(word_path, raw_only_sources) == []

    # Also verify reference_parts-built docx passes compliance_misses.
    parts_path = tmp_path / "et-al-parts.docx"
    _write_docx_from_reference_parts(
        parts_path, "Urban cooling (Segura et al., 2022).", raw_only_sources
    )
    assert compliance_misses(parts_path, raw_only_sources) == []


def test_step9_harvard_ref_check_still_strictly_refuses_bad_et_al_references(
    tmp_path: Path,
) -> None:
    source: dict[str, object] = {
        "source_id": "doi:10.1000/segura.2022",
        "author": "R. Segura et al.",
        "authors": structured_authors("R. Segura et al."),
        "year": "2022",
        "title": "Urban canopy radiation exchange",
        "container": "Urban Climate",
        "volume": "44",
        "pages": "1-14",
        "doi": "10.1000/segura.2022",
    }

    def _save_custom_ref(name: str, ref_prefix: str) -> Path:
        path = tmp_path / name
        doc = Document()
        doc.add_paragraph("Urban cooling evidence (Segura et al., 2022).")
        doc.add_heading("References", level=1)
        if ref_prefix:
            para = doc.add_paragraph()
            para.add_run(ref_prefix)
            run = para.add_run("Urban Climate")
            run.italic = True
            para.add_run(", 44, pp. 1-14. Available at: doi:10.1000/segura.2022.")
        doc.save(str(path))
        return path

    # Wrong year must be refused.
    wrong_year = _save_custom_ref(
        "wrong-year.docx", "Segura, R. et al. (2020) 'Urban canopy radiation exchange', "
    )
    wrong_year_codes = {m["code"] for m in compliance_misses(wrong_year, [source])}
    assert "year" in wrong_year_codes

    # Missing year must be refused.
    missing_year = _save_custom_ref(
        "missing-year.docx", "Segura, R. et al. 'Urban canopy radiation exchange', "
    )
    missing_year_codes = {m["code"] for m in compliance_misses(missing_year, [source])}
    assert "year" in missing_year_codes

    # Wrong surname must be refused.
    wrong_surname = _save_custom_ref(
        "wrong-surname.docx", "Martilli, A. et al. (2022) 'Urban canopy radiation exchange', "
    )
    wrong_surname_codes = {m["code"] for m in compliance_misses(wrong_surname, [source])}
    assert "author" in wrong_surname_codes
    assert "year" in wrong_surname_codes

    # Surname-only stub (missing initial R.) must be refused.
    stub_ref = _save_custom_ref(
        "stub-ref.docx", "Segura et al. (2022) 'Urban canopy radiation exchange', "
    )
    stub_codes = {m["code"] for m in compliance_misses(stub_ref, [source])}
    assert "author" in stub_codes

    # Missing reference line must be refused with lead surname Segura (never al.).
    missing_ref = _save_custom_ref("missing-ref.docx", "")
    # Add an unrelated reference so the References section itself is non-empty.
    doc = Document(str(missing_ref))
    para = doc.add_paragraph()
    para.add_run("Other, A. (2020) 'Unrelated study', ")
    run = para.add_run("Cities")
    run.italic = True
    para.add_run(", 10, pp. 1-5.")
    doc.save(str(missing_ref))
    missing_misses = compliance_misses(missing_ref, [source])
    assert any(m["code"] == "source-line" for m in missing_misses)
    assert any("Segura (2022)" in m["detail"] for m in missing_misses)
    assert all("al." not in m["detail"] for m in missing_misses)
