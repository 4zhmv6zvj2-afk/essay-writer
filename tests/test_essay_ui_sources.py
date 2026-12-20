"""Unit tests for the standalone ``essay_ui`` package and bundled MCP App HTML."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
ASSETS_HTML = REPO / "src" / "essay_ui" / "assets" / "sources.html"


class _FakeModel:
    """Minimal duck-typed model exposing only ``to_dict()``."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    def to_dict(self) -> dict[str, Any]:
        return self._data


def _sample_evidence() -> dict[str, Any]:
    return {
        "records": [
            {
                "source_id": "S1",
                "title": "Urban Heat Mitigation",
                "authors": ["Smith, Alice", "Jones, Bob"],
                "year": "2024",
                "doi": "10.1000/heat.2024",
                "journal": "Urban Studies",
                "locator": "10.1000/heat.2024",
                "printed_pages": ["12", "13"],
                "quotes": ["Green canopies lower peak surface temperatures."],
                "key_findings": ["Tree canopy lowers peak temperatures by 2-4 C."],
                "retracted": False,
            },
            {
                "source_id": "S2",
                "title": "Transit Density and Emissions",
                "authors": ["Patel, Priya"],
                "year": "2023",
                "doi": "10.1000/transit.2023",
                "journal": "Transport Policy",
                "locator": "10.1000/transit.2023",
                "printed_pages": ["45"],
                "quotes": ["Higher rail access correlates with lower car trips."],
                "key_findings": ["Rail corridors reduce household car use."],
                "retracted": False,
            },
            {
                "source_id": "S3",
                "title": "Retracted Study on Solar Pavements",
                "authors": ["Brown, Chris", "Lee, Dana", "Kim, Min"],
                "year": "2021",
                "doi": None,
                "journal": "Energy Notes",
                "locator": "local/s3.pdf",
                "printed_pages": [],
                "quotes": [],
                "key_findings": ["Withdrawn due to dataset error."],
                "retracted": True,
            },
            {
                "source_id": "S4",
                "title": "Coastal Flood Adaptation",
                "authors": ["WHO"],
                "year": "",
                "doi": None,
                "journal": None,
                "locator": "local/s4.pdf",
                "printed_pages": ["8"],
                "quotes": ["Early warning saves lives."],
                "key_findings": ["Flood barriers need maintenance budgets."],
                "retracted": False,
            },
        ]
    }


def _sample_claim_graph() -> dict[str, Any]:
    return {
        "thesis_or_purpose": "Evaluate urban climate interventions.",
        "nodes": [
            {
                "claim_id": "C1",
                "section_id": "sec-1",
                "claim_text": "Canopy cools dense districts.",
                "rhetorical_move": "argument",
                "evidence_refs": [
                    {
                        "source_id": "S1",
                        "page": "12",
                        "quote_or_fact": "2-4 C drop",
                    }
                ],
            },
            {
                "claim_id": "C2",
                "section_id": "sec-2",
                "claim_text": "Rail corridors curb transport emissions.",
                "rhetorical_move": "synthesis",
                "evidence_refs": [
                    {
                        "source_id": "S2",
                        "page": "45",
                        "quote_or_fact": "lower car trips",
                    }
                ],
            },
        ],
    }


def _sample_manuscript(ir_sha256: str = "a" * 64) -> dict[str, Any]:
    return {
        "sequence_id": "URB7010-1",
        "revision": 2,
        "title": "Urban Climate Interventions",
        "ir_sha256": ir_sha256,
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Cooling Measures",
                "paragraphs": [
                    [
                        {
                            "sentence_id": "s1",
                            "text": "Canopies cool streets [@S1, p. 12].",
                            "origin": "assistant",
                            "locked_citations": [
                                {"source_id": "S1", "page": "12", "raw_marker": "@S1"}
                            ],
                        },
                        {
                            "sentence_id": "s2",
                            "text": "Also noted by @S4 in coastal reviews.",
                            "origin": "assistant",
                            "locked_citations": [],
                        },
                    ]
                ],
                "visuals": [
                    {
                        "visual_id": "tbl-1",
                        "kind": "table",
                        "label": "Summary [@S1, p. 13]",
                        "label_citations": [{"source_id": "S1", "page": "13", "raw_marker": "@S1"}],
                        "caption": "Also compared with @S4.",
                        "source_note": "",
                    }
                ],
            },
            {
                "section_id": "sec-2",
                "heading": "Transport",
                "paragraphs": [],
                "visuals": [],
            },
        ],
    }


