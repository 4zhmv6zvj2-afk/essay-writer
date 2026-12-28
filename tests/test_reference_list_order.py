"""Tests for alphabetical reference-list order and no-author title placement."""

from __future__ import annotations

import importlib.util
import io
from pathlib import Path

from docx import Document
from helpers import harvard_cite, harvard_reference_entries

from camp_cite.styles.harvard_ctr import format_reference
from essay_writer.word.render import render_word


def in_text(markers: list[dict], sources: list[dict], cited_ids: list[str] | None = None) -> str:
    return harvard_cite(sources, markers, cited_ids=cited_ids)


def reference_list(cited_ids: list[str], sources: list[dict]) -> list[str]:
    return [entry.text for entry in harvard_reference_entries(sources, cited_ids=cited_ids)]


def reference_line(source: dict) -> str:
    return format_reference(source).text


def reference_parts(source: dict) -> list[tuple[str, bool]]:
    return [(run.text, run.italic) for run in format_reference(source).runs]


ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "ref_order_report", ROOT / "tools" / "citation_report.py"
)
assert _SPEC is not None and _SPEC.loader is not None
citation_report = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(citation_report)

KING_AUTHOR = "Brian H. King and Jamie E. Shinn and Kelley A. Crews and Kenneth R. Young"
KING_TITLE = "Fluid Waters and Rigid Livelihoods in the Okavango Delta of Botswana"
PASTORAL_TITLE = "Pastoral care and environmental justice in Okavango water governance"


def _reference_texts(data: bytes) -> list[str]:
    doc = Document(io.BytesIO(data))
    paras = list(doc.paragraphs)
    idx = next(i for i, p in enumerate(paras) if p.text.strip().casefold() == "references")
    return [p.text.strip() for p in paras[idx + 1 :] if p.text.strip()]


def test_no_author_reference_prints_title_first() -> None:
    undated = {"source_id": "pastoral", "title": PASTORAL_TITLE}
    dated = {"source_id": "dated", "year": "2020", "title": "A note with no address"}
    journal = {
        "source_id": "journal",
        "year": "2020",
        "title": "River allocation note",
        "container": "Water Journal",
        "volume": "4",
        "pages": "12-18",
    }

    assert reference_list(["pastoral"], [undated]) == [f"{PASTORAL_TITLE} (no date)"]
    assert not reference_list(["pastoral"], [undated])[0].startswith("(no date)")
    assert reference_parts({**undated, "year": "no date"}) == [
        (PASTORAL_TITLE, True),
        (" (no date)", False),
        (".", False),
    ]
    assert reference_line({**dated}) == "A note with no address (2020)."
    assert (
        reference_line(journal)
        == "'River allocation note' (2020), Water Journal, 4, pp. 12\u201318."
    )


def test_okavango_king_and_no_author_title_pass_citation_report(tmp_path: Path) -> None:
    king = {
        "source_id": "king",
        "short_id": "S1",
        "author": KING_AUTHOR,
        "title": KING_TITLE,
    }
    pastoral = {
        "source_id": "pastoral",
        "short_id": "S2",
        "title": PASTORAL_TITLE,
    }
    early = {
        "source_id": "early",
        "short_id": "S3",
        "title": "A strategic environmental water rights market for Delta reallocation",
    }
    sources = [pastoral, king, early]
    draft = {
        "title": "Okavango Water Governance",
        "sections": [
            {
                "heading": "Analysis",
                "paragraphs": ["Water access varies across users [@S2], [@S1], and [@S3]."],
            }
        ],
    }
    data = render_word(draft, sources, {"module": "PHIL5001HK"})
    refs = _reference_texts(data)
    assert refs == [
        "King, B.H., Shinn, J.E., Crews, K.A. and Young, K.R. (no date) Fluid waters and rigid livelihoods in the okavango delta of Botswana.",
        f"{PASTORAL_TITLE} (no date)",
        "A strategic environmental water rights market for Delta reallocation (no date)",
    ]
    assert in_text([{"source_id": "king"}], sources) == "(King et al., no date)"

    docx_path = tmp_path / "final.docx"
    docx_path.write_bytes(data)
    report = citation_report.render(docx_path)
    assert "references-alphabetical\tyes" in report, report
    assert "citation-without-entry\tnone" in report, report


def test_same_author_same_year_letters_keep_no_date_a_and_b(tmp_path: Path) -> None:
    first = {
        "source_id": "smith-a",
        "short_id": "S1",
        "author": "Ada Smith",
        "title": "Apples in the basin",
    }
    second = {
        "source_id": "smith-b",
        "short_id": "S2",
        "author": "Ada Smith",
        "title": "Bananas in the basin",
    }
    no_author = {
        "source_id": "pastoral",
        "short_id": "S3",
        "title": PASTORAL_TITLE,
    }
    sources = [second, no_author, first]
    draft = {
        "title": "Basin Study",
        "sections": [
            {
                "heading": "Body",
                "paragraphs": ["Evidence differs [@S1], [@S3], and [@S2]."],
            }
        ],
    }
    data = render_word(draft, sources, {"module": "PHIL5001HK"})
    refs = _reference_texts(data)
    assert refs == [
        f"{PASTORAL_TITLE} (no date)",
        "Smith, A. (no date a) Apples in the basin.",
        "Smith, A. (no date b) Bananas in the basin.",
    ]
    assert in_text([{"source_id": "smith-a"}], sources, ["smith-b", "smith-a", "pastoral"]) == (
        "(Smith, no date a)"
    )
    assert in_text([{"source_id": "smith-b"}], sources, ["smith-b", "smith-a", "pastoral"]) == (
        "(Smith, no date b)"
    )

    reversed_draft = {
        "title": "Basin Study",
        "sections": [
            {
                "heading": "Body",
                "paragraphs": ["Evidence differs [@S2], [@S3], and [@S1]."],
            }
        ],
    }
    rev_refs = _reference_texts(render_word(reversed_draft, sources, {"module": "PHIL5001HK"}))
    assert rev_refs == [
        f"{PASTORAL_TITLE} (no date)",
        "Smith, A. (no date a) Bananas in the basin.",
        "Smith, A. (no date b) Apples in the basin.",
    ]

    docx_path = tmp_path / "no-date-ab.docx"
    docx_path.write_bytes(data)
    report = citation_report.render(docx_path)
    assert "references-alphabetical\tyes" in report, report
    assert "same-author-same-year-lacks-letter\tno" in report, report
