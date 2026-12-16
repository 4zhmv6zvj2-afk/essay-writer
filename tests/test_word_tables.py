"""Tests for marker completeness across titles/figures/tables and Word table citation projection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from helpers import extract_docx_citation_field_ids

from essay_writer.citations.writer_markers import check_writer_pack
from essay_writer.word.docx_primitives import open_docx_safe
from essay_writer.word.render import read_citation_fields, render_word


def test_check_writer_pack_covers_title_figures_and_tables() -> None:
    sources = [
        {"short_id": "S1", "author": "Smith, J.", "year": "2020"},
        {"short_id": "S2", "author": "Jones, K.", "year": "2021"},
    ]
    base: dict[str, Any] = {
        "title": "Corridor Operations Analysis",
        "sections": [{"heading": "Findings", "body": "Costs rose [@S1]."}],
        "figures": [{"title": "Flow trends [@S1]", "label": "Figure 1. Flow trends"}],
        "tables": [
            {
                "title": "Delay comparison",
                "label": "Table 1. Delay comparison",
                "source_line": "Source: Jones (2021)",
                "headers": ["Metric", "Evidence [@S1]"],
                "rows": [["Queuing", "Elevated [@S2]"]],
            }
        ],
    }
    assert check_writer_pack(base, sources) is None

    bad_cases = (
        ({**base, "title": "Analysis following (Smith, 2020)"}, "author-year"),
        ({**base, "title": "Analysis [@S99]"}, "source-marker"),
        ({**base, "figures": [{"title": "Flows (Smith, 2020)"}]}, "author-year"),
        ({**base, "figures": [{"label": "Figure 1. Flows [@S99]"}]}, "source-marker"),
        ({**base, "tables": [{"title": "Delays (Jones, 2021)"}]}, "author-year"),
        ({**base, "tables": [{"label": "Table 1. Delays [@S1, p. 1-2]"}]}, "source-marker"),
        (
            {
                **base,
                "tables": [
                    {
                        "title": "Summary",
                        "headers": ["Metric", "Source (Smith, 2020)"],
                        "rows": [["A", "B"]],
                    }
                ],
            },
            "author-year",
        ),
        (
            {
                **base,
                "tables": [
                    {
                        "title": "Summary",
                        "headers": ["Metric", "Evidence"],
                        "rows": [["Queuing", "High [@S99]"]],
                    }
                ],
            },
            "source-marker",
        ),
        (
            {
                **base,
                "tables": [
                    {
                        "title": "Summary",
                        "headers": ["Metric", "Evidence"],
                        "rows": [
                            [
                                "Ref",
                                "Smith, J. (2020) 'Maritime volatility', Transport Studies, 14, pp. 10-24.",
                            ]
                        ],
                    }
                ],
            },
            "references-from-model",
        ),
    )
    for mutated, expected_code in bad_cases:
        issue = check_writer_pack(mutated, sources)
        assert issue is not None and issue.code == expected_code, (mutated, issue)


def test_render_word_emits_table_citation_fields_and_references(tmp_path: Path) -> None:
    sources = [
        {
            "source_id": "doi:10.1000/bottlenecks",
            "short_id": "S1",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Maritime bottleneck volatility",
            "container": "Transport Studies",
            "volume": "14",
            "pages": "10-24",
            "doi": "10.1000/bottlenecks",
        },
        {
            "source_id": "doi:10.1000/queuing",
            "short_id": "S2",
            "author": "Jones, K.",
            "year": "2021",
            "title": "Terminal queuing costs",
            "container": "Port Economics",
            "volume": "9",
            "pages": "30-45",
            "doi": "10.1000/queuing",
        },
    ]
    draft = {
        "title": "Table Citation Verification",
        "sections": [{"heading": "Findings", "paragraphs": ["Body cites only [@S1]."]}],
        "tables": [
            {
                "label": "Table 1. Evidence",
                "headers": ["Driver", "Evidence"],
                "rows": [["Congestion", "Table cites [@S2]"]],
            }
        ],
    }
    docx_bytes = render_word(draft, sources, {"module": "TBL7003AA"})
    full_path = tmp_path / "with-table-cite.docx"
    full_path.write_bytes(docx_bytes)

    doc = open_docx_safe(full_path)
    field_ids = extract_docx_citation_field_ids(doc)
    assert "doi:10.1000/bottlenecks" in field_ids
    assert "doi:10.1000/queuing" in field_ids
    table_texts = [
        p.text.strip()
        for table in doc.tables
        for row in table.rows
        for cell in row.cells
        for p in cell.paragraphs
        if p.text.strip()
    ]
    assert any("(Jones, 2021)" in text for text in table_texts)
    ref_heading_idx = next(
        i for i, p in enumerate(doc.paragraphs) if p.text.strip() == "References"
    )
    ref_paras = [p for p in doc.paragraphs[ref_heading_idx + 1 :] if p.text.strip()]
    assert any("Terminal queuing costs" in p.text for p in ref_paras)
    assert any(
        r.italic and "Port Economics" in (r.text or "")
        for p in ref_paras
        if "Terminal queuing costs" in p.text
        for r in p.runs
    )

    # read_citation_fields preserves both body and table citation markers on the rendered docx.
    field_read = read_citation_fields(full_path, sources)
    assert "[@S1]" in field_read.markers
    assert any("Body cites only [@S1]." in p for p in field_read.paragraphs)