def test_build_sources_view_classifies_statuses_and_counts() -> None:
    from essay_ui import build_sources_view

    payload = build_sources_view(
        contract=_FakeModel(
            {
                "question": "How can cities reduce heat and emissions?",
                "referencing_style": "harvard_ctr",
            }
        ),
        evidence=_FakeModel(_sample_evidence()),
        claim_graph=_FakeModel(_sample_claim_graph()),
        manuscript=_FakeModel(_sample_manuscript()),
        review_verdict=_FakeModel(
            {
                "ir_sha256": "a" * 64,
                "passed": False,
                "claim_support_notes": [
                    {
                        "section_id": "sec-1",
                        "sentence_id": "s1",
                        "source_id": "S1",
                        "essay_claim": "Canopies cool all streets equally.",
                        "source_says": "Peak surface temperatures dropped in shaded blocks.",
                        "suggested_fix": "Qualify to shaded streets.",
                        "severity": "advisory",
                    }
                ],
            }
        ),
        projects=[
            {
                "essay_id": "URB7010-1",
                "module": "URB7010",
                "title": "Urban Climate Interventions",
                "phase": "VERIFY_AND_REVISE",
                "version_archived": False,
                "status_label": "In progress",
                "read_only": False,
            }
        ],
        formatted_references_by_id={
            "S1": "Smith, A. and Jones, B. (2024) 'Urban Heat Mitigation', Urban Studies.",
        },
        pdf_file_uris_by_id={
            "S1": "file:///Users/student/Documents/Essay%20Bot/URB7010/s1.pdf",
            "S2": "file:///Users/student/Documents/Essay%20Bot/URB7010/s2.pdf",
            "S3": "file:///Users/student/Documents/Essay%20Bot/URB7010/s3.pdf",
        },
        missing_pdf_ids={"S3", "S4"},
        active_essay_id="URB7010-1",
        phase="VERIFY_AND_REVISE",
        referencing_style="harvard_ctr",
        referencing_style_label="Harvard (Cite Them Right)",
        read_only=False,
    )

    assert payload.schema_version == 1
    assert payload.active_essay_id == "URB7010-1"
    assert payload.essay_title == "Urban Climate Interventions"
    assert payload.essay_question == "How can cities reduce heat and emissions?"
    assert payload.phase == "VERIFY_AND_REVISE"
    assert payload.referencing_style == "harvard_ctr"
    assert payload.referencing_style_label == "Harvard (Cite Them Right)"
    assert payload.review_passed is False
    assert payload.review_is_current is True
    assert payload.empty_reason is None

    by_id = {card.source_id: card for card in payload.sources}
    assert list(by_id) == ["S1", "S2", "S3", "S4"]

    # S1: cited via locked_citations and visual label_citations (not double-counted with text marker)
    s1 = by_id["S1"]
    assert s1.status == "cited"
    assert s1.retracted is False
    assert s1.missing_pdf is False
    assert s1.pdf_file_uri == "file:///Users/student/Documents/Essay%20Bot/URB7010/s1.pdf"
    assert s1.short_citation == "Smith & Jones (2024)"
    assert s1.formatted_reference == (
        "Smith, A. and Jones, B. (2024) 'Urban Heat Mitigation', Urban Studies."
    )
    assert len(s1.draft_sections) == 1
    assert s1.draft_sections[0].section_id == "sec-1"
    assert s1.draft_sections[0].heading == "Cooling Measures"
    assert s1.draft_sections[0].pages == ("12", "13")
    assert s1.draft_sections[0].citation_count == 2
    assert len(s1.planned_claims) == 1
    assert s1.planned_claims[0].section_heading == "Cooling Measures"
    assert len(s1.review_notes) == 1
    assert s1.review_notes[0].severity == "advisory"
    assert s1.review_notes[0].suggested_fix == "Qualify to shaded streets."

    # S2: planned only
    s2 = by_id["S2"]
    assert s2.status == "planned"
    assert s2.short_citation == "Patel (2023)"
    assert len(s2.planned_claims) == 1
    assert s2.planned_claims[0].section_heading == "Transport"
    assert s2.draft_sections == ()

    # S3: unused + retracted + missing PDF (URI suppressed when missing)
    s3 = by_id["S3"]
    assert s3.status == "unused"
    assert s3.retracted is True
    assert s3.missing_pdf is True
    assert s3.pdf_file_uri is None
    assert s3.short_citation == "Brown et al. (2021)"

    # S4: cited via raw @S4 marker in sentence text and visual caption
    s4 = by_id["S4"]
    assert s4.status == "cited"
    assert s4.missing_pdf is True
    assert s4.short_citation == "WHO (n.d.)"
    assert s4.draft_sections[0].citation_count == 2

    assert payload.counts.total == 4
    assert payload.counts.cited == 2
    assert payload.counts.planned == 1
    assert payload.counts.unused == 1
    assert payload.counts.retracted == 1
    assert payload.counts.missing_pdf == 2

    # Round-trips strictly as JSON-safe primitives.
    raw = payload.to_dict()
    encoded = json.dumps(raw)
    assert json.loads(encoded) == raw


