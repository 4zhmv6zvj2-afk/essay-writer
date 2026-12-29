"""Direct unit tests for Camp Cite generate() pipeline helpers and re-exports."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from camp_cite import _engine_generate as eg
from camp_cite import engine
from camp_cite.model import (
    Contributor,
    FieldProvenance,
    PartialDate,
    SourceCard,
    SourceType,
)


class _StubResolver:
    """In-memory MetadataResolver stub recording every lookup call."""

    def __init__(
        self,
        *,
        by_doi: dict[str, SourceCard] | None = None,
        by_query: dict[str, list[SourceCard]] | None = None,
    ) -> None:
        self.by_doi = by_doi or {}
        self.by_query = by_query or {}
        self.doi_calls: list[str] = []
        self.query_calls: list[tuple[str, str, int | None]] = []

    def resolve_doi(self, doi: str) -> SourceCard | None:
        self.doi_calls.append(doi)
        return self.by_doi.get(doi)

    def resolve_query(
        self, *, title: str, author: str = "", year: int | None = None
    ) -> list[SourceCard]:
        self.query_calls.append((title, author, year))
        return list(self.by_query.get(title, ()))


def _author(family: str = "Smith", given: str = "Alice") -> Contributor:
    return Contributor(family=family, given=given)


def _complete_journal_card(source_id: str = "S1", **overrides: Any) -> SourceCard:
    base: dict[str, Any] = {
        "source_id": source_id,
        "source_type": SourceType.JOURNAL_ARTICLE,
        "authors": (_author(),),
        "published_date": PartialDate(year=2022),
        "title": "Testing citation engines",
        "container_title": "Journal of Examples",
        "volume": "10",
        "issue": "2",
        "pages": "15-30",
        "doi": "10.1000/example.2022",
    }
    base.update(overrides)
    return SourceCard(**base)


def test_reexport_identity_on_engine() -> None:
    for name in (
        "GeneratedSourceOutput",
        "GenerateResult",
        "TextDraftInput",
        "generate",
        "_PLACEHOLDER_RE",
        "_NON_REGISTRY_TITLE_TYPES",
        "_looks_like_doi_string",
        "_card_from_input",
        "_merge_resolved_card",
    ):
        assert getattr(engine, name) is getattr(eg, name)


def test_tag_user_provenance_covers_all_field_categories() -> None:
    card = SourceCard(
        source_id="S1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(_author(),),
        descriptors=("audio",),
        published_date=PartialDate(year=2023),
        conference_date=PartialDate(year=2022),
        title="Sample title",
        subtitle="   ",
        legal_citation="[2023] UKSC 1",
        doi="10.1000/sample",
        field_provenance={"title": FieldProvenance.CROSSREF},
    )

    tagged = eg._tag_user_provenance(card)

    assert tagged.field_provenance["title"] == FieldProvenance.CROSSREF
    assert tagged.field_provenance["authors"] == FieldProvenance.USER_SUPPLIED
    assert tagged.field_provenance["descriptors"] == FieldProvenance.USER_SUPPLIED
    assert tagged.field_provenance["published_date"] == FieldProvenance.USER_SUPPLIED
    assert tagged.field_provenance["conference_date"] == FieldProvenance.USER_SUPPLIED
    assert tagged.field_provenance["legal_citation"] == FieldProvenance.USER_SUPPLIED
    assert tagged.field_provenance["doi"] == FieldProvenance.USER_SUPPLIED
    assert "subtitle" not in tagged.field_provenance
    assert "editors" not in tagged.field_provenance
    assert "accessed_date" not in tagged.field_provenance


def test_card_from_input_variants_and_errors() -> None:
    card_in = _complete_journal_card(source_id="")
    card_out, bare = eg._card_from_input(card_in, 2)
    assert card_out.source_id == "S3"
    assert bare is False
    assert card_out.field_provenance["title"] == FieldProvenance.USER_SUPPLIED

    doi_card, bare_doi = eg._card_from_input("https://doi.org/10.1000/xyz", 0)
    assert bare_doi is True
    assert doi_card.source_type == SourceType.JOURNAL_ARTICLE
    assert doi_card.doi == "10.1000/xyz"

    url_card, bare_url = eg._card_from_input("https://example.org/post", 1)
    assert bare_url is True
    assert url_card.source_type == SourceType.WEBPAGE
    assert url_card.url == "https://example.org/post"

    title_card, bare_title = eg._card_from_input("Plain Example Title", 4)
    assert bare_title is True
    assert title_card.source_type == SourceType.OTHER
    assert title_card.title == "Plain Example Title"
    assert title_card.source_id == "S5"

    mapped_card, bare_map = eg._card_from_input(
        {"source_id": 42, "source_type": "book", "title": "Mapped Book"}, 0
    )
    assert bare_map is False
    assert mapped_card.source_id == "42"
    assert mapped_card.field_provenance["title"] == FieldProvenance.USER_SUPPLIED

    bool_id_card, _ = eg._card_from_input({"source_id": True, "title": "Bool ID"}, 3)
    assert bool_id_card.source_id == "S4"

    with pytest.raises(ValueError, match="cannot be empty"):
        eg._card_from_input("   ", 0)

    with pytest.raises(TypeError, match="Unsupported source entry type"):
        eg._card_from_input(123, 1)  # type: ignore[arg-type]


def test_merge_resolved_card_preserves_user_fields_and_flags_retraction() -> None:
    user = SourceCard(
        source_id="S1",
        source_type=SourceType.OTHER,
        title="User title",
        field_provenance={"title": FieldProvenance.USER_SUPPLIED},
    )
    resolved = SourceCard(
        source_id="R1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(_author("Jones", "Bob"),),
        published_date=PartialDate(year=2021),
        title="Resolved title",
        container_title="Example Review",
        volume="5",
        doi="10.1000/res",
        retracted=True,
        retraction_doi="10.1000/retract",
        field_provenance={"container_title": FieldProvenance.CROSSREF},
    )

    merged = eg._merge_resolved_card(user, resolved)
    assert merged.source_type == SourceType.JOURNAL_ARTICLE
    assert merged.title == "User title"
    assert merged.authors == (_author("Jones", "Bob"),)
    assert merged.container_title == "Example Review"
    assert merged.volume == "5"
    assert merged.retracted is True
    assert merged.retraction_doi == "10.1000/retract"
    assert merged.field_provenance["title"] == FieldProvenance.USER_SUPPLIED
    assert merged.field_provenance["container_title"] == FieldProvenance.CROSSREF
    assert merged.field_provenance["volume"] == FieldProvenance.INFERRED

    typed_user = replace(user, source_type=SourceType.BOOK)
    kept = eg._merge_resolved_card(typed_user, resolved, allow_source_type_override=False)
    assert kept.source_type == SourceType.BOOK
    overridden = eg._merge_resolved_card(typed_user, resolved, allow_source_type_override=True)
    assert overridden.source_type == SourceType.JOURNAL_ARTICLE


def test_needs_resolution_rules() -> None:
    assert eg._needs_resolution(_complete_journal_card()) is False
    assert eg._needs_resolution(_complete_journal_card(container_title="")) is True

    case_no_doi = SourceCard(
        source_id="C1",
        source_type=SourceType.CASE_LAW,
        title="Smith v Jones",
    )
    assert eg._needs_resolution(case_no_doi) is False

    case_with_doi = SourceCard(
        source_id="C2",
        source_type=SourceType.CASE_LAW,
        title="Smith v Jones",
        doi="10.1000/case",
    )
    assert eg._needs_resolution(case_with_doi) is True

    complete_software = SourceCard(
        source_id="SW1",
        source_type=SourceType.SOFTWARE,
        authors=(_author("Dev", "Dan"),),
        published_date=PartialDate(year=2024),
        title="Tool",
        doi="10.1000/sw",
    )
    assert eg._needs_resolution(complete_software) is False


def test_generate_offline_dedup_warnings_and_docx_export(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least one source"):
        eg.generate([])

    c1 = _complete_journal_card(source_id="S1", retracted=True)
    c2 = _complete_journal_card(source_id="S1", title="Second paper", authors=(_author("Lee"),))
    out_path = tmp_path / "refs.docx"

    result = eg.generate(
        [c1, c2, "Unresolved bare title"],
        style_id="apa7",
        output_docx=out_path,
    )

    assert result.used_online_lookup is False
    assert out_path.exists()
    assert result.output_docx == str(out_path)
    assert {c.source_id for c in result.citations} == {"S1", "S1_2", "S3"}
    assert any("S1: Retracted work flagged." in w for w in result.warnings)
    assert result.before_you_submit
    assert all(isinstance(c.field_provenance, MappingProxyType) for c in result.citations)
    assert all("[missing" not in e.text.casefold() for e in result.entries)


def test_generate_online_resolution_skips_non_registry_titles() -> None:
    resolved_doi = _complete_journal_card(source_id="R1", title="Resolved by DOI")
    resolved_query = _complete_journal_card(source_id="R2", title="Query Paper", doi="")
    resolver = _StubResolver(
        by_doi={"10.1000/example.2022": resolved_doi},
        by_query={"Query Paper": [resolved_query]},
    )

    result = eg.generate(
        [
            "10.1000/example.2022",
            "Query Paper",
            "Missing Bare Title",
            SourceCard(source_id="LAW1", source_type=SourceType.LEGISLATION, title="Example Act"),
        ],
        style_id="harvard_ctr",
        resolver=resolver,
    )

    assert result.used_online_lookup is True
    assert resolver.doi_calls == ["10.1000/example.2022"]
    assert [title for title, _, _ in resolver.query_calls] == ["Query Paper", "Missing Bare Title"]
    assert any("S3: Online lookup found no matching" in w for w in result.warnings)
    assert not any("Example Act" in title for title, _, _ in resolver.query_calls)


def test_generate_sanitizes_bare_lookup_miss_warning_and_dedupes_source_card_authors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolver = _StubResolver()
    bare_card = SourceCard(
        source_id="miss\x9b\u034f\U000e01001",
        source_type=SourceType.JOURNAL_ARTICLE,
        title="Unfound Paper",
    )
    monkeypatch.setattr(eg, "_card_from_input", lambda _raw, _idx: (bare_card, True))
    res_miss = eg.generate(["Unfound Paper"], style_id="harvard_ctr", resolver=resolver)
    assert res_miss.warnings == ("miss1: Online lookup found no matching bibliographic record.",)
    monkeypatch.undo()

    dup_card = _complete_journal_card(
        source_id="D1",
        authors=(_author("Fletcher", "N."), _author("Fletcher", "N"), _author("Fletcher", "N.")),
    )
    coerced, _ = eg._card_from_input(dup_card, 0)
    assert len(coerced.authors) == 1
    assert coerced.authors[0].given == "N."
