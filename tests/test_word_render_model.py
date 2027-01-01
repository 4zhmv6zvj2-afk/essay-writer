"""Characterization and pure-seam tests for Word rendering, validation, and render-model preparation."""

from __future__ import annotations

import ast
import io
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml.ns import qn
from lxml import etree

from camp_cite import TextRun
from essay_writer.citations.textutil import WORD
from essay_writer.citations.writer_markers import parse_markers
from essay_writer.word.render import (
    count_rendered_word_breakdown,
    render_word,
    render_word_document,
)
from essay_writer.word.render_model import (
    PreparedRender,
    RenderedCitation,
    cover_without_opening,
    first_essay_paragraph,
    prepare_render_draft,
)
from essay_writer.word.render_validate import (
    preserve_runs_after_strip,
    strip_redundant_narrative_author,
    validate_draft,
    validate_table_grid,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_FORBIDDEN_PURE_IMPORT_ROOTS = frozenset({"docx", "lxml", "zipfile"})


def _sample_sources() -> list[dict[str, Any]]:
    return [
        {
            "source_id": "doi:10.1000/maritime",
            "short_id": "S1",
            "author": "Smith, J.",
            "authors": [{"family": "Smith", "given": "Jane"}],
            "year": "2020",
            "title": "Port resilience under shock",
            "container": "Maritime Policy",
            "volume": "14",
            "issue": "2",
            "pages": "101-118",
            "doi": "10.1000/maritime",
        },
        {
            "source_id": "doi:10.1000/team",
            "short_id": "S2",
            "author": "Brown, A., Clark, B., Davis, C. and Evans, D.",
            "authors": [
                {"family": "Brown", "given": "Alice"},
                {"family": "Clark", "given": "Ben"},
                {"family": "Davis", "given": "Cara"},
                {"family": "Evans", "given": "Dan"},
            ],
            "year": "2021",
            "title": "Container bottlenecks across ports",
            "container": "Logistics Review",
            "volume": "9",
            "issue": "1",
            "pages": "12-25",
            "doi": "10.1000/team",
        },
    ]


def _run_formatting(para: Any) -> list[tuple[str, bool, bool]]:
    """Return ``(text, is_bold, is_italic)`` for each non-empty run in ``para``."""
    out: list[tuple[str, bool, bool]] = []
    for run in para._p.findall(qn("w:r")):
        text = "".join(t.text or "" for t in run.findall(qn("w:t")))
        if not text:
            continue
        rpr = run.find(qn("w:rPr"))
        is_bold = rpr is not None and rpr.find(qn("w:b")) is not None
        is_italic = rpr is not None and rpr.find(qn("w:i")) is not None
        out.append((text, is_bold, is_italic))
    return out


def _docx_body_word_count(
    docx_bytes: bytes, *, skip_headings: set[str], cover_texts: set[str]
) -> int:
    doc = Document(io.BytesIO(docx_bytes))
    total = 0
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        if text.casefold() == "references":
            break
        if text in cover_texts or text in skip_headings:
            continue
        style_name = para.style.name if para.style is not None else ""
        if style_name.startswith("Heading"):
            continue
        total += len(WORD.findall(text))
    return total


def test_ooxml_run_property_isolation_across_citations_markdown_and_references() -> None:
    """Italic/bold runs inside citations, markdown spans, and references stay isolated per run."""
    draft = {
        "title": "Run Property Isolation",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Analysis",
                "paragraphs": [
                    "Plain lead **bold claim** middle *italic note* tail [@S2, p. 15] after.",
                ],
            }
        ],
    }
    raw = render_word(
        draft,
        _sample_sources(),
        {"module": "OPS101", "referencing_style": "harvard_ctr"},
    )
    doc = Document(io.BytesIO(raw))
    body_para = next(p for p in doc.paragraphs if "Plain lead" in p.text)
    body_runs = _run_formatting(body_para)
    assert body_runs

    assert ("Plain lead ", False, False) in body_runs
    assert ("bold claim", True, False) in body_runs
    assert (" middle ", False, False) in body_runs
    assert ("italic note", False, True) in body_runs
    assert (" tail ", False, False) in body_runs
    assert (" after.", False, False) in body_runs

    et_al_runs = [item for item in body_runs if "et al." in item[0]]
    assert len(et_al_runs) == 1
    assert et_al_runs[0][2] is True
    assert et_al_runs[0][1] is False
    non_et_al_cite_runs = [item for item in body_runs if "2021" in item[0] or "Brown" in item[0]]
    assert non_et_al_cite_runs
    assert all(item[2] is False and item[1] is False for item in non_et_al_cite_runs)

    ref_idx = next(i for i, p in enumerate(doc.paragraphs) if p.text.strip() == "References")
    ref_paras = [p for p in doc.paragraphs[ref_idx + 1 :] if p.text.strip()]
    assert len(ref_paras) == 1
    ref_runs = _run_formatting(ref_paras[0])
    assert ref_runs
    italic_ref_runs = [item for item in ref_runs if item[2] is True]
    plain_ref_runs = [item for item in ref_runs if item[2] is False]
    assert any("Logistics Review" in text for text, _b, _i in italic_ref_runs)
    assert any("Brown" in text for text, _b, _i in plain_ref_runs)
    assert all("Brown" not in text for text, _b, _i in italic_ref_runs)
    assert all("Logistics Review" not in text for text, _b, _i in plain_ref_runs)


