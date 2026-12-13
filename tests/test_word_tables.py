"""Tests for Policy B & marker completeness across titles/figures/tables, partial pack.sources,
write_docx table marker refusal, project_docx table scanning, tailored refusal next text,
and state_lock read-modify-write protection."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import ESSAY, TOPIC, card_digest_for, mark_stage7_edited, open_sequence, write_upload

from essay_writer.citations.harvard import HarvardCatalog
from essay_writer.citations.harvard._docx import read_reference_document
from essay_writer.citations.writer_markers import check_writer_pack
from essay_writer.research.research import essay_research_summary
from essay_writer.research.saved_sources import receive_sources
from essay_writer.word import revise as revise_mod
from essay_writer.word import validate as validate_mod
from essay_writer.word import word as word_mod
from essay_writer.word.revise import essay_revise
from essay_writer.word.validate import essay_pack_validate, inspect_pack
from essay_writer.word.word import essay_pack_render_word, render_word, write_docx
from essay_writer.workspace.paths import essay_dir, work_dir
from essay_writer.workspace.state import load_state, save_state, state_lock


def _plant_two_sources(workspace: Path, module: str = ESSAY) -> tuple[str, list[dict[str, Any]]]:
    brief_dir = essay_dir(module)
    brief_dir.mkdir(parents=True, exist_ok=True)
    (brief_dir / "brief.md").write_text(
        (
            f"Module code: {module}\n"
            "Assignment title: Corridor Operations Analysis\n"
            "Format: report\n"
            "Question: How do bottlenecks affect corridor operations?\n"
        ),
        encoding="utf-8",
    )
    q1 = "Freight volatility rises during maritime corridor bottlenecks."
    q2 = "Corridor bottlenecks escalate terminal queuing costs."
    write_upload(
        workspace,
        module,
        "smith.md",
        f"Smith, J. (2020)\nMaritime bottleneck volatility\nTransport Studies 14 pp. 10-24\n10.1000/bottlenecks\n{q1}\n",
    )
    write_upload(
        workspace,
        module,
        "jones.md",
        f"Jones, K. (2021)\nTerminal queuing costs\nPort Economics 9 pp. 30-45\n10.1000/queuing\n{q2}\n",
    )
    seq = open_sequence(module)
    sources: list[dict[str, Any]] = [
        {
            "id": "doi:10.1000/bottlenecks",
            "origin": "upload",
            "locator": f"uploads/{module}/smith.md",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Maritime bottleneck volatility",
            "quote": q1,
        },
        {
            "id": "doi:10.1000/queuing",
            "origin": "upload",
            "locator": f"uploads/{module}/jones.md",
            "author": "Jones, K.",
            "year": "2021",
            "title": "Terminal queuing costs",
            "quote": q2,
        },
    ]
    preview = essay_research_summary(seq, TOPIC, "preview", sources)
    assert preview["ok"] is True, preview
    saved = essay_research_summary(
        seq,
        TOPIC,
        "save",
        sources,
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert saved["ok"] is True, saved
    notes: dict[str, str] = {}
    for idx, src in enumerate(sources, start=1):
        rel = f"Essay-writer/{module}/versions/1/reviews/source-{idx}.md"
        p = workspace / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"# {src['title']}\n\nFit. Evidence on {src['title']}.\n", encoding="utf-8")
        notes[src["id"]] = rel
    receive_sources(seq, sources, notes)
    return seq, sources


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


def test_inspect_pack_validates_table_markers_and_merges_partial_pack_sources(
    workspace: Path,
) -> None:
    seq, sources = _plant_two_sources(workspace, "TBL7001AA")

    # Partial pack.sources (only S1 supplied) while body/table cite both @S1 and @S2.
    partial_pack: dict[str, Any] = {
        "essay_id": seq,
        "title": "Corridor Operations Analysis",
        "referencing": "harvard",
        "assessment": "Individual report",
        "sections": [
            {
                "heading": "Analysis",
                "body": "Bottlenecks raise freight volatility [@S1].",
            }
        ],
        "sources": [sources[0]],
        "tables": [
            {
                "title": "Queuing impacts",
                "source_id": sources[0]["id"],
                "headers": ["Metric", "Finding"],
                "rows": [["Terminal queuing", "Costs escalate [@S2]"]],
            }
        ],
    }
    report = inspect_pack(seq, partial_pack)
    assert report["passed"] is True, report["blockers"]
    assert len(report["sources"]) == 2
    assert not any(n["code"] == "unused-source" for n in report["notes"]), report["notes"]

    # Explicit empty pack.sources=[] must NOT auto-merge sources.json and must stay refused.
    empty_sources_pack = {**partial_pack, "sources": [], "tables": []}
    empty_report = inspect_pack(seq, empty_sources_pack)
    assert empty_report["passed"] is False
    assert any(b["code"] == "not-in-sources" for b in empty_report["blockers"])

    # Unknown marker inside table cell must fail inspect_pack (not silently pass).
    bad_table_pack = {
        **partial_pack,
        "tables": [
            {
                "title": "Broken marker table",
                "source_id": sources[0]["id"],
                "headers": ["Metric", "Finding"],
                "rows": [["Terminal queuing", "Unknown source [@S99]"]],
            }
        ],
    }
    bad_report = inspect_pack(seq, bad_table_pack)
    assert bad_report["passed"] is False
    assert any(
        b["code"] == "not-in-sources" and "@S99" in b["reason"] for b in bad_report["blockers"]
    ), bad_report["blockers"]

    # Broken marker syntax inside table cell must fail inspect_pack.
    broken_table_pack = {
        **partial_pack,
        "tables": [
            {
                "title": "Broken syntax table",
                "source_id": sources[0]["id"],
                "headers": ["Metric", "Finding"],
                "rows": [["Terminal queuing", "Bad syntax [@S1, p. 1-2]"]],
            }
        ],
    }
    broken_report = inspect_pack(seq, broken_table_pack)
    assert broken_report["passed"] is False
    assert any(b["code"] == "source-marker" for b in broken_report["blockers"]), broken_report[
        "blockers"
    ]


def test_write_docx_refuses_unknown_or_broken_table_markers(workspace: Path) -> None:
    seq, sources = _plant_two_sources(workspace, "TBL7002AA")
    out = work_dir(seq) / "output" / "bad-table.docx"
    pack = {
        "essay_id": seq,
        "title": "Direct Table Export",
        "sections": [{"heading": "Findings", "body": "Operational summary."}],
        "sources": sources,
    }
    report = {
        "sources": sources,
        "sections": [{"heading": "Findings", "body": "Operational summary."}],
        "figures": [],
        "tables": [
            {
                "label": "Table 1. Broken reference",
                "source_line": "Source: Jones (2021)",
                "headers": ["Driver", "Impact"],
                "rows": [["Congestion", "Unknown [@S99]"]],
            }
        ],
    }
    with pytest.raises(ValueError, match="S99"):
        write_docx(seq, pack, report, out, product_log=False)
    assert not out.exists()


def test_project_docx_scans_table_citations_for_harvard_verify(tmp_path: Path) -> None:
    sources: list[dict[str, Any]] = [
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

    # Remove S2's reference entry while keeping S2 cited in the table: accounted_only must flag it.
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


def test_tailored_marker_refusal_next_text_and_draft_wording(workspace: Path) -> None:
    seq, sources = _plant_two_sources(workspace, "TBL7004AA")
    clean_pack: dict[str, Any] = {
        "essay_id": seq,
        "title": "Corridor Operations Analysis",
        "referencing": "harvard",
        "assessment": "Individual report",
        "sections": [{"heading": "Findings", "body": "Volatility rises [@S1]."}],
        "sources": sources,
    }

    ref_pack = {
        **clean_pack,
        "references": [
            "Smith, J. (2020) 'Maritime bottleneck volatility', Transport Studies, 14, pp. 10-24."
        ],
    }
    marker_pack = {
        **clean_pack,
        "sections": [{"heading": "Findings", "body": "Volatility rises [@S99]."}],
    }
    ay_pack = {
        **clean_pack,
        "sections": [{"heading": "Findings", "body": "Volatility rises (Smith, 2020)."}],
    }

    for fn in (
        lambda p: essay_pack_validate(seq, p, "preview"),
        lambda p: essay_pack_render_word(seq, p, "preview", stage="6"),
        lambda p: essay_revise(seq, "Update paragraph.", "preview", pack=p),
    ):
        r_ref = fn(ref_pack)
        assert r_ref["refused"] == "references-from-model"
        assert "reference" in str(r_ref["next"]).casefold()
        assert "bare citations" not in str(r_ref["next"]).casefold()

        r_mark = fn(marker_pack)
        assert r_mark["refused"] == "source-marker"
        assert "marker" in str(r_mark["next"]).casefold()
        assert "bare citations" not in str(r_mark["next"]).casefold()

        r_ay = fn(ay_pack)
        assert r_ay["refused"] == "author-year"
        assert "bare citations" in str(r_ay["next"]).casefold()

    # Revise message refusals also tailor next text.
    rev_ref = essay_revise(
        seq,
        "References\nSmith, J. (2020) 'Maritime bottleneck volatility', Transport Studies, 14, pp. 10-24.",
        "preview",
    )
    assert rev_ref["refused"] == "references-from-model"
    assert "bare citations" not in str(rev_ref["next"]).casefold()

    rev_mark = essay_revise(seq, "Cite [@S99] here.", "preview")
    assert rev_mark["refused"] == "source-marker"
    assert "bare citations" not in str(rev_mark["next"]).casefold()

    # Validation blockers say 'draft', never internal 'pack'.
    fresh = open_sequence("TBL7005AA")
    write_upload(workspace, "TBL7005AA", "extra.md", "Extra, A. (2022)\nExtra\nExtra text.\n")
    no_res = inspect_pack(
        fresh,
        {
            "essay_id": fresh,
            "title": "Test",
            "referencing": "harvard",
            "sections": [{"heading": "Intro", "body": "Body."}],
            "sources": [
                {
                    "id": "src-extra",
                    "origin": "upload",
                    "locator": "uploads/TBL7005AA/extra.md",
                    "author": "Extra, A.",
                    "year": "2022",
                    "title": "Extra",
                    "quote": "Extra text.",
                }
            ],
        },
    )
    research_reasons = [b["reason"] for b in no_res["blockers"] if b["code"] == "research"]
    assert len(research_reasons) == 2
    assert all("pack" not in reason.casefold() for reason in research_reasons), research_reasons
    assert all("draft" in reason.casefold() for reason in research_reasons), research_reasons


def test_validate_word_and_revise_wrap_state_save_in_state_lock(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq, sources = _plant_two_sources(workspace, "TBL7006AA")
    # Seed a sibling record in state.json to verify joint-state preservation.
    st = load_state(seq)
    st["user_feedback"] = [{"note": "keep-me"}]
    save_state(seq, st)

    lock_events: list[str] = []

    @contextmanager
    def _spy_lock(module_name: str, eid: str):
        lock_events.append(f"{module_name}:{eid}")
        with state_lock(eid):
            yield

    monkeypatch.setattr(validate_mod, "state_lock", lambda eid: _spy_lock("validate", eid))
    monkeypatch.setattr(word_mod, "state_lock", lambda eid: _spy_lock("word", eid))
    monkeypatch.setattr(revise_mod, "state_lock", lambda eid: _spy_lock("revise", eid))

    pack: dict[str, Any] = {
        "essay_id": seq,
        "title": "Corridor Operations Analysis",
        "referencing": "harvard",
        "assessment": "Individual report",
        "sections": [{"heading": "Findings", "body": "Bottlenecks raise volatility [@S1]."}],
        "sources": sources,
    }

    p_val = essay_pack_validate(seq, pack, "preview")
    assert p_val["ok"] is True, p_val
    s_val = essay_pack_validate(seq, pack, "save")
    assert s_val["stored"] is True, s_val
    assert f"validate:{seq}" in lock_events

    mark_stage7_edited(seq)
    p_word = essay_pack_render_word(seq, pack, "preview", stage="7")
    assert p_word["ok"] is True, p_word
    s_word = essay_pack_render_word(seq, pack, "save", stage="7")
    assert s_word["wrote"] is True, s_word
    assert f"word:{seq}" in lock_events

    p_rev = essay_revise(seq, "Tighten the opening sentence.", "preview")
    assert p_rev["ok"] is True, p_rev
    s_rev = essay_revise(seq, "Tighten the opening sentence.", "save")
    assert s_rev["stored"] is True, s_rev
    assert f"revise:{seq}" in lock_events

    final_state = load_state(seq)
    assert final_state["user_feedback"] == [{"note": "keep-me"}]
    assert final_state["validations"]
    assert final_state["word"]
    assert final_state["revisions"]