def test_build_sources_view_handles_stale_review_and_invalid_pdf_uris() -> None:
    from essay_ui import build_sources_view

    payload = build_sources_view(
        evidence={
            "records": [
                {
                    "source_id": "S1",
                    "title": "Paper A",
                    "authors": ["Alice"],
                    "year": "2020",
                },
                {
                    "source_id": "S2",
                    "title": "Paper B",
                    "authors": ["Bob"],
                    "year": "2021",
                },
                {
                    "source_id": "S3",
                    "title": "Paper C",
                    "authors": ["Carol"],
                    "year": "2022",
                },
                {
                    "source_id": "S4",
                    "title": "Paper D",
                    "authors": ["Dave"],
                    "year": "2023",
                },
                {
                    "source_id": "S5",
                    "title": "Paper E",
                    "authors": ["Eve"],
                    "year": "2024",
                },
            ]
        },
        manuscript={"title": "Test", "ir_sha256": "a" * 64, "sections": []},
        review_verdict={"ir_sha256": "b" * 64, "passed": True, "claim_support_notes": []},
        pdf_file_uris_by_id={
            "S1": "https://example.com/paper.pdf",
            "S2": "javascript:alert(1)",
            "S3": "file:///Users/student/a.pdf\nfile:///evil",
            "S4": "file:///Users/student/a.pdf\x00.exe",
            "S5": "file://",
        },
        active_essay_id="MOD1001-1",
    )
    assert payload.review_passed is True
    assert payload.review_is_current is False
    for card in payload.sources:
        assert card.pdf_file_uri is None


def test_build_sources_view_review_current_false_when_either_sha_missing() -> None:
    from essay_ui import build_sources_view

    p1 = build_sources_view(
        manuscript={"title": "T", "ir_sha256": "", "sections": []},
        review_verdict={"ir_sha256": "a" * 64, "passed": True},
        active_essay_id="MOD1001-1",
    )
    assert p1.review_is_current is False
    p2 = build_sources_view(
        manuscript={"title": "T", "ir_sha256": "a" * 64, "sections": []},
        review_verdict={"ir_sha256": "", "passed": True},
        active_essay_id="MOD1001-1",
    )
    assert p2.review_is_current is False
    p3 = build_sources_view(
        manuscript=None,
        review_verdict={"ir_sha256": "a" * 64, "passed": True},
        active_essay_id="MOD1001-1",
    )
    assert p3.review_is_current is False


