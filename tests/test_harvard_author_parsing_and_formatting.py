"""Regression tests for Harvard author parsing, short-form citations, and reference-line formatting."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from helpers import harvard_cite, harvard_reference_entries

from camp_cite.styles.harvard_ctr import accepted_author_variants, format_reference
from essay_writer.research.sources import short_form, stored_authors, structured_authors


def in_text(markers: list[dict], sources: list[dict]) -> str:
    return harvard_cite(sources, markers)


def reference_list(cited_ids: list[str], sources: list[dict]) -> list[str]:
    return [entry.text for entry in harvard_reference_entries(sources, cited_ids=cited_ids)]


def reference_line(source: dict) -> str:
    return format_reference(source).text


def reference_parts(source: dict) -> list[tuple[str, bool]]:
    return [(run.text, run.italic) for run in format_reference(source).runs]


def _assert_docx_references_match(path: Path, sources: list[dict[str, object]]) -> None:
    doc = Document(str(path))
    ref_heading_idx = next(
        i for i, p in enumerate(doc.paragraphs) if p.text.strip() == "References"
    )
    ref_paras = [p for p in doc.paragraphs[ref_heading_idx + 1 :] if p.text.strip()]
    assert len(ref_paras) == len(sources)
    for para, src in zip(ref_paras, sources, strict=True):
        expected_variants = accepted_author_variants(src)
        assert any(para.text.startswith(variant) for variant in expected_variants), (
            para.text,
            expected_variants,
        )
        italic_target = str(src.get("container") or src.get("title") or "")
        if italic_target:
            assert any(r.italic and italic_target in (r.text or "") for r in para.runs), (
                italic_target,
                [(r.text, r.italic) for r in para.runs],
            )


def _write_reference_docx(path: Path, body: str, sources: list[dict[str, object]]) -> None:
    document = Document()
    document.add_paragraph(body)
    document.add_heading("References", level=1)
    for source in sources:
        paragraph = document.add_paragraph()
        for piece, italic in reference_parts(dict(source)):
            run = paragraph.add_run(piece)
            run.italic = italic
    document.save(str(path))


def _write_harvard_list_docx(
    path: Path, body: str, cited_ids: list[str], sources: list[dict[str, object]]
) -> None:
    """Write a Word doc using reference_list lines with italicised containers/titles."""
    lines = reference_list(cited_ids, sources)
    document = Document()
    document.add_paragraph(body)
    document.add_heading("References", level=1)
    by_id = {str(src.get("source_id") or src.get("id")): src for src in sources}
    for source_id, line in zip(cited_ids, lines, strict=True):
        source = by_id[source_id]
        italic_target = str(source.get("container") or source.get("title") or "")
        paragraph = document.add_paragraph()
        if italic_target and italic_target in line:
            before, after = line.split(italic_target, 1)
            if before:
                paragraph.add_run(before)
            run = paragraph.add_run(italic_target)
            run.italic = True
            if after:
                paragraph.add_run(after)
        else:
            paragraph.add_run(line)
    document.save(str(path))


def test_comma_separated_multi_author_initials_parse_as_distinct_authors(tmp_path: Path) -> None:
    two_raw = "Anguelovski, I., Connolly, J. J."
    two_parsed = structured_authors(two_raw)
    assert two_parsed == [
        {"family": "Anguelovski", "given": "I."},
        {"family": "Connolly", "given": "J. J."},
    ]

    three_raw = "Anguelovski, I., Connolly, J. J., Garcia-Lamarca, M."
    three_parsed = structured_authors(three_raw)
    assert three_parsed == [
        {"family": "Anguelovski", "given": "I."},
        {"family": "Connolly", "given": "J. J."},
        {"family": "Garcia-Lamarca", "given": "M."},
    ]

    four_raw = "Anguelovski, I., Connolly, J. J., Garcia-Lamarca, M., Cole, H."
    four_parsed = structured_authors(four_raw)
    assert len(four_parsed) == 4
    assert [item["family"] for item in four_parsed] == [
        "Anguelovski",
        "Connolly",
        "Garcia-Lamarca",
        "Cole",
    ]

    hyphenated_raw = "Li, Y., Svenning, J.-C., Zhou, W."
    assert structured_authors(hyphenated_raw) == [
        {"family": "Li", "given": "Y."},
        {"family": "Svenning", "given": "J.-C."},
        {"family": "Zhou", "given": "W."},
    ]

    with_and_raw = "Keith, A., Jones, B., Smith, C. and Patel, D."
    assert structured_authors(with_and_raw) == [
        {"family": "Keith", "given": "A."},
        {"family": "Jones", "given": "B."},
        {"family": "Smith", "given": "C."},
        {"family": "Patel", "given": "D."},
    ]

    oxford_raw = "Smith, J., Lee, C., Patel, A., and Wu, B."
    assert structured_authors(oxford_raw) == [
        {"family": "Smith", "given": "J."},
        {"family": "Lee", "given": "C."},
        {"family": "Patel", "given": "A."},
        {"family": "Wu", "given": "B."},
    ]

    assert stored_authors({}, two_raw) == two_parsed
    assert short_form({"author": two_raw, "year": "2018"}) == "(Anguelovski and Connolly, 2018)"
    assert (
        short_form({"author": three_raw, "year": "2018"})
        == "(Anguelovski, Connolly and Garcia-Lamarca, 2018)"
    )
    assert short_form({"author": four_raw, "year": "2018"}) == "(Anguelovski et al., 2018)"
    assert short_form({"author": hyphenated_raw, "year": "2024"}) == "(Li, Svenning and Zhou, 2024)"

    source_two: dict[str, object] = {
        "source_id": "src-ang-2",
        "author": two_raw,
        "authors": two_parsed,
        "year": "2018",
        "title": "Green gentrification in Barcelona",
        "container": "Cities",
        "volume": "81",
        "pages": "10-20",
        "doi": "10.1000/ang2",
    }
    source_three: dict[str, object] = {
        "source_id": "src-ang-3",
        "author": three_raw,
        "authors": three_parsed,
        "year": "2019",
        "title": "Urban greening justice",
        "container": "Urban Studies",
        "volume": "56",
        "issue": "2",
        "pages": "100-118",
        "doi": "10.1000/ang3",
    }
    source_hyphen: dict[str, object] = {
        "source_id": "src-hy",
        "author": hyphenated_raw,
        "year": "2024",
        "title": "Cooling corridors",
    }
    assert in_text([{"source_id": "src-ang-2"}], [source_two]) == "(Anguelovski and Connolly, 2018)"
    assert (
        in_text([{"source_id": "src-ang-3"}], [source_three])
        == "(Anguelovski, Connolly and Garcia-Lamarca, 2019)"
    )
    assert in_text([{"source_id": "src-hy"}], [source_hyphen]) == "(Li, Svenning and Zhou, 2024)"

    line_two = reference_list(["src-ang-2"], [source_two])[0]
    assert line_two == (
        "Anguelovski, I. and Connolly, J.J. (2018) 'Green gentrification in Barcelona', "
        "Cities, 81, pp. 10\u201320. Available at: https://doi.org/10.1000/ang2"
    )
    assert "I.C.J.J." not in line_two
    assert "I.C.J.J." not in reference_line(source_two)

    line_three = reference_list(["src-ang-3"], [source_three])[0]
    assert line_three == (
        "Anguelovski, I., Connolly, J.J. and Garcia-Lamarca, M. (2019) "
        "'Urban greening justice', Urban Studies, 56(2), pp. 100\u2013118. Available at: https://doi.org/10.1000/ang3"
    )
    assert "I.C.J.J." not in line_three

    docx_path = tmp_path / "anguelovski.docx"
    _write_harvard_list_docx(
        docx_path,
        "Urban greening shapes housing (Anguelovski and Connolly, 2018).",
        ["src-ang-2", "src-ang-3"],
        [source_two, source_three],
    )
    _assert_docx_references_match(docx_path, [source_two, source_three])


def test_short_form_and_in_text_extract_surnames_for_single_personal_authors_but_keep_orgs() -> (
    None
):
    personal_cases = [
        ("Dillip Kumar Das", "2025", "(Das, 2025)"),
        ("Osman Zeybek", "2026", "(Zeybek, 2026)"),
        ("Jane Smith", "2024", "(Smith, 2024)"),
        ("Ann van der Berg", "2024", "(van der Berg, 2024)"),
        ("Jens-Christian Svenning", "2024", "(Svenning, 2024)"),
        ("Georgios-Rafail Papadopoulos", "2023", "(Papadopoulos, 2023)"),
        ("Erin L. O’Donnell", "2018", "(O’Donnell, 2018)"),
        ("Ahmet ÜNAL", "2024", "(Ünal, 2024)"),
        ("Cem CÜCE", "2023", "(Cüce, 2023)"),
        ("María GARCÍA-LAMARCA", "2022", "(García-Lamarca, 2022)"),
        ("Fosso Wamba, S.", "2020", "(Fosso Wamba, 2020)"),
        ("van der Berg, Ann", "2018", "(van der Berg, 2018)"),
    ]
    for author, year, expected in personal_cases:
        assert short_form({"author": author, "year": year}) == expected, author
        src = {"source_id": "p1", "author": author, "year": year, "title": "Study"}
        assert in_text([{"source_id": "p1"}], [src]) == expected, author

    org_cases = [
        ("WHO", "2024", "(WHO, 2024)"),
        ("IPCC", "2023", "(IPCC, 2023)"),
        ("UN-Habitat", "2022", "(UN-Habitat, 2022)"),
        ("World Health Organization", "2024", "(World Health Organization, 2024)"),
        ("World Bank", "2021", "(World Bank, 2021)"),
        ("Department for Education", "2024", "(Department for Education, 2024)"),
        ("Department for Health", "2024", "(Department for Health, 2024)"),
        ("Food and Agriculture Organization", "2023", "(Food and Agriculture Organization, 2023)"),
        ("UK Government", "2023", "(UK Government, 2023)"),
        ("UK DEFRA", "2023", "(UK DEFRA, 2023)"),
        ("IPCC WGI", "2023", "(IPCC WGI, 2023)"),
    ]
    for org, year, expected in org_cases:
        assert short_form({"author": org, "year": year}) == expected, org
        src = {"source_id": "o1", "author": org, "year": year, "title": "Policy report"}
        assert in_text([{"source_id": "o1"}], [src]) == expected, org

    explicit_org = {
        "source_id": "o2",
        "author": "Custom Think Tank",
        "organisation": True,
        "year": "2024",
        "title": "Briefing",
    }
    assert short_form(explicit_org) == "(Custom Think Tank, 2024)"
    assert in_text([{"source_id": "o2"}], [explicit_org]) == "(Custom Think Tank, 2024)"


def test_reference_line_and_reference_list_format_given_first_authors_in_harvard_style(
    tmp_path: Path,
) -> None:
    cases = [
        (
            "Dillip Kumar Das",
            "Das, D.K.",
            "2025",
            "Smart urban mobility",
            "Cities",
            "150",
            "1",
            "12-24",
            "10.1000/das2025",
        ),
        (
            "Osman Zeybek",
            "Zeybek, O.",
            "2026",
            "Landscape connectivity",
            "Urban Forestry",
            "94",
            "",
            "45-58",
            "10.1000/zeybek2026",
        ),
        (
            "Yuxiang Li and Jens-Christian Svenning and Wei Zhou",
            "Li, Y., Svenning, J.-C. and Zhou, W.",
            "2024",
            "Urban cooling networks",
            "Nature Cities",
            "1",
            "3",
            "101-115",
            "10.1000/li2024",
        ),
        (
            "Yuxiang Li and Jens-Christian Svenning",
            "Li, Y. and Svenning, J.-C.",
            "2024",
            "Canopy equity",
            "Landscape Ecology",
            "39",
            "4",
            "77-90",
            "10.1000/lisvenning2024",
        ),
        (
            "Georgios-Rafail Papadopoulos and Ahmet ÜNAL",
            "Papadopoulos, G.-R. and Ünal, A.",
            "2024",
            "Mediterranean heat islands",
            "Sustainable Cities",
            "102",
            "",
            "1-14",
            "10.1000/papa2024",
        ),
        (
            "Cem CÜCE and María GARCÍA-LAMARCA",
            "Cüce, C. and García-Lamarca, M.",
            "2023",
            "Thermal comfort retrofits",
            "Energy Policy",
            "178",
            "2",
            "30-42",
            "10.1000/cuce2023",
        ),
    ]

    flat_sources: list[dict[str, object]] = []
    for index, (
        raw_author,
        expected_author,
        year,
        title,
        journal,
        vol,
        iss,
        pages,
        doi,
    ) in enumerate(cases, start=1):
        src: dict[str, object] = {
            "source_id": f"flat-{index}",
            "author": raw_author,
            "year": year,
            "title": title,
            "container": journal,
            "volume": vol,
            "pages": pages,
            "doi": doi,
        }
        if iss:
            src["issue"] = iss
        line = reference_line(src)
        assert line.startswith(f"{expected_author} ({year}) '{title}', {journal}"), raw_author
        assert reference_list([f"flat-{index}"], [src]) == [line], raw_author
        flat_sources.append(src)

    # Every rendered flat given-name-first line must carry accepted Harvard author & italic runs.
    flat_docx = tmp_path / "flat-harvard.docx"
    _write_reference_docx(flat_docx, "Urban climate evidence across cities.", flat_sources)
    _assert_docx_references_match(flat_docx, flat_sources)

    # Particle surnames preserve particles cleanly in structured and flat forms.
    particle_raw = "Ann van der Berg"
    assert structured_authors(particle_raw) == [{"family": "van der Berg", "given": "Ann"}]
    particle_source: dict[str, object] = {
        "source_id": "particle-1",
        "author": particle_raw,
        "authors": structured_authors(particle_raw),
        "year": "2024",
        "title": "Delta flood governance",
        "container": "Water Policy",
        "volume": "26",
        "pages": "5-18",
        "doi": "10.1000/vdb2024",
    }
    particle_line = reference_line(particle_source)
    assert particle_line == (
        "van der Berg, A. (2024) 'Delta flood governance', Water Policy, 26, pp. 5\u201318. "
        "Available at: https://doi.org/10.1000/vdb2024"
    )
    assert reference_line({k: v for k, v in particle_source.items() if k != "authors"}) == (
        particle_line
    )
    assert reference_list(["particle-1"], [particle_source]) == [particle_line]

    particle_docx = tmp_path / "particle-harvard.docx"
    _write_harvard_list_docx(
        particle_docx,
        "Flood governance matters (van der Berg, 2024).",
        ["particle-1"],
        [particle_source],
    )
    _assert_docx_references_match(particle_docx, [particle_source])

    # Organisational authors stay intact and keep italicised titles in .docx output.
    org_sources: list[dict[str, object]] = [
        {
            "source_id": "org-who",
            "author": "World Health Organization",
            "year": "2024",
            "title": "Urban health guidelines",
            "url": "https://example.org/who-urban-health",
            "accessed": "10 January 2025",
        },
        {
            "source_id": "org-ipcc",
            "author": "IPCC",
            "year": "2023",
            "title": "Climate change synthesis",
            "publisher": "IPCC",
        },
        {
            "source_id": "org-unh",
            "author": "UN-Habitat",
            "year": "2022",
            "title": "World cities report",
            "publisher": "UN-Habitat",
        },
        {
            "source_id": "org-dfh",
            "author": "Department for Health",
            "year": "2024",
            "title": "Heatwave preparedness plan",
            "place": "London",
            "publisher": "Department for Health",
        },
    ]
    for org_src in org_sources:
        line = reference_line(org_src)
        assert line.startswith(f"{org_src['author']} ({org_src['year']})"), org_src["author"]
        assert reference_list([str(org_src["source_id"])], [org_src]) == [line], org_src["author"]

    org_docx = tmp_path / "orgs-harvard.docx"
    _write_reference_docx(
        org_docx, "Policy guidance (World Health Organization, 2024).", org_sources
    )
    _assert_docx_references_match(org_docx, org_sources)
