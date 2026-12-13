"""Tests for Harvard reference checking, OpenAlex/Consensus biblio lookup, and whitespace normalization."""

from __future__ import annotations

import json
from pathlib import Path

from docx import Document
from helpers import (
    card_digest_for,
    confirm_download_words,
    open_sequence,
    plant_review_word_hash,
    store_confirmed_question,
    write_upload,
)

from essay_writer.brief.assignment_gate import remember_registration
from essay_writer.citations.harvard import HarvardCatalog
from essay_writer.citations.not_in_sources import gather_source
from essay_writer.research.saved_sources import abstract_lookup_fields, same_lookup_value
from essay_writer.research.search import essay_dig, openalex_search
from essay_writer.stages.late_chain import write_stage10
from essay_writer.word.word import word_manifest, write_docx
from essay_writer.workspace.paths import essay_dir, module_code, work_dir
from essay_writer.workspace.state import load_state, save_state


def compliance_misses(path, sources):
    return HarvardCatalog.from_sources(sources).verify(path).miss_dicts()


MODULE = "RPT5001AA"
NUMBER = "445566"
BRIEF = """
Assignment title: Individual reflective diary

Module title: Practice module
Module code: RPT5001AA

Aim: Understand the practice by reflecting on your own decisions.

Assignment task: Write four entries. Each entry names one decision and critically analyses it with theory and evidence.

Title page: module title, module code, assignment title, and the word count.
Include your student ID.
The name stays off the title page and the file.

Pages: Arial, size 12. 2.5 cm margins on all sides. Page numbers in the lower right.
"""


def _save_doc(path: Path, body: str, parts: list[tuple[str, bool]]) -> None:
    document = Document()
    document.add_paragraph(body)
    document.add_paragraph("References")
    paragraph = document.add_paragraph()
    for text, italic in parts:
        run = paragraph.add_run(text)
        run.italic = italic
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(path))


def _pdf_bytes(text: str) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode()
    content = (
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
    )
    return b"\n".join(
        [
            b"%PDF-1.4",
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj",
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj",
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>\nendobj",
            b"4 0 obj\n" + content + b"\nendobj",
            b"%%EOF",
        ]
    )


def _inverted_index(text: str) -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for index, word in enumerate(text.split()):
        found.setdefault(word, []).append(index)
    return found


def test_harvard_ref_check_accepts_given_name_first_as_harvard_initials(tmp_path):
    """Flat given-name-first authors pass with compact and spaced Harvard initials."""
    cases = [
        (
            {
                "id": "src-frisvold",
                "author": "George B. Frisvold and Dari Duval",
                "year": "2023",
                "title": "Water markets in arid basins",
                "container": "Water Resources Research",
                "volume": "59",
                "issue": "4",
                "pages": "101-118",
                "doi": "10.1000/frisvold",
            },
            "Frisvold, G.B. and Duval, D.",
            "Frisvold, G. B. and Duval, D.",
        ),
        (
            {
                "id": "src-womble",
                "author": (
                    "Philip Womble and Steven M. Gorelick and Barton H. Thompson "
                    "and J. Sebastian Hernandez\u2010Suarez"
                ),
                "year": "2024",
                "title": "Instream flow transfers",
                "container": "Environmental Research Letters",
                "volume": "19",
                "issue": "2",
                "pages": "12-25",
                "doi": "10.1000/womble",
            },
            "Womble, P., Gorelick, S.M., Thompson, B.H. and Hernandez-Suarez, J.S.",
            "Womble, P., Gorelick, S. M., Thompson, B. H. and Hernandez\u2010Suarez, J. S.",
        ),
        (
            {
                "id": "src-odonnell",
                "author": "Erin L. O\u2019Donnell",
                "year": "2018",
                "title": "Legal rights for rivers",
                "container": "Journal of Water Law",
                "volume": "25",
                "issue": "6",
                "pages": "40-52",
                "doi": "10.1000/odonnell",
            },
            "O'Donnell, E.L.",
            "O\u2019Donnell, E. L.",
        ),
        (
            {
                "id": "src-russo",
                "author": "T. A. Russo and Katherine A. Alfredo and Joshua Fisher",
                "year": "2014",
                "title": "Sustainable water management",
                "container": "Water Policy",
                "volume": "16",
                "issue": "3",
                "pages": "5-19",
                "doi": "10.1000/russo",
            },
            "Russo, T.A., Alfredo, K.A. and Fisher, J.",
            "Russo, T. A., Alfredo, K. A. and Fisher, J.",
        ),
    ]

    for index, (source, compact_author, spaced_author) in enumerate(cases):
        for variant, printed_author in (("compact", compact_author), ("spaced", spaced_author)):
            doc_path = tmp_path / f"case-{index}-{variant}.docx"
            parts = [
                (f"{printed_author} ({source['year']}) '{source['title']}', ", False),
                (source["container"], True),
                (
                    f", {source['volume']}({source['issue']}), pp. {source['pages']}. "
                    f"Available at: doi:{source['doi']}.",
                    False,
                ),
            ]
            _save_doc(doc_path, "Basin transfers shape allocation.", parts)
            assert compliance_misses(doc_path, [source]) == [], (source["id"], variant)


