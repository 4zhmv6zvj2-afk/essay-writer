"""Regression tests for Run 2 Medium Batch 2 (M03, M05, M06, M18, M19, M21, M22, M24)."""

from __future__ import annotations

from helpers import (
    TOPIC,
    card_digest_for,
    marker_pack,
    marker_source,
    open_sequence,
    plant_gathered_source,
    write_upload,
)

from essay_writer import draft_record, gates, validate, word
from essay_writer.citations import writer_markers
from essay_writer.paths import work_dir
from essay_writer.research.research import essay_research_full, essay_research_summary


def test_m03_m06_m19_m24_body_paragraphs_and_headings_stay_aligned(workspace) -> None:
    write_upload(workspace)
    seq = open_sequence()
    plant_gathered_source(seq)

    mixed_pack = {
        "title": "Test Title",
        "sections": [
            {
                "heading": "Introduction [@S1] Smith (2020)",
                "body": "Body text [@S1].",
                "paragraphs": ["Paragraph text [@S2]."],
            }
        ],
        "sources": [
            {
                "id": "S1",
                "short_id": "S1",
                "locator": "uploads/MOD1004AA/paper.md",
                "author": "Smith, J.",
                "year": "2020",
                "title": "Chokepoints and crude",
                "quote": "The Strait handles a large share of flows.",
            }
        ],
    }

    report = validate.inspect_pack(seq, mixed_pack)
    assert report["passed"] is False
    assert any(
        "must not supply both body and paragraphs" in b["reason"] for b in report["blockers"]
    )

    rec = draft_record.record_from_pack(mixed_pack)
    assert rec["sections"][0]["paragraphs"] == ["Body text [@S1]."]

    combined = gates._section_body_text(mixed_pack["sections"][0])
    assert "Body text [@S1]." in combined
    assert "Paragraph text [@S2]." in combined

    heading_issue = writer_markers.check_writer_pack(
        {
            "title": "T",
            "sections": [{"heading": "Intro (Jones, 2021)", "paragraphs": ["Claim [@S1]."]}],
        },
        sources=mixed_pack["sources"],
        require_known_ids=True,
    )
    assert heading_issue is not None

    para_issue = writer_markers.check_writer_pack(
        {
            "title": "T",
            "sections": [{"heading": "Intro", "paragraphs": ["Claim [@S99]."]}],
        },
        sources=mixed_pack["sources"],
        require_known_ids=True,
    )
    assert para_issue is not None


def test_m05_draft_record_scans_heading_markers() -> None:
    sources = [{"short_id": "S1", "author": "Smith, J.", "year": "2020", "title": "Paper"}]
    rec = {
        "title": "Title",
        "sections": [{"heading": "Overview [@S99]", "paragraphs": ["Body paragraph."]}],
    }
    refusals = draft_record.draft_refusals(rec, sources)
    assert any("Overview [@S99]" in r for r in refusals)

    checked = draft_record.check_record_citations(rec, sources)
    assert checked["ok"] is False
    assert any("heading" in issue["reason"].casefold() for issue in checked["issues"])


def test_m18_validate_loads_stored_critical_reviews_from_disk(workspace) -> None:
    write_upload(workspace)
    seq = open_sequence()
    plant_gathered_source(seq)

    source_row = {
        "locator": "uploads/MOD1004AA/paper.md",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Chokepoints and crude",
        "quote": "The Strait handles a large share of flows.",
    }
    essay_research_summary(seq, TOPIC, "preview", [source_row])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source_row],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    reviews_dir = work_dir(seq) / "output" / "reviews"
    reviews_dir.mkdir(parents=True, exist_ok=True)
    review_md = (
        "# Critical review\n\n"
        "The corridor bottleneck concentrates nearly half of seaborne crude flows across "
        "a very shallow maritime transit channel during peak winter storms.\n"
    )
    (reviews_dir / "S1.md").write_text(review_md, encoding="utf-8")

    # Caller omits critical_reviews and sends a spoofed override, yet retelling the disk review blocks!
    pack = {
        "title": "Title",
        "sections": [
            {
                "heading": "Body",
                "body": (
                    "The corridor bottleneck concentrates nearly half of seaborne crude flows "
                    "across a very shallow maritime transit channel during peak winter storms."
                ),
            }
        ],
        "sources": [source_row],
        "critical_reviews": [{"paper_id": "SPOOF", "markdown": "unrelated fake review note text"}],
    }
    report = validate.inspect_pack(seq, pack)
    assert any(b["code"] in {"critical-review", "argument"} for b in report["blockers"])


def test_m21_m22_render_word_uses_validated_sections_and_sources(workspace, monkeypatch) -> None:
    write_upload(workspace, name="smith.md")
    seq = open_sequence()

    captured: dict[str, object] = {}

    def fake_evaluate(essay_id: str, passed_pack: dict) -> dict:
        captured["pack"] = passed_pack
        return {
            "passed": True,
            "gates": [],
            "plagiarism": {"passed": True, "reason": ""},
        }

    monkeypatch.setattr(gates, "evaluate_gates", fake_evaluate)
    monkeypatch.setattr(word, "assignment_requirements", lambda _eid: {})

    src = marker_source()
    essay_research_summary(seq, TOPIC, "preview", [src])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [src],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert essay_research_full  # reference kept intentionally

    raw_pack = marker_pack()
    raw_pack["essay_id"] = seq
    raw_pack["sections"] = [
        {"heading": section["heading"], "paragraphs": [section["body"]]}
        for section in raw_pack["sections"]
    ]
    res = word.essay_pack_render_word(seq, raw_pack, "preview", stage="6")
    assert "pack" in captured, res
    assert "body" in captured["pack"]["sections"][0]
    assert "paragraphs" not in captured["pack"]["sections"][0]