def test_path_redaction_in_prose_and_references_preserves_urls_and_dois() -> None:
    """POSIX and Windows local paths are redacted in prose and references while URLs/DOIs survive."""
    sources = [
        {
            "source_id": "doi:10.1000/Users/alice/paper",
            "short_id": "S1",
            "author": "Lee, M.",
            "year": "2023",
            "title": "Audit log from /Users/alice/secret/draft.pdf and C:\\Users\\bob\\notes.txt",
            "publisher": "Archive Press /home/bob/local.pdf",
            "source_type": "book",
            "doi": "10.1000/Users/alice/paper",
        },
        {
            "source_id": "url-src",
            "short_id": "S2",
            "author": "Kim, R.",
            "year": "2024",
            "title": "Public repository dataset",
            "source_type": "webpage",
            "accessed": "12 May 2024",
            "url": "https://example.org/Users/alice/public/report.pdf",
        },
    ]
    draft = {
        "title": "Redaction Parity",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Findings",
                "paragraphs": [
                    "Evidence at https://example.org/Users/alice/public/report.pdf and "
                    "doi:10.1000/Users/alice/paper stays visible while "
                    "/Users/alice/secret/draft.pdf and C:\\Users\\bob\\notes.txt vanish [@S1; @S2]."
                ],
            }
        ],
    }
    raw = render_word(draft, sources, {"module": "SEC201", "referencing_style": "harvard_ctr"})
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        root = etree.fromstring(zf.read("word/document.xml"))
    ns = {"w": _W_NS}
    all_text = "\n".join(
        "".join(t.text or "" for t in p.findall(".//w:t", ns)) for p in root.findall(".//w:p", ns)
    )
    assert "Lee, M." in all_text
    assert "Kim, R." in all_text
    assert "https://example.org/Users/alice/public/report.pdf" in all_text
    assert "10.1000/Users/alice/paper" in all_text
    for leaked in (
        "/Users/alice/secret/draft.pdf",
        r"C:\Users\bob\notes.txt",
        "/home/bob/local.pdf",
    ):
        assert leaked not in all_text


