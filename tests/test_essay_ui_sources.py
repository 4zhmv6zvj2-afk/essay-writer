"""Unit tests for the standalone ``essay_ui`` package and bundled MCP App HTML."""

from __future__ import annotations

import json
import os
import re
import sys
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
    assert payload.ui_language == "en"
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

    bad_uris = [
        "https://example.com/paper.pdf",
        "javascript:alert(1)",
        "file:///Users/student/a.pdf\nfile:///evil",
        "file:///Users/student/a.pdf\x00.pdf",
        "file://",
        "file://attacker.example/share/a.pdf",
        "file://localhost/tmp/a.pdf",
        "file://\\\\example\\share\\a.pdf",
        "file:///",
        "file:///a/../b.pdf",
        "file:///a/%2e%2e/b.pdf",
        "file:///a/%00.pdf",
        "file:///a/%ZZ.pdf",
        "file:///Users/student/setup.secrets.json",
        "file:///Users/student/a\x7f.pdf",
        "file:///Users/student/a\u0085.pdf",
        "file:///Users/student/a\u009b.pdf",
        "file:///Users/student/a\u202e.pdf",
        "file:///Users/student/a.pdf?x=1",
        "file:///Users/student/a.pdf#page=1",
        "file:///Users/student/.pdf",
        "file:///Users/student/a\\b.pdf",
        "file:///tmp/a\ud800.pdf",
        "file:///tmp/a%2520b.pdf",
        "file:////host/a.pdf",
        "file:///%2fhost/a.pdf",
        "file:///tmp/.ssh/a.pdf",
        "file:///tmp/.hidden.pdf",
        "file:///tmp/a.pdf ",
        "file:///Users/student/a\u200b.pdf",
        "file:///Users/student/a\u2060.pdf",
        "file:///Users/student/a\u00ad.pdf",
        "file:///Users/student/a\u180e.pdf",
        "file:///Users/student/a\ufeff.pdf",
        "file:///Users/student/a\u2028.pdf",
        "file:///Users/student/a\u2029.pdf",
        "file:///Users/student/a\u0600.pdf",
        "file:///Users/student/a%e2%80%8b.pdf",
        "file:///Users/student/a%e2%81%a0.pdf",
    ]
    records = [
        {"source_id": f"S{idx}", "title": f"Paper {idx}", "authors": ["Alice"], "year": "2024"}
        for idx in range(1, len(bad_uris) + 2)
    ]
    uri_map = {f"S{idx}": uri for idx, uri in enumerate(bad_uris, start=1)}
    valid_id = f"S{len(bad_uris) + 1}"
    valid_uri = "file:///Users/student/My%20Paper.pdf"
    uri_map[valid_id] = valid_uri

    payload = build_sources_view(
        evidence={"records": records},
        manuscript={"title": "Test", "ir_sha256": "a" * 64, "sections": []},
        review_verdict={"ir_sha256": "b" * 64, "passed": True, "claim_support_notes": []},
        pdf_file_uris_by_id=uri_map,
        active_essay_id="MOD1001-1",
    )
    assert payload.review_passed is True
    assert payload.review_is_current is False
    by_id = {card.source_id: card for card in payload.sources}
    for idx in range(1, len(bad_uris) + 1):
        assert by_id[f"S{idx}"].pdf_file_uri is None, (
            f"Expected rejection for {bad_uris[idx - 1]!r}"
        )
    assert by_id[valid_id].pdf_file_uri == valid_uri


def test_build_sources_view_rejects_str_missing_pdf_ids_and_bounds_source_id_int() -> None:
    from essay_ui import build_sources_view

    with pytest.raises(TypeError):
        build_sources_view(missing_pdf_ids="S1")

    with pytest.raises(TypeError):
        build_sources_view(missing_pdf_ids=b"S1")

    huge_id = "S" + "9" * 5000
    payload = build_sources_view(
        evidence={
            "records": [
                {"source_id": huge_id, "title": "Huge", "authors": ["A"], "year": "2024"},
                {"source_id": "S2", "title": "Two", "authors": ["B"], "year": "2024"},
            ]
        },
        active_essay_id="MOD1001-1",
    )
    assert [c.source_id for c in payload.sources] == ["S2", huge_id]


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


def test_build_sources_view_ui_language_normalization() -> None:
    from essay_ui import build_sources_view

    for raw, expected in (
        ("en", "en"),
        ("zh-HK", "zh-HK"),
        ("zh-hk", "zh-HK"),
        ("yue", "zh-HK"),
        (" YUE\u202e ", "zh-HK"),
        ("zh-CN", "zh-CN"),
        ("zh-cn", "zh-CN"),
        ("\x85zh-HK\x9f", "zh-HK"),
        ("zh\t-HK", "en"),
        ("zh-HK" + " " * 252, "en"),
        ("fr", "en"),
        ("", "en"),
    ):
        payload = build_sources_view(ui_language=raw)
        assert payload.ui_language == expected
        assert payload.to_dict()["ui_language"] == expected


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

    # Symlink target file (error must not leak symlink name or host path)
    sym_file = base / "link.html"
    os.symlink(real_html, sym_file)
    with pytest.raises(ValueError) as sym_exc:
        resolve_sources_html_override(str(sym_file))
    assert str(base) not in str(sym_exc.value)
    assert "link.html" not in str(sym_exc.value)
    with pytest.raises(ValueError):
        load_sources_html(env={UI_SOURCES_ENV_VAR: str(sym_file)})

    # Symlink ancestor directory
    real_dir = base / "real_dir"
    real_dir.mkdir()
    nested_html = real_dir / "sources.html"
    nested_html.write_text("<html></html>", encoding="utf-8")
    sym_dir = base / "sym_dir"
    os.symlink(real_dir, sym_dir)
    with pytest.raises(ValueError) as sym_dir_exc:
        resolve_sources_html_override(str(sym_dir / "sources.html"))
    assert str(base) not in str(sym_dir_exc.value)
    assert "sym_dir" not in str(sym_dir_exc.value)
    with pytest.raises(ValueError):
        load_sources_html(env={UI_SOURCES_ENV_VAR: str(sym_dir / "sources.html")})

    # Non-root symlink named tmp/var/etc must still be rejected
    for os_name in ("tmp", "var", "etc"):
        non_root_link = base / os_name
        os.symlink(real_dir, non_root_link)
        with pytest.raises(ValueError):
            resolve_sources_html_override(str(non_root_link / "sources.html"))
        with pytest.raises(ValueError):
            load_sources_html(env={UI_SOURCES_ENV_VAR: str(non_root_link / "sources.html")})

    # Missing file (error must not leak host path)
    missing_path = base / "missing.html"
    with pytest.raises(ValueError) as missing_exc:
        load_sources_html(env={UI_SOURCES_ENV_VAR: str(missing_path)})
    assert str(base) not in str(missing_exc.value)
    assert "missing.html" not in str(missing_exc.value)

    # Trailing slash directory ending in .html/
    dir_html = base / "dir.html"
    dir_html.mkdir()
    with pytest.raises(ValueError):
        resolve_sources_html_override(f"{dir_html}/")
    with pytest.raises(ValueError):
        load_sources_html(env={UI_SOURCES_ENV_VAR: str(dir_html)})

    # FIFO named pipe must be rejected without blocking
    if hasattr(os, "mkfifo"):
        fifo_path = base / "pipe.html"
        os.mkfifo(fifo_path)
        with pytest.raises(ValueError):
            load_sources_html(env={UI_SOURCES_ENV_VAR: str(fifo_path)})

    # Exact MAX_UI_HTML_BYTES boundary succeeds
    exact_html = base / "exact.html"
    exact_prefix = b"<!doctype html>"
    exact_body = exact_prefix + (b" " * (MAX_UI_HTML_BYTES - len(exact_prefix)))
    assert len(exact_body) == MAX_UI_HTML_BYTES
    exact_html.write_bytes(exact_body)
    assert (
        len(load_sources_html(env={UI_SOURCES_ENV_VAR: str(exact_html)}).encode("utf-8"))
        == MAX_UI_HTML_BYTES
    )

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

    # Empty and whitespace-only env vars fall back to bundled asset
    assert "<html" in load_sources_html(env={UI_SOURCES_ENV_VAR: ""}).lower()
    assert "<html" in load_sources_html(env={UI_SOURCES_ENV_VAR: "   "}).lower()


def test_load_sources_html_override_rejects_foreign_uid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_ui import UI_SOURCES_ENV_VAR, load_sources_html

    base = tmp_path / "uid_check"
    base.mkdir()
    html_file = base / "sources.html"
    html_file.write_text("<!doctype html><html><body>OK</body></html>", encoding="utf-8")

    real_fstat = os.fstat

    def _foreign_fstat(fd: int) -> os.stat_result:
        st = real_fstat(fd)
        return os.stat_result(
            (
                st.st_mode,
                st.st_ino,
                st.st_dev,
                st.st_nlink,
                st.st_uid + 1,
                st.st_gid,
                st.st_size,
                st.st_atime,
                st.st_mtime,
                st.st_ctime,
            )
        )

    if hasattr(os, "getuid"):
        monkeypatch.setattr(os, "fstat", _foreign_fstat)
        with pytest.raises(ValueError) as exc_info:
            load_sources_html(env={UI_SOURCES_ENV_VAR: str(html_file)})
        assert UI_SOURCES_ENV_VAR in str(exc_info.value)
        assert str(base) not in str(exc_info.value)
    else:
        assert "OK" in load_sources_html(env={UI_SOURCES_ENV_VAR: str(html_file)})


def _assert_no_floats(value: Any, path: str = "$") -> None:
    if isinstance(value, float):
        raise AssertionError(f"Unexpected float at {path}: {value!r}")
    if isinstance(value, dict):
        for k, v in value.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _assert_no_floats(item, f"{path}[{i}]")


def test_build_sources_view_extracts_draft_citations_with_bounds() -> None:
    from essay_ui import SourceDraftCitation, build_sources_view

    long_sentence = "Word   " * 80 + "[@S1, p. 12]."
    many_sentences = [
        {
            "sentence_id": f"m{i}",
            "text": f"Sentence {i} citing @S2.",
            "origin": "assistant",
            "locked_citations": [{"source_id": "S2", "page": str(i), "raw_marker": "@S2"}],
        }
        for i in range(1, 16)
    ]

    payload = build_sources_view(
        evidence={
            "records": [
                {"source_id": "S1", "title": "One", "authors": ["Smith, A."], "year": "2024"},
                {"source_id": "S2", "title": "Two", "authors": ["Jones, B."], "year": "2023"},
                {"source_id": "S3", "title": "Three", "authors": ["Lee, C."], "year": "2022"},
            ]
        },
        manuscript={
            "title": "Proof Pairing",
            "ir_sha256": "a" * 64,
            "sections": [
                {
                    "section_id": "sec-1",
                    "heading": "Analysis",
                    "paragraphs": [
                        [
                            {
                                "sentence_id": "s1",
                                "text": "  Multi-page   claim\nwith spaces [@S1, p. 4; @S1, p. 7; @S1, p. 4].  ",
                                "origin": "assistant",
                                "locked_citations": [
                                    {"source_id": "S1", "page": "4", "raw_marker": "@S1"},
                                    {"source_id": "S1", "page": "7", "raw_marker": "@S1"},
                                    {"source_id": "S1", "page": "4", "raw_marker": "@S1"},
                                ],
                            },
                            {
                                "sentence_id": "s2",
                                "text": "Fallback marker @S3 without locked anchor.",
                                "origin": "assistant",
                                "locked_citations": [],
                            },
                            {
                                "sentence_id": "s3",
                                "text": long_sentence,
                                "origin": "assistant",
                                "locked_citations": [
                                    {"source_id": "S1", "page": "12", "raw_marker": "@S1"}
                                ],
                            },
                            *many_sentences,
                        ]
                    ],
                    "visuals": [
                        {
                            "visual_id": "fig-1",
                            "kind": "figure",
                            "label": "Figure label [@S1]",
                            "label_citations": [
                                {"source_id": "S1", "page": "9", "raw_marker": "@S1"}
                            ],
                            "caption": "Preferred caption text.",
                            "source_note": "Fallback source note.",
                        },
                        {
                            "visual_id": "tbl-1",
                            "kind": "table",
                            "label": "Table label with @S3.",
                            "label_citations": [],
                            "caption": "   ",
                            "source_note": "Source note fallback.",
                        },
                        {
                            "visual_id": "tbl-2",
                            "kind": "table",
                            "label": "",
                            "label_citations": [
                                {"source_id": "S3", "page": "15", "raw_marker": "@S3"}
                            ],
                            "caption": "",
                            "source_note": "Only source note.",
                        },
                    ],
                }
            ],
        },
        active_essay_id="MOD1001-1",
    )

    by_id = {c.source_id: c for c in payload.sources}

    s1_cits = by_id["S1"].draft_citations
    assert len(s1_cits) == 3
    assert isinstance(s1_cits[0], SourceDraftCitation)
    assert s1_cits[0].section_id == "sec-1"
    assert s1_cits[0].section_heading == "Analysis"
    assert s1_cits[0].sentence_id == "s1"
    assert s1_cits[0].page == "4, 7"
    assert s1_cits[0].kind == "sentence"
    assert s1_cits[0].text == "Multi-page claim with spaces [@S1, p. 4; @S1, p. 7; @S1, p. 4]."

    # Long text collapsed and capped at 400 chars ending with ellipsis.
    assert len(s1_cits[1].text) == 400
    assert s1_cits[1].text.endswith("…")
    assert "  " not in s1_cits[1].text

    # Visual prefers caption over label and source_note.
    assert s1_cits[2].kind == "visual"
    assert s1_cits[2].sentence_id == "fig-1"
    assert s1_cits[2].page == "9"
    assert s1_cits[2].text == "Preferred caption text."

    # Capped at 12 draft citations per source.
    assert len(by_id["S2"].draft_citations) == 12
    assert by_id["S2"].draft_citations[0].sentence_id == "m1"
    assert by_id["S2"].draft_citations[-1].sentence_id == "m12"

    # Fallback raw @S3 markers in sentence and visuals.
    s3_cits = by_id["S3"].draft_citations
    assert [c.kind for c in s3_cits] == ["sentence", "visual", "visual"]
    assert s3_cits[0].page is None
    assert s3_cits[1].text == "Table label with @S3."
    assert s3_cits[2].text == "Only source note."
    assert s3_cits[2].page == "15"

    # Zero floats anywhere in serialized payload.
    _assert_no_floats(payload.to_dict())


def test_build_sources_view_verification_statuses_all_states() -> None:
    from essay_ui import build_sources_view

    evidence = {
        "records": [
            {"source_id": "S1", "title": "Cited clean", "authors": ["A"], "year": "2024"},
            {"source_id": "S2", "title": "Cited flagged", "authors": ["B"], "year": "2024"},
            {"source_id": "S3", "title": "Planned only", "authors": ["C"], "year": "2024"},
            {"source_id": "S4", "title": "Unused", "authors": ["D"], "year": "2024"},
        ]
    }
    claim_graph = {
        "thesis_or_purpose": "Test",
        "nodes": [
            {
                "claim_id": "C1",
                "section_id": "sec-1",
                "claim_text": "Planned claim",
                "rhetorical_move": "argument",
                "evidence_refs": [{"source_id": "S3", "page": "2", "quote_or_fact": "Fact"}],
            }
        ],
    }
    manuscript = {
        "title": "Test",
        "ir_sha256": "a" * 64,
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Body",
                "paragraphs": [
                    [
                        {
                            "sentence_id": "s1",
                            "text": "Claim one @S1 and two @S2.",
                            "origin": "assistant",
                            "locked_citations": [
                                {"source_id": "S1", "page": "1", "raw_marker": "@S1"},
                                {"source_id": "S2", "page": "2", "raw_marker": "@S2"},
                            ],
                        }
                    ]
                ],
                "visuals": [],
            }
        ],
    }
    flag_note = {
        "section_id": "sec-1",
        "sentence_id": "s1",
        "source_id": "S2",
        "essay_claim": "Overstated claim",
        "source_says": "Modest effect",
        "suggested_fix": "Hedge claim",
        "severity": "advisory",
    }

    # 1. No review verdict yet -> unreviewed for cited, None for planned/unused
    p_unrev = build_sources_view(
        evidence=evidence,
        claim_graph=claim_graph,
        manuscript=manuscript,
        review_verdict=None,
        active_essay_id="MOD1001-1",
    )
    by_id = {c.source_id: c for c in p_unrev.sources}
    assert by_id["S1"].verification_status == "unreviewed"
    assert by_id["S2"].verification_status == "unreviewed"
    assert by_id["S3"].verification_status is None
    assert by_id["S4"].verification_status is None

    # 2. Outdated verdict -> review_outdated for cited clean, review_flagged for flagged
    p_outdated = build_sources_view(
        evidence=evidence,
        claim_graph=claim_graph,
        manuscript=manuscript,
        review_verdict={
            "ir_sha256": "b" * 64,
            "passed": True,
            "claim_support_notes": [flag_note],
        },
        active_essay_id="MOD1001-1",
    )
    by_id = {c.source_id: c for c in p_outdated.sources}
    assert by_id["S1"].verification_status == "review_outdated"
    assert by_id["S2"].verification_status == "review_flagged"
    assert by_id["S3"].verification_status is None
    assert by_id["S4"].verification_status is None

    # 3. Current passing verdict -> reviewed_supported for cited clean
    p_pass = build_sources_view(
        evidence=evidence,
        claim_graph=claim_graph,
        manuscript=manuscript,
        review_verdict={"ir_sha256": "a" * 64, "passed": True, "claim_support_notes": []},
        active_essay_id="MOD1001-1",
    )
    by_id = {c.source_id: c for c in p_pass.sources}
    assert by_id["S1"].verification_status == "reviewed_supported"
    assert by_id["S2"].verification_status == "reviewed_supported"
    assert by_id["S3"].verification_status is None
    assert by_id["S4"].verification_status is None

    # 4. Current failing verdict with note on S2 only -> S1 review_no_flags, S2 review_flagged
    p_fail = build_sources_view(
        evidence=evidence,
        claim_graph=claim_graph,
        manuscript=manuscript,
        review_verdict={
            "ir_sha256": "a" * 64,
            "passed": False,
            "claim_support_notes": [flag_note],
        },
        active_essay_id="MOD1001-1",
    )
    by_id = {c.source_id: c for c in p_fail.sources}
    assert by_id["S1"].verification_status == "review_no_flags"
    assert by_id["S2"].verification_status == "review_flagged"
    assert by_id["S3"].verification_status is None
    assert by_id["S4"].verification_status is None

    # 5. Review note on a non-cited source still yields review_flagged
    p_noncited_note = build_sources_view(
        evidence=evidence,
        claim_graph=claim_graph,
        manuscript=manuscript,
        review_verdict={
            "ir_sha256": "a" * 64,
            "passed": False,
            "claim_support_notes": [{**flag_note, "source_id": "S3"}],
        },
        active_essay_id="MOD1001-1",
    )
    by_id = {c.source_id: c for c in p_noncited_note.sources}
    assert by_id["S3"].verification_status == "review_flagged"
    _assert_no_floats(p_noncited_note.to_dict())


def test_build_sources_view_decision_ai_audit_and_revision_metadata() -> None:
    from essay_ui import DecisionAuditLane, DecisionAuditSummary, build_sources_view

    full_ms_sha = "0123456789abcdef" * 4
    full_rv_sha = "fedcba9876543210" * 4

    payload = build_sources_view(
        evidence={"records": [{"source_id": "S1", "title": "A", "authors": ["X"], "year": "2024"}]},
        manuscript={"title": "T", "revision": 3, "ir_sha256": full_ms_sha, "sections": []},
        review_verdict={"ir_sha256": full_rv_sha, "passed": True, "claim_support_notes": []},
        decision_ai_audit={
            "lanes": {
                "discovery_rerank": [
                    {"provider": "google", "model": "gemini-3", "prompt_version": "v1"}
                ],
                "unknown_stage": [{"provider": "evil", "model": "bad"}],
                "claim_audit_visual": [
                    {"provider": "openrouter", "model": "gpt-vision", "prompt_version": "v2"},
                    {"provider": "bad\u202eprov", "model": "skipped"},
                    {"provider": "", "model": "skipped"},
                ],
                "claim_audit_text": [
                    {"provider": "typesafe", "model": "check-1", "prompt_version": "v3"}
                ],
                "plan_audit": [{"provider": "google", "model": "gemini-plan"}],
            },
            "fallback_hops": [
                {"from": "a", "to": "b", "fallback_to_local": False},
                {"from": "b", "to": "local", "fallback_to_local": True},
                "not-a-mapping",
            ],
        },
        active_essay_id="MOD1001-1",
    )

    assert payload.manuscript_revision == 3
    assert payload.manuscript_sha_short == "01234567"
    assert payload.review_sha_short == "fedcba98"
    assert isinstance(payload.decision_ai_audit, DecisionAuditSummary)
    assert payload.decision_ai_audit.fallback_hop_count == 2
    assert payload.decision_ai_audit.fallback_to_local_count == 1
    assert [lane.stage for lane in payload.decision_ai_audit.lanes] == [
        "claim_audit_text",
        "claim_audit_visual",
        "plan_audit",
        "discovery_rerank",
    ]
    assert isinstance(payload.decision_ai_audit.lanes[0], DecisionAuditLane)
    assert payload.decision_ai_audit.lanes[0].provider == "typesafe"
    assert payload.decision_ai_audit.lanes[0].model == "check-1"
    assert payload.decision_ai_audit.lanes[0].prompt_version == "v3"
    _assert_no_floats(payload.to_dict())

    # Rejects floats anywhere in decision_ai_audit
    with_float = build_sources_view(
        decision_ai_audit={
            "lanes": {"claim_audit_text": [{"provider": "g", "model": "m", "score": 0.91}]},
        },
        active_essay_id="MOD1001-1",
    )
    assert with_float.decision_ai_audit is None

    # Empty / all-invalid decision_ai_audit -> None
    empty_audit = build_sources_view(
        decision_ai_audit={
            "lanes": {"bogus": [{"provider": "x", "model": "y"}]},
            "fallback_hops": [],
        },
        active_essay_id="MOD1001-1",
    )
    assert empty_audit.decision_ai_audit is None

    # Rejects bool/float/negative revision and non-hex or too-short SHAs
    for bad_rev in (True, False, 1.5, -1, "3"):
        p = build_sources_view(
            manuscript={"title": "T", "revision": bad_rev, "ir_sha256": "zzzzzzzz", "sections": []},
            review_verdict={"ir_sha256": "abc123", "passed": True},
            active_essay_id="MOD1001-1",
        )
        assert p.manuscript_revision is None
        assert p.manuscript_sha_short == ""
        assert p.review_sha_short == ""


