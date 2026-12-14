"""Tests for marker completeness across titles/figures/tables and Word table citation projection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from docx import Document

from essay_writer.citations.harvard import HarvardCatalog
from essay_writer.citations.harvard._docx import read_reference_document
from essay_writer.citations.writer_markers import check_writer_pack
from essay_writer.word.render import render_word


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


def test_project_docx_scans_tables_and_flags_missing_reference(tmp_path: Path) -> None:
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

    projected = read_reference_document(full_path)
    assert projected is not None
    assert "doi:10.1000/queuing" in projected.field_keys
    assert any("(Jones, 2021)" in text for text in projected.body_paragraphs)
    assert HarvardCatalog.from_sources(sources).verify(full_path, accounted_only=True).ok is True

    doc = Document(str(full_path))
    for para in list(doc.paragraphs):
        if "Terminal queuing costs" in para.text:
            para._element.getparent().remove(para._element)
    missing_ref_path = tmp_path / "missing-table-ref.docx"
    doc.save(str(missing_ref_path))
    report = HarvardCatalog.from_sources(sources).verify(missing_ref_path, accounted_only=True)
    assert report.ok is False
    assert any(
        miss.code == "source-line" and "Jones (2021)" in miss.detail for miss in report.misses
    )