def test_body_word_count_parity_across_narrative_citations_visuals_and_cover() -> None:
    """count_rendered_word_breakdown matches rendered .docx body word count exactly."""
    sources = _sample_sources()
    draft = {
        "title": "Global Maritime Corridors",
        "sections": [
            {
                "section_id": "intro",
                "heading": "Introduction",
                "paragraphs": [
                    "Smith [@S1, p. 104] demonstrates that port buffers absorb supply shocks.",
                    "Brown et al. [@S2, p. 15] confirm throughput recovery after disruptions.",
                ],
            },
            {
                "section_id": "method",
                "heading": "Analysis",
                "paragraphs": [
                    "### Subheading excluded from count",
                    "Port throughput rose steadily across terminals [@S1].",
                ],
            },
        ],
        "tables": [
            {
                "section_id": "method",
                "label": "Table 1: Port throughput metrics",
                "headers": ["Port", "TEU"],
                "rows": [["Rotterdam", "14.5M"], ["Singapore", "37.3M"]],
                "caption": "Annual container volumes [@S1].",
            }
        ],
    }
    req = {
        "module": "LOG301",
        "programme": "MSc Supply Chain",
        "referencing_style": "harvard_ctr",
    }

    counted, per_section = count_rendered_word_breakdown(draft, sources, req)
    docx_bytes, rendered_counted = render_word_document(draft, sources, req)

    assert counted == rendered_counted
    assert sum(per_section.values()) == counted
    assert set(per_section) == {"intro", "method"}

    cover_and_visual_nonbody = {
        "Global Maritime Corridors",
        "Programme: MSc Supply Chain",
        "LOG301",
        f"Word count: {counted}",
        "Table 1: Port throughput metrics",
        "Annual container volumes (Smith, 2020).",
    }
    docx_body_words = _docx_body_word_count(
        docx_bytes,
        skip_headings={"Introduction", "Analysis", "Subheading excluded from count"},
        cover_texts=cover_and_visual_nonbody,
    )
    assert docx_body_words == counted


def test_validate_table_grid_and_draft_fail_closed_on_malformed_inputs() -> None:
    """Table grid and draft validators fail closed on invalid headers, ragged rows, and bad charts."""
    headers, rows, err = validate_table_grid(["Col A", "Col B"], [["1", "2"]], table_index=0)
    assert (headers, rows, err) == (["Col A", "Col B"], [["1", "2"]], None)

    _, _, empty_hdr_err = validate_table_grid(["   "], [["1"]], table_index=2)
    assert empty_hdr_err == "tables[2].headers must be a non-empty list of text cells."

    _, _, ragged_err = validate_table_grid(["A", "B"], [["1"]], table_index=1)
    assert ragged_err == "tables[1].rows[0] has 1 cells; expected 2."

    _, _, tuple_rejected = validate_table_grid(("A",), (("1",),), allow_sequence=False)
    assert tuple_rejected == "Draft table headers must be a non-empty list of text cells."

    hdr_seq, rows_seq, seq_err = validate_table_grid(("A",), (("1",),), allow_sequence=True)
    assert (hdr_seq, rows_seq, seq_err) == (["A"], [["1"]], None)

    with pytest.raises(ValueError, match="Unsupported chart_type"):
        validate_draft(
            {
                "title": "Bad Chart",
                "sections": [],
                "figures": [{"label": "Figure 1", "chart_type": "pie"}],
            }
        )

    with pytest.raises(ValueError, match="only valid on figures"):
        validate_draft(
            {
                "title": "Table With Chart Type",
                "sections": [],
                "tables": [{"label": "Table 1", "chart_type": "bar"}],
            }
        )

    with pytest.raises(ValueError, match="match the table column count"):
        validate_draft(
            {
                "title": "Ragged Table",
                "sections": [],
                "tables": [{"label": "Table 1", "headers": ["A", "B"], "rows": [["only-one"]]}],
            },
            strict_visuals=True,
        )