def test_harvard_ref_check_rejects_bare_and_truncated_authors_with_lead_surname(tmp_path):
    """Bare surnames and truncated author lists fail with the lead author's surname label."""
    frisvold = {
        "id": "src-frisvold",
        "author": "George B. Frisvold and Dari Duval",
        "year": "2023",
        "title": "Water markets in arid basins",
        "container": "Water Resources Research",
        "volume": "59",
        "issue": "4",
        "pages": "101-118",
        "doi": "10.1000/frisvold",
    }

    bare_path = tmp_path / "bare-frisvold.docx"
    _save_doc(
        bare_path,
        "Basin transfers shape allocation (Frisvold and Duval, 2023).",
        [
            ("Frisvold (2023) 'Water markets in arid basins', ", False),
            ("Water Resources Research", True),
            (", 59(4), pp. 101-118. Available at: doi:10.1000/frisvold.", False),
        ],
    )
    bare_misses = compliance_misses(bare_path, [frisvold])
    assert [item["code"] for item in bare_misses] == ["author"]
    assert bare_misses[0]["detail"].startswith("Reference for Frisvold (2023) ")
    assert "Reference for Duval" not in bare_misses[0]["detail"]

    truncated_path = tmp_path / "truncated-frisvold.docx"
    _save_doc(
        truncated_path,
        "Basin transfers shape allocation (Frisvold and Duval, 2023).",
        [
            ("Frisvold, G.B. (2023) 'Water markets in arid basins', ", False),
            ("Water Resources Research", True),
            (", 59(4), pp. 101-118. Available at: doi:10.1000/frisvold.", False),
        ],
    )
    truncated_misses = compliance_misses(truncated_path, [frisvold])
    assert [item["code"] for item in truncated_misses] == ["author"]
    assert truncated_misses[0]["detail"].startswith("Reference for Frisvold (2023) ")
    assert "Reference for Duval" not in truncated_misses[0]["detail"]

    # Matching by author/year fallback (no matching title or DOI) still locates lead author.
    fallback_source = {
        "id": "s1",
        "author": "George B. Frisvold and Dari Duval",
        "year": "2023",
        "title": "Short",
    }
    fallback_path = tmp_path / "fallback-truncated.docx"
    _save_doc(
        fallback_path,
        "Basin transfers shape allocation.",
        [("Frisvold, G.B. (2023) ", False), ("Short", True), (".", False)],
    )
    fallback_misses = compliance_misses(fallback_path, [fallback_source])
    assert [item["code"] for item in fallback_misses] == ["author"]
    assert fallback_misses[0]["detail"].startswith("Reference for Frisvold (2023) ")

    # Missing line label uses lead author surname, not last author surname.
    womble = {
        "id": "src-womble",
        "author": (
            "Philip Womble and Steven M. Gorelick and Barton H. Thompson "
            "and J. Sebastian Hernandez\u2010Suarez"
        ),
        "year": "2024",
        "title": "Instream flow transfers",
    }
    other_path = tmp_path / "other-ref.docx"
    _save_doc(
        other_path,
        "Body text.",
        [("Jones, A. (2020) ", False), ("Other study", True), (".", False)],
    )
    missing_misses = compliance_misses(other_path, [womble])
    assert [item["code"] for item in missing_misses] == ["source-line"]
    assert "Womble (2024)" in missing_misses[0]["detail"]
    assert "Hernandez" not in missing_misses[0]["detail"]

    # Bare surname for single author still fails.
    qin = {
        "id": "src-qin",
        "author": "Qin, Y.",
        "year": "2021",
        "title": "Stakeholder mapping",
    }
    qin_path = tmp_path / "bare-qin.docx"
    _save_doc(
        qin_path,
        "Body text.",
        [("Qin (2021) ", False), ("Stakeholder mapping", True), (".", False)],
    )
    qin_misses = compliance_misses(qin_path, [qin])
    assert [item["code"] for item in qin_misses] == ["author"]
    assert qin_misses[0]["detail"].startswith("Reference for Qin (2021) ")


