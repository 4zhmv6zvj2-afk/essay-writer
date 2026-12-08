from __future__ import annotations

import importlib.util
from pathlib import Path

from essay_writer import (
    citation_limits,
    draft_from_review,
    saved_sources,
    sources_cited,
    textutil,
    word,
)

ROOT = Path(__file__).resolve().parents[1]


def _load_tool(name: str):
    path = ROOT / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"deleted_reader_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_prose_citation_reader_and_word_lists_are_deleted():
    for name in (
        "cite_sightings",
        "citation_records",
        "citation_tokens",
        "without_narrative_citations",
        "in_text_forms",
        "token_allowed",
        "_NON_PERSON",
        "_TITLES",
        "_PARTICLES",
        "_narrative_spans",
        "_narrative_attempts",
        "CiteSighting",
        "CitationRecord",
    ):
        assert not hasattr(textutil, name), name

    for name in (
        "PAREN",
        "YEAR",
        "fold_name",
        "family_name",
        "prepare_word_citations",
        "_strip_counted_citations",
        "sentences",
        "norm_space",
    ):
        assert hasattr(textutil, name), name

    assert textutil._strip_counted_citations("Smith (2020) [@S1]") == "Smith (2020)      "


def test_word_plain_citations_plain_prose_and_convert_old_draft(tmp_path: Path):
    convert_old_draft = _load_tool("convert_old_draft")
    citation_report = _load_tool("citation_report")

    assert word._find_plain_citations("(Smith, 2020)") == ["(Smith, 2020)"]
    assert word._find_plain_citations("Smith (2020)") == ["Smith (2020)"]
    assert word._find_plain_citations("Smith (2020, p. 12)") == ["Smith (2020, p. 12)"]
    assert word._find_plain_citations("(1922)") == []
    assert word._find_plain_citations("[@S1]") == []
    assert not hasattr(word, "_NARRATIVE_PAGE_RE")

    prose = draft_from_review._plain_prose("Smith (2020) argued [@S1].")
    assert "smith" in prose
    assert "s1" not in prose

    record, listed = convert_old_draft.convert_text(
        "Smith (2020) argued.",
        [{"short_id": "S1", "source_id": "src-1", "in_text": "(Smith, 2020)"}],
    )
    assert listed == []
    assert record["sections"] == [{"heading": "", "paragraphs": ["Smith (2020) argued."]}]

    sample = tmp_path / "draft.md"
    sample.write_text("Smith (2020) argued.\n", encoding="utf-8")
    report = citation_report.render(sample)
    assert "sighting\t(2020)" in report
    assert "sightings\tnone" not in report


def test_exact_short_form_matching_and_readme_citation_policy():
    sources = [
        {
            "id": "src-1",
            "author": "Smith, A.",
            "year": "2020",
            "in_text": "(Smith et al., 2020)",
        }
    ]
    assert citation_limits._source_for("src-1", sources) == sources[0]
    assert citation_limits._source_for("smith et al., 2020", sources) == sources[0]
    assert citation_limits._source_for("smith, 2020", sources) is None

    assert sources_cited._short_match("smith et al., 2020", sources[0]) is True
    assert sources_cited._short_match("smith, 2020", sources[0]) is False

    assert saved_sources._wording_matches("smith, 2020", sources[0]) is False

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    policy = readme.split("## Citation policy", 1)[1].split("## ", 1)[0]
    assert "12 distinct works per 1,000 words" in policy
    assert "source marker" in policy
    assert "Word citation field" in policy
    assert "surname and year written in the essay is not a citation" in policy
    assert "non-person list" not in policy
    assert "shouted surname" not in policy