def test_narrative_author_deduplication_preserves_styled_runs_and_pure_prepare_render_draft() -> (
    None
):
    """Pure prepare_render_draft and narrative author dedup run in memory and preserve styled runs."""
    sources = _sample_sources()
    sections = [
        {
            "section_id": "s1",
            "heading": "## Evidence Base",
            "paragraphs": [
                "Brown et al. [@S2, p. 15] argue that delays cascade.",
                "- Bullet item [@S1]",
            ],
        }
    ]
    prepared = prepare_render_draft(
        sections,
        sources=sources,
        visuals=(),
        exclude_citations=False,
        referencing_style="harvard_ctr",
    )
    assert isinstance(prepared, PreparedRender)
    assert prepared.render_error is None
    assert prepared.cited_ids == ("doi:10.1000/team", "doi:10.1000/maritime")
    assert len(prepared.sections) == 1
    assert prepared.sections[0].heading_level == 2
    assert prepared.sections[0].heading_surface == "Evidence Base"
    assert [p.kind for p in prepared.sections[0].paragraphs] == ["body", "bullet"]

    span = parse_markers("[@S2, p. 15]").spans[0]
    rendered_cite = prepared.render_span(span, preceding_text="Brown et al. ")
    assert isinstance(rendered_cite, RenderedCitation)
    assert rendered_cite.visible == "(2021, p. 15)"
    assert rendered_cite.field_items == (("doi:10.1000/team", "15"),)

    raw_runs = (
        TextRun("(Brown "),
        TextRun("et al.", italic=True),
        TextRun(", 2021, "),
        TextRun("emphasis", italic=True),
        TextRun(")"),
    )
    raw_visible = "".join(r.text for r in raw_runs)
    stripped = strip_redundant_narrative_author(span, raw_visible, "Brown et al. ")
    assert stripped == "(2021, emphasis)"
    preserved = preserve_runs_after_strip(raw_runs, raw_visible, stripped)
    assert "".join(r.text for r in preserved) == "(2021, emphasis)"
    assert any(r.text == "emphasis" and r.italic is True for r in preserved)
    assert any("2021" in r.text and r.italic is False for r in preserved)

    assert first_essay_paragraph([{"heading": "Intro", "body": "Opening sentence."}]) == (
        "Opening sentence."
    )
    assert cover_without_opening(
        ["Essay Title", "Opening sentence.", "Word count: 10"],
        [{"heading": "Intro", "body": "Opening sentence."}],
    ) == ["Essay Title", "Word count: 10"]


def test_prepare_render_draft_fails_closed_for_retracted_and_missing_sources() -> None:
    """Pure prepare_render_draft records fail-closed errors for retracted and missing sources."""
    retracted_sources = [
        {
            "source_id": "doi:10.1000/retracted",
            "short_id": "S1",
            "author": "Ghost, X.",
            "year": "2019",
            "title": "Retracted study",
            "retracted": True,
        }
    ]
    retracted_prepared = prepare_render_draft(
        [{"section_id": "s1", "heading": "Intro", "paragraphs": ["Claim [@S1]."]}],
        sources=retracted_sources,
        visuals=(),
        exclude_citations=False,
    )
    assert retracted_prepared.render_error is not None
    assert "retracted" in retracted_prepared.render_error
    with pytest.raises(ValueError, match="retracted"):
        retracted_prepared.require_renderable()

    missing_prepared = prepare_render_draft(
        [{"section_id": "s1", "heading": "Intro", "paragraphs": ["Claim [@S99]."]}],
        sources=_sample_sources(),
        visuals=(),
        exclude_citations=False,
    )
    assert missing_prepared.render_error == "S99: that source is not on the list."
    with pytest.raises(ValueError, match="not on the list"):
        missing_prepared.require_renderable()


def test_pure_render_modules_import_zero_docx_lxml_or_zipfile() -> None:
    """AST purity guard: pure render modules never import docx, lxml, or zipfile."""
    target_paths = (
        REPO_ROOT / "src" / "essay_writer" / "word" / "render_validate.py",
        REPO_ROOT / "src" / "essay_writer" / "word" / "render_staging.py",
        REPO_ROOT / "src" / "essay_writer" / "word" / "render_model.py",
        REPO_ROOT / "src" / "essay_writer" / "word" / "render_references.py",
    )
    violations: list[str] = []
    parsed_files = 0
    for path in target_paths:
        assert path.is_file(), f"Missing pure render module: {path}"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        parsed_files += 1
        rel = path.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".", 1)[0]
                    if root in _FORBIDDEN_PURE_IMPORT_ROOTS:
                        violations.append(f"{rel}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                root = mod.split(".", 1)[0] if mod else ""
                if root in _FORBIDDEN_PURE_IMPORT_ROOTS:
                    violations.append(f"{rel}: from {mod} import ...")
    assert parsed_files == len(target_paths)
    assert violations == []