def test_write_stage10_passes_for_given_name_first_author_with_harvard_line(
    workspace, monkeypatch, tmp_path
):
    """write_stage10 passes when a gathered given-name-first source prints standard Harvard initials."""
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(tmp_path / "Documents"))
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(BRIEF, encoding="utf-8")
    write_upload(
        workspace,
        MODULE,
        "frisvold.md",
        "\n".join(
            [
                "George B. Frisvold and Dari Duval",
                "2023",
                "Water markets in arid basins",
                "Water Resources Research",
                "59",
                "4",
                "101-118",
                "10.1000/frisvold",
            ]
        ),
    )
    seq = open_sequence(MODULE)
    remember_registration(seq, NUMBER)

    source = {
        "id": "src-frisvold",
        "origin": "upload",
        "locator": f"uploads/{MODULE}/frisvold.md",
        "author": "George B. Frisvold and Dari Duval",
        "year": "2023",
        "title": "Water markets in arid basins",
        "container": "Water Resources Research",
        "volume": "59",
        "issue": "4",
        "pages": "101-118",
        "doi": "10.1000/frisvold",
    }
    harvard_line = (
        "Frisvold, G.B. and Duval, D. (2023) 'Water markets in arid basins', "
        "Water Resources Research, 59(4), pp. 101-118. Available at: doi:10.1000/frisvold."
    )
    pack = {
        "essay_id": seq,
        "title": "Individual reflective diary",
        "referencing": "harvard",
        "assessment": "Individual reflective diary",
        "conclusion": "noted",
        "sources": [source],
        "sections": [
            {
                "heading": "One decision",
                "body": "Basin transfers shape allocation (Frisvold and Duval, 2023).",
            }
        ],
        "references_markdown": harvard_line,
    }
    state = load_state(seq)
    state["research"] = {"summary": {"sources": [source]}, "full": None}
    state["saved_pack"] = pack
    save_state(seq, state)

    prepared, report = word_manifest(seq, pack, product_log=False)
    path = work_dir(seq) / "output" / f"{seq}.docx"
    write_docx(seq, prepared, report, path)
    plant_review_word_hash(seq, path)

    result = write_stage10(seq)
    assert result["ok"] is True, result
    assert result.get("sequence_written") is True