def test_build_sources_view_validates_decision_audit_summary_instance() -> None:
    from essay_ui import DecisionAuditLane, DecisionAuditSummary, build_sources_view

    # Unknown stage, BiDi chars, duplicates, and non-canonical order must all be normalized.
    raw_summary = DecisionAuditSummary(
        lanes=(
            DecisionAuditLane(stage="discovery_rerank", provider="google", model="gemini-3"),
            DecisionAuditLane(stage="bogus_stage", provider="evil", model="bad"),
            DecisionAuditLane(stage="claim_audit_text", provider="bad\u202e", model="skipped"),
            DecisionAuditLane(stage="claim_audit_text", provider="typesafe", model="check-1"),
            DecisionAuditLane(stage="claim_audit_text", provider="typesafe", model="check-1"),
            DecisionAuditLane(
                stage="plan_audit", provider="google", model="gemini-plan", prompt_version="v1"
            ),
        ),
        fallback_hop_count=2,
        fallback_to_local_count=5,
    )
    payload = build_sources_view(decision_ai_audit=raw_summary, active_essay_id="MOD1001-1")
    assert payload.decision_ai_audit is not None
    assert [
        (lane.stage, lane.provider, lane.model) for lane in payload.decision_ai_audit.lanes
    ] == [
        ("claim_audit_text", "typesafe", "check-1"),
        ("plan_audit", "google", "gemini-plan"),
        ("discovery_rerank", "google", "gemini-3"),
    ]
    assert payload.decision_ai_audit.fallback_hop_count == 2
    assert payload.decision_ai_audit.fallback_to_local_count == 2
    _assert_no_floats(payload.to_dict())

    # Float count fails closed to None with zero floats leaked into to_dict().
    float_summary = DecisionAuditSummary(
        lanes=(DecisionAuditLane(stage="claim_audit_text", provider="typesafe", model="check-1"),),
        fallback_hop_count=1.5,  # type: ignore[arg-type]
        fallback_to_local_count=0,
    )
    float_payload = build_sources_view(decision_ai_audit=float_summary, active_essay_id="MOD1001-1")
    assert float_payload.decision_ai_audit is None
    _assert_no_floats(float_payload.to_dict())

    # Bool or negative count fails closed cleanly (0).
    bad_int_summary = DecisionAuditSummary(
        lanes=(),
        fallback_hop_count=True,
        fallback_to_local_count=-3,
    )
    bad_int_payload = build_sources_view(
        decision_ai_audit=bad_int_summary, active_essay_id="MOD1001-1"
    )
    assert bad_int_payload.decision_ai_audit is None
    _assert_no_floats(bad_int_payload.to_dict())

    # Raw float elements mixed into raw.lanes or float inside DecisionAuditLane must fail closed.
    valid_lane = DecisionAuditLane(stage="claim_audit_text", provider="typesafe", model="check-1")
    mixed_float = DecisionAuditSummary(
        lanes=(valid_lane, 1.5),  # type: ignore[arg-type]
        fallback_hop_count=1,
    )
    assert (
        build_sources_view(
            decision_ai_audit=mixed_float, active_essay_id="MOD1001-1"
        ).decision_ai_audit
        is None
    )

    only_float = DecisionAuditSummary(
        lanes=(1.5,),  # type: ignore[arg-type]
        fallback_hop_count=1,
    )
    assert (
        build_sources_view(
            decision_ai_audit=only_float, active_essay_id="MOD1001-1"
        ).decision_ai_audit
        is None
    )

    lane_with_float = DecisionAuditLane(
        stage="claim_audit_text",
        provider="typesafe",
        model="check-1",
        prompt_version=0.5,  # type: ignore[arg-type]
    )
    assert (
        build_sources_view(
            decision_ai_audit=DecisionAuditSummary(lanes=(lane_with_float,), fallback_hop_count=1),
            active_essay_id="MOD1001-1",
        ).decision_ai_audit
        is None
    )


def test_build_sources_view_draft_citation_backing_matching() -> None:
    from essay_ui import build_sources_view

    evidence = {
        "records": [
            {"source_id": "S1", "title": "Paper", "authors": ["Smith, A."], "year": "2024"},
        ]
    }
    claim_graph = {
        "thesis_or_purpose": "Verify backing pairing.",
        "nodes": [
            {
                "claim_id": "C1",
                "section_id": "sec-1",
                "claim_text": "Claim on page 7",
                "rhetorical_move": "argument",
                "evidence_refs": [
                    {"source_id": "S1", "page": "7", "quote_or_fact": "Fact from p7"}
                ],
            },
            {
                "claim_id": "C2",
                "section_id": "sec-2",
                "claim_text": "Claim on page 11",
                "rhetorical_move": "argument",
                "evidence_refs": [
                    {"source_id": "S1", "page": "11", "quote_or_fact": "Fact from p11"}
                ],
            },
            {
                "claim_id": "C3",
                "section_id": "sec-3",
                "claim_text": "Unpaged section claim",
                "rhetorical_move": "synthesis",
                "evidence_refs": [
                    {"source_id": "S1", "page": None, "quote_or_fact": "Unpaged section fact"}
                ],
            },
            {
                "claim_id": "C4",
                "section_id": "sec-other-a",
                "claim_text": "Unique global page 21",
                "rhetorical_move": "argument",
                "evidence_refs": [
                    {"source_id": "S1", "page": "21", "quote_or_fact": "Unique p21 fact"}
                ],
            },
            {
                "claim_id": "C5",
                "section_id": "sec-other-b",
                "claim_text": "Ambiguous page 30 A",
                "rhetorical_move": "argument",
                "evidence_refs": [
                    {"source_id": "S1", "page": "30", "quote_or_fact": "Ambiguous A"}
                ],
            },
            {
                "claim_id": "C6",
                "section_id": "sec-other-c",
                "claim_text": "Ambiguous page 30 B",
                "rhetorical_move": "argument",
                "evidence_refs": [
                    {"source_id": "S1", "page": "30", "quote_or_fact": "Ambiguous B"}
                ],
            },
        ],
    }
    manuscript = {
        "title": "Backing Tests",
        "ir_sha256": "a" * 64,
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "One",
                "paragraphs": [
                    [
                        {
                            "sentence_id": "s_exact",
                            "text": "Exact match [@S1, p. 7].",
                            "origin": "assistant",
                            "locked_citations": [
                                {"source_id": "S1", "page": "7", "raw_marker": "@S1"}
                            ],
                        },
                        {
                            "sentence_id": "s_conflict",
                            "text": "Conflicting explicit page [@S1, p. 11].",
                            "origin": "assistant",
                            "locked_citations": [
                                {"source_id": "S1", "page": "11", "raw_marker": "@S1"}
                            ],
                        },
                        {
                            "sentence_id": "s_overlap",
                            "text": "Multi-page overlap [@S1, p. 7; @S1, p. 11].",
                            "origin": "assistant",
                            "locked_citations": [
                                {"source_id": "S1", "page": "7", "raw_marker": "@S1"},
                                {"source_id": "S1", "page": "11", "raw_marker": "@S1"},
                            ],
                        },
                        {
                            "sentence_id": "s_no_overlap",
                            "text": "Multi-page conflict [@S1, p. 12; @S1, p. 13].",
                            "origin": "assistant",
                            "locked_citations": [
                                {"source_id": "S1", "page": "12", "raw_marker": "@S1"},
                                {"source_id": "S1", "page": "13", "raw_marker": "@S1"},
                            ],
                        },
                        {
                            "sentence_id": "s_cit_unpaged",
                            "text": "Citation without page @S1.",
                            "origin": "assistant",
                            "locked_citations": [
                                {"source_id": "S1", "page": None, "raw_marker": "@S1"}
                            ],
                        },
                    ]
                ],
                "visuals": [],
            },
            {
                "section_id": "sec-2",
                "heading": "Two",
                "paragraphs": [
                    [
                        {
                            "sentence_id": "s_sec2_overlap",
                            "text": "Multi-page citing p. 7 and 11 [@S1].",
                            "origin": "assistant",
                            "locked_citations": [
                                {"source_id": "S1", "page": "7", "raw_marker": "@S1"},
                                {"source_id": "S1", "page": "11", "raw_marker": "@S1"},
                            ],
                        }
                    ]
                ],
                "visuals": [],
            },
            {
                "section_id": "sec-3",
                "heading": "Three",
                "paragraphs": [
                    [
                        {
                            "sentence_id": "s_claim_unpaged",
                            "text": "Paged citation vs unpaged section claim [@S1, p. 9].",
                            "origin": "assistant",
                            "locked_citations": [
                                {"source_id": "S1", "page": "9", "raw_marker": "@S1"}
                            ],
                        }
                    ]
                ],
                "visuals": [],
            },
            {
                "section_id": "sec-4",
                "heading": "Four",
                "paragraphs": [
                    [
                        {
                            "sentence_id": "s_global_unique",
                            "text": "Global unique page 21 [@S1, p. 21].",
                            "origin": "assistant",
                            "locked_citations": [
                                {"source_id": "S1", "page": "21", "raw_marker": "@S1"}
                            ],
                        },
                        {
                            "sentence_id": "s_global_ambig",
                            "text": "Ambiguous global page 30 [@S1, p. 30].",
                            "origin": "assistant",
                            "locked_citations": [
                                {"source_id": "S1", "page": "30", "raw_marker": "@S1"}
                            ],
                        },
                    ]
                ],
                "visuals": [],
            },
        ],
    }

    payload = build_sources_view(
        evidence=evidence,
        claim_graph=claim_graph,
        manuscript=manuscript,
        active_essay_id="MOD1001-1",
    )
    by_sid = {c.sentence_id: c for c in payload.sources[0].draft_citations}

    # Same section + matching page
    assert by_sid["s_exact"].backing_quote == "Fact from p7"
    assert by_sid["s_exact"].backing_page == "7"

    # Same section + conflicting explicit page -> NEVER paired
    assert by_sid["s_conflict"].backing_quote == ""
    assert by_sid["s_conflict"].backing_page is None

    # Comma-separated multi-page citation overlapping claim page
    assert by_sid["s_overlap"].backing_quote == "Fact from p7"
    assert by_sid["s_overlap"].backing_page == "7"
    assert by_sid["s_sec2_overlap"].backing_quote == "Fact from p11"
    assert by_sid["s_sec2_overlap"].backing_page == "11"

    # Comma-separated multi-page citation with no overlap -> not paired
    assert by_sid["s_no_overlap"].backing_quote == ""
    assert by_sid["s_no_overlap"].backing_page is None

    # Citation without page + unique section claim with page -> paired
    assert by_sid["s_cit_unpaged"].backing_quote == "Fact from p7"
    assert by_sid["s_cit_unpaged"].backing_page == "7"

    # Citation with page + unique section claim without page -> paired
    assert by_sid["s_claim_unpaged"].backing_quote == "Unpaged section fact"
    assert by_sid["s_claim_unpaged"].backing_page is None

    # No section match + unique global page match -> paired; ambiguous -> not paired
    assert by_sid["s_global_unique"].backing_quote == "Unique p21 fact"
    assert by_sid["s_global_unique"].backing_page == "21"
    assert by_sid["s_global_ambig"].backing_quote == ""
    assert by_sid["s_global_ambig"].backing_page is None

    _assert_no_floats(payload.to_dict())


def test_build_sources_view_decision_verdicts_coercion_and_float_guard() -> None:
    from essay_ui import SourceDecisionVerdicts, build_sources_view

    evidence = {
        "records": [
            {"source_id": "S1", "title": "One", "authors": ["A"], "year": "2024"},
            {"source_id": "S2", "title": "Two", "authors": ["B"], "year": "2024"},
            {"source_id": "S3", "title": "Three", "authors": ["C"], "year": "2024"},
            {"source_id": "S4", "title": "Four", "authors": ["D"], "year": "2024"},
            {"source_id": "S5", "title": "Five", "authors": ["E"], "year": "2024"},
            {"source_id": "S6", "title": "Six", "authors": ["F"], "year": "2024"},
        ]
    }
    payload = build_sources_view(
        evidence=evidence,
        decision_verdicts_by_id={
            "S1": {"supported": 3, "overclaims": 1, "total": 999},
            "S2": SourceDecisionVerdicts(
                supported=2, overclaims=0, contradicted=1, not_addressed=1, uncertain=1
            ),
            "S3": {
                "supported": 0,
                "overclaims": 0,
                "contradicted": 0,
                "not_addressed": 0,
                "uncertain": 0,
            },
            "S4": {"supported": 1.0, "overclaims": 0},
            "S5": SourceDecisionVerdicts(
                supported=1,
                overclaims=0.5,  # type: ignore[arg-type]
            ),
            "S6": {"supported": True, "overclaims": -2, "uncertain": 1},
        },
        active_essay_id="MOD1001-1",
    )
    by_id = {c.source_id: c for c in payload.sources}

    s1 = by_id["S1"].decision_verdicts
    assert isinstance(s1, SourceDecisionVerdicts)
    assert s1.supported == 3
    assert s1.overclaims == 1
    assert s1.total == 4
    assert s1.to_dict() == {
        "supported": 3,
        "overclaims": 1,
        "contradicted": 0,
        "not_addressed": 0,
        "uncertain": 0,
        "total": 4,
    }

    s2 = by_id["S2"].decision_verdicts
    assert isinstance(s2, SourceDecisionVerdicts)
    assert s2.total == 5
    assert s2.contradicted == 1
    assert s2.not_addressed == 1
    assert s2.uncertain == 1

    # Zero-total -> None
    assert by_id["S3"].decision_verdicts is None

    # Float in dict OR instance -> fail closed to None
    assert by_id["S4"].decision_verdicts is None
    assert by_id["S5"].decision_verdicts is None

    # Bool / negative coerced to 0; remaining valid count kept
    s6 = by_id["S6"].decision_verdicts
    assert isinstance(s6, SourceDecisionVerdicts)
    assert s6.supported == 0
    assert s6.overclaims == 0
    assert s6.uncertain == 1
    assert s6.total == 1

    _assert_no_floats(payload.to_dict())


def test_sources_model_has_any_float_depth_limit() -> None:
    from essay_ui.sources_model import _has_any_float

    nested: object = 1
    for _ in range(40):
        nested = [nested]
    assert _has_any_float(nested) is True

    nested_map: object = "ok"
    for _ in range(40):
        nested_map = {"k": nested_map}
    assert _has_any_float(nested_map) is True

    shallow: object = 1
    for _ in range(10):
        shallow = {"k": [shallow]}
    assert _has_any_float(shallow) is False


def test_load_sources_html_os_root_symlink_and_enotdir_fail_closed(tmp_path: Path) -> None:
    import tempfile

    from essay_ui import UI_SOURCES_ENV_VAR, load_sources_html
    from essay_ui.resources import _step_dir_nofollow

    # Real path through /tmp (which is a symlink to private/tmp on macOS and returns ENOTDIR
    # on open(..., O_DIRECTORY | O_NOFOLLOW)).
    if sys.platform != "win32":
        content = "<!doctype html><html><body>Root link ok</body></html>"
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="ew-ui-rootlink-") as td:
            html_path = Path(td) / "sources.html"
            html_path.write_text(content, encoding="utf-8")
            assert load_sources_html(env={UI_SOURCES_ENV_VAR: str(html_path)}) == content

    # A non-symlink regular file that causes ENOTDIR must still fail closed even when named "tmp".
    if hasattr(os, "O_DIRECTORY"):
        fake_root = tmp_path / "fake_root"
        fake_root.mkdir()
        not_a_dir = fake_root / "tmp"
        not_a_dir.write_text("not a directory", encoding="utf-8")
        root_fd = os.open(fake_root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            with pytest.raises(ValueError) as exc_info:
                _step_dir_nofollow(root_fd, "tmp", allow_os_root_link=True)
            assert str(fake_root) not in str(exc_info.value)
        finally:
            os.close(root_fd)

    # A regular file used as an ancestor directory in a full path must also fail closed.
    parent_file = tmp_path / "parent_file"
    parent_file.write_text("not a dir", encoding="utf-8")
    with pytest.raises(ValueError) as path_exc:
        load_sources_html(env={UI_SOURCES_ENV_VAR: str(parent_file / "sources.html")})
    assert str(tmp_path) not in str(path_exc.value)


def test_sources_html_bundle_static_invariants() -> None:
    from essay_ui import MAX_UI_HTML_BYTES

    assert ASSETS_HTML.is_file(), "src/essay_ui/assets/sources.html must be committed"
    raw = ASSETS_HTML.read_bytes()
    assert 0 < len(raw) <= MAX_UI_HTML_BYTES
    html = raw.decode("utf-8", errors="strict")
    # esbuild escapes non-ASCII characters as \uXXXX by default; decode for string checks.
    html_decoded = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16)),
        html,
    )

    # Required MCP App hooks, protocol strings, layout structure, and hardening guards
    for token in (
        "com.google.antigravity/toggle-aux-pane",
        "updateModelContext",
        "essay_ui_sources_state",
        "--color-background-primary",
        "--color-text-primary",
        "BEGIN UNTRUSTED SOURCE DATA",
        "END UNTRUSTED SOURCE DATA",
        "[redacted-fence]",
        r"\p{Cf}",
        "hasOwnProperty",
        "Reference",
        "select-wrap",
        "select-chevron",
        "source-ref-block",
        "essay-header",
        "max-width:1040px",
        "Cited in draft",
    ):
        assert token in html_decoded, f"Missing required token in sources.html: {token}"

    # Plain-English proof checklist tokens must be present in the compiled bundle.
    for token in (
        "usage-pair",
        "usage-backing",
        "Not reviewed yet",
        "From paper",
        "draft_citations",
        "verify-trigger-btn",
        "verify-proof-wrap",
        "proof-panel",
        "proof-panel-card",
        "proof-checklist",
        "data-pinned",
        "decision_ai_audit",
        "Reviewer (AI): no issues on your latest draft",
        "Reviewer (AI): draft changed since last review",
        "Reviewer (AI): not reviewed yet",
        "Reviewer (AI) supported this on your latest draft",
        "Reviewer (AI) found no issues for @",
        "Reviewer (AI) flagged wording to check for @",
        "Draft changed since the last Reviewer (AI) review.",
        "Reviewer (AI): not reviewed yet. Hover or select for details.",
        "Needs fixing",
        "Decision Model",
        "Decision Model:",
        "goes further than the paper supports",
        "with Decision Model",
        "Saved version",
        "Submitted",
        "Ready to export",
        "Supported",
        "aria-expanded",
        "document.documentElement.lang",
        "zh-HK",
        "zh-CN",
        "決策模型",
        "决策模型",
        "引用與文獻",
        "引用与文献",
        "進度與審閱",
        "进度与审阅",
        "寫作表",
        "写作表",
        "哈佛引用格式",
        "資料查核",
        "资料核查",
        "獨立審閱",
        "独立审阅",
        "匯出 Word 檔",
        "导出 Word 文件",
        "目前版本",
        "当前版本",
        "已傳送到對話",
        "已发送到对话",
        "essay_ui_draft_save_section",
        "draft-cite-chip",
    ):
        assert token in html_decoded, f"Missing required token in sources.html: {token}"
    assert re.search(
        r"Reviewer \(AI\): \$\{[A-Za-z_$][A-Za-z0-9_$]*\} wording issue"
        r"\$\{[A-Za-z_$][A-Za-z0-9_$]*===1\?\"\":\"s\"\} to check below",
        html,
    ), "Missing Reviewer (AI) wording-issue attribution template in sources.html"
    for old_copy in (
        "Second AI check",
        "second AI check",
        "Checked against your latest draft.",
        '"Checked against your latest draft"',
        "Decision model:",
        "Decision model ran on this essay",
        "Decision model: ran on an earlier draft",
        "Decision model: ran on this essay",
        "than the paper support`",
        'than the paper support"',
        "Decision AI",
        "PDF checks plus Decision AI",
        "Review passed",
        "Review notes",
        "Supported by your latest check",
        "No issues found for @",
        "Check the wording for @",
        "Your draft changed since the last check.",
        "Not reviewed yet. Hover or select for details.",
    ):
        assert old_copy not in html, (
            f"Old passive/overclaimed phrasing leaked into sources.html: {old_copy}"
        )
    for token in (
        'role="tablist"',
        "tab-sources",
        "tab-progress",
        "tab-writing-sheet",
        "essay_ui_writing_sheet",
        "ws-point",
        "ws-source-link",
        "Save & start drafting",
        "Citations &amp; sources",
        "Progress &amp; review",
        "flow-node",
        "flow-loop-btn",
        "timeline-item-btn",
        "progress-view-bar",
        "live-indicator",
        "attention-item",
        "claim-disclosure",
        "detail-panel",
        "Needs your attention",
        "Claim-by-claim check",
        "Open Word file",
        "reviewer_to_writer",
        "reviewer_to_final",
        'role="tabpanel"',
        "aria-labelledby",
        "filter-row[hidden]{display:none}",
        "data-focus-key",
        "PDF checks plus Decision Model",
        "PDF & citations",
        "Source ranking",
        "Plan check",
        "Claim check",
        "PDF page check",
        "Planned claim:",
        "Local backup used",
        "Papers ranked",
        "check-stage:",
        "Partial match",
        "Goes further than paper",
        "Needs a closer look",
    ):
        assert token in html, f"Missing required Progress & Review token in sources.html: {token}"
    assert html.index('id="tab-progress"') < html.index('id="tab-sources"')
    assert 'aria-labelledby="tab-progress"' in html
    assert 'aria-label="Filter sources by status" hidden' in html

    # Unified shell width across all tabs; legacy wide override classes must be gone.
    style_match = re.search(r"(?is)<style>(.*?)</style>", html)
    assert style_match is not None
    css = style_match.group(1)
    assert re.search(r"\.toolbar-inner\{[^}]*max-width:1040px(?:[;}])", css) is not None, (
        ".toolbar-inner must use max-width:1040px"
    )
    assert re.search(r"\.content\{[^}]*max-width:1040px(?:[;}])", css) is not None, (
        ".content must use max-width:1040px"
    )
    assert re.search(r"\.notice-bar\{[^}]*1004px[);}]", css) is not None, (
        ".notice-bar must use 1004px max width"
    )
    for removed_class in ("toolbar-inner-wide", "content-wide", "notice-bar-wide"):
        assert removed_class not in html_decoded, (
            f"Removed legacy override class still present in sources.html: {removed_class}"
        )
    for jargon in (
        "sealed review",
        "support flags",
        "Essay-level provenance",
        "Local heuristic fallback",
        "Ready to compile",
        "unexpected sources payload",
        "PDF matched",
        "PDF file missing",
        "Double-checked against text & PDF pages",
        "sequence.db",
        "?mode=ro",
        "read-only DB",
        "pending_tx",
        "RevisionTicket",
        "ClaimSupportNote",
        "ManuscriptIR",
    ):
        assert jargon not in html, f"Engineering jargon leaked into sources.html: {jargon}"
    assert not re.search(r"(?<!expected_)ir_sha256", html), (
        "Engineering jargon ir_sha256 leaked outside expected_ir_sha256 wire parameter"
    )
    for word_jargon in ("stdio", "provenance", "actor"):
        assert not re.search(rf"\b{re.escape(word_jargon)}\b", html), (
            f"Technical word leaked into sources.html: {word_jargon}"
        )
    # Check our own UI source files strictly (the bundled @modelcontextprotocol/ext-apps SDK
    # includes its own "[MCP Apps]" console warnings and role schema literal "assistant").
    for ui_src in (
        "index.html",
        "main.ts",
        "progress_views.ts",
        "citation_details.ts",
        "i18n.ts",
        "styles.css",
        "writing_sheet.ts",
        "draft.ts",
    ):
        src_text = (REPO / "ui" / "sources" / "src" / ui_src).read_text(encoding="utf-8")
        for ui_jargon in (
            "sequence.db",
            "?mode=ro",
            "read-only DB",
            "pending_tx",
            "RevisionTicket",
            "ClaimSupportNote",
            "ManuscriptIR",
        ):
            assert ui_jargon not in src_text, (
                f"Engineering jargon leaked into ui/sources/src/{ui_src}: {ui_jargon}"
            )
        assert not re.search(r"(?<!expected_)ir_sha256", src_text), (
            f"Engineering jargon ir_sha256 leaked into ui/sources/src/{ui_src}"
        )
        for ui_word in (
            "MCP",
            "stdio",
            "provenance",
            "actor",
            "assistant",
            "multimodal",
            "heuristic",
        ):
            assert not re.search(rf"\b{re.escape(ui_word)}\b", src_text), (
                f"Technical word leaked into ui/sources/src/{ui_src}: {ui_word}"
            )
        assert '"Rules"' not in src_text and "'Rules'" not in src_text, (
            f"Banned label 'Rules' leaked into ui/sources/src/{ui_src}"
        )
    assert "ref-box" not in html, (
        "Always-visible .ref-box should be replaced by Full citation toggle"
    )
    header_start = html.find('<header class="toolbar">')
    header_end = html.find("</header>")
    assert header_start != -1 and header_end > header_start
    toolbar_html = html[header_start:header_end]
    assert 'id="meta-row"' not in toolbar_html, "Metadata pills must move out of the sticky toolbar"
    assert "<svg" in toolbar_html and 'aria-hidden="true"' in toolbar_html
    assert "pointer-events:none" in html

    # Forbidden generative_ui, external CDN, browser storage, dangerous sinks, and sourcemap patterns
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
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "createContextualFragment",
        "eval(",
        "fetch(",
        "XMLHttpRequest",
        "sendBeacon",
        "window.open",
        "location.href",
        "javascript:",
        "data:text/html",
        "srcdoc",
    ):
        assert forbidden not in html, f"Forbidden token found in sources.html: {forbidden}"

    # Exactly one </style and </script tag, zero CSS url(, and zero HTML comment openers inside <script>
    lower_html = html.lower()
    assert lower_html.count("</style") == 1
    assert lower_html.count("</script") == 1
    style_start = lower_html.find("<style>")
    style_end = lower_html.find("</style>")
    assert style_start != -1 and style_end > style_start
    style_body = lower_html[style_start + len("<style>") : style_end]
    assert "url(" not in style_body
    script_start = lower_html.find("<script>")
    script_end = lower_html.rfind("</script>")
    assert script_start != -1 and script_end > script_start
    script_body = html[script_start + len("<script>") : script_end]
    assert "<!--" not in script_body

    # Zero external script/link/img URLs
    assert not re.search(r"""<(?:script|link|img)[^>]+(?:src|href)\s*=\s*["']https?:""", html, re.I)

    # Every static DOM id in compiled HTML markup must be referenced by JS, CSS, or ARIA/for attrs.
    from html.parser import HTMLParser

    class _StaticDomIdCollector(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.static_ids: list[str] = []
            self.referenced_ids: set[str] = set()

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            del tag
            for name, value in attrs:
                if not value:
                    continue
                if name == "id":
                    self.static_ids.append(value)
                elif name in {
                    "for",
                    "aria-controls",
                    "aria-labelledby",
                    "aria-describedby",
                    "aria-owns",
                }:
                    self.referenced_ids.update(value.split())

    collector = _StaticDomIdCollector()
    collector.feed(html)
    collector.close()
    assert collector.static_ids, "Expected static DOM id attributes in compiled sources.html markup"
    unused_ids = [
        el_id
        for el_id in collector.static_ids
        if not (
            el_id in collector.referenced_ids
            or re.search(rf'getElementById\(\s*["\']{re.escape(el_id)}["\']\s*\)', script_body)
            or re.search(
                rf'querySelector(?:All)?\(\s*["\'][^"\']*#{re.escape(el_id)}(?![A-Za-z0-9_-])',
                script_body,
            )
            or re.search(rf"#{re.escape(el_id)}(?![A-Za-z0-9_-])", css)
        )
    ]
    assert not unused_ids, (
        f"Unused static DOM id(s) in compiled sources.html: {unused_ids}. "
        "Remove unused id attributes from ui/sources/src/index.html (or reference them in "
        "JS/CSS/ARIA/for) and rebuild with (cd ui/sources && npm run typecheck && npm run build)."
    )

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


def test_compiled_sources_html_visual_and_layout_contract() -> None:
    from essay_ui import load_sources_html

    html = load_sources_html(env={})
    style_match = re.search(r"(?is)<style>(.*?)</style>", html)
    assert style_match is not None, "Compiled HTML must inline a <style> block"
    css = style_match.group(1)

    css_without_tokens = re.sub(
        r"""(?::root|\[data-theme=["']?dark["']?\])\{[^}]*\}""",
        "",
        css,
        count=2,
    )
    assert not re.search(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})\b", css_without_tokens), (
        "Opaque hex color found outside :root / [data-theme=dark] token blocks"
    )
    css_without_shadows = re.sub(r"box-shadow:[^;}]*", "", css_without_tokens)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css_without_shadows), (
        "Hardcoded hex color found outside token blocks and translucent shadows"
    )
    assert "url(" not in css.lower()

    prose_match = re.search(r"\.draft-para-prose\{([^}]*)\}", css)
    assert prose_match is not None
    prose_css = prose_match.group(1)
    assert "text-align:justify" in prose_css
    assert "hyphens:auto" in prose_css
    assert "overflow-wrap:anywhere" in prose_css

    drawer_match = re.search(r"(?<![a-zA-Z0-9_-])\.draft-ask-drawer\{([^}]*)\}", css)
    assert drawer_match is not None
    drawer_css = drawer_match.group(1)
    assert "max-height:" in drawer_css
    assert "overflow-y:auto" in drawer_css

    tab_row_match = re.search(r"(?<![a-zA-Z0-9_-])\.tab-row\{([^}]*)\}", css)
    assert tab_row_match is not None
    assert "flex-wrap:nowrap" in tab_row_match.group(1)

    assert ".draft-sent-inline-readonly{" in css
    assert ".draft-sent-btn-readonly{" in css