def test_build_sources_view_empty_states() -> None:
    from essay_ui import build_sources_view

    no_projects = build_sources_view()
    assert no_projects.sources == ()
    assert no_projects.counts.total == 0
    assert no_projects.empty_reason is not None

    has_projects = build_sources_view(
        projects=[
            {
                "essay_id": "MOD1001-1",
                "module": "MOD1001",
                "title": "Draft",
                "phase": "INGEST_CONTRACT",
                "version_archived": False,
                "status_label": "In progress",
                "read_only": False,
            }
        ]
    )
    assert has_projects.empty_reason is not None
    assert has_projects.empty_reason != no_projects.empty_reason

    active_empty = build_sources_view(active_essay_id="MOD1001-1")
    assert active_empty.empty_reason is not None


def test_build_sources_view_sorts_source_ids_numerically() -> None:
    from essay_ui import build_sources_view

    payload = build_sources_view(
        evidence={
            "records": [
                {"source_id": "S10", "title": "Ten", "authors": ["Z"], "year": "2020"},
                {"source_id": "S2", "title": "Two", "authors": ["B"], "year": "2020"},
                {"source_id": "S1", "title": "One", "authors": ["A"], "year": "2020"},
            ]
        },
        active_essay_id="MOD1001-1",
    )
    assert [c.source_id for c in payload.sources] == ["S1", "S2", "S10"]


def test_load_sources_html_bundled_default() -> None:
    from essay_ui import (
        MAX_UI_HTML_BYTES,
        UI_SOURCES_MIME,
        UI_SOURCES_URI,
        load_sources_html,
    )

    assert UI_SOURCES_URI == "ui://essay-writer/sources.html"
    assert UI_SOURCES_MIME == "text/html;profile=mcp-app"
    html = load_sources_html(env={})
    assert html
    encoded = html.encode("utf-8")
    assert 0 < len(encoded) <= MAX_UI_HTML_BYTES
    assert "<html" in html.lower()


def test_load_sources_html_valid_override(tmp_path: Path) -> None:
    from essay_ui import UI_SOURCES_ENV_VAR, load_sources_html, resolve_sources_html_override

    subdir = tmp_path / "ui_override"
    subdir.mkdir()
    html_file = subdir / "sources.html"
    content = "<!doctype html><html><body>Hello</body></html>"
    html_file.write_text(content, encoding="utf-8")

    resolved = resolve_sources_html_override(str(html_file))
    assert resolved == html_file
    loaded = load_sources_html(env={UI_SOURCES_ENV_VAR: str(html_file)})
    assert loaded == content