def test_openalex_biblio_fields_saved_on_pdfs_and_abstracts_and_accepted_by_gather(
    workspace, monkeypatch
):
    """OpenAlex journal/volume/issue/pages stay on pdf_files and abstract_files and work in gather_source."""
    pdf_url = "https://example.org/frisvold.pdf"
    pdf_text = "Basin transfer evidence without printing the journal name."
    payload = {
        "results": [
            {
                "title": "Water markets in arid basins",
                "publication_year": 2023,
                "doi": "https://doi.org/10.1000/frisvold",
                "authorships": [
                    {"author": {"display_name": "George B. Frisvold"}},
                    {"author": {"display_name": "Dari Duval"}},
                ],
                "primary_location": {"source": {"display_name": "Water Resources Research"}},
                "biblio": {
                    "volume": "59",
                    "issue": "4",
                    "first_page": "101",
                    "last_page": "118",
                },
                "open_access": {"oa_url": pdf_url, "is_oa": True},
                "best_oa_location": {"pdf_url": pdf_url},
                "abstract_inverted_index": _inverted_index("Basin transfer abstract."),
            },
            {
                "title": "Single page and article id abstract",
                "publication_year": 2022,
                "doi": "https://doi.org/10.1000/single",
                "authorships": [{"author": {"display_name": "Jan  H. Kwakkel"}}],
                "primary_location": {"source": {"display_name": "Environmental Modelling"}},
                "biblio": {
                    "volume": "140",
                    "issue": "2",
                    "first_page": "104567",
                    "last_page": "104567",
                },
                "abstract_inverted_index": _inverted_index("Robust decision making abstract."),
            },
            {
                "title": "Work with missing biblio",
                "publication_year": 2021,
                "doi": "https://doi.org/10.1000/blank",
                "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
                "primary_location": {"source": {"display_name": "  "}},
                "biblio": {"volume": None, "issue": "", "first_page": None, "last_page": None},
                "abstract_inverted_index": _inverted_index("Sparse metadata abstract."),
            },
        ]
    }

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "0")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _name: None)
    monkeypatch.setattr(
        "essay_writer.research.search._get_json", lambda _url, _headers=None: payload
    )
    monkeypatch.setattr(
        "essay_writer.research.downloads.fetch_url",
        lambda url: (
            (200, "application/pdf", _pdf_bytes(pdf_text))
            if str(url) == pdf_url
            else (404, "text/html", b"missing")
        ),
    )

    direct = openalex_search("water markets")
    by_title = {hit["title"]: hit for hit in direct["hits"]}

    full_hit = by_title["Water markets in arid basins"]
    assert full_hit["journal"] == "Water Resources Research"
    assert full_hit["volume"] == "59"
    assert full_hit["issue"] == "4"
    assert full_hit["pages"] == "101-118"

    single_hit = by_title["Single page and article id abstract"]
    assert single_hit["journal"] == "Environmental Modelling"
    assert single_hit["volume"] == "140"
    assert single_hit["issue"] == "2"
    assert single_hit["pages"] == "104567"
    assert single_hit["authors"] == ["Jan H. Kwakkel"]

    blank_hit = by_title["Work with missing biblio"]
    assert "journal" not in blank_hit
    assert "volume" not in blank_hit
    assert "issue" not in blank_hit
    assert "pages" not in blank_hit

    seq = open_sequence()
    confirm_download_words(
        seq,
        "Water markets in arid basins Single page and article id abstract Work with missing biblio",
    )
    store_confirmed_question(seq, "water markets")
    draft = essay_dig(seq, "water markets", "preview")
    assert draft["ok"] is True, draft
    saved = essay_dig(
        seq,
        "water markets",
        "save",
        previewFingerprint=card_digest_for(seq, "essay_search"),
    )
    assert saved["ok"] is True, saved

    pdf_rows = saved["pdf_files"]
    assert len(pdf_rows) == 1
    pdf_row = pdf_rows[0]
    assert pdf_row["journal"] == "Water Resources Research"
    assert pdf_row["volume"] == "59"
    assert pdf_row["issue"] == "4"
    assert pdf_row["pages"] == "101-118"
    assert pdf_row["field_sources"]["journal"] == "lookup"
    assert pdf_row["field_sources"]["volume"] == "lookup"
    assert pdf_row["field_sources"]["issue"] == "lookup"
    assert pdf_row["field_sources"]["pages"] == "lookup"

    abstract_by_doi = {row["doi"]: row for row in saved["abstract_files"]}
    single_row = abstract_by_doi["10.1000/single"]
    assert single_row["author"] == "Jan H. Kwakkel"
    assert single_row["journal"] == "Environmental Modelling"
    assert single_row["volume"] == "140"
    assert single_row["issue"] == "2"
    assert single_row["pages"] == "104567"

    blank_row = abstract_by_doi["10.1000/blank"]
    assert "journal" not in blank_row
    assert "volume" not in blank_row
    assert "issue" not in blank_row
    assert "pages" not in blank_row

    # abstract_lookup_fields exposes container alongside journal on both pdf_files and abstract_files.
    pdf_fields = abstract_lookup_fields(seq, pdf_row["locator"])
    assert pdf_fields["journal"] == "Water Resources Research"
    assert pdf_fields["container"] == "Water Resources Research"
    assert pdf_fields["volume"] == "59"
    assert pdf_fields["issue"] == "4"
    assert pdf_fields["pages"] == "101-118"

    abs_fields = abstract_lookup_fields(seq, single_row["locator"])
    assert abs_fields["journal"] == "Environmental Modelling"
    assert abs_fields["container"] == "Environmental Modelling"
    assert abs_fields["issue"] == "2"

    # gather_source accepts claimed container/volume/issue/pages even when PDF text omits them.
    kept_claimed, claimed_issues = gather_source(
        seq,
        {
            "id": "src-pdf-claimed",
            "origin": "upload",
            "locator": pdf_row["locator"],
            "author": "George B. Frisvold and Dari Duval",
            "year": "2023",
            "title": "Water markets in arid basins",
            "container": "Water Resources Research",
            "volume": "59",
            "issue": "4",
            "pages": "101-118",
            "doi": "10.1000/frisvold",
        },
        0,
    )
    assert claimed_issues == []
    assert kept_claimed is not None
    assert kept_claimed["container"] == "Water Resources Research"
    assert kept_claimed["volume"] == "59"
    assert kept_claimed["issue"] == "4"
    assert kept_claimed["pages"] == "101-118"
    for field in ("container", "volume", "issue", "pages"):
        assert kept_claimed["field_sources"][field] == "lookup"

    # gather_source fills omitted container/volume/issue/pages from official lookup records.
    kept_filled, filled_issues = gather_source(
        seq,
        {
            "id": "src-pdf-filled",
            "origin": "upload",
            "locator": pdf_row["locator"],
        },
        0,
    )
    assert filled_issues == []
    assert kept_filled is not None
    assert kept_filled["container"] == "Water Resources Research"
    assert kept_filled["volume"] == "59"
    assert kept_filled["issue"] == "4"
    assert kept_filled["pages"] == "101-118"
    for field in ("container", "volume", "issue", "pages"):
        assert kept_filled["field_sources"][field] == "lookup"

    # Article-number pages from lookup promote to article_number when omitted in raw.
    kept_article, article_issues = gather_source(
        seq,
        {
            "id": "src-abs-article",
            "origin": "upload",
            "locator": single_row["locator"],
        },
        0,
    )
    assert article_issues == []
    assert kept_article is not None
    assert kept_article["container"] == "Environmental Modelling"
    assert kept_article["volume"] == "140"
    assert kept_article["issue"] == "2"
    assert kept_article["article_number"] == "104567"
    assert kept_article["field_sources"]["article_number"] == "lookup"
    assert "pages" not in kept_article

    # Missing lookup fields remain blank (nothing invented).
    kept_blank, blank_issues = gather_source(
        seq,
        {
            "id": "src-abs-blank",
            "origin": "upload",
            "locator": blank_row["locator"],
        },
        0,
    )
    assert blank_issues == []
    assert kept_blank is not None
    for field in ("container", "volume", "issue", "pages", "article_number"):
        assert field not in kept_blank

    # Invented journal name still fails with not-in-sources.
    invented, invented_issues = gather_source(
        seq,
        {
            "id": "src-pdf-invented",
            "origin": "upload",
            "locator": pdf_row["locator"],
            "container": "Invented Journal Name",
        },
        0,
    )
    assert invented is None
    assert invented_issues
    assert invented_issues[0]["code"] == "not-in-sources"
    assert "Invented Journal Name" in invented_issues[0]["reason"]