def test_compiled_sources_html_a11y_and_locale_contract() -> None:
    from essay_ui import load_sources_html

    html = load_sources_html(env={})
    decoded = re.sub(
        r"\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))",
        lambda m: chr(int(m.group(1) or m.group(2), 16)),
        html,
    )

    live_match = re.search(r'<div\b[^>]*\bid="sr-live"[^>]*>', html)
    assert live_match is not None, "Persistent live status region #sr-live is missing"
    live_tag = live_match.group(0)
    assert 'role="status"' in live_tag
    assert 'aria-live="polite"' in live_tag
    assert html.index("</main>") < live_match.start(), "#sr-live must sit outside <main>"

    progress_tab = re.search(r'<button\b[^>]*\bid="tab-progress"[^>]*>', html)
    assert progress_tab is not None and 'tabindex="0"' in progress_tab.group(0)
    for inactive_tab_id in ("tab-sources", "tab-writing-sheet", "tab-draft"):
        tab_match = re.search(rf'<button\b[^>]*\bid="{inactive_tab_id}"[^>]*>', html)
        assert tab_match is not None and 'tabindex="-1"' in tab_match.group(0), (
            f"Inactive tab #{inactive_tab_id} must start with tabindex=-1"
        )

    for copy in (
        "Please confirm in chat to finish updating your writing sheet.",
        "請在對話中確認，以完成更新寫作表。",
        "请在对话中确认，以完成更新写作表。",
        "Ask scope",
        "詢問範圍",
        "询问范围",
        "matching sentence",
        "符合條件的句子",
        "符合条件的句子",
        "約 ",
        "约 ",
        "節",
        "节",
    ):
        assert copy in decoded, f"Missing expected student-facing copy in compiled HTML: {copy}"


def test_compiled_sources_html_module_version_picker_contract() -> None:
    from essay_ui import load_sources_html

    html = load_sources_html(env={})
    decoded = re.sub(
        r"\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))",
        lambda m: chr(int(m.group(1) or m.group(2), 16)),
        html,
    )

    for removed_copy in (
        "Previous version (read-only)",
        "舊版本（唯讀）",
        "旧版本（只读）",
    ):
        assert removed_copy not in decoded, f"Unused label leaked into sources.html: {removed_copy}"

    header_start = html.find('<header class="toolbar">')
    header_end = html.find("</header>")
    assert header_start != -1 and header_end > header_start
    toolbar_html = html[header_start:header_end]

    top_start = toolbar_html.find('<div class="toolbar-top">')
    tab_row_start = toolbar_html.find('<div id="tab-row"')
    assert top_start != -1 and tab_row_start > top_start
    toolbar_top = toolbar_html[top_start:tab_row_start]

    assert "select-wrap-module" in toolbar_top
    assert re.search(
        r'<label\b[^>]*for="project-select"[^>]*class="sr-only"[^>]*>Essay module</label>',
        toolbar_top,
    )
    assert re.search(
        r'<select\b[^>]*id="project-select"[^>]*aria-label="Essay module"',
        toolbar_top,
    )

    version_wrap = re.search(r'<div\b[^>]*id="version-picker-wrap"[^>]*>', toolbar_top)
    assert version_wrap is not None, "Missing #version-picker-wrap inside .toolbar-top"
    wrap_tag = version_wrap.group(0)
    assert "version-picker-wrap" in wrap_tag
    assert re.search(r"\bhidden\b", wrap_tag), "#version-picker-wrap must start hidden"

    assert re.search(
        r'<button\b[^>]*id="version-picker-btn"[^>]*aria-haspopup="menu"',
        toolbar_top,
    )
    assert re.search(
        r'<div\b[^>]*id="version-popover"[^>]*role="menu"[^>]*aria-labelledby="version-picker-btn"',
        toolbar_top,
    )
    assert (
        toolbar_top.index('id="project-select"')
        < toolbar_top.index('id="version-picker-wrap"')
        < toolbar_top.index('id="version-picker-btn"')
        < toolbar_top.index('id="version-popover"')
        < toolbar_top.index('id="refresh-btn"')
    )

    style_match = re.search(r"(?is)<style>(.*?)</style>", html)
    assert style_match is not None
    css = style_match.group(1)
    assert ".select-wrap[hidden]{display:none}" in css
    assert ".version-picker-wrap[hidden]{display:none}" in css
    assert ".version-popover[hidden]{display:none}" in css
    mod_match = re.search(r"\.select-wrap-module\{([^}]*)\}", css)
    assert mod_match is not None and "min-width:0" in mod_match.group(1)

    for copy in (
        "Essay module",
        "論文科目",
        "论文科目",
        "Essay version",
        "論文版本",
        "论文版本",
        "Current",
        "目前版本",
        "当前版本",
        "Submitted",
        "已提交",
        "Saved version",
        "已儲存版本",
        "已保存版本",
        "Archived",
        "已封存",
        "已归档",
        "Start new version…",
        "Compare versions…",
        "Sent to chat",
        "已傳送到對話",
        "已发送到对话",
    ):
        assert copy in decoded, f"Missing expected picker copy in compiled HTML: {copy}"


def test_sources_view_preserves_corporate_authors_and_sanitizes_short_citation_override() -> None:
    from essay_ui import build_sources_view

    evidence = {
        "records": [
            {
                "source_id": "S1",
                "title": "Urban Heat Mitigation",
                "authors": ["Smith, Alice", "Jones, Bob"],
                "year": "2024",
                "locator": "local/s1.pdf",
            },
            {
                "source_id": "S2",
                "title": "Transit Density and Emissions",
                "authors": ["Priya Patel"],
                "year": "2023",
                "locator": "local/s2.pdf",
            },
            {
                "source_id": "S3",
                "title": "Municipal Climate Guide",
                "authors": ["World Health Organization"],
                "year": "2021",
                "locator": "local/s3.pdf",
            },
            {
                "source_id": "S4",
                "title": "Urban Transport Outlook",
                "authors": ["World Bank"],
                "year": "2023",
                "locator": "local/s4.pdf",
            },
        ]
    }
    payload = build_sources_view(evidence=evidence)
    by_id = {card.source_id: card.short_citation for card in payload.sources}
    assert by_id == {
        "S1": "Smith & Jones (2024)",
        "S2": "Patel (2023)",
        "S3": "World Health Organization (2021)",
        "S4": "World Bank (2023)",
    }

    overridden = build_sources_view(
        evidence=evidence,
        short_citations_by_id={"S3": "WHO\u202e\x07 (2021)"},
    )
    overridden_by_id = {card.source_id: card.short_citation for card in overridden.sources}
    assert overridden_by_id["S3"] == "WHO (2021)"
    assert overridden_by_id["S4"] == "World Bank (2023)"


def test_compiled_sources_html_trash_archived_contract() -> None:
    from essay_ui import load_sources_html

    html = load_sources_html(env={})
    decoded = re.sub(
        r"\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))",
        lambda m: chr(int(m.group(1) or m.group(2), 16)),
        html,
    )

    assert "essay_ui_delete_archived" in decoded
    assert "expected_state_sha256" in decoded
    assert "stale-trash-state" in decoded
    assert "trash-confirm-strip" in decoded
    assert "btn-trash-archived" in decoded
    assert "btn-trash-confirm" in decoded

    style_match = re.search(r"(?is)<style>(.*?)</style>", html)
    assert style_match is not None
    css = style_match.group(1)
    for selector in (
        ".btn-trash-archived{",
        ".trash-confirm-strip{",
        ".btn-trash-confirm{",
    ):
        assert selector in css, f"Missing CSS rule for {selector}"
    assert re.search(r"""\.notice-bar\[data-kind=["']?ok["']?\]\{""", css) is not None

    for copy in (
        "Move to Trash",
        "移至廢紙簍",
        "移至废纸篓",
        "Move archived essay to Trash?",
        "確定將已封存論文移至廢紙簍？",
        "确定将已归档论文移至废纸篓？",
        "This removes the entire archived module folder and moves it to your Trash or Recycle Bin.",
        "此操作會將整個已封存科目資料夾移至廢紙簍或資源回收筒。",
        "此操作会将整个已归档科目文件夹移至废纸篓或回收站。",
        "Only this archived version will move to your Trash or Recycle Bin.",
        "只會將這個已封存版本移至廢紙簍或資源回收筒",
        "只会将这个已归档版本移至废纸篓或回收站",
        "Word copies saved in your Documents folder stay safe and untouched.",
        "已儲存於「文件」資料夾的 Word 副本不會受影響。",
        "已保存于「文档」文件夹中的 Word 副本不会受影响。",
        "Confirm move to Trash",
        "確認移至廢紙簍",
        "确认移至废纸篓",
        "A system confirmation popup will appear on screen.",
        "畫面上會顯示系統確認視窗",
        "屏幕上会显示系统确认窗口",
        "Moved archived essay to Trash.",
        "已將已封存論文移至廢紙簍。",
        "已将已归档论文移至废纸篓。",
        "Canceled. Your archived essay was kept and not moved to Trash.",
        "已取消。已封存論文會保留不變，未移至廢紙簍。",
        "已取消。已归档论文会保留不变，未移至废纸篓。",
        "Could not move this archived essay to Trash.",
        "無法將此已封存論文移至廢紙簍",
        "无法将此已归档论文移至废纸篓",
    ):
        assert copy in decoded, f"Missing expected Trash copy in compiled HTML: {copy}"

    for forbidden in ("deepseek", "cordis", "grok"):
        assert forbidden not in decoded.lower(), f"Host-specific token leaked: {forbidden}"


def test_sources_payload_trash_fields_fail_closed() -> None:
    from essay_ui.sources_model import SourcesViewPayload, build_sources_view

    sha = "a" * 64
    base = build_sources_view(
        evidence={"records": []},
        active_essay_id="URB7010-1",
        read_only=True,
        can_trash_archived=True,
        trash_scope="version",
        trash_state_sha256=sha,
    )
    assert base.can_trash_archived is True
    assert base.trash_scope == "version"
    assert base.trash_state_sha256 == sha

    roundtripped = SourcesViewPayload.from_dict(base.to_dict())
    assert roundtripped.can_trash_archived is True
    assert roundtripped.trash_scope == "version"
    assert roundtripped.trash_state_sha256 == sha

    bad_scope = dict(base.to_dict(), trash_scope="everything")
    parsed_bad_scope = SourcesViewPayload.from_dict(bad_scope)
    assert parsed_bad_scope.can_trash_archived is False
    assert parsed_bad_scope.trash_scope == ""
    assert parsed_bad_scope.trash_state_sha256 == ""

    bad_sha = dict(base.to_dict(), trash_state_sha256="not-a-sha")
    parsed_bad_sha = SourcesViewPayload.from_dict(bad_sha)
    assert parsed_bad_sha.can_trash_archived is False
    assert parsed_bad_sha.trash_scope == ""
    assert parsed_bad_sha.trash_state_sha256 == ""


def test_sources_view_pdf_page_index_map_and_total_pages_sanitization() -> None:
    from essay_ui.sources_model import SourcesViewPayload, build_sources_view

    # Backward-compatible defaults when omitted
    default_payload = build_sources_view(
        evidence=_sample_evidence(),
        active_essay_id="URB7010-1",
    )
    by_default = {card.source_id: card for card in default_payload.sources}
    assert dict(by_default["S1"].pdf_page_index_map) == {}
    assert by_default["S1"].pdf_total_pages is None
    assert default_payload.ai_use_declaration is None

    # Valid mappings + fail-closed checks for missing, retracted, and invalid inputs
    payload = build_sources_view(
        evidence=_sample_evidence(),
        pdf_page_index_maps_by_id={
            "S1": {"214": 3, "215\u202e": 4, "bad_zero": 0, "bad_neg": -2, "too_high": 99},
            "S2": {"45": 2.5},  # type: ignore[dict-item]
            "S3": {"1": 1},  # retracted -> must fail closed
            "S4": {"8": 2},  # marked missing_pdf -> must fail closed
        },
        pdf_total_pages_by_id={
            "S1": 18,
            "S2": True,  # type: ignore[dict-item]
            "S3": 10,
            "S4": 5,
        },
        missing_pdf_ids={"S4"},
        active_essay_id="URB7010-1",
    )
    by_id = {card.source_id: card for card in payload.sources}

    assert dict(by_id["S1"].pdf_page_index_map) == {"214": 3, "215": 4}
    assert by_id["S1"].pdf_total_pages == 18
    assert dict(by_id["S2"].pdf_page_index_map) == {}
    assert by_id["S2"].pdf_total_pages is None
    assert dict(by_id["S3"].pdf_page_index_map) == {}
    assert by_id["S3"].pdf_total_pages is None
    assert dict(by_id["S4"].pdf_page_index_map) == {}
    assert by_id["S4"].pdf_total_pages is None

    serialized = payload.to_dict()
    _assert_no_floats(serialized)
    roundtripped = SourcesViewPayload.from_dict(serialized)
    rt_by_id = {card.source_id: card for card in roundtripped.sources}
    assert dict(rt_by_id["S1"].pdf_page_index_map) == {"214": 3, "215": 4}
    assert rt_by_id["S1"].pdf_total_pages == 18

    # Legacy serialized payload without new keys still parses cleanly
    legacy = dict(serialized)
    legacy.pop("ai_use_declaration", None)
    for src in legacy["sources"]:
        src.pop("pdf_page_index_map", None)
        src.pop("pdf_total_pages", None)
    parsed_legacy = SourcesViewPayload.from_dict(legacy)
    assert parsed_legacy.ai_use_declaration is None
    assert dict(parsed_legacy.sources[0].pdf_page_index_map) == {}
    assert parsed_legacy.sources[0].pdf_total_pages is None


def test_sources_view_ai_use_declaration_sanitization_and_roundtrip() -> None:
    from essay_ui.sources_model import SourcesViewPayload, build_sources_view

    sha_leak = "deadbeef" * 8
    raw_decl: dict[str, Any] = {
        "essay_id": "URB7010-1\u202e",
        "question": (
            f"Evaluate /Users/alice/Documents/brief.pdf and C:\\Users\\bob\\notes.txt {sha_leak} policy."
        ),
        "genre": "essay",
        "body_words": 1050,
        "statement": (
            "I used Essay Writer, a local academic planning and verification assistant, "
            f"while preparing this essay\x07 (1050 words). Path /Users/alice/secret.pdf {sha_leak}"
        ),
        "stages_assisted": ["assignment_planning", "source_verification\u202e"],
        "opened_pdf_count": 4,
        "cited_source_count": 3,
        "checkpoints_approved": ["plan_approved", "final_draft_approved"],
        "student_voice_notes_used": 2,
        "review_passed": True,
        "student_approved": True,
        "unverified_citations_exported": 0,
    }
    payload = build_sources_view(
        evidence={"records": []},
        active_essay_id="URB7010-1",
        ai_use_declaration=raw_decl,
    )
    decl = payload.ai_use_declaration
    assert decl is not None
    assert decl["essay_id"] == "URB7010-1"
    assert "/Users/alice" not in decl["question"]
    assert "C:\\Users\\bob" not in decl["question"]
    assert sha_leak not in decl["question"]
    assert "assistant" in decl["statement"]
    assert "/Users/alice" not in decl["statement"]
    assert sha_leak not in decl["statement"]
    assert "\x07" not in decl["statement"]
    assert "\u202e" not in json.dumps(decl)
    assert decl["body_words"] == 1050
    assert decl["stages_assisted"] == ["assignment_planning", "source_verification"]
    assert decl["unverified_citations_exported"] == 0

    serialized = payload.to_dict()
    _assert_no_floats(serialized)
    roundtripped = SourcesViewPayload.from_dict(serialized)
    assert roundtripped.ai_use_declaration == decl

    # Float in declaration fails closed to None
    bad_float_decl = dict(raw_decl, body_words=1050.5)
    bad_payload = build_sources_view(
        evidence={"records": []},
        active_essay_id="URB7010-1",
        ai_use_declaration=bad_float_decl,
    )
    assert bad_payload.ai_use_declaration is None

    # Empty statement fails closed to None
    empty_stmt_payload = build_sources_view(
        evidence={"records": []},
        active_essay_id="URB7010-1",
        ai_use_declaration=dict(raw_decl, statement="   "),
    )
    assert empty_stmt_payload.ai_use_declaration is None