def test_load_sources_html_override_security_rejections(tmp_path: Path) -> None:
    from essay_ui import (
        MAX_UI_HTML_BYTES,
        UI_SOURCES_ENV_VAR,
        load_sources_html,
        resolve_sources_html_override,
    )

    base = tmp_path / "override_sec"
    base.mkdir()
    real_html = base / "real.html"
    real_html.write_text("<html></html>", encoding="utf-8")

    # Control characters / newlines / NUL
    for bad in (
        f"{real_html}\x00",
        f"{real_html}\n",
        f"{real_html}\r",
        "~/sources.html",
        str(base / ".." / "sources.html"),
        "relative/sources.html",
        str(base / "sources.txt"),
        str(base / "sources.html.bak"),
        str(base / "sources"),
    ):
        with pytest.raises(ValueError):
            resolve_sources_html_override(bad)
        with pytest.raises(ValueError):
            load_sources_html(env={UI_SOURCES_ENV_VAR: bad})

    # Symlink target file
    sym_file = base / "link.html"
    os.symlink(real_html, sym_file)
    with pytest.raises(ValueError):
        resolve_sources_html_override(str(sym_file))
    with pytest.raises(ValueError):
        load_sources_html(env={UI_SOURCES_ENV_VAR: str(sym_file)})

    # Symlink ancestor directory
    real_dir = base / "real_dir"
    real_dir.mkdir()
    nested_html = real_dir / "sources.html"
    nested_html.write_text("<html></html>", encoding="utf-8")
    sym_dir = base / "sym_dir"
    os.symlink(real_dir, sym_dir)
    with pytest.raises(ValueError):
        resolve_sources_html_override(str(sym_dir / "sources.html"))
    with pytest.raises(ValueError):
        load_sources_html(env={UI_SOURCES_ENV_VAR: str(sym_dir / "sources.html")})

    # Missing file
    with pytest.raises(ValueError):
        load_sources_html(env={UI_SOURCES_ENV_VAR: str(base / "missing.html")})

    # Directory ending in .html
    dir_html = base / "dir.html"
    dir_html.mkdir()
    with pytest.raises(ValueError):
        load_sources_html(env={UI_SOURCES_ENV_VAR: str(dir_html)})

    # Empty file
    empty_html = base / "empty.html"
    empty_html.write_bytes(b"")
    with pytest.raises(ValueError):
        load_sources_html(env={UI_SOURCES_ENV_VAR: str(empty_html)})

    # Invalid UTF-8
    bad_utf8 = base / "bad_utf8.html"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")
    with pytest.raises(ValueError):
        load_sources_html(env={UI_SOURCES_ENV_VAR: str(bad_utf8)})

    # Oversized (> MAX_UI_HTML_BYTES) via sparse file
    big_html = base / "big.html"
    with big_html.open("wb") as fh:
        fh.seek(MAX_UI_HTML_BYTES)
        fh.write(b"x")
    assert big_html.stat().st_size == MAX_UI_HTML_BYTES + 1
    with pytest.raises(ValueError):
        load_sources_html(env={UI_SOURCES_ENV_VAR: str(big_html)})

    # Blank env var falls back to bundled asset
    assert "<html" in load_sources_html(env={UI_SOURCES_ENV_VAR: "   "}).lower()


def test_sources_html_bundle_static_invariants() -> None:
    from essay_ui import MAX_UI_HTML_BYTES

    assert ASSETS_HTML.is_file(), "src/essay_ui/assets/sources.html must be committed"
    raw = ASSETS_HTML.read_bytes()
    assert 0 < len(raw) <= MAX_UI_HTML_BYTES
    html = raw.decode("utf-8", errors="strict")

    # Required MCP App hooks & protocol strings
    for token in (
        "com.google.antigravity/toggle-aux-pane",
        "updateModelContext",
        "essay_ui_sources_state",
        "--color-background-primary",
        "--color-text-primary",
    ):
        assert token in html, f"Missing required token in sources.html: {token}"

    # Forbidden generative_ui, external CDN, browser storage, innerHTML, and sourcemap patterns
    for forbidden in (
        "<agent-embed",
        "--card",
        "--foreground",
        "cdn.jsdelivr.net",
        "cdnjs.cloudflare.com",
        "unpkg.com",
        "fonts.googleapis.com",
        "tailwindcss",
        "localStorage",
        "sessionStorage",
        "IndexedDB",
        "document.cookie",
        "sourceMappingURL",
        ".innerHTML",
    ):
        assert forbidden not in html, f"Forbidden token found in sources.html: {forbidden}"

    # Zero external script/link/img URLs
    assert not re.search(r"""<(?:script|link|img)[^>]+(?:src|href)\s*=\s*["']https?:""", html, re.I)

    # Zero machine-local paths
    allowed_segments = {
        "student",
        "example",
        "alice",
        "bob",
        "user",
        "you",
        "ResearchDrive",
        "ArchiveDrive",
        "workspace",
        "Data",
    }
    for match in re.finditer(r"/(Users|Volumes|home)/([A-Za-z0-9][A-Za-z0-9._-]*)", html):
        assert match.group(2) in allowed_segments, f"Machine path leaked: {match.group(0)}"