def test_whitespace_normalization_in_same_lookup_value_and_gather_source(workspace):
    """Internal whitespace runs match cleanly on non-DOI fields while DOI matching stays exact."""
    assert same_lookup_value("author", "Jan H. Kwakkel", "Jan  H. Kwakkel") is True
    assert same_lookup_value("author", "Jan  H. Kwakkel", "Jan H. Kwakkel") is True
    assert (
        same_lookup_value(
            "container",
            "Water Resources Research",
            "Water   Resources\tResearch",
        )
        is True
    )
    assert same_lookup_value("doi", "10.1000/abc", "https://doi.org/10.1000/ABC") is True
    assert same_lookup_value("doi", "10.1000/a b", "10.1000/a  b") is False

    seq = open_sequence()
    module = module_code(seq)
    folder = workspace / "uploads" / module
    folder.mkdir(parents=True, exist_ok=True)
    locator = f"uploads/{module}/kwakkel.md"
    (workspace / locator).write_text(
        "Robust decision making under uncertainty.\n", encoding="utf-8"
    )
    (work_dir(seq) / "search-results.json").write_text(
        json.dumps(
            {
                "abstract_files": [
                    {
                        "locator": locator,
                        "author": "Jan  H. Kwakkel",
                        "year": "2017",
                        "title": "The Exploratory Modeling Workbench",
                        "journal": "Environmental  Modelling & Software",
                    }
                ]
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    kept, issues = gather_source(
        seq,
        {
            "id": "src-kwakkel",
            "origin": "upload",
            "locator": locator,
            "author": "Jan H. Kwakkel",
            "year": "2017",
            "title": "The Exploratory Modeling Workbench",
            "container": "Environmental Modelling & Software",
        },
        0,
    )
    assert issues == []
    assert kept is not None
    assert kept["field_sources"]["author"] == "lookup"
    assert kept["field_sources"]["container"] == "lookup"