def test_build_sources_view_localized_fields_and_header_fallbacks() -> None:
    from essay_ui.sources_model import build_sources_view

    contract = {
        "question": "English question",
        "question_localized": "中文問題",
        "title_localized": "中文標題",
        "referencing_style": "apa7",
    }
    evidence = {
        "records": [
            {
                "source_id": "S1",
                "title": "English Paper",
                "translated_title": "中文論文",
                "summary_localized": "中文摘要",
                "authors": ["Chan, T."],
                "year": "2024",
            }
        ]
    }
    claim_graph = {
        "nodes": [
            {
                "claim_id": "C1",
                "section_id": "sec-1",
                "heading_localized": "第一節",
                "claim_text": "English claim",
                "claim_text_localized": "中文論點",
                "rhetorical_move": "claim",
                "evidence_refs": [{"source_id": "S1", "page": "12", "quote_or_fact": "Fact"}],
            }
        ]
    }
    manuscript = {
        "title": "Manuscript Title",
        "sections": [{"section_id": "sec-1", "heading": "Section 1", "paragraphs": []}],
    }
    projects = [
        {
            "essay_id": "LOC1001-1",
            "module": "LOC1001",
            "title": "Project Fallback Title",
            "phase": "EVIDENCE_GRAPH",
            "version_archived": False,
            "status_label": "In progress",
            "read_only": False,
            "version_archived_reason": "compiled",
        }
    ]

    zh_payload = build_sources_view(
        contract=contract,
        evidence=evidence,
        claim_graph=claim_graph,
        manuscript=manuscript,
        projects=projects,
        active_essay_id="LOC1001-1",
        ui_language="zh-HK",
    )
    assert zh_payload.ui_language == "zh-HK"
    assert zh_payload.essay_title == "中文標題"
    assert zh_payload.essay_question == "中文問題"
    assert zh_payload.referencing_style == "apa7"
    assert zh_payload.referencing_style_label == "APA 7th Edition"
    assert zh_payload.projects[0].version_archived_reason == "compiled"
    s1_zh = zh_payload.sources[0]
    assert s1_zh.translated_title == "中文論文"
    assert s1_zh.summary_localized == "中文摘要"
    assert s1_zh.planned_claims[0].section_heading == "第一節"
    assert s1_zh.planned_claims[0].claim_text == "中文論點"

    en_payload = build_sources_view(
        contract=contract,
        evidence=evidence,
        claim_graph=claim_graph,
        manuscript=manuscript,
        projects=projects,
        active_essay_id="LOC1001-1",
        ui_language="en",
    )
    assert en_payload.essay_title == "Manuscript Title"
    assert en_payload.essay_question == "English question"
    s1_en = en_payload.sources[0]
    assert s1_en.translated_title == ""
    assert s1_en.summary_localized == ""
    assert s1_en.planned_claims[0].section_heading == "Section 1"
    assert s1_en.planned_claims[0].claim_text == "English claim"

    # Without manuscript title or localized title, falls back to active project title.
    fallback_payload = build_sources_view(
        projects=projects,
        active_essay_id="LOC1001-1",
        ui_language="en",
    )
    assert fallback_payload.essay_title == "Project Fallback Title"
    assert fallback_payload.referencing_style == "harvard_ctr"
    assert fallback_payload.referencing_style_label == "Harvard (Cite Them Right)"


def test_build_sources_view_retracted_vs_missing_pdf_and_full_from_dict_roundtrip() -> None:
    from types import MappingProxyType

    from essay_ui.sources_model import (
        SourceCitationDiagnostic,
        SourceManualCitation,
        SourcesViewPayload,
        build_sources_view,
    )

    valid_uri_s1 = "file:///Users/student/sources/s1.pdf"
    valid_uri_s2 = "file:///Users/student/sources/s2.pdf"
    valid_uri_s3 = "file:///Users/student/sources/s3.pdf"
    sha = "ab" * 32
    payload = build_sources_view(
        contract={"question": "Q?", "referencing_style": "harvard_au"},
        evidence={
            "records": [
                {
                    "source_id": "S1",
                    "title": "Healthy PDF",
                    "authors": ["Smith, J."],
                    "year": "2023",
                    "doi": "10.1000/s1",
                    "journal": "Journal A",
                    "locator": "s1.pdf",
                    "key_findings": ["Finding 1"],
                    "quotes": ["Quote 1"],
                    "printed_pages": ["10"],
                    "title_casing": "sentence",
                    "source_origin": "crossref",
                },
                {
                    "source_id": "S2",
                    "title": "Retracted PDF",
                    "authors": ["Lee, M."],
                    "year": "2022",
                    "retracted": True,
                },
                {
                    "source_id": "S3",
                    "title": "Missing PDF",
                    "authors": ["Ng, K."],
                    "year": "2021",
                },
            ]
        },
        manuscript={
            "title": "Roundtrip Essay",
            "revision": 4,
            "ir_sha256": sha,
            "sections": [
                {
                    "section_id": "sec-1",
                    "heading": "Body",
                    "paragraphs": [
                        [
                            {
                                "sentence_id": "p1",
                                "text": "Cited claim @S1.",
                                "locked_citations": [{"source_id": "S1", "page": "10"}],
                            }
                        ]
                    ],
                }
            ],
        },
        review_verdict={"ir_sha256": sha, "passed": True, "claim_support_notes": []},
        projects=[
            {
                "essay_id": "RT1001-1",
                "module": "RT1001",
                "title": "Roundtrip Essay",
                "phase": "VERIFY_AND_REVISE",
                "version_archived": True,
                "status_label": "Archived",
                "read_only": True,
                "version_archived_reason": "superseded",
            }
        ],
        formatted_references_by_id={"S1": "Smith, J. (2023) Healthy PDF."},
        pdf_file_uris_by_id={"S1": valid_uri_s1, "S2": valid_uri_s2, "S3": valid_uri_s3},
        missing_pdf_ids={"S3"},
        pdf_page_index_maps_by_id={
            "S1": {"10": 2, "11": 3},
            "S2": {"1": 1},
            "S3": {"5": 1},
        },
        pdf_total_pages_by_id={"S1": 12, "S2": 8, "S3": 6},
        title_casing_advisories_by_id={"S1": ["Check proper noun"]},
        citation_meta_by_id={
            "S1": {
                "citation_style_id": "harvard_au",
                "citation_section_rule_id": "R1",
                "citation_verdict": "ready",
                "source_origin": "crossref",
                "missing_fields": ["issue"],
                "citation_diagnostics": [
                    {
                        "code": "WARN_ISSUE",
                        "severity": "warning",
                        "message": "Issue missing",
                        "location": "ref",
                        "source_id": "S1",
                        "suggestion": "Add issue",
                    }
                ],
                "manual_citation": {
                    "in_text": "(Smith 2023)",
                    "reference_text": "Smith, J 2023, Healthy PDF.",
                },
            }
        },
        active_essay_id="RT1001-1",
        phase="VERIFY_AND_REVISE",
        read_only=True,
        ui_language="zh-CN",
        can_trash_archived=True,
        trash_scope="version",
        trash_state_sha256=sha,
        ai_use_declaration={
            "essay_id": "RT1001-1",
            "statement": "Declared use.",
            "body_words": 500,
        },
    )

    by_id = {card.source_id: card for card in payload.sources}
    assert by_id["S1"].pdf_file_uri == valid_uri_s1
    assert isinstance(by_id["S1"].pdf_page_index_map, MappingProxyType)
    assert dict(by_id["S1"].pdf_page_index_map) == {"10": 2, "11": 3}
    assert by_id["S1"].pdf_total_pages == 12
    # Retracted suppresses page map & total pages while preserving valid pdf_file_uri.
    assert by_id["S2"].retracted is True
    assert by_id["S2"].pdf_file_uri == valid_uri_s2
    assert dict(by_id["S2"].pdf_page_index_map) == {}
    assert by_id["S2"].pdf_total_pages is None
    # Missing PDF suppresses pdf_file_uri, page map, and total pages.
    assert by_id["S3"].missing_pdf is True
    assert by_id["S3"].pdf_file_uri is None
    assert dict(by_id["S3"].pdf_page_index_map) == {}
    assert by_id["S3"].pdf_total_pages is None

    serialized = payload.to_dict()
    _assert_no_floats(serialized)
    rt = SourcesViewPayload.from_dict(serialized)
    assert rt.schema_version == payload.schema_version
    assert rt.active_essay_id == "RT1001-1"
    assert rt.essay_title == "Roundtrip Essay"
    assert rt.essay_question == "Q?"
    assert rt.phase == "VERIFY_AND_REVISE"
    assert rt.referencing_style == "harvard_au"
    assert rt.referencing_style_label == "Harvard (Australian / UNSW)"
    assert rt.read_only is True
    assert rt.review_passed is True
    assert rt.review_is_current is True
    assert rt.manuscript_revision == 4
    assert rt.manuscript_sha_short == "abababab"
    assert rt.review_sha_short == "abababab"
    assert rt.ui_language == "zh-CN"
    assert rt.can_trash_archived is True
    assert rt.trash_scope == "version"
    assert rt.trash_state_sha256 == sha
    assert rt.counts == payload.counts
    assert rt.projects == payload.projects
    assert rt.ai_use_declaration == payload.ai_use_declaration

    rt_by_id = {card.source_id: card for card in rt.sources}
    assert isinstance(rt_by_id["S1"].pdf_page_index_map, MappingProxyType)
    assert dict(rt_by_id["S1"].pdf_page_index_map) == {"10": 2, "11": 3}
    assert rt_by_id["S1"].pdf_total_pages == 12
    assert rt_by_id["S1"].title_casing == "sentence"
    assert rt_by_id["S1"].title_casing_advisories == ("Check proper noun",)
    assert rt_by_id["S1"].citation_style_id == "harvard_au"
    assert rt_by_id["S1"].citation_section_rule_id == "R1"
    assert rt_by_id["S1"].citation_verdict == "ready"
    assert rt_by_id["S1"].source_origin == "crossref"
    assert rt_by_id["S1"].missing_fields == ("issue",)
    assert rt_by_id["S1"].citation_diagnostics == (
        SourceCitationDiagnostic(
            code="WARN_ISSUE",
            severity="warning",
            message="Issue missing",
            location="ref",
            source_id="S1",
            suggestion="Add issue",
        ),
    )
    assert rt_by_id["S1"].manual_citation == SourceManualCitation(
        in_text="(Smith 2023)",
        reference_text="Smith, J 2023, Healthy PDF.",
    )
    assert dict(rt_by_id["S2"].pdf_page_index_map) == {}
    assert rt_by_id["S2"].pdf_total_pages is None
    assert rt_by_id["S3"].pdf_file_uri is None
    assert dict(rt_by_id["S3"].pdf_page_index_map) == {}


def test_build_sources_view_visual_and_sentence_marker_dedup_usage() -> None:
    from essay_ui.sources_model import build_sources_view

    payload = build_sources_view(
        evidence={
            "records": [
                {"source_id": "S1", "title": "First", "authors": ["A"], "year": "2024"},
                {"source_id": "S2", "title": "Second", "authors": ["B"], "year": "2024"},
            ]
        },
        manuscript={
            "title": "Visual Usage",
            "sections": [
                {
                    "section_id": "sec-1",
                    "heading": "Analysis",
                    "paragraphs": [
                        [
                            {
                                "sentence_id": "s1",
                                "text": "Both @S1 and @S2 appear here.",
                                "locked_citations": [
                                    {"source_id": "S1", "page": "4"},
                                    {"source_id": "S1", "page": "4"},
                                ],
                            }
                        ]
                    ],
                    "visuals": [
                        {
                            "visual_id": "fig-1",
                            "label": "Figure 1",
                            "caption": "Chart comparing @S1 and @S2.",
                            "source_note": "Adapted from @S2.",
                            "label_citations": [{"source_id": "S1", "page": "9"}],
                        }
                    ],
                }
            ],
        },
        active_essay_id="VIS1001-1",
    )
    by_id = {c.source_id: c for c in payload.sources}

    # S1: locked in sentence (2 anchors -> count 2, marker skipped) + locked in visual (count 1, marker skipped) = 3
    assert len(by_id["S1"].draft_sections) == 1
    assert by_id["S1"].draft_sections[0].citation_count == 3
    assert by_id["S1"].draft_sections[0].pages == ("4", "9")
    assert [(c.kind, c.sentence_id, c.page) for c in by_id["S1"].draft_citations] == [
        ("sentence", "s1", "4"),
        ("visual", "fig-1", "9"),
    ]

    # S2: marker in sentence (1) + two markers in visual caption/source_note (2) = 3
    assert len(by_id["S2"].draft_sections) == 1
    assert by_id["S2"].draft_sections[0].citation_count == 3
    assert by_id["S2"].draft_sections[0].pages == ()
    assert [(c.kind, c.sentence_id, c.text) for c in by_id["S2"].draft_citations] == [
        ("sentence", "s1", "Both @S1 and @S2 appear here."),
        ("visual", "fig-1", "Chart comparing @S1 and @S2."),
    ]


def test_sources_view_pdf_page_map_dedup_lru_cache_invalidation_and_size_cap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from helpers import make_standard_pdf, setup_workspace

    from essay_writer.domain.ir import (
        AssignmentContract,
        CoverSpec,
        EvidenceCatalog,
        EvidenceRecord,
        RubricRow,
        WordBand,
    )
    from essay_writer.engine import evidence_verify
    from essay_writer.engine.ui_sources import load_sources_view_state
    from essay_writer.store.sequence_db import SequenceStore
    from essay_writer.workspace.fingerprint import file_sha256
    from essay_writer.workspace.paths import sequence_dir

    setup_workspace(tmp_path, monkeypatch)
    essay_id = "CAC9001-1"
    seq_folder = sequence_dir("CAC9001", 1)
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    pdf_v1 = make_standard_pdf(
        [
            [
                "Journal of Urban Transport",
                "This content downloaded from 198.51.100.1 on Mon, 01 Jan 2024",
                "All use subject to https://about.jstor.org/terms",
            ],
            ["214", "First page of transit pricing evidence."],
            ["215", "Second page of transit pricing evidence."],
        ]
    )
    pdf_path = sources_dir / "shared.pdf"
    pdf_path.write_bytes(pdf_v1)
    sha_v1 = file_sha256(pdf_path)

    store = SequenceStore(essay_id)
    store.initialize()
    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Evaluate urban transit policy.",
            referencing_style="apa7",
            word_band=WordBand(min_words=800, target_words=1000, max_words=1200),
            cover_spec=CoverSpec(required_fields=("module_code",), optional_fields=()),
            required_headings=("Introduction", "Conclusion"),
            rubric_criteria=(
                RubricRow(
                    criterion="Evidence",
                    weight_percent=50.0,
                    top_band_description="Grounded in verified sources.",
                ),
            ),
            gather_floor=1,
        )
    )
    # S1 and S2 reference the exact same verified PDF; S3 references it with a tampered hash.
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Shared Paper Copy A",
                    authors=("Smith, Alice",),
                    year="2024",
                    locator="sources/shared.pdf",
                    file_sha256=sha_v1,
                    printed_pages=("214", "215"),
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Shared Paper Copy B",
                    authors=("Smith, Alice",),
                    year="2024",
                    locator="sources/shared.pdf",
                    file_sha256=sha_v1,
                    printed_pages=("214", "215"),
                ),
                EvidenceRecord(
                    source_id="S3",
                    title="Shared Paper Wrong Hash",
                    authors=("Smith, Alice",),
                    year="2024",
                    locator="sources/shared.pdf",
                    file_sha256="0" * 64,
                    printed_pages=("214",),
                ),
            )
        )
    )

    real_extract = evidence_verify.extract_printed_page_index_map_and_total
    calls: list[Path] = []

    def _counting_extract(
        path: Path, *, essay_id: str | None = None
    ) -> tuple[dict[str, tuple[int, int]], int]:
        calls.append(Path(path))
        return real_extract(path, essay_id=essay_id)

    monkeypatch.setattr(
        evidence_verify, "extract_printed_page_index_map_and_total", _counting_extract
    )

    entries_before = {p.relative_to(seq_folder).as_posix() for p in seq_folder.rglob("*")}

    # First call: duplicate S1/S2 locators deduplicated -> exactly 1 PDF extraction.
    state1 = load_sources_view_state(essay_id=essay_id)
    assert len(calls) == 1
    by_sid1 = {c.source_id: c for c in state1.payload.sources}
    assert dict(by_sid1["S1"].pdf_page_index_map) == {"214": 2, "215": 3}
    assert by_sid1["S1"].pdf_total_pages == 3
    assert dict(by_sid1["S2"].pdf_page_index_map) == {"214": 2, "215": 3}
    assert by_sid1["S2"].pdf_total_pages == 3
    assert dict(by_sid1["S3"].pdf_page_index_map) == {}
    assert by_sid1["S3"].pdf_total_pages is None

    # Second poll on unchanged PDF: hits process-local LRU cache -> still 1 extraction total.
    state2 = load_sources_view_state(essay_id=essay_id)
    assert len(calls) == 1
    by_sid2 = {c.source_id: c for c in state2.payload.sources}
    assert dict(by_sid2["S1"].pdf_page_index_map) == {"214": 2, "215": 3}
    assert by_sid2["S1"].pdf_total_pages == 3
    assert {p.relative_to(seq_folder).as_posix() for p in seq_folder.rglob("*")} == entries_before

    # Modifying PDF invalidates cache and reflects updated page map and total pages.
    pdf_v2 = make_standard_pdf(
        [
            [
                "Journal of Urban Transport",
                "This content downloaded from 198.51.100.1 on Mon, 01 Jan 2024",
                "All use subject to https://about.jstor.org/terms",
            ],
            ["214", "First page of transit pricing evidence."],
            ["215", "Second page of transit pricing evidence."],
            ["216", "Third page added in revised PDF."],
        ]
    )
    pdf_path.write_bytes(pdf_v2)
    sha_v2 = file_sha256(pdf_path)
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Shared Paper Copy A",
                    authors=("Smith, Alice",),
                    year="2024",
                    locator="sources/shared.pdf",
                    file_sha256=sha_v2,
                    printed_pages=("214", "215", "216"),
                ),
            )
        )
    )
    state3 = load_sources_view_state(essay_id=essay_id)
    assert len(calls) == 2
    by_sid3 = {c.source_id: c for c in state3.payload.sources}
    assert dict(by_sid3["S1"].pdf_page_index_map) == {"214": 2, "215": 3, "216": 4}
    assert by_sid3["S1"].pdf_total_pages == 4

    # Oversized PDF exceeding MAX_PAGE_IMAGE_PDF_BYTES fails closed without parsing.
    monkeypatch.setattr(evidence_verify, "MAX_PAGE_IMAGE_PDF_BYTES", 64)
    state_over = load_sources_view_state(essay_id=essay_id)
    assert len(calls) == 2
    by_over = {c.source_id: c for c in state_over.payload.sources}
    assert dict(by_over["S1"].pdf_page_index_map) == {}
    assert by_over["S1"].pdf_total_pages is None


def test_compiled_sources_html_popover_disclosure_locale_stepper_and_loop_contrast(
    tmp_path: Path,
) -> None:
    import shutil
    import subprocess

    from essay_ui import load_sources_html

    html = load_sources_html(env={})
    decoded = re.sub(
        r"\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))",
        lambda m: chr(int(m.group(1) or m.group(2), 16)),
        html,
    )
    style_match = re.search(r"(?is)<style>(.*?)</style>", html)
    assert style_match is not None
    css = style_match.group(1)

    # Item 1: Proof popover CSS dismissal override rules.
    assert ".verify-proof-wrap" in decoded
    assert "data-dismissed" in decoded
    assert ":hover" in decoded
    assert ":focus-within" in decoded

    # Item 5a: Localized Hide copy present in compiled bundle.
    for copy in (
        "Hide ${",
        "隱藏 ",
        "隐藏 ",
        "checked plan claim",
        "checked draft claim",
        "checked PDF page claim",
    ):
        assert copy in decoded, f"Missing disclosure toggle copy in sources.html: {copy}"

    assert ".flow-stage{" in css
    assert ".flow-node{" in css
    assert ".timeline-list{" in css
    assert ".step-dot{" in css
    assert ".step-dot-warn{" in css
    assert (
        "@media (prefers-reduced-motion: no-preference)" in css
        or "prefers-reduced-motion:no-preference" in css
    )
    assert re.search(r"@media\s*\(min-width:\s*720px\)", css) is not None
    assert re.search(r"@media\s*\(min-width:\s*900px\)", css) is not None
    assert "grid-template-columns:320px minmax(0,1fr)" in css
    assert ".attention-item{" in css
    assert "border-left:2px solid var(--ui-flag)" in css

    # Behavioral verification against the compiled <script> inside sources.html.
    node_bin = shutil.which("node")
    if node_bin is None:
        return
    script_match = re.search(r"(?is)<script>(.*?)</script>", html)
    assert script_match is not None
    bundle_js = tmp_path / "sources_bundle.js"
    bundle_js.write_text(script_match.group(1), encoding="utf-8")

    harness = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const scriptSrc = fs.readFileSync(process.argv[1], "utf8");
class NodeBase {
  constructor(tag, text = "") {
    this.nodeType = tag === "#text" ? 3 : 1;
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.id = "";
    this._text = text;
    this.children = [];
    this.parentNode = null;
    this.attrs = new Map();
    this.dataset = {};
    this.listeners = new Map();
    this.style = { colorScheme: "", setProperty() {}, removeProperty() {} };
    this.hidden = false;
    this.disabled = false;
    this.tabIndex = 0;
    this.type = "";
    this.value = "";
    this.title = "";
    this.open = false;
    this.rows = 0;
    this.placeholder = "";
    this.selected = false;
    this.checked = false;
    this._hovered = false;
    this.scrollWidth = 0;
    this.clientWidth = 460;
    this.offsetWidth = 100;
    this.offsetHeight = 40;
    this.scrollHeight = 40;
    this.classList = {
      add: (...cs) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); for (const c of cs) if (c) s.add(c); this.className = [...s].join(" "); },
      remove: (...cs) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); for (const c of cs) s.delete(c); this.className = [...s].join(" "); },
      toggle: (c, force) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); const has = force !== undefined ? !!force : !s.has(c); if (has) s.add(c); else s.delete(c); this.className = [...s].join(" "); return has; },
      contains: (c) => this.className.split(/\s+/).filter(Boolean).includes(c),
    };
  }
  get childNodes() { return this.children; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this._text = String(v ?? ""); this.children = []; }
  get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
  get nextSibling() {
    if (!this.parentNode) return null;
    const idx = this.parentNode.children.indexOf(this);
    return idx >= 0 && idx + 1 < this.parentNode.children.length ? this.parentNode.children[idx + 1] : null;
  }
  appendChild(child) { child.parentNode = this; this.children.push(child); return child; }
  remove() { if (this.parentNode) { const i = this.parentNode.children.indexOf(this); if (i >= 0) this.parentNode.children.splice(i, 1); this.parentNode = null; } }
  setAttribute(k, v) { this.attrs.set(k, String(v)); if (k === "id") this.id = String(v); if (k === "class") this.className = String(v); if (k.startsWith("data-")) { this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(v); } }
  removeAttribute(k) { this.attrs.delete(k); if (k === "id") this.id = ""; if (k === "class") this.className = ""; if (k.startsWith("data-")) { delete this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())]; } }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  hasAttribute(k) { return this.attrs.has(k); }
  contains(n) { return n === this || this.children.some((c) => c.contains(n)); }
  addEventListener(t, fn) { if (!this.listeners.has(t)) this.listeners.set(t, []); this.listeners.get(t).push(fn); }
  removeEventListener() {}
  dispatch(t, ev = {}) {
    const event = { type: t, target: this, currentTarget: this, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() {}, ...ev };
    let cur = this;
    while (cur) { event.currentTarget = cur; for (const fn of (cur.listeners.get(t) || []).slice()) fn(event); cur = cur.parentNode; }
    return event;
  }
  focus() { doc.activeElement = this; }
  click() { this.dispatch("click"); }
  scrollIntoView() {}
  getBoundingClientRect() { return { top: 0, bottom: 20, left: 0, right: 100, width: 100, height: 20 }; }
  matches(sel) {
    if (sel === ":hover") return this._hovered;
    if (sel === ":focus-within") return this.contains(doc.activeElement);
    const parts = sel.match(/#[a-zA-Z0-9_-]+|\[[^\]]+\]|\.[a-zA-Z0-9_-]+|^[a-zA-Z0-9]+/g);
    if (!parts || parts.length === 0) return false;
    for (const part of parts) {
      if (part.startsWith("#")) { if (this.id !== part.slice(1)) return false; }
      else if (part.startsWith(".")) { if (!this.classList.contains(part.slice(1))) return false; }
      else if (part.startsWith("[")) {
        const m = part.match(/^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]$/);
        if (!m) return false;
        const val = m[1].startsWith("data-") ? this.dataset[m[1].slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] : this.getAttribute(m[1]);
        if (m[2] !== undefined ? val !== m[2] : (val === undefined || val === null)) return false;
      } else { if (this.tagName !== part.toUpperCase()) return false; }
    }
    return true;
  }
  closest(sel) { let c = this; while (c) { if (c.nodeType === 1 && c.matches(sel)) return c; c = c.parentNode; } return null; }
  querySelectorAll(sel) { const o = []; const w = (n) => { for (const c of n.children) { if (c.nodeType === 1 && c.matches(sel)) o.push(c); w(c); } }; w(this); return o; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
const byId = new Map();
const makeEl = (id, tag) => { const n = new NodeBase(tag); n.id = id; byId.set(id, n); return n; };
const rootEl = new NodeBase("html"); rootEl.lang = "en";
const bodyEl = new NodeBase("body"); rootEl.appendChild(bodyEl);
const labelProject = new NodeBase("label");
const projectSelect = makeEl("project-select", "select");
const versionPickerWrap = makeEl("version-picker-wrap", "div"); versionPickerWrap.hidden = true;
const versionPickerBtn = makeEl("version-picker-btn", "button");
const versionPopover = makeEl("version-popover", "div"); versionPopover.hidden = true;
versionPickerWrap.appendChild(versionPickerBtn);
versionPickerWrap.appendChild(versionPopover);
const refreshBtn = makeEl("refresh-btn", "button");
const tabRow = makeEl("tab-row", "div");
const makeTab = (id) => {
  const b = makeEl(id, "button");
  const s = new NodeBase("span"); s.className = "tab-label-short";
  const f = new NodeBase("span"); f.className = "tab-label-full";
  b.appendChild(s); b.appendChild(f);
  return b;
};
const tabProgress = makeTab("tab-progress");
const tabSources = makeTab("tab-sources");
const tabWritingSheet = makeTab("tab-writing-sheet");
const tabDraft = makeTab("tab-draft");
const filterRow = makeEl("filter-row", "nav");
const readonlyStrip = makeEl("readonly-strip", "div"); readonlyStrip.hidden = true;
const noticeBar = makeEl("notice-bar", "div"); noticeBar.hidden = true;
const toastEl = makeEl("toast", "div"); toastEl.hidden = true;
const content = makeEl("content", "main");
const srLive = makeEl("sr-live", "div");
for (const n of [labelProject, projectSelect, versionPickerWrap, refreshBtn, tabRow, tabProgress, tabSources, tabWritingSheet, tabDraft, filterRow, readonlyStrip, noticeBar, toastEl, content, srLive]) bodyEl.appendChild(n);
const docListeners = new Map();
const doc = {
  documentElement: rootEl, body: bodyEl, title: "", activeElement: bodyEl,
  createElement: (t) => new NodeBase(t), createElementNS: (_ns, t) => new NodeBase(t), createTextNode: (t) => new NodeBase("#text", t),
  getElementById: (id) => byId.get(id) || null,
  querySelector: (s) => s === 'label[for="project-select"]' ? labelProject : rootEl.querySelector(s),
  querySelectorAll: (s) => rootEl.querySelectorAll(s),
  addEventListener: (t, fn) => { if (!docListeners.has(t)) docListeners.set(t, []); docListeners.get(t).push(fn); },
  removeEventListener: () => {},
  dispatch: (t, ev = {}) => { const e = { type: t, target: doc.activeElement, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() {}, ...ev }; for (const fn of (docListeners.get(t) || []).slice()) fn(e); return e; },
};
const winListeners = new Map();
const toolCalls = [];
const sandboxErrors = [];
let toolHandler = () => ({ isError: true, content: [] });
const win = {
  document: doc, innerWidth: 460, innerHeight: 800, setTimeout, clearTimeout,
  matchMedia: () => ({ matches: false }),
  requestAnimationFrame: (cb) => setTimeout(cb, 0),
  cancelAnimationFrame: clearTimeout,
  scrollBy() {},
  addEventListener: (t, fn) => { if (!winListeners.has(t)) winListeners.set(t, []); winListeners.get(t).push(fn); },
  removeEventListener: () => {},
  parent: null,
  Node: NodeBase, HTMLElement: NodeBase, HTMLInputElement: NodeBase, HTMLTextAreaElement: NodeBase, HTMLButtonElement: NodeBase, HTMLSelectElement: NodeBase,
};
const deliverMessage = (data) => { for (const fn of (winListeners.get("message") || []).slice()) fn({ data, source: hostWin }); };
const hostWin = {
  postMessage: (msg) => {
    if (msg && msg.method === "ui/initialize") {
      setImmediate(() => deliverMessage({
        jsonrpc: "2.0", id: msg.id,
        result: { protocolVersion: msg.params.protocolVersion, hostInfo: { name: "test-host", version: "1.0" }, hostCapabilities: {}, hostContext: { locale: "zh-HK", theme: "dark" } },
      }));
    } else if (msg && msg.method === "tools/call") {
      toolCalls.push(msg.params.name);
      const resp = toolHandler(msg.params.name, msg.params.arguments);
      setImmediate(() => deliverMessage({ jsonrpc: "2.0", id: msg.id, result: resp }));
    }
  },
};
win.parent = hostWin;
const sandbox = {
  window: win, document: doc, navigator: {}, Node: NodeBase, HTMLElement: NodeBase, HTMLInputElement: NodeBase, HTMLTextAreaElement: NodeBase, HTMLButtonElement: NodeBase, HTMLSelectElement: NodeBase, InputEvent: class InputEvent {},
  console: { log() {}, warn() {}, error(...args) { sandboxErrors.push(args.map((a) => String(a)).join(" ")); }, debug() {} },
  setTimeout, clearTimeout,
  requestAnimationFrame: win.requestAnimationFrame,
  cancelAnimationFrame: win.cancelAnimationFrame,
  URL, AbortController, AbortSignal, Object, Array, Map, Set, Promise, RegExp, JSON, Math, Date, Number, String, Boolean, Error, TypeError, Symbol, WeakMap, WeakSet, parseInt, parseFloat, isNaN, isFinite, encodeURIComponent, decodeURIComponent, queueMicrotask,
  ResizeObserver: class { observe() {} disconnect() {} },
};
const waitFor = async (predicate, label, timeoutMs = 15000) => {
  if (predicate()) return;
  await new Promise((r) => setImmediate(r));
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  if (predicate()) return;
  const buttons = content.querySelectorAll("button").map((b) => b.textContent);
  assert.fail(
    `Timed out after ${timeoutMs}ms waiting for: ${label} (lang=${rootEl.lang}, notice=${JSON.stringify(noticeBar.textContent)}, buttons=${JSON.stringify(buttons)}, toolCalls=${JSON.stringify(toolCalls)}, sandboxErrors=${JSON.stringify(sandboxErrors)})`,
  );
};
(async () => {
  // Item 6: Pre-hydration locale from ui/initialize (zh-HK).
  vm.runInNewContext(scriptSrc, sandbox);
  await waitFor(
    () => rootEl.lang === "zh-HK" && tabProgress.querySelector(".tab-label-full").textContent === "進度與審閱" && !noticeBar.hidden,
    "zh-HK pre-hydration locale and noticeBar visible after failed initial fetch",
  );
  assert.equal(rootEl.lang, "zh-HK");
  assert.equal(tabProgress.querySelector(".tab-label-full").textContent, "進度與審閱");
  assert.equal(noticeBar.hidden, false);

  // Item 6: Pre-hydration host-context-changed locale (zh-CN).
  deliverMessage({ jsonrpc: "2.0", method: "ui/notifications/host-context-changed", params: { locale: "zh-CN" } });
  await waitFor(
    () => rootEl.lang === "zh-CN" && tabProgress.querySelector(".tab-label-full").textContent === "进度与审阅",
    "zh-CN pre-hydration locale from host-context-changed",
  );
  assert.equal(rootEl.lang, "zh-CN");
  assert.equal(tabProgress.querySelector(".tab-label-full").textContent, "进度与审阅");

  // Item 3: switchTab clears tab-scoped notice-bar.
  tabSources.click();
  await waitFor(
    () => noticeBar.hidden && noticeBar.textContent === "",
    "noticeBar cleared on tab switch",
  );
  assert.equal(noticeBar.hidden, true);
  assert.equal(noticeBar.textContent, "");

  toolHandler = (name) => {
    if (name === "essay_ui_writing_sheet") {
      return {
        isError: false,
        content: [],
        structuredContent: {
          schema_version: 1, ui_language: "en", active_essay_id: "URB7010-1", essay_title: "Urban Policy",
          phase: "MICRO_SHEET_AND_DRAFTING", read_only: false, plan_approved: true, can_edit: true,
          writing_sheet_status: "pending", target_words: 1000,
          points: [{ section_id: "sec-1", heading: "Intro", target_words: 200, goal: "Frame.", sources: [], note_text: "", word_count: 0 }],
        },
      };
    }
    return { isError: false, content: [], structuredContent: {} };
  };
  deliverMessage({
    jsonrpc: "2.0", method: "ui/notifications/tool-result",
    params: {
      structuredContent: {
        schema_version: 1, ui_language: "en", active_essay_id: "URB7010-1", essay_title: "Urban Policy",
        phase: "MICRO_SHEET_AND_DRAFTING",
        projects: [{ essay_id: "URB7010-1", module: "URB7010", title: "Urban Policy", phase: "MICRO_SHEET_AND_DRAFTING", version_archived: false, status_label: "Current", read_only: false }],
        counts: { total: 1, cited: 1, planned: 0, unused: 0, retracted: 0, missing_pdf: 0 },
        sources: [{
          source_id: "S1", status: "cited", retracted: false, missing_pdf: false,
          title: "Urban Heat", short_citation: "Smith (2020)",
          draft_citations: [{ section_id: "sec-1", section_heading: "Intro", text: "Claim.", kind: "sentence" }],
          verification_status: "review_flagged",
          review_notes: [{ section_id: "sec-1", severity: "advisory", essay_claim: "Claim." }],
        }],
        activity: {
          schema_version: 1, ui_language: "en",
          roles: [{ role_id: "fact_check", label: "Fact Check", status_label: "Issues found", tone: "warn", step_count: 1 }],
          flow_edges: [], events: [],
          readiness: { is_ready: false, headline: "Draft in progress", status_label: "Drafting", tone: "neutral", deliverables: [] },
          decision_checks: {
            claim_check: {
              stage_id: "claim_check", checked_count: 1, issue_count: 1,
              pills: [{ label: "Goes further than paper", count: 1, tone: "warn" }],
              items: [{ status_label: "Goes further than paper", tone: "warn", source_label: "Smith (2020)", claim_text: "Claim.", source_quote: "Quote." }],
            },
          },
        },
      },
    },
  });
  await waitFor(
    () => rootEl.lang === "en" && content.querySelector(".verify-proof-wrap") !== null,
    "hydrated English sources view with verify-proof-wrap",
  );
  assert.equal(rootEl.lang, "en");

  // Item 1: Hovered proof popover Escape dismissal with focus on body.
  const verifyWrap = content.querySelector(".verify-proof-wrap");
  const verifyBtn = verifyWrap.querySelector(".verify-trigger-btn");
  verifyWrap._hovered = true;
  verifyWrap.dispatch("mouseenter");
  assert.equal(verifyBtn.getAttribute("aria-expanded"), "true");
  doc.activeElement = bodyEl;
  doc.dispatch("keydown", { key: "Escape" });
  assert.equal(verifyWrap.dataset.dismissed, "true");
  assert.equal(verifyBtn.getAttribute("aria-expanded"), "false");
  verifyWrap._hovered = false;
  verifyWrap.dispatch("mouseleave");
  assert.equal(verifyWrap.dataset.dismissed, undefined);

  // Item 5a: Decision check disclosure toggles Show / Hide summary text with no aria-expanded.
  tabProgress.click();
  await waitFor(
    () => content.querySelector('[data-node-id="fact_check"]') !== null,
    "fact_check node rendered on Progress tab",
  );
  content.querySelector('[data-node-id="fact_check"]').click();
  await waitFor(
    () => content.querySelector("details") !== null,
    "decision check details rendered for fact_check",
  );
  const details = content.querySelector("details");
  const summary = details.querySelector("summary");
  assert.equal(details.open, true);
  assert.equal(summary.textContent, "Hide 1 checked draft claim");
  assert.equal(summary.getAttribute("aria-expanded"), null);
  details.open = false;
  details.dispatch("toggle");
  assert.equal(summary.textContent, "Show 1 checked draft claim");

  // Item 2 & Item 4: Global Save notes label, Skip confirm strip, Escape focus restore, tab reset.
  tabWritingSheet.click();
  await waitFor(
    () => content.querySelectorAll("button").some((b) => b.textContent === "Save notes"),
    "Writing Sheet Save notes button rendered",
  );
  const allBtns = content.querySelectorAll("button");
  assert.ok(allBtns.some((b) => b.textContent === "Save notes"));
  allBtns.find((b) => b.dataset.focusKey === "ws-skip-btn").click();
  await waitFor(
    () => content.querySelector("#ws-skip-confirm") !== null,
    "ws-skip-confirm strip opened",
  );
  assert.ok(content.querySelector("#ws-skip-confirm"));
  doc.dispatch("keydown", { key: "Escape" });
  await waitFor(
    () => content.querySelector("#ws-skip-confirm") === null && doc.activeElement.dataset.focusKey === "ws-skip-btn",
    "ws-skip-confirm closed on Escape and focus restored to ws-skip-btn",
  );
  assert.equal(content.querySelector("#ws-skip-confirm"), null);
  assert.equal(doc.activeElement.dataset.focusKey, "ws-skip-btn");
  content.querySelectorAll("button").find((b) => b.dataset.focusKey === "ws-skip-btn").click();
  await waitFor(
    () => content.querySelector("#ws-skip-confirm") !== null,
    "ws-skip-confirm strip reopened",
  );
  assert.ok(content.querySelector("#ws-skip-confirm"));
  tabSources.click();
  await waitFor(
    () => content.querySelector(".verify-proof-wrap") !== null,
    "switched to Sources tab",
  );
  tabWritingSheet.click();
  await waitFor(
    () => content.querySelectorAll("button").some((b) => b.dataset.focusKey === "ws-skip-btn"),
    "returned to Writing Sheet tab",
  );
  assert.equal(content.querySelector("#ws-skip-confirm"), null);

  // Clicking Save with empty notes while #ws-skip-confirm is open closes the strip immediately
  // and syncs Skip's aria-expanded to "false" alongside the empty-notes warning notice.
  const wsSkipBtn = content.querySelectorAll("button").find((b) => b.dataset.focusKey === "ws-skip-btn");
  wsSkipBtn.click();
  await waitFor(
    () => content.querySelector("#ws-skip-confirm") !== null,
    "ws-skip-confirm strip opened before empty Save",
  );
  assert.equal(
    content.querySelectorAll("button").find((b) => b.dataset.focusKey === "ws-skip-btn").getAttribute("aria-expanded"),
    "true",
  );
  content.querySelectorAll("button").find((b) => b.textContent === "Save notes" || b.textContent === "Save & start drafting").click();
  await waitFor(
    () => content.querySelector("#ws-skip-confirm") === null && !noticeBar.hidden,
    "ws-skip-confirm closed and warning notice shown on empty Save",
  );
  assert.equal(content.querySelector("#ws-skip-confirm"), null);
  assert.equal(
    content.querySelectorAll("button").find((b) => b.dataset.focusKey === "ws-skip-btn").getAttribute("aria-expanded"),
    "false",
  );
  assert.equal(noticeBar.hidden, false);
  assert.equal(noticeBar.dataset.kind, "warn");
  assert.match(noticeBar.textContent, /Write at least one short note/i);
})().catch((err) => { console.error(err); process.exit(1); });
"""
    proc = subprocess.run(
        [node_bin, "-e", harness, str(bundle_js)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Compiled bundle check failed:\n{proc.stderr}\n{proc.stdout}"


def test_compiled_sources_html_narrow_ask_and_cite_pointer_events() -> None:
    from essay_ui import load_sources_html

    html = load_sources_html(env={})
    style_match = re.search(r"(?is)<style>(.*?)</style>", html)
    assert style_match is not None
    css = style_match.group(1)

    drawer_block = re.search(r"\.draft-ask-drawer\s*\{([^}]*)\}", css)
    assert drawer_block is not None
    assert "max-height:60vh" in drawer_block.group(1)
    assert "overflow-y:auto" in drawer_block.group(1)

    # Inline citation spans inside interactive sentences must pass clicks straight through.
    assert (
        re.search(
            r"\.draft-sent-inline\s+\.draft-cite-inline\s*\{[^}]*pointer-events\s*:\s*none",
            css,
        )
        is not None
    )


def test_sources_model_strips_cf_bidi_and_plane14_tags_defense_in_depth() -> None:
    from essay_ui import EssayProjectOption, build_sources_view

    poison = "\u202e\u2061\u180e\U000e0020\x07"
    sha = "a" * 64
    payload = build_sources_view(
        contract={
            "question": f"Heat{poison} islands?",
            "referencing_style": "harvard_ctr",
        },
        evidence={
            "records": [
                {
                    "source_id": "S1",
                    "title": f"Urban{poison} Cooling",
                    "authors": [f"Alice{poison} Smith"],
                    "year": f"2024{poison}",
                    "doi": f"10.1000/{poison}xyz",
                    "journal": f"City{poison} Press",
                    "locator": f"local/{poison}s1.pdf",
                    "key_findings": [f"Shade{poison} works"],
                    "quotes": [f"Quote{poison} text"],
                    "printed_pages": [f"12{poison}"],
                }
            ]
        },
        claim_graph={
            "nodes": [
                {
                    "claim_id": "C1",
                    "section_id": "sec-1",
                    "rhetorical_move": f"claim{poison}",
                    "claim_text": f"Trees{poison} cool",
                    "evidence_refs": [
                        {"source_id": "S1", "page": f"12{poison}", "quote_or_fact": f"Fact{poison}"}
                    ],
                }
            ]
        },
        manuscript={
            "ir_sha256": sha,
            "title": f"Essay{poison} Title",
            "sections": [
                {
                    "section_id": "sec-1",
                    "heading": f"Intro{poison}",
                    "paragraphs": [
                        [
                            {
                                "sentence_id": "s1",
                                "text": f"Trees{poison} cool [@S1, p. 12].",
                                "locked_citations": [{"source_id": "S1", "page": f"12{poison}"}],
                            }
                        ]
                    ],
                }
            ],
        },
        review_verdict={
            "ir_sha256": sha,
            "passed": False,
            "claim_support_notes": [
                {
                    "source_id": "S1",
                    "section_id": "sec-1",
                    "sentence_id": "s1",
                    "severity": "advisory",
                    "essay_claim": f"Claim{poison}",
                    "source_says": f"Says{poison}",
                    "suggested_fix": f"Fix{poison}",
                }
            ],
        },
        projects=[
            EssayProjectOption(
                essay_id="URB7010-1",
                module="URB7010",
                title=f"Proj{poison} Title",
                phase="draft",
                version_archived=False,
                status_label=f"Current{poison}",
                read_only=False,
            )
        ],
        formatted_references_by_id={"S1": f"Smith (2024){poison} Ref."},
        short_citations_by_id={"S1": f"Smith{poison} (2024)"},
        active_essay_id="URB7010-1",
        phase=f"draft{poison}",
        referencing_style_label=f"Harvard{poison}",
    )
    serialized = json.dumps(payload.to_dict(), ensure_ascii=False)
    for bad in ("\u202e", "\u2061", "\u180e", "\U000e0020", "\x07"):
        assert bad not in serialized
    assert payload.essay_title == "Essay Title"
    assert payload.essay_question == "Heat islands?"
    assert payload.referencing_style_label == "Harvard"
    assert payload.projects[0].title == "Proj Title"
    assert payload.review_is_current is True
    card = payload.sources[0]
    assert card.title == "Urban Cooling"
    assert card.formatted_reference == "Smith (2024) Ref."
    assert card.short_citation == "Smith (2024)"
    assert card.quotes == ("Quote text",)

    # Stripping control/bidi chars must never turn a bogus ir_sha256 into a matching SHA.
    bogus_verdict = build_sources_view(
        manuscript={"ir_sha256": sha, "sections": []},
        review_verdict={"ir_sha256": f"{sha}\u202e", "passed": True},
    )
    assert bogus_verdict.review_is_current is False


def test_load_sources_view_state_scrubs_local_paths_and_cf_chars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.domain.ir import (
        AssignmentContract,
        ClaimGraph,
        ClaimNode,
        ClaimSupportNote,
        CoverSpec,
        EvidenceCatalog,
        EvidenceRecord,
        EvidenceSpanRef,
        ManuscriptIR,
        ReviewVerdict,
        RubricRow,
        SectionIR,
        SentenceUnit,
        WordBand,
    )
    from essay_writer.engine.ui_sources import load_sources_view_state
    from essay_writer.store.sequence_db import SequenceStore
    from essay_writer.workspace.paths import work_dir

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    monkeypatch.setenv("ESSAY_WRITER_CONFIG_HOME", str(tmp_path / "cfg"))
    seq_id = "URB7099-1"
    folder = work_dir(seq_id)
    folder.mkdir(parents=True)
    store = SequenceStore(seq_id, db_path=folder / "sequence.db")
    store.initialize()

    leak_path = "/Users/alice/secret/notes.pdf"
    poison_path = "/Users/\u200balice/hidden/file.pdf"
    cf = "\u202e\u2061\u180e\U000e0020"
    contract = AssignmentContract(
        brief_sha256="1" * 64,
        rubric_sha256="2" * 64,
        genre="essay",
        question=f"How does {leak_path} affect {cf}cities?",
        word_band=WordBand(min_words=900, max_words=1100, target_words=1000),
        cover_spec=CoverSpec(required_fields=("module_code",), optional_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=100.0,
                top_band_description="Uses verified sources.",
            ),
        ),
        gather_floor=1,
    )
    contract_sha = store.save_contract(contract, actor="student")
    ev = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title=f"Report from {leak_path} {cf}",
                authors=(f"Alice Smith {cf}",),
                year="2024",
                locator=leak_path,
                quotes=(f"Quote mentions {poison_path} and {cf}end.",),
                key_findings=(f"Finding from {leak_path} {cf}",),
            ),
        )
    )
    evidence_sha = store.save_evidence(ev, actor="assistant")
    cg = ClaimGraph(
        thesis_or_purpose=f"Thesis {leak_path} {cf}",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                rhetorical_move="argument",
                claim_text=f"Claim from {leak_path} {cf}",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S1",
                        page="2",
                        quote_or_fact=f"Fact from {leak_path} {cf}",
                    ),
                ),
            ),
        ),
    )
    store.save_claim_graph(cg, actor="assistant")
    ms = ManuscriptIR(
        sequence_id=seq_id,
        revision=1,
        contract_sha256=contract_sha,
        evidence_sha256=evidence_sha,
        title=f"Essay {leak_path} {cf}",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading=f"Intro {leak_path} {cf}",
                heading_locked_by_outline=False,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="s1",
                            text=f"Evidence shows {leak_path} {cf} matters [@S1, p. 2].",
                            origin="assistant",
                        ),
                    ),
                ),
            ),
        ),
    )
    ms = store.save_manuscript(ms, actor="assistant", summary="draft")
    verdict = ReviewVerdict(
        ir_sha256=ms.ir_sha256,
        passed=False,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        examiner_summary=f"Checked {leak_path} {cf}",
        claim_support_notes=(
            ClaimSupportNote(
                source_id="S1",
                section_id="sec-1",
                sentence_id="s1",
                severity="advisory",
                essay_claim=f"Claim {leak_path} {cf}",
                source_says=f"Source {poison_path} {cf}",
                suggested_fix=f"Fix {leak_path} {cf}",
            ),
        ),
    )
    store.save_review_verdict(verdict)

    state = load_sources_view_state(essay_id=seq_id)
    raw_json = json.dumps(state.payload_dict, ensure_ascii=False)
    for bad in ("/Users/alice", "\u200b", "\u202e", "\u2061", "\u180e", "\U000e0020"):
        assert bad not in raw_json, f"Leaked {bad!r} in sources payload"
    assert state.payload.review_is_current is True
    assert state.payload.manuscript_sha_short == ms.ir_sha256[:8]


def test_sources_empty_state_scrubs_project_options(tmp_path: Path) -> None:
    from essay_ui import EssayProjectOption
    from essay_writer.engine.ui_access import DiscoveredProject
    from essay_writer.engine.ui_sources import _empty_state

    leak_path = "/Users/alice/secret/project.pdf"
    cf = "\u200b\u202e\u2061\u180e\U000e0020"
    dirty_project = DiscoveredProject(
        option=EssayProjectOption(
            essay_id="URB7099-1",
            module="URB7099",
            title=f"Essay {leak_path} {cf}Title",
            phase="INTAKE",
            version_archived=False,
            read_only=False,
            status_label=f"Ready {leak_path} {cf}",
        ),
        is_current=True,
        is_effectively_archived=False,
        mtime_ns=0,
        db_file=tmp_path / "sequence.db",
    )
    state = _empty_state(projects=[dirty_project], empty_reason="No readable essay.")
    raw_json = json.dumps(state.payload_dict, ensure_ascii=False)
    for bad in ("/Users/alice", "\u200b", "\u202e", "\u2061", "\u180e", "\U000e0020"):
        assert bad not in raw_json, f"Leaked {bad!r} in _empty_state payload"
    assert state.payload.projects[0].title.endswith("Title")


def test_compiled_sources_html_tokens_chrome_and_stepper(tmp_path: Path) -> None:
    import shutil
    import subprocess

    from essay_ui import load_sources_html

    html = load_sources_html(env={})
    style_match = re.search(r"(?is)<style>(.*?)</style>", html)
    assert style_match is not None
    css = style_match.group(1)

    for required_css in (
        "#f4f6f8",
        "#161a21",
        "#22409a",
        "#14602f",
        "#8a5a0b",
        "#a8251b",
        "#1b1f25",
        "#e7eaef",
        "#9fb4f2",
        "#8cc9a0",
        "#e0a948",
        "--ui-font-serif:",
        "--ui-font-mono:",
        "--ui-accent:",
        "--ui-accent-hover:",
        "--ui-accent-on:",
        "--ui-flag:",
        "--ui-flag-bg:",
        "--ui-cite-bg:",
        "--ui-select-bg:",
        "--ui-diff-del-bg:",
        "--ui-diff-ins-bg:",
        "--ui-shadow-pop:",
        ":lang(zh-HK)",
        ":lang(zh-CN)",
    ):
        assert required_css in css, f"Missing CSS token/value: {required_css}"

    for removed_css in (
        "radial-gradient",
        "124,180,255",
        "124, 180, 255",
        ".flow-frame",
        ".flow-canvas",
        ".flow-svg",
        ".flow-node-reviewer",
        ".flow-edge-pill",
    ):
        assert removed_css not in css, f"Legacy noise/flow CSS still present: {removed_css}"

    for required_markup in (
        'id="version-picker-btn"',
        'id="version-popover"',
        'id="toast"',
        "tab-label-short",
        "tab-label-full",
    ):
        assert required_markup in html, f"Missing expected markup: {required_markup}"

    node_bin = shutil.which("node")
    if node_bin is None:
        return
    script_match = re.search(r"(?is)<script>(.*?)</script>", html)
    assert script_match is not None
    bundle_js = tmp_path / "sources_chrome_stepper_bundle.js"
    bundle_js.write_text(script_match.group(1), encoding="utf-8")

    harness = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const scriptSrc = fs.readFileSync(process.argv[1], "utf8");
let activeDoc = null;

class NodeBase {
  constructor(tag, text = "") {
    this.nodeType = tag === "#text" ? 3 : 1;
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.id = "";
    this._text = text;
    this.children = [];
    this.parentNode = null;
    this.attrs = new Map();
    this.dataset = {};
    this.listeners = new Map();
    this.style = { colorScheme: "", setProperty() {}, removeProperty() {} };
    this.hidden = false;
    this.disabled = false;
    this.tabIndex = 0;
    this.type = "";
    this.value = "";
    this.title = "";
    this.open = false;
    this.selected = false;
    this.checked = false;
    this.scrollIntoViewCount = 0;
    this.classList = {
      add: (...cs) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); for (const c of cs) if (c) s.add(c); this.className = [...s].join(" "); },
      remove: (...cs) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); for (const c of cs) s.delete(c); this.className = [...s].join(" "); },
      toggle: (c, force) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); const has = force !== undefined ? !!force : !s.has(c); if (has) s.add(c); else s.delete(c); this.className = [...s].join(" "); return has; },
      contains: (c) => this.className.split(/\s+/).filter(Boolean).includes(c),
    };
  }
  get childNodes() { return this.children; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this._text = String(v ?? ""); this.children = []; }
  get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
  get nextSibling() {
    if (!this.parentNode) return null;
    const idx = this.parentNode.children.indexOf(this);
    return idx >= 0 && idx + 1 < this.parentNode.children.length ? this.parentNode.children[idx + 1] : null;
  }
  appendChild(child) { child.parentNode = this; this.children.push(child); return child; }
  remove() { if (this.parentNode) { const i = this.parentNode.children.indexOf(this); if (i >= 0) this.parentNode.children.splice(i, 1); this.parentNode = null; } }
  setAttribute(k, v) { this.attrs.set(k, String(v)); if (k === "id") this.id = String(v); if (k === "class") this.className = String(v); if (k.startsWith("data-")) { this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(v); } }
  removeAttribute(k) { this.attrs.delete(k); if (k === "id") this.id = ""; if (k === "class") this.className = ""; if (k.startsWith("data-")) { delete this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())]; } }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  hasAttribute(k) { return this.attrs.has(k); }
  contains(n) { return n === this || this.children.some((c) => c.contains(n)); }
  addEventListener(t, fn) { if (!this.listeners.has(t)) this.listeners.set(t, []); this.listeners.get(t).push(fn); }
  removeEventListener() {}
  dispatch(t, ev = {}) {
    const event = { type: t, target: this, currentTarget: this, defaultPrevented: false, stopped: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }, ...ev };
    let cur = this;
    while (cur && !event.stopped) { event.currentTarget = cur; for (const fn of (cur.listeners.get(t) || []).slice()) fn(event); cur = cur.parentNode; }
    if (t === "click" && !event.stopped && activeDoc) { activeDoc.dispatch("click", { target: this }); }
    return event;
  }
  focus() { if (activeDoc) activeDoc.activeElement = this; }
  click() { this.dispatch("click"); }
  scrollIntoView() { this.scrollIntoViewCount += 1; }
  getBoundingClientRect() { return { top: 0, bottom: 20, left: 0, right: 100, width: 100, height: 20 }; }
  matches(sel) {
    const parts = sel.match(/#[a-zA-Z0-9_-]+|\[[^\]]+\]|\.[a-zA-Z0-9_-]+|^[a-zA-Z0-9]+/g);
    if (!parts || parts.length === 0) return false;
    for (const part of parts) {
      if (part.startsWith("#")) { if (this.id !== part.slice(1)) return false; }
      else if (part.startsWith(".")) { if (!this.classList.contains(part.slice(1))) return false; }
      else if (part.startsWith("[")) {
        const m = part.match(/^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]$/);
        if (!m) return false;
        const val = m[1].startsWith("data-") ? this.dataset[m[1].slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] : this.getAttribute(m[1]);
        if (m[2] !== undefined ? val !== m[2] : (val === undefined || val === null)) return false;
      } else { if (this.tagName !== part.toUpperCase()) return false; }
    }
    return true;
  }
  closest(sel) { let c = this; while (c) { if (c.nodeType === 1 && c.matches(sel)) return c; c = c.parentNode; } return null; }
  querySelectorAll(sel) { const o = []; const w = (n) => { for (const c of n.children) { if (c.nodeType === 1 && c.matches(sel)) o.push(c); w(c); } }; w(this); return o; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

function runScenario(canMessage) {
  return new Promise((resolve, reject) => {
    const byId = new Map();
    const makeEl = (id, tag) => { const n = new NodeBase(tag); n.id = id; byId.set(id, n); return n; };
    const rootEl = new NodeBase("html"); rootEl.lang = "en";
    const bodyEl = new NodeBase("body"); rootEl.appendChild(bodyEl);
    const labelProject = new NodeBase("label");
    const projectSelect = makeEl("project-select", "select");
    const versionPickerWrap = makeEl("version-picker-wrap", "div"); versionPickerWrap.hidden = true;
    const versionPickerBtn = makeEl("version-picker-btn", "button");
    const versionPopover = makeEl("version-popover", "div"); versionPopover.hidden = true;
    versionPickerWrap.appendChild(versionPickerBtn);
    versionPickerWrap.appendChild(versionPopover);
    const refreshBtn = makeEl("refresh-btn", "button");
    const tabRow = makeEl("tab-row", "div");
    const makeTab = (id) => {
      const b = makeEl(id, "button");
      const s = new NodeBase("span"); s.className = "tab-label-short";
      const f = new NodeBase("span"); f.className = "tab-label-full";
      b.appendChild(s); b.appendChild(f);
      return b;
    };
    const tabProgress = makeTab("tab-progress");
    const tabSources = makeTab("tab-sources");
    const tabWritingSheet = makeTab("tab-writing-sheet");
    const tabDraft = makeTab("tab-draft");
    const filterRow = makeEl("filter-row", "nav");
    const readonlyStrip = makeEl("readonly-strip", "div"); readonlyStrip.hidden = true;
    const noticeBar = makeEl("notice-bar", "div"); noticeBar.hidden = true;
    const toastEl = makeEl("toast", "div"); toastEl.hidden = true;
    const content = makeEl("content", "main");
    const srLive = makeEl("sr-live", "div");
    for (const n of [labelProject, projectSelect, versionPickerWrap, refreshBtn, tabRow, tabProgress, tabSources, tabWritingSheet, tabDraft, filterRow, readonlyStrip, noticeBar, toastEl, content, srLive]) bodyEl.appendChild(n);

    const docListeners = new Map();
    const doc = {
      documentElement: rootEl, body: bodyEl, title: "", activeElement: bodyEl,
      createElement: (t) => new NodeBase(t), createElementNS: (_ns, t) => new NodeBase(t), createTextNode: (t) => new NodeBase("#text", t),
      getElementById: (id) => byId.get(id) || null,
      querySelector: (s) => s === 'label[for="project-select"]' ? labelProject : rootEl.querySelector(s),
      querySelectorAll: (s) => rootEl.querySelectorAll(s),
      addEventListener: (t, fn) => { if (!docListeners.has(t)) docListeners.set(t, []); docListeners.get(t).push(fn); },
      removeEventListener: () => {},
      dispatch: (t, ev = {}) => { const e = { type: t, target: doc.activeElement, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() {}, ...ev }; for (const fn of (docListeners.get(t) || []).slice()) fn(e); return e; },
    };
    activeDoc = doc;

    const winListeners = new Map();
    const sentMessages = [];
    const pendingFetches = [];
    const multiProjects = [
      { essay_id: "URB7010-3", module: "URB7010", title: "Urban Heat", phase: "VERIFY_AND_REVISE", version_archived: false, version_archived_reason: null, status_label: "Current", read_only: false },
      { essay_id: "URB7010-2", module: "URB7010", title: "Urban Heat", phase: "VERIFY_AND_REVISE", version_archived: true, version_archived_reason: "superseded", status_label: "Archived", read_only: true },
      { essay_id: "URB7010-1", module: "URB7010", title: "Urban Heat", phase: "COMPLETE", version_archived: true, status_label: "Archived", read_only: true },
      { essay_id: "SOLO101-1", module: "SOLO101", title: "Solo Essay", phase: "INGEST_CONTRACT", version_archived: false, status_label: "Current", read_only: false },
    ];
    const makeSourcesPayload = (essayId) => {
      const proj = multiProjects.find((p) => p.essay_id === essayId) || multiProjects[0];
      return {
        schema_version: 1, ui_language: "en", active_essay_id: proj.essay_id, essay_title: proj.title,
        essay_question: "Evaluate how urban tree canopy and transit pricing shape daytime and nocturnal heat.",
        phase: proj.phase, referencing_style: "harvard_ctr", referencing_style_label: "Harvard (Cite Them Right, UK)",
        read_only: proj.read_only, projects: multiProjects,
        counts: { total: 1, cited: 1, planned: 0, unused: 0, retracted: 0, missing_pdf: 0 },
        sources: [{ source_id: "S3", status: "cited", title: "Nocturnal Heat", short_citation: "Smith & Brown (2022)", draft_citations: [], review_notes: [] }],
        decision_ai_audit: { lanes: [{ stage: "claim_audit_text", provider: "local", model: "dm", prompt_version: "1" }], fallback_hop_count: 0, fallback_to_local_count: 0 },
        activity: {
          schema_version: 1, ui_language: "en", latest_draft_number: 2, review_round_count: 1,
          roles: [
            { role_id: "you", label: "You", status_label: "Plan approved", tone: "ok", step_count: 1 },
            { role_id: "writer", label: "Writer", status_label: "Draft 2 saved", tone: "ok", step_count: 2 },
            { role_id: "fact_check", label: "Fact Check", status_label: "Facts checked ✓", tone: "ok", step_count: 1 },
            { role_id: "reviewer", label: "Reviewer", status_label: "1 change requested", tone: "warn", step_count: 1 },
          ],
          flow_edges: [
            { edge_id: "reviewer_to_writer", from_node: "reviewer", to_node: "writer", label: "1 change requested", tone: "warn", active: true, event_ids: ["ev-r1"] },
          ],
          events: [
            {
              event_id: "ev-r1", kind: "review_round", sender_role: "reviewer", recipient_role: "writer",
              title: "Round 1", round_label: "Round 1", review_round: 1, status_label: "1 change requested", tone: "warn",
              draft_match_label: "Checked against your latest draft ✓", draft_is_current: true,
              examiner_summary: "The essay integrates daytime cooling well.",
              requested_changes: [{
                section_label: "Urban Heat Mitigation",
                reason: "Overstated night-time cooling compared with S3.",
                excerpt: "guarantees lower indoor temperatures throughout the entire night",
                suggested_action: "Reflect the nocturnal limitation reported by Smith and Brown (2022).",
                severity: "blocker",
              }],
              claim_checks: [{
                section_label: "Urban Heat Mitigation", source_id: "S3", status_label: "Needs revision",
                essay_claim: "Canopy guarantees lower night temperatures.", source_says: "Shading helps in afternoon.", suggested_fix: "Qualify to daytime.", severity: "blocker",
              }],
              fact_check_items: [], deliverables: [],
            },
          ],
          readiness: { is_ready: false, headline: "Revisions in progress", detail: "Resolve 1 change first.", status_label: "Waiting on revision", tone: "neutral", deliverables: [] },
        },
      };
    };
    const draftPayload = {
      schema_version: 1, ui_language: "en", active_essay_id: "URB7010-3", essay_title: "Urban Heat",
      referencing_style: "harvard_ctr", phase: "VERIFY_AND_REVISE", read_only: false, draft_version: "v2",
      total_word_count: 115, selected_section_id: "sec-1", selected_section_word_count: 43,
      review_state: "flagged", draft_approved_for_compile: false, total_note_count: 1, reviewer_note_count: 1, decision_note_count: 0,
      filter_mode: "section", query: "", truncated: false,
      sections: [{ section_id: "sec-1", index: 1, heading: "Urban Heat Mitigation", heading_subtitle: "", word_count: 43, note_count: 1, drafted: true }],
      paragraphs: [{
        section_id: "sec-1", section_index: 1, section_heading: "Urban Heat Mitigation", paragraph_index: 1,
        sentences: [{
          section_id: "sec-1", section_index: 1, section_heading: "Urban Heat Mitigation", sentence_id: "s2",
          paragraph_index: 1, sentence_index: 2,
          prose_text: "Expanding tree canopy guarantees lower indoor temperatures throughout the entire night.",
          display_text: "Expanding tree canopy guarantees lower indoor temperatures throughout the entire night (Smith and Brown, 2022, p. 88).",
          citation_summary: "Smith and Brown, 2022, p. 88", citations: [], origin: "writer", notes: [],
        }],
      }],
      advisories: [],
    };

    let deferSourcesFetches = false;
    const win = {
      document: doc, innerWidth: 440, innerHeight: 800, setTimeout, clearTimeout,
      matchMedia: () => ({ matches: false }),
      requestAnimationFrame: (cb) => setTimeout(cb, 0), cancelAnimationFrame: clearTimeout, scrollBy() {},
      addEventListener: (t, fn) => { if (!winListeners.has(t)) winListeners.set(t, []); winListeners.get(t).push(fn); },
      removeEventListener: () => {},
      parent: null,
      Node: NodeBase, HTMLElement: NodeBase, HTMLInputElement: NodeBase, HTMLTextAreaElement: NodeBase, HTMLButtonElement: NodeBase, HTMLSelectElement: NodeBase,
    };
    const deliverMessage = (data) => { for (const fn of (winListeners.get("message") || []).slice()) fn({ data, source: hostWin }); };
    const hostWin = {
      postMessage: (msg) => {
        if (msg && msg.method === "ui/initialize") {
          setImmediate(() => deliverMessage({
            jsonrpc: "2.0", id: msg.id,
            result: { protocolVersion: msg.params.protocolVersion, hostInfo: { name: "test", version: "1.0" }, hostCapabilities: canMessage ? { message: {} } : {}, hostContext: { locale: "en", theme: "light" } },
          }));
        } else if (msg && msg.method === "ui/message") {
          sentMessages.push(msg.params?.content?.[0]?.text ?? "");
          setImmediate(() => deliverMessage({ jsonrpc: "2.0", id: msg.id, result: {} }));
        } else if (msg && msg.method === "tools/call") {
          const name = msg.params.name;
          const args = msg.params.arguments || {};
          const respond = () => {
            if (name === "essay_ui_sources_state") {
              deliverMessage({ jsonrpc: "2.0", id: msg.id, result: { isError: false, content: [], structuredContent: makeSourcesPayload(args.essay_id || "URB7010-3") } });
            } else if (name === "essay_ui_draft_state") {
              deliverMessage({ jsonrpc: "2.0", id: msg.id, result: { isError: false, content: [], structuredContent: draftPayload } });
            } else {
              deliverMessage({ jsonrpc: "2.0", id: msg.id, result: { isError: false, content: [], structuredContent: {} } });
            }
          };
          if (deferSourcesFetches && name === "essay_ui_sources_state") {
            pendingFetches.push({ essayId: args.essay_id, respond });
          } else {
            setImmediate(respond);
          }
        }
      },
    };
    win.parent = hostWin;
    const sandbox = {
      window: win, document: doc, navigator: {}, Node: NodeBase, HTMLElement: NodeBase, HTMLInputElement: NodeBase, HTMLTextAreaElement: NodeBase, HTMLButtonElement: NodeBase, HTMLSelectElement: NodeBase, InputEvent: class InputEvent {},
      console: { log() {}, warn() {}, error() {}, debug() {} },
      setTimeout, clearTimeout, requestAnimationFrame: win.requestAnimationFrame, cancelAnimationFrame: win.cancelAnimationFrame,
      URL, AbortController, AbortSignal, Object, Array, Map, Set, Promise, RegExp, JSON, Math, Date, Number, String, Boolean, Error, TypeError, Symbol, WeakMap, WeakSet, parseInt, parseFloat, isNaN, isFinite, encodeURIComponent, decodeURIComponent, queueMicrotask,
      ResizeObserver: class { observe() {} disconnect() {} },
    };
    const waitFor = async (pred, label) => {
      const deadline = Date.now() + 8000;
      while (Date.now() < deadline) {
        if (pred()) return;
        await new Promise((r) => setTimeout(r, 10));
      }
      throw new Error(`Timeout waiting for ${label}`);
    };

    (async () => {
      vm.runInNewContext(scriptSrc, sandbox);
      await waitFor(() => content.querySelector(".flow-stage") !== null, "flow graph rendered");

      const nodes = content.querySelectorAll(".flow-node");
      assert.equal(nodes.length, 5);
      assert.ok(content.querySelector(".live-indicator") !== null);
      assert.ok(content.querySelector(".flow-loop-btn") !== null);
      assert.ok(content.textContent.includes("Decision model"));
      assert.ok(content.textContent.includes("Read-only, checked Draft 2"));
      assert.ok(content.textContent.includes("sent back to Writer"));
      assert.ok(content.querySelector(".attention-item") !== null);
      const claimDisclosure = content.querySelector(".claim-disclosure");
      assert.ok(claimDisclosure !== null);
      assert.equal(claimDisclosure.open, false);

      const timelineToggle = content.querySelector('[data-progress-view="timeline"]');
      assert.ok(timelineToggle !== null);
      timelineToggle.click();
      await waitFor(() => content.querySelector(".timeline-list") !== null, "timeline view rendered");
      assert.ok(content.querySelectorAll(".timeline-item-btn").length >= 1);
      content.querySelector('[data-progress-view="flow"]').click();
      await waitFor(() => content.querySelector(".flow-stage") !== null, "flow view restored");

      assert.ok(content.querySelector(".essay-header") !== null);
      tabSources.click();
      await waitFor(() => content.querySelector(".source-row") !== null, "sources tab rendered");
      assert.equal(content.querySelector(".essay-header"), null);
      tabProgress.click();
      await waitFor(() => content.querySelector(".flow-stage") !== null, "back to progress tab");

      assert.equal(versionPickerWrap.hidden, false);
      assert.ok(versionPickerBtn.textContent.includes("V3"));
      assert.ok(versionPickerBtn.textContent.includes("Current"));
      versionPickerBtn.click();
      assert.equal(versionPopover.hidden, false);
      const popText = versionPopover.textContent;
      assert.ok(popText.includes("Current"));
      assert.ok(popText.includes("Saved version"));
      assert.ok(popText.includes("Submitted"));

      if (canMessage) {
        assert.ok(popText.includes("Start new version…"));
        assert.ok(popText.includes("Compare versions…"));
        const startNewBtn = versionPopover.querySelector('[data-action="start-new-version"]');
        assert.ok(startNewBtn !== null);
        startNewBtn.click();
        await waitFor(() => sentMessages.length === 1 && !toastEl.hidden, "start new version sent");
        assert.ok(sentMessages[0].includes("Start a new version of URB7010 from V3."));
        assert.equal(toastEl.textContent, "Sent to chat");
        assert.equal(versionPopover.hidden, true);

        versionPickerBtn.click();
        versionPopover.querySelector('[data-action="compare-versions"]').click();
        const compareSubmit = versionPopover.querySelector('[data-action="compare-submit"]');
        assert.ok(compareSubmit !== null);
        compareSubmit.click();
        await waitFor(() => sentMessages.length === 2, "compare versions sent");
        assert.match(sentMessages[1], /Create a Word Track Changes comparison of URB7010 V\d+ vs V\d+\./);
      } else {
        assert.equal(versionPopover.querySelector('[data-action="start-new-version"]'), null);
        assert.equal(versionPopover.querySelector('[data-action="compare-versions"]'), null);
        versionPickerBtn.click();
        assert.equal(versionPopover.hidden, true);
      }

      deferSourcesFetches = true;
      versionPickerBtn.click();
      const v2Btn = versionPopover.querySelector('[data-version-id="URB7010-2"]');
      assert.ok(v2Btn !== null);
      v2Btn.click();
      assert.equal(versionPopover.hidden, true);
      versionPickerBtn.click();
      const v1Btn = versionPopover.querySelector('[data-version-id="URB7010-1"]');
      v1Btn.click();
      assert.equal(pendingFetches.length, 2);
      pendingFetches[1].respond();
      await waitFor(() => !readonlyStrip.hidden && readonlyStrip.textContent.includes("Viewing V1 — Submitted, read-only"), "V1 read-only strip");
      pendingFetches[0].respond();
      await new Promise((r) => setTimeout(r, 40));
      assert.ok(readonlyStrip.textContent.includes("Viewing V1 — Submitted, read-only"));

      if (canMessage) {
        const contBtn = readonlyStrip.querySelector('[data-action="continue-from-version"]');
        assert.ok(contBtn !== null && contBtn.textContent.includes("Continue from V1"));
        contBtn.click();
        await waitFor(() => sentMessages.length === 3, "continue from V1 sent");
        assert.equal(sentMessages[2], "Start a new version of URB7010 from V1.");
      } else {
        assert.equal(readonlyStrip.querySelector('[data-action="continue-from-version"]'), null);
      }

      deferSourcesFetches = false;
      projectSelect.value = "SOLO101";
      projectSelect.dispatch("change");
      await waitFor(
        () => content.textContent.includes("Solo Essay") && !versionPickerBtn.disabled,
        "solo module loaded",
      );
      assert.ok(versionPickerBtn.textContent.includes("V1 Current"));
      versionPickerBtn.click();
      assert.equal(versionPopover.hidden, false);
      assert.equal(versionPopover.querySelector('[data-action="compare-versions"]'), null);
      if (canMessage) {
        assert.ok(versionPopover.querySelector('[data-action="start-new-version"]') !== null);
      }
      doc.dispatch("keydown", { key: "Escape" });
      assert.equal(versionPopover.hidden, true);

      deferSourcesFetches = true;
      refreshBtn.click();
      assert.equal(refreshBtn.disabled, true);
      assert.equal(refreshBtn.classList.contains("is-spinning"), true);
      pendingFetches.pop().respond();
      await waitFor(() => !refreshBtn.disabled, "refresh completed");

      deferSourcesFetches = false;
      projectSelect.value = "URB7010";
      projectSelect.dispatch("change");
      await waitFor(() => content.querySelector('[data-action="show-in-draft"]') !== null, "show in draft link");
      content.querySelector('[data-action="show-in-draft"]').click();
      await waitFor(() => content.querySelector(".draft-sent-flash") !== null, "draft sentence flashed");
      assert.equal(tabDraft.getAttribute("aria-selected"), "true");

      resolve();
    })().catch(reject);
  });
}

(async () => {
  await runScenario(true);
  await runScenario(false);
})().catch((err) => { console.error(err); process.exit(1); });
"""
    proc = subprocess.run(
        [node_bin, "-e", harness, str(bundle_js)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Chrome/stepper bundle check failed:\n{proc.stderr}\n{proc.stdout}"
    )


_VM_DOM_SHELL_JS = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const scriptSrc = fs.readFileSync(process.argv[1], "utf8");
let activeDoc = null;

class NodeBase {
  constructor(tag, text = "") {
    this.nodeType = tag === "#text" ? 3 : 1;
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.id = "";
    this._text = text;
    this.children = [];
    this.parentNode = null;
    this.attrs = new Map();
    this.dataset = {};
    this.listeners = new Map();
    this.style = { colorScheme: "", setProperty() {}, removeProperty() {} };
    this.hidden = false;
    this.disabled = false;
    this.tabIndex = 0;
    this.type = "";
    this.value = "";
    this.title = "";
    this.open = false;
    this.selected = false;
    this.checked = false;
    this.classList = {
      add: (...cs) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); for (const c of cs) if (c) s.add(c); this.className = [...s].join(" "); },
      remove: (...cs) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); for (const c of cs) s.delete(c); this.className = [...s].join(" "); },
      toggle: (c, force) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); const has = force !== undefined ? !!force : !s.has(c); if (has) s.add(c); else s.delete(c); this.className = [...s].join(" "); return has; },
      contains: (c) => this.className.split(/\s+/).filter(Boolean).includes(c),
    };
  }
  get childNodes() { return this.children; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this._text = String(v ?? ""); this.children = []; }
  get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
  get nextSibling() {
    if (!this.parentNode) return null;
    const idx = this.parentNode.children.indexOf(this);
    return idx >= 0 && idx + 1 < this.parentNode.children.length ? this.parentNode.children[idx + 1] : null;
  }
  appendChild(child) { child.parentNode = this; this.children.push(child); return child; }
  remove() { if (this.parentNode) { const i = this.parentNode.children.indexOf(this); if (i >= 0) this.parentNode.children.splice(i, 1); this.parentNode = null; } }
  setAttribute(k, v) { this.attrs.set(k, String(v)); if (k === "id") this.id = String(v); if (k === "class") this.className = String(v); if (k.startsWith("data-")) { this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(v); } }
  removeAttribute(k) { this.attrs.delete(k); if (k === "id") this.id = ""; if (k === "class") this.className = ""; if (k.startsWith("data-")) { delete this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())]; } }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  hasAttribute(k) { return this.attrs.has(k); }
  contains(n) { return n === this || this.children.some((c) => c.contains(n)); }
  addEventListener(t, fn) { if (!this.listeners.has(t)) this.listeners.set(t, []); this.listeners.get(t).push(fn); }
  removeEventListener() {}
  dispatch(t, ev = {}) {
    const event = { type: t, target: this, currentTarget: this, defaultPrevented: false, stopped: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }, ...ev };
    let cur = this;
    while (cur && !event.stopped) { event.currentTarget = cur; for (const fn of (cur.listeners.get(t) || []).slice()) fn(event); cur = cur.parentNode; }
    if (t === "click" && !event.stopped && activeDoc) { activeDoc.dispatch("click", { target: this }); }
    return event;
  }
  focus() { if (activeDoc) activeDoc.activeElement = this; }
  click() { this.dispatch("click"); }
  scrollIntoView() {}
  getBoundingClientRect() { return { top: 0, bottom: 20, left: 0, right: 100, width: 100, height: 20 }; }
  matches(sel) {
    const parts = sel.match(/#[a-zA-Z0-9_-]+|\[[^\]]+\]|\.[a-zA-Z0-9_-]+|^[a-zA-Z0-9]+/g);
    if (!parts || parts.length === 0) return false;
    for (const part of parts) {
      if (part.startsWith("#")) { if (this.id !== part.slice(1)) return false; }
      else if (part.startsWith(".")) { if (!this.classList.contains(part.slice(1))) return false; }
      else if (part.startsWith("[")) {
        const m = part.match(/^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]$/);
        if (!m) return false;
        const val = m[1].startsWith("data-") ? this.dataset[m[1].slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] : this.getAttribute(m[1]);
        if (m[2] !== undefined ? val !== m[2] : (val === undefined || val === null)) return false;
      } else { if (this.tagName !== part.toUpperCase()) return false; }
    }
    return true;
  }
  closest(sel) { let c = this; while (c) { if (c.nodeType === 1 && c.matches(sel)) return c; c = c.parentNode; } return null; }
  querySelectorAll(sel) { const o = []; const w = (n) => { for (const c of n.children) { if (c.nodeType === 1 && c.matches(sel)) o.push(c); w(c); } }; w(this); return o; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

const byId = new Map();
const makeEl = (id, tag) => { const n = new NodeBase(tag); n.id = id; byId.set(id, n); return n; };
const rootEl = new NodeBase("html"); rootEl.lang = "en";
const bodyEl = new NodeBase("body"); rootEl.appendChild(bodyEl);
const labelProject = new NodeBase("label");
const projectSelect = makeEl("project-select", "select");
const versionPickerWrap = makeEl("version-picker-wrap", "div"); versionPickerWrap.hidden = true;
const versionPickerBtn = makeEl("version-picker-btn", "button");
const versionPopover = makeEl("version-popover", "div"); versionPopover.hidden = true;
versionPickerWrap.appendChild(versionPickerBtn);
versionPickerWrap.appendChild(versionPopover);
const refreshBtn = makeEl("refresh-btn", "button");
const tabRow = makeEl("tab-row", "div");
const makeTab = (id) => {
  const b = makeEl(id, "button");
  const s = new NodeBase("span"); s.className = "tab-label-short";
  const f = new NodeBase("span"); f.className = "tab-label-full";
  b.appendChild(s); b.appendChild(f);
  return b;
};
const tabProgress = makeTab("tab-progress");
const tabSources = makeTab("tab-sources");
const tabWritingSheet = makeTab("tab-writing-sheet");
const tabDraft = makeTab("tab-draft");
const filterRow = makeEl("filter-row", "nav");
const readonlyStrip = makeEl("readonly-strip", "div"); readonlyStrip.hidden = true;
const noticeBar = makeEl("notice-bar", "div"); noticeBar.hidden = true;
const toastEl = makeEl("toast", "div"); toastEl.hidden = true;
const content = makeEl("content", "main");
const srLive = makeEl("sr-live", "div");
for (const n of [labelProject, projectSelect, versionPickerWrap, refreshBtn, tabRow, tabProgress, tabSources, tabWritingSheet, tabDraft, filterRow, readonlyStrip, noticeBar, toastEl, content, srLive]) bodyEl.appendChild(n);

const docListeners = new Map();
const doc = {
  documentElement: rootEl, body: bodyEl, title: "", activeElement: bodyEl,
  visibilityState: "visible",
  createElement: (t) => new NodeBase(t), createElementNS: (_ns, t) => new NodeBase(t), createTextNode: (t) => new NodeBase("#text", t),
  getElementById: (id) => byId.get(id) || null,
  querySelector: (s) => s === 'label[for="project-select"]' ? labelProject : rootEl.querySelector(s),
  querySelectorAll: (s) => rootEl.querySelectorAll(s),
  addEventListener: (t, fn) => { if (!docListeners.has(t)) docListeners.set(t, []); docListeners.get(t).push(fn); },
  removeEventListener: () => {},
  dispatch: (t, ev = {}) => { const e = { type: t, target: doc.activeElement, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() {}, ...ev }; for (const fn of (docListeners.get(t) || []).slice()) fn(e); return e; },
};
activeDoc = doc;
"""


def test_compiled_sources_html_tab2_sources_wave2b(tmp_path: Path) -> None:
    import shutil
    import subprocess

    from essay_ui import load_sources_html

    html = load_sources_html(env={})
    style_match = re.search(r"(?is)<style>(.*?)</style>", html)
    assert style_match is not None
    css = style_match.group(1)

    for required_css in (
        ".segmented-control",
        ".copy-list-btn",
        ".source-row",
        ".source-ref-block",
        "text-indent:-24px",
        ".proof-popover-failed",
    ):
        assert required_css in css, f"Missing Tab 2 Wave 2B CSS: {required_css}"
    assert re.search(r"@media\s*\(max-width:\s*479px\)", css) is not None

    for removed_css in (
        ".source-card{",
        ".pill-cited{",
        ".pill-planned{",
        ".pill-unused{",
        ".card-disclosures{",
    ):
        assert removed_css not in css, f"Removed legacy Tab 2 CSS still present: {removed_css}"

    node_bin = shutil.which("node")
    if node_bin is None:
        return
    script_match = re.search(r"(?is)<script>(.*?)</script>", html)
    assert script_match is not None
    bundle_js = tmp_path / "tab2_sources_bundle.js"
    bundle_js.write_text(script_match.group(1), encoding="utf-8")

    harness = (
        _VM_DOM_SHELL_JS
        + r"""
const winListeners = new Map();
const copiedTexts = [];
const win = {
  document: doc, innerWidth: 440, innerHeight: 800, setTimeout, clearTimeout,
  matchMedia: () => ({ matches: false }),
  requestAnimationFrame: (cb) => setTimeout(cb, 0), cancelAnimationFrame: clearTimeout, scrollBy() {},
  addEventListener: (t, fn) => { if (!winListeners.has(t)) winListeners.set(t, []); winListeners.get(t).push(fn); },
  removeEventListener: () => {},
  parent: null,
  Node: NodeBase, HTMLElement: NodeBase, HTMLInputElement: NodeBase, HTMLTextAreaElement: NodeBase, HTMLButtonElement: NodeBase, HTMLSelectElement: NodeBase,
};
const deliverMessage = (data) => { for (const fn of (winListeners.get("message") || []).slice()) fn({ data, source: hostWin }); };
const sourcesPayload = {
  schema_version: 1, ui_language: "en", active_essay_id: "URB7010-1", essay_title: "Urban Heat",
  phase: "VERIFY_AND_REVISE", referencing_style: "harvard_ctr", referencing_style_label: "Harvard (Cite Them Right, UK)",
  read_only: false, review_passed: false, review_is_current: true,
  projects: [{ essay_id: "URB7010-1", module: "URB7010", title: "Urban Heat", phase: "VERIFY_AND_REVISE", version_archived: false, status_label: "Current", read_only: false }],
  counts: { total: 2, cited: 1, planned: 1, unused: 0, retracted: 0, missing_pdf: 0 },
  sources: [
    {
      source_id: "S1", status: "cited", retracted: false, missing_pdf: false,
      title: "Urban street tree canopy and peak afternoon cooling",
      short_citation: "Chen & Davies (2024)", journal: "Urban Climate Studies",
      formatted_reference: "Chen, L. and Davies, O. (2024) 'Urban street tree canopy', Urban Climate Studies.",
      key_findings: ["Mature canopy yields 2.4 C daytime surface cooling."],
      draft_citations: [{
        section_id: "sec-1", section_heading: "Urban Heat Mitigation", sentence_id: "s1",
        text: "Mature street trees reduce peak afternoon temperatures.", page: "14", kind: "sentence",
        backing_quote: "2.4 C afternoon surface cooling", backing_page: "14",
      }],
      draft_sections: [{ section_id: "sec-1", heading: "Urban Heat Mitigation", pages: ["14"], citation_count: 1 }],
      planned_claims: [], review_notes: [], verification_status: "reviewed_supported",
      decision_verdicts: { supported: 1, overclaims: 0, contradicted: 0, not_addressed: 0, uncertain: 0, total: 1 },
      quotes: ["Mature canopy produced 2.4 C afternoon surface cooling across corridors."],
      printed_pages: ["14"],
    },
    {
      source_id: "S2", status: "planned", retracted: false, missing_pdf: true,
      title: "Transit pricing and equity",
      short_citation: "Smith & Brown (2022)", journal: "Transport Policy",
      formatted_reference: "Smith, A. and Brown, B. (2022) 'Transit pricing and equity', Transport Policy.",
      key_findings: ["Rebates protect low-income riders."],
      draft_citations: [], draft_sections: [],
      planned_claims: [{ claim_id: "C2", section_id: "sec-2", section_heading: "Transit Equity", rhetorical_move: "argument", claim_text: "Rebates widen access.", page: "88", quote_or_fact: "Low-income commuters benefit." }],
      review_notes: [], verification_status: "review_flagged",
      decision_verdicts: { supported: 0, overclaims: 0, contradicted: 1, not_addressed: 0, uncertain: 0, total: 1 },
      quotes: [], printed_pages: [],
    },
  ],
};
const hostWin = {
  postMessage: (msg) => {
    if (msg && msg.method === "ui/initialize") {
      setImmediate(() => deliverMessage({
        jsonrpc: "2.0", id: msg.id,
        result: { protocolVersion: msg.params.protocolVersion, hostInfo: { name: "test", version: "1.0" }, hostCapabilities: { message: {}, updateModelContext: {} }, hostContext: { locale: "en", theme: "light" } },
      }));
    } else if (msg && msg.method === "tools/call") {
      setImmediate(() => deliverMessage({ jsonrpc: "2.0", id: msg.id, result: { isError: false, content: [], structuredContent: sourcesPayload } }));
    }
  },
};
win.parent = hostWin;
const sandbox = {
  window: win, document: doc,
  navigator: { clipboard: { writeText: async (text) => { copiedTexts.push(text); } } },
  Node: NodeBase, HTMLElement: NodeBase, HTMLInputElement: NodeBase, HTMLTextAreaElement: NodeBase, HTMLButtonElement: NodeBase, HTMLSelectElement: NodeBase, InputEvent: class InputEvent {},
  console: { log() {}, warn() {}, error() {}, debug() {} },
  setTimeout, clearTimeout, requestAnimationFrame: win.requestAnimationFrame, cancelAnimationFrame: win.cancelAnimationFrame,
  URL, AbortController, AbortSignal, Object, Array, Map, Set, Promise, RegExp, JSON, Math, Date, Number, String, Boolean, Error, TypeError, Symbol, WeakMap, WeakSet, parseInt, parseFloat, isNaN, isFinite, encodeURIComponent, decodeURIComponent, queueMicrotask,
  ResizeObserver: class { observe() {} disconnect() {} },
};
const waitFor = async (pred, label) => {
  const deadline = Date.now() + 8000;
  while (Date.now() < deadline) {
    if (pred()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`Timeout waiting for ${label}`);
};

(async () => {
  vm.runInNewContext(scriptSrc, sandbox);
  await waitFor(() => projectSelect.children.length > 0, "hydrated");
  tabSources.click();
  await waitFor(() => content.querySelectorAll(".source-row").length === 2, "2 hairline source rows rendered");

  assert.ok(filterRow.querySelector(".segmented-control") !== null);
  const copyListBtn = filterRow.querySelector(".copy-list-btn");
  assert.ok(copyListBtn !== null);
  copyListBtn.click();
  await waitFor(() => copiedTexts.length === 1 && copyListBtn.textContent.includes("Copied"), "Copy list feedback");
  assert.ok(copiedTexts[0].includes("Chen, L. and Davies, O."));
  assert.ok(copiedTexts[0].includes("Smith, A. and Brown, B."));
  const firstAnnouncement = srLive.textContent;
  assert.ok(firstAnnouncement.includes("Copied"));
  copyListBtn.click();
  await waitFor(
    () => copiedTexts.length === 2 && srLive.textContent !== firstAnnouncement,
    "Second Copy list click re-announces",
  );
  assert.ok(srLive.textContent.includes("Copied"));
  assert.notEqual(srLive.textContent, firstAnnouncement);

  const rows = content.querySelectorAll(".source-row");
  assert.equal(rows[0].querySelector(".source-row-body") !== null, true, "S1 initially expanded");
  assert.equal(rows[1].querySelector(".source-row-body"), null, "S2 initially collapsed");
  assert.ok(rows[0].querySelector(".source-ref-block") !== null, "Reference always visible when expanded");

  const copyRefBtn = rows[0].querySelector(".source-copy-ref-btn");
  assert.ok(copyRefBtn !== null);
  copyRefBtn.click();
  await waitFor(() => copiedTexts.length === 3 && copyRefBtn.textContent.includes("Copied"), "Copy single ref");

  const verifyWrap = rows[0].querySelector(".verify-proof-wrap");
  const verifyBtn = rows[0].querySelector(".verify-trigger-btn");
  assert.ok(verifyWrap !== null && verifyBtn !== null);
  verifyBtn.click();
  const pop = rows[0].querySelector(".proof-panel");
  assert.ok(pop !== null);
  assert.equal(pop.querySelector(".proof-popover-failed"), null);
  verifyBtn.focus();
  doc.dispatch("keydown", { key: "Escape" });
  assert.equal(verifyWrap.dataset.dismissed, "true");
  assert.equal(verifyBtn.getAttribute("aria-expanded"), "false");
  verifyWrap.dispatch("mouseleave");
  assert.equal(verifyWrap.dataset.dismissed, "true");
  assert.equal(verifyBtn.getAttribute("aria-expanded"), "false");
  verifyWrap.dispatch("focusout", { relatedTarget: bodyEl });
  assert.equal(verifyWrap.dataset.dismissed, undefined);

  rows[1].querySelector(".source-row-toggle").click();
  await waitFor(() => content.querySelectorAll(".source-row")[1].querySelector(".source-row-body") !== null, "S2 expanded");
  assert.equal(content.querySelectorAll(".source-row")[0].querySelector(".source-row-body"), null, "S1 collapsed on narrow accordion");
  const s2VerifyBtn = content.querySelectorAll(".source-row")[1].querySelector(".verify-trigger-btn");
  assert.ok(s2VerifyBtn !== null);
  s2VerifyBtn.click();
  assert.ok(content.querySelectorAll(".source-row")[1].querySelector(".proof-popover-failed") !== null);

  win.innerWidth = 960;
  content.querySelectorAll(".source-row")[0].querySelector(".source-row-toggle").click();
  await waitFor(() => content.querySelectorAll(".source-row")[0].querySelector(".source-row-body") !== null, "S1 expanded at wide");
  assert.ok(content.querySelectorAll(".source-row")[1].querySelector(".source-row-body") !== null, "S2 stays open at wide");

  const unusedBtn = filterRow.querySelector('[data-focus-key="filter-pill:unused"]');
  assert.ok(unusedBtn !== null);
  unusedBtn.click();
  await waitFor(() => content.querySelector(".empty-state") !== null, "unused empty state");
  assert.ok(content.textContent.includes("No unused sources"));

  tabProgress.click();
  await waitFor(() => tabProgress.getAttribute("aria-selected") === "true", "switched away from Sources");
  tabSources.click();
  await waitFor(() => filterRow.querySelector(".copy-list-btn") !== null, "returned to Sources");
  assert.equal(filterRow.querySelector(".copy-list-btn").textContent.includes("Copied"), false);
})().catch((err) => { console.error(err); process.exit(1); });
"""
    )
    proc = subprocess.run(
        [node_bin, "-e", harness, str(bundle_js)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Tab 2 Sources Wave 2B check failed:\n{proc.stderr}\n{proc.stdout}"
    )


def test_compiled_sources_html_live_polling_guards_and_backoff(tmp_path: Path) -> None:
    import shutil
    import subprocess

    from essay_ui import load_sources_html

    node_bin = shutil.which("node")
    if node_bin is None:
        return
    html = load_sources_html(env={})
    script_match = re.search(r"(?is)<script>(.*?)</script>", html)
    assert script_match is not None
    bundle_js = tmp_path / "live_poll_bundle.js"
    bundle_js.write_text(script_match.group(1), encoding="utf-8")

    harness = (
        _VM_DOM_SHELL_JS
        + r"""
let nextTimerId = 1;
const scheduledTimers = new Map();
const fakeSetTimeout = (fn, ms = 0) => {
  const id = nextTimerId++;
  scheduledTimers.set(id, { id, fn, ms });
  return id;
};
const fakeClearTimeout = (id) => { scheduledTimers.delete(id); };
const findPollTimer = () => [...scheduledTimers.values()].find((t) => t.ms >= 5000) || null;

const winListeners = new Map();
const win = {
  document: doc, innerWidth: 1040, innerHeight: 900,
  setTimeout: fakeSetTimeout, clearTimeout: fakeClearTimeout,
  matchMedia: () => ({ matches: false }),
  requestAnimationFrame: (cb) => fakeSetTimeout(cb, 0), cancelAnimationFrame: fakeClearTimeout, scrollBy() {},
  addEventListener: (t, fn) => { if (!winListeners.has(t)) winListeners.set(t, []); winListeners.get(t).push(fn); },
  removeEventListener: () => {},
  parent: null,
  Node: NodeBase, HTMLElement: NodeBase, HTMLInputElement: NodeBase, HTMLTextAreaElement: NodeBase, HTMLButtonElement: NodeBase, HTMLSelectElement: NodeBase,
};
const deliverMessage = (data) => { for (const fn of (winListeners.get("message") || []).slice()) fn({ data, source: hostWin }); };

let pollCalls = 0;
let failNextPoll = false;
let currentPhase = "VERIFY_AND_REVISE";
let currentReadOnly = false;
let currentDraftNum = 1;
let currentSourceTitle = "Urban Heat Mitigation";

const buildPayload = () => ({
  schema_version: 1, ui_language: "en", active_essay_id: "URB7010-1", essay_title: "Urban Heat",
  phase: currentPhase, referencing_style: "harvard_ctr", referencing_style_label: "Harvard (Cite Them Right, UK)",
  read_only: currentReadOnly, projects: [
    { essay_id: "URB7010-1", module: "URB7010", title: "Urban Heat", phase: currentPhase, version_archived: currentReadOnly, status_label: currentReadOnly ? "Archived" : "Current", read_only: currentReadOnly },
  ],
  counts: { total: 1, cited: 1, planned: 0, unused: 0, retracted: 0, missing_pdf: 0 },
  sources: [
    {
      source_id: "S1", status: "cited", retracted: false, missing_pdf: false,
      title: currentSourceTitle, short_citation: "Smith (2024)", journal: "Urban Studies",
      formatted_reference: "Smith, A. (2024) Urban Studies.", key_findings: [],
      draft_citations: [], draft_sections: [], planned_claims: [], review_notes: [],
      verification_status: "reviewed_supported", quotes: [], printed_pages: [],
    },
  ],
  activity: {
    schema_version: 1, ui_language: "en", latest_draft_number: currentDraftNum, review_round_count: 0,
    roles: [
      { role_id: "you", label: "You", status_label: "Plan approved", tone: "ok", step_count: 1 },
      { role_id: "writer", label: "Writer", status_label: `Draft ${currentDraftNum} saved`, tone: "info", step_count: currentDraftNum },
      { role_id: "fact_check", label: "Fact Check", status_label: "Waiting for draft", tone: "neutral", step_count: 0 },
      { role_id: "reviewer", label: "Reviewer", status_label: "Waiting for checks", tone: "neutral", step_count: 0 },
    ],
    flow_edges: [],
    events: [
      { event_id: `ev-d${currentDraftNum}`, kind: "draft_saved", sender_role: "writer", recipient_role: "fact_check", title: `Draft ${currentDraftNum} saved`, timestamp: "2026-01-15T10:00:00Z", status_label: `Draft ${currentDraftNum}`, tone: "info", draft_is_current: false, updated_sections: [], requested_changes: [], claim_checks: [], fact_check_items: [], deliverables: [] },
    ],
    readiness: { is_ready: currentPhase === "COMPLETE", headline: "Drafting", detail: "", status_label: currentPhase === "COMPLETE" ? "Ready ✓" : "Drafting", tone: currentPhase === "COMPLETE" ? "ok" : "neutral", deliverables: [] },
  },
});

const draftPayload = {
  schema_version: 1, ui_language: "en", active_essay_id: "URB7010-1", essay_title: "Urban Heat",
  referencing_style: "harvard_ctr", phase: "VERIFY_AND_REVISE", read_only: false, draft_version: "v1",
  total_word_count: 20, selected_section_id: "sec-1", selected_section_word_count: 20,
  review_state: "clear", draft_approved_for_compile: false, total_note_count: 0, reviewer_note_count: 0, decision_note_count: 0,
  filter_mode: "section", query: "", truncated: false, advisories: [],
  sections: [{ section_id: "sec-1", index: 1, heading: "Intro", heading_subtitle: "", word_count: 20, note_count: 0, drafted: true }],
  paragraphs: [{
    section_id: "sec-1", section_index: 1, section_heading: "Intro", paragraph_index: 1,
    sentences: [{
      section_id: "sec-1", section_index: 1, section_heading: "Intro", sentence_id: "s1",
      paragraph_index: 1, sentence_index: 1, prose_text: "Urban trees cool streets.",
      display_text: "Urban trees cool streets.", citation_summary: "", citations: [], origin: "writer", notes: [],
    }],
  }],
};

const hostWin = {
  postMessage: (msg) => {
    if (msg && msg.method === "ui/initialize") {
      setImmediate(() => deliverMessage({
        jsonrpc: "2.0", id: msg.id,
        result: { protocolVersion: msg.params.protocolVersion, hostInfo: { name: "test", version: "1.0" }, hostCapabilities: { message: {} }, hostContext: { locale: "en", theme: "light" } },
      }));
    } else if (msg && msg.method === "tools/call") {
      if (msg.params.name === "essay_ui_draft_state") {
        setImmediate(() => deliverMessage({ jsonrpc: "2.0", id: msg.id, result: { isError: false, content: [], structuredContent: draftPayload } }));
        return;
      }
      pollCalls += 1;
      const resp = failNextPoll
        ? { isError: true, content: [] }
        : { isError: false, content: [], structuredContent: buildPayload() };
      setImmediate(() => deliverMessage({ jsonrpc: "2.0", id: msg.id, result: resp }));
    }
  },
};
win.parent = hostWin;
const sandbox = {
  window: win, document: doc, navigator: {}, Node: NodeBase, HTMLElement: NodeBase, HTMLInputElement: NodeBase, HTMLTextAreaElement: NodeBase, HTMLButtonElement: NodeBase, HTMLSelectElement: NodeBase, InputEvent: class InputEvent {},
  console: { log() {}, warn() {}, error() {}, debug() {} },
  setTimeout: fakeSetTimeout, clearTimeout: fakeClearTimeout,
  requestAnimationFrame: win.requestAnimationFrame, cancelAnimationFrame: win.cancelAnimationFrame,
  URL, AbortController, AbortSignal, Object, Array, Map, Set, Promise, RegExp, JSON, Math, Date, Number, String, Boolean, Error, TypeError, Symbol, WeakMap, WeakSet, parseInt, parseFloat, isNaN, isFinite, encodeURIComponent, decodeURIComponent, queueMicrotask,
  ResizeObserver: class { observe() {} disconnect() {} },
};

const flushMicro = () => new Promise((r) => setImmediate(() => setImmediate(r)));

(async () => {
  vm.runInNewContext(scriptSrc, sandbox);
  await flushMicro();
  await flushMicro();
  assert.ok(content.querySelector(".live-indicator") !== null, "Live indicator visible on active essay");
  const initialCalls = pollCalls;

  const firstTimer = findPollTimer();
  assert.ok(firstTimer !== null && firstTimer.ms === 5000, "5s live poll scheduled");

  const stageBeforeNoop = content.querySelector(".flow-stage");
  scheduledTimers.delete(firstTimer.id);
  firstTimer.fn();
  await flushMicro();
  await flushMicro();
  assert.equal(pollCalls, initialCalls + 1, "poll fired after 5s");
  assert.equal(content.querySelector(".flow-stage"), stageBeforeNoop, "unchanged fingerprint must not re-render DOM");

  tabSources.click();
  await flushMicro();
  assert.ok(content.textContent.includes("Urban Heat Mitigation"));
  currentSourceTitle = "Updated Urban Cooling Findings";
  const sourceUpdateTimer = findPollTimer();
  scheduledTimers.delete(sourceUpdateTimer.id);
  sourceUpdateTimer.fn();
  await flushMicro();
  await flushMicro();
  assert.equal(pollCalls, initialCalls + 2, "poll fired for source change");
  assert.ok(content.textContent.includes("Updated Urban Cooling Findings"), "complete fingerprint detects changes in sources[]");

  tabDraft.click();
  await flushMicro();
  await flushMicro();
  const sentEl = content.querySelector(".draft-sent-inline");
  assert.ok(sentEl !== null, "draft sentence rendered");
  sentEl.click();
  await flushMicro();
  assert.ok(content.querySelector(".draft-ask-drawer") !== null, "draftAskOpen drawer opened");
  const askGuardTimer = findPollTimer();
  assert.ok(askGuardTimer !== null);
  scheduledTimers.delete(askGuardTimer.id);
  askGuardTimer.fn();
  await flushMicro();
  assert.equal(pollCalls, initialCalls + 2, "poll skipped while draftAskOpen drawer is open");
  doc.dispatch("keydown", { key: "Escape" });
  tabProgress.click();
  await flushMicro();

  versionPickerBtn.click();
  assert.equal(versionPopover.hidden, false);
  const guardedTimer = findPollTimer();
  assert.ok(guardedTimer !== null);
  scheduledTimers.delete(guardedTimer.id);
  guardedTimer.fn();
  await flushMicro();
  assert.equal(pollCalls, initialCalls + 2, "poll skipped while version popover is open");
  doc.dispatch("keydown", { key: "Escape" });

  failNextPoll = true;
  const errTimer1 = findPollTimer();
  scheduledTimers.delete(errTimer1.id);
  errTimer1.fn();
  await flushMicro();
  await flushMicro();
  assert.equal(findPollTimer()?.ms, 15000, "first poll error backs off to 15s");

  const errTimer2 = findPollTimer();
  scheduledTimers.delete(errTimer2.id);
  errTimer2.fn();
  await flushMicro();
  await flushMicro();
  assert.equal(findPollTimer()?.ms, 30000, "second poll error backs off to 30s");

  failNextPoll = false;
  doc.visibilityState = "hidden";
  doc.dispatch("visibilitychange");
  assert.equal(findPollTimer(), null, "hidden tab cancels pending poll timer");

  currentDraftNum = 2;
  doc.visibilityState = "visible";
  doc.dispatch("visibilitychange");
  await flushMicro();
  await flushMicro();
  assert.ok(content.textContent.includes("Draft 2 saved"), "becoming visible runs quiet refresh and updates changed state");
  assert.equal(findPollTimer()?.ms, 5000, "successful poll resets interval to 5s");

  currentPhase = "COMPLETE";
  const completeTimer = findPollTimer();
  scheduledTimers.delete(completeTimer.id);
  completeTimer.fn();
  await flushMicro();
  await flushMicro();
  assert.equal(content.querySelector(".live-indicator"), null, "COMPLETE phase hides Live badge");
  assert.equal(findPollTimer(), null, "COMPLETE phase stops live polling");

  for (const fn of (winListeners.get("pagehide") || []).slice()) fn({});
  assert.equal(findPollTimer(), null, "pagehide cleans up polling");
})().catch((err) => { console.error(err); process.exit(1); });
"""
    )
    proc = subprocess.run(
        [node_bin, "-e", harness, str(bundle_js)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Live polling guard check failed:\n{proc.stderr}\n{proc.stdout}"


def test_compiled_sources_bundle_renders_citation_guardrails_provenance_and_refusals(
    tmp_path: Path,
) -> None:
    import shutil
    import subprocess

    from essay_ui import load_sources_html

    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node binary not available")

    html = load_sources_html(env={})
    script_match = re.search(r"(?is)<script>(.*?)</script>", html)
    assert script_match is not None
    bundle_js = tmp_path / "guardrails_bundle.js"
    bundle_js.write_text(script_match.group(1), encoding="utf-8")

    harness_path = REPO / "ui" / "sources" / "browser_test.mjs"
    dump_proc = subprocess.run(
        [node_bin, str(harness_path), "--dump-fixtures"],
        capture_output=True,
        text=True,
        check=True,
    )
    fixtures_file = tmp_path / "fixtures.json"
    fixtures_file.write_text(dump_proc.stdout, encoding="utf-8")

    runner = (
        _VM_DOM_SHELL_JS
        + r"""
const fixtures = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const winListeners = new Map();
const win = {
  document: doc, innerWidth: 1040, innerHeight: 900,
  setTimeout: () => 1, clearTimeout: () => {},
  matchMedia: () => ({ matches: false }),
  requestAnimationFrame: (cb) => { cb(0); return 1; }, cancelAnimationFrame: () => {}, scrollBy() {},
  addEventListener: (t, fn) => { if (!winListeners.has(t)) winListeners.set(t, []); winListeners.get(t).push(fn); },
  removeEventListener: () => {},
  parent: null,
  Node: NodeBase, HTMLElement: NodeBase, HTMLInputElement: NodeBase, HTMLTextAreaElement: NodeBase, HTMLButtonElement: NodeBase, HTMLSelectElement: NodeBase,
};
const deliverMessage = (data) => { for (const fn of (winListeners.get("message") || []).slice()) fn({ data, source: hostWin }); };
const hostWin = {
  postMessage: (msg) => {
    if (msg && msg.method === "ui/initialize") {
      setImmediate(() => deliverMessage({
        jsonrpc: "2.0", id: msg.id,
        result: { protocolVersion: msg.params.protocolVersion, hostInfo: { name: "test", version: "1.0" }, hostCapabilities: { message: {} }, hostContext: { locale: "en", theme: "light" } },
      }));
    } else if (msg && msg.method === "tools/call" && msg.params.name === "essay_ui_sources_state") {
      setImmediate(() => deliverMessage({
        jsonrpc: "2.0", id: msg.id,
        result: { isError: false, content: [], structuredContent: fixtures.sourcesState },
      }));
    }
  },
};
win.parent = hostWin;
const sandbox = {
  window: win, document: doc, navigator: {}, Node: NodeBase, HTMLElement: NodeBase, HTMLInputElement: NodeBase, HTMLTextAreaElement: NodeBase, HTMLButtonElement: NodeBase, HTMLSelectElement: NodeBase, InputEvent: class InputEvent {},
  console: { log() {}, warn() {}, error() {}, debug() {} },
  setTimeout: win.setTimeout, clearTimeout: win.clearTimeout,
  requestAnimationFrame: win.requestAnimationFrame, cancelAnimationFrame: win.cancelAnimationFrame,
  URL, AbortController, AbortSignal, Object, Array, Map, Set, Promise, RegExp, JSON, Math, Date, Number, String, Boolean, Error, TypeError, Symbol, WeakMap, WeakSet, parseInt, parseFloat, isNaN, isFinite, encodeURIComponent, decodeURIComponent, queueMicrotask,
  ResizeObserver: class { observe() {} disconnect() {} },
};
const findRow = (sid) => content.querySelectorAll(".source-row").find((n) => n.dataset && n.dataset.sourceId === sid) || null;
const flushMicro = () => new Promise((r) => setImmediate(() => setImmediate(r)));

(async () => {
  vm.runInNewContext(scriptSrc, sandbox);
  await flushMicro();
  await flushMicro();
  tabSources.click();
  await flushMicro();

  const row1 = findRow("S1");
  assert.ok(row1, "S1 row rendered");
  const prov1 = row1.querySelector(".cite-prov");
  assert.ok(prov1, "S1 provenance line rendered");
  assert.ok(prov1.textContent.includes("Harvard"), "S1 shows style label");
  assert.ok(prov1.textContent.includes("rule G2.1"), "S1 shows rule ID");
  assert.ok(prov1.textContent.includes("from Crossref"), "S1 shows Crossref origin");
  assert.ok(!prov1.textContent.includes("\u00b7"), "S1 provenance line uses no U+00B7");
  assert.strictEqual(row1.querySelector(".source-cite-meta"), null, "legacy .source-cite-meta removed");
  assert.strictEqual(row1.querySelector(".source-cite-callout"), null, "legacy .source-cite-callout removed");
  assert.strictEqual(row1.querySelector(".attention-item"), null, "S1 ready has no note");

  const row2 = findRow("S2");
  assert.ok(row2, "S2 row rendered");
  row2.querySelector(".source-row-toggle").click();
  await flushMicro();
  const row2Open = findRow("S2");
  const prov2 = row2Open.querySelector(".cite-prov");
  const note2 = row2Open.querySelector(".attention-item");
  assert.ok(prov2 && note2, "S2 provenance line and single note rendered");
  assert.ok(prov2.textContent.includes("rule G1.1"), "S2 shows rule ID");
  assert.ok(!prov2.textContent.includes("\u00b7"), "S2 provenance line uses no U+00B7");
  assert.ok(note2.textContent.includes("Needs input"), "S2 shows Needs input heading");
  assert.ok(
    note2.textContent.includes("Add publisher to finish this citation."),
    "S2 synthesizes missing fields sentence",
  );
  assert.ok(
    note2.textContent.includes("We couldn't match these details to a published record."),
    "S2 includes unverified line inside the same single note",
  );
  assert.strictEqual(row2Open.querySelectorAll(".attention-item").length, 1, "S2 renders one note");

  const row3 = findRow("S3");
  assert.ok(row3, "S3 row rendered");
  row3.querySelector(".source-row-toggle").click();
  await flushMicro();
  const row3Open = findRow("S3");
  const prov3 = row3Open.querySelector(".cite-prov");
  const note3 = row3Open.querySelector(".attention-item");
  const manualDetails = row3Open.querySelector("details.manual-entry");
  assert.ok(prov3 && note3 && manualDetails, "S3 provenance, note, and Enter manually disclosure rendered");
  assert.ok(!prov3.textContent.includes("rule "), "S3 unsupported section omits rule ID");
  assert.ok(!prov3.textContent.includes("\u00b7"), "S3 provenance line uses no U+00B7");
  assert.ok(note3.textContent.includes("Not supported in Harvard"), "S3 shows refusal title");
  assert.ok(
    note3.textContent.includes("not supported by the verified citation kernel"),
    "S3 shows plain-English refusal reason",
  );
  assert.strictEqual(row3Open.querySelector(".source-ref-block"), null, "S3 hides reference box");
  assert.strictEqual(note3.contains(manualDetails), false, "Enter manually sits below the note");
  assert.ok(manualDetails.textContent.includes("Enter manually"), "Enter manually summary visible");
})().catch((err) => { console.error(err); process.exit(1); });
"""
    )
    proc = subprocess.run(
        [node_bin, "-e", runner, str(bundle_js), str(fixtures_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Compiled sources guardrail UI check failed:\n{proc.stderr}\n{proc.stdout}"
    )
