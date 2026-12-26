"""End-to-end integration tests for APA 7th Edition across Essay Writer."""

from __future__ import annotations

from pathlib import Path

import pytest

from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    RubricRow,
    WordBand,
    content_sha256,
)


def _legacy_contract_dict() -> dict[str, object]:
    return {
        "schema_version": 2,
        "brief_sha256": "a" * 64,
        "rubric_sha256": None,
        "genre": "essay",
        "question": "Evaluate urban transit resilience.",
        "word_band": {
            "min_words": 1800,
            "max_words": 2200,
            "target_words": 2000,
            "tolerance": 0.1,
            "exclude_in_text_citations": False,
        },
        "cover_spec": {
            "required_fields": ["Module code", "Word count"],
            "optional_fields": [],
            "title_required": True,
            "registration_required": False,
            "layout_justified": True,
            "anonymous_marking": False,
            "field_values": {},
        },
        "required_headings": ["Introduction", "Analysis", "Conclusion"],
        "rubric_criteria": [
            {
                "criterion": "Critical analysis",
                "weight_percent": 50.0,
                "top_band_description": "Sustained critical engagement.",
            }
        ],
        "gather_floor": 6,
    }


def _legacy_evidence_record_dict() -> dict[str, object]:
    return {
        "source_id": "S1",
        "title": "Urban transit resilience under climate stress",
        "authors": ["Smith, Alice", "Jones, Brian"],
        "year": "2020",
        "doi": "10.1234/utr.2020",
        "locator": "uploads/MOD1001/smith2020.pdf",
        "printed_pages": ["12", "13"],
        "quotes": [],
        "key_findings": ["Transit networks recover faster with redundant corridors."],
        "retracted": False,
        "file_sha256": "b" * 64,
        "journal": "Journal of Urban Policy",
        "volume": "12",
        "issue": "3",
        "pages": "45-60",
        "publisher": None,
        "place": None,
        "edition": None,
        "url": None,
        "accessed": None,
        "source_type": "journal_article",
    }


class TestSparseHashSafeIR:
    def test_legacy_contract_preserves_exact_sha256(self) -> None:
        raw = _legacy_contract_dict()
        expected_sha = content_sha256(raw)

        loaded = AssignmentContract.from_dict(raw)
        assert loaded.referencing_style == "harvard_ctr"
        assert "referencing_style" not in loaded.to_dict()
        assert loaded.content_sha256() == expected_sha

    @pytest.mark.parametrize(
        ("raw_style", "expected"),
        [
            ("harvard", "harvard_ctr"),
            ("harvard_ctr", "harvard_ctr"),
            ("Harvard (Cite Them Right, UK)", "harvard_ctr"),
            ("apa", "apa7"),
            ("apa7", "apa7"),
            ("APA 7", "apa7"),
            ("APA 7th", "apa7"),
            ("APA 7th ed.", "apa7"),
            ("APA 7th Edition", "apa7"),
            ("APA 7th Edition.", "apa7"),
        ],
    )
    def test_contract_referencing_style_normalization(self, raw_style: str, expected: str) -> None:
        contract = AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Evaluate urban transit resilience.",
            word_band=WordBand(min_words=1800, max_words=2200, target_words=2000),
            cover_spec=CoverSpec(
                required_fields=("Module code",),
                field_values=(("Module code", "PSY3001"),),
            ),
            required_headings=("Introduction",),
            rubric_criteria=(RubricRow("Analysis", 100.0, "Strong"),),
            gather_floor=4,
            referencing_style=raw_style,  # type: ignore[arg-type]
        )
        assert contract.referencing_style == expected
        serialized = contract.to_dict()
        if expected == "harvard_ctr":
            assert "referencing_style" not in serialized
        else:
            assert serialized["referencing_style"] == "apa7"
            roundtripped = AssignmentContract.from_dict(serialized)
            assert roundtripped.referencing_style == "apa7"
            assert roundtripped.content_sha256() == contract.content_sha256()

    def test_contract_rejects_unknown_referencing_style(self) -> None:
        with pytest.raises(ValueError, match="referencing_style"):
            AssignmentContract(
                brief_sha256="a" * 64,
                rubric_sha256=None,
                genre="essay",
                question="Evaluate urban transit resilience.",
                word_band=WordBand(min_words=1800, max_words=2200, target_words=2000),
                cover_spec=CoverSpec(required_fields=()),
                required_headings=(),
                rubric_criteria=(),
                gather_floor=4,
                referencing_style="chicago",  # type: ignore[arg-type]
            )

    def test_legacy_evidence_catalog_preserves_exact_sha256(self) -> None:
        raw_rec = _legacy_evidence_record_dict()
        legacy_catalog_sha = content_sha256({"records": [raw_rec]})

        loaded_catalog = EvidenceCatalog.from_dict(
            {
                "records": [raw_rec],
                "catalog_sha256": legacy_catalog_sha,
            }
        )
        assert loaded_catalog.catalog_sha256 == legacy_catalog_sha
        rec_dict = loaded_catalog.by_id("S1").to_dict()
        for sparse_key in (
            "editors",
            "translators",
            "published_date",
            "article_number",
            "subtitle",
            "container_title_short",
            "institution",
            "genre",
            "report_number",
            "organisation_abbreviation",
            "is_dynamic_web",
            "isbn",
            "issn",
            "pmid",
            "arxiv_id",
            "version",
            "archive",
            "short_title",
            "handle",
            "descriptors",
            "translated_title",
            "part_label",
            "jurisdiction",
            "legal_citation",
            "court",
            "archive_id",
            "conference_name",
            "conference_location",
            "conference_date",
            "other_contributors",
        ):
            assert sparse_key not in rec_dict

    def test_enriched_evidence_record_roundtrip(self) -> None:
        rec = EvidenceRecord(
            source_id="S2",
            title="Global climate adaptation",
            authors=("World Health Organization",),
            year="2023",
            editors=("Editor, Jane",),
            translators=("Translator, John",),
            published_date="2023-05-14",
            article_number="e012345",
            subtitle="A policy synthesis",
            container_title_short="Glob. Clim.",
            institution="World Health Organization",
            genre="Technical report",
            report_number="WHO-2023-09",
            organisation_abbreviation="WHO",
            is_dynamic_web=True,
            isbn="978-0-12-345678-9",
            issn="1234-5678",
            pmid="12345678",
            arxiv_id="2305.01234",
            version="2.1",
            archive="OSF Preprints",
            source_type="report",
        )
        payload = rec.to_dict()
        assert payload["organisation_abbreviation"] == "WHO"
        assert payload["is_dynamic_web"] is True
        reloaded = EvidenceRecord.from_dict(payload)
        assert reloaded == rec


class TestCampCiteAdapter:
    def test_evidence_record_to_source_card_preserves_rich_fields_without_invention(self) -> None:
        from camp_cite import SourceType
        from essay_writer.citations.camp_cite_adapter import (
            evidence_record_to_source_card,
            get_essay_style,
            source_mapping_to_card,
            style_display_name,
        )

        assert style_display_name("harvard_ctr") == "Harvard (Cite Them Right, UK)"
        assert style_display_name("apa7") == "APA 7th Edition"
        assert get_essay_style("apa7").metadata.display_name == "APA 7th Edition"

        rec = EvidenceRecord(
            source_id="S1",
            title="Urban transit resilience",
            authors=("World Health Organization",),
            year="2023",
            published_date="2023-05-14",
            subtitle="Regional benchmarks",
            journal="Global Health Policy",
            container_title_short="Glob. Health Policy",
            volume="12",
            issue="3",
            pages="45-60",
            doi="10.1234/ghp.2023.01",
            organisation_abbreviation="WHO",
            source_type="journal-article",
            issn="1234-5678",
        )
        card = evidence_record_to_source_card(rec)
        assert card.source_id == "S1"
        assert card.source_type == SourceType.JOURNAL_ARTICLE
        assert len(card.authors) == 1
        assert card.authors[0].is_organisation is True
        assert card.authors[0].organisation_abbreviation == "WHO"
        assert card.published_date is not None
        assert (card.published_date.year, card.published_date.month, card.published_date.day) == (
            2023,
            5,
            14,
        )
        assert card.subtitle == "Regional benchmarks"
        assert card.container_title == "Global Health Policy"
        assert card.container_title_short == "Glob. Health Policy"
        assert card.issn == "1234-5678"
        # Unspecified fields remain cleanly empty (zero invention)
        assert card.publisher == ""
        assert card.publisher_place == ""
        assert card.isbn == ""

        # Verify source_mapping_to_card fixes the "source_type" vs "type" mismatch
        mapped = source_mapping_to_card(
            {
                "source_id": "S2",
                "title": "Modern research design",
                "authors": ["Smith, Alice"],
                "year": "2021",
                "source_type": "book",
                "publisher": "Academic Press",
                "place": "London",
            }
        )
        assert mapped.source_type == SourceType.BOOK
        assert mapped.publisher == "Academic Press"

        # Negative tests: organisation_abbreviation must never convert any non-org contributor
        # (including personal authors with given names, surname-only, mononyms, or family-only dicts)
        personal_with_org_abbr = source_mapping_to_card(
            {
                "source_id": "S3",
                "title": "Personal study",
                "authors": ["Smith, Alice"],
                "year": "2022",
                "organisation_abbreviation": "WHO",
            }
        )
        assert len(personal_with_org_abbr.authors) == 1
        assert personal_with_org_abbr.authors[0].is_organisation is False
        assert personal_with_org_abbr.authors[0].family == "Smith"
        assert personal_with_org_abbr.authors[0].given == "Alice"
        assert personal_with_org_abbr.authors[0].organisation_abbreviation is None

        for raw_non_org in (
            evidence_record_to_source_card(
                EvidenceRecord(
                    source_id="S4",
                    title="Surname-only study",
                    authors=("Smith",),
                    year="2022",
                    organisation_abbreviation="WHO",
                )
            ),
            evidence_record_to_source_card(
                EvidenceRecord(
                    source_id="S5",
                    title="Classical treatise",
                    authors=("Plato",),
                    year="2022",
                    organisation_abbreviation="WHO",
                )
            ),
            source_mapping_to_card(
                {
                    "source_id": "S6",
                    "title": "Dict surname-only study",
                    "authors": [{"family": "Smith"}],
                    "year": "2022",
                    "organisation_abbreviation": "WHO",
                }
            ),
        ):
            assert len(raw_non_org.authors) == 1
            assert raw_non_org.authors[0].is_organisation is False
            assert raw_non_org.authors[0].organisation_abbreviation is None

        # Rich date ranges, original_date/original_title, and structured contributors
        rich_rec = EvidenceRecord(
            source_id="S7",
            title="The interpretation of dreams",
            authors=("Freud, Sigmund",),
            year="2021",
            published_date="2021-05-14/2021-05-16",
            original_date="1908",
            original_title="Die Traumdeutung",
            publisher="Academic Press",
            source_type="book",
        )
        rich_card = evidence_record_to_source_card(rich_rec)
        assert rich_card.published_date is not None
        assert (
            rich_card.published_date.year,
            rich_card.published_date.month,
            rich_card.published_date.day,
            rich_card.published_date.end_day,
        ) == (2021, 5, 14, 16)
        assert rich_card.original_date is not None and rich_card.original_date.year == 1908
        assert rich_card.original_title == "Die Traumdeutung"

        mapped_rich = source_mapping_to_card(
            {
                "source_id": "S8",
                "title": "Mental health brief",
                "authors": [
                    {
                        "organisation": "National Institute of Mental Health",
                        "organisation_abbreviation": "NIMH",
                        "parent_organisation": "U.S. Department of Health and Human Services",
                    }
                ],
                "published_date": "2024-05\u201306",
                "original_date": "1999",
                "original_title": "Original brief",
                "source_type": "report",
            }
        )
        assert mapped_rich.authors[0].is_organisation is True
        assert mapped_rich.authors[0].organisation_abbreviation == "NIMH"
        assert (
            mapped_rich.authors[0].parent_organisation
            == "U.S. Department of Health and Human Services"
        )
        assert mapped_rich.published_date is not None
        assert (mapped_rich.published_date.month, mapped_rich.published_date.end_month) == (5, 6)
        assert mapped_rich.original_date is not None and mapped_rich.original_date.year == 1999
        assert mapped_rich.original_title == "Original brief"

        # Invalid ISO month "2024-13" must not be misparsed as end_year=13
        bad_month_card = evidence_record_to_source_card(
            EvidenceRecord(
                source_id="S9",
                title="Invalid month check",
                authors=("Lee, Sam",),
                year="2024",
                published_date="2024-13",
                source_type="magazine",
            )
        )
        assert bad_month_card.published_date is not None
        assert bad_month_card.published_date.year == 2024
        assert bad_month_card.published_date.month is None
        assert bad_month_card.published_date.end_year is None


class TestResolverMetadataFunnel:
    def test_crossref_extracts_rich_fields_without_invention(self) -> None:
        from essay_writer.research import resolvers

        msg = {
            "DOI": "10.1234/book.2022.01",
            "type": "book-chapter",
            "title": ["Climate Governance"],
            "subtitle": ["Institutions and Adaptation"],
            "container-title": ["Handbook of Environmental Policy"],
            "short-container-title": ["Handb. Environ. Policy"],
            "volume": "2",
            "issue": "1",
            "page": "101-125",
            "article-number": "e44210",
            "publisher": "Academic Press",
            "publisher-location": "London",
            "institution": [{"name": "Institute for Climate Research"}],
            "ISBN": ["978-0-12-345678-9"],
            "ISSN": ["2049-3630"],
            "issued": {"date-parts": [[2022, 6, 15]]},
            "editor": [
                {"family": "Patel", "given": "Priya"},
                {"family": "O'Connor", "given": "Liam"},
            ],
            "translator": [{"family": "Dupont", "given": "Marie"}],
        }
        rec = resolvers.crossref_lookup(
            "Climate Governance",
            fetch=lambda _q: {"message": {"items": [msg]}},
        )
        assert rec is not None
        assert rec["doi"] == "10.1234/book.2022.01"
        assert rec["source_type"] == "book-chapter"
        assert rec["subtitle"] == "Institutions and Adaptation"
        assert rec["container"] == "Handbook of Environmental Policy"
        assert rec["container_title_short"] == "Handb. Environ. Policy"
        assert rec["published_date"] == "2022-06-15"
        assert rec["isbn"] == "978-0-12-345678-9"
        assert rec["issn"] == "2049-3630"
        assert rec["institution"] == "Institute for Climate Research"
        assert rec["article_number"] == "e44210"
        assert rec["editors"] == ["Patel, Priya", "O'Connor, Liam"]
        assert rec["translators"] == ["Dupont, Marie"]

        # Sparse payload must not invent missing fields
        sparse = resolvers.crossref_lookup(
            "Minimal Study",
            fetch=lambda _q: {
                "message": {"items": [{"DOI": "10.5555/minimal", "title": ["Minimal Study"]}]}
            },
        )
        assert sparse is not None
        assert sparse["doi"] == "10.5555/minimal"
        for absent in (
            "editors",
            "translators",
            "published_date",
            "subtitle",
            "container_title_short",
            "isbn",
            "issn",
            "institution",
            "source_type",
        ):
            assert absent not in sparse

    def test_openalex_extracts_rich_fields_without_invention(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from essay_writer.research import resolvers

        work = {
            "title": "Climate Adaptation Metrics",
            "publication_year": 2023,
            "doi": "https://doi.org/10.1234/oa.2023.77",
            "type_crossref": "journal-article",
            "publication_date": "2023-03-09",
            "biblio": {
                "volume": "14",
                "issue": "2",
                "first_page": "88",
                "last_page": "104",
            },
            "primary_location": {
                "source": {
                    "display_name": "Journal of Climate Adaptation",
                    "abbreviated_title": "J. Clim. Adapt.",
                    "issn_l": "1999-1234",
                    "host_organization_name": "Springer Nature",
                },
                "landing_page_url": "https://example.org/oa-article",
            },
        }
        monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
        monkeypatch.setattr(resolvers, "_lookup_json", lambda _url: {"results": [work]})
        rec = resolvers.openalex_lookup("Climate Adaptation Metrics", year=2023)
        assert rec is not None
        assert rec["doi"] == "10.1234/oa.2023.77"
        assert rec["source_type"] == "journal-article"
        assert rec["published_date"] == "2023-03-09"
        assert rec["container"] == "Journal of Climate Adaptation"
        assert rec["container_title_short"] == "J. Clim. Adapt."
        assert rec["issn"] == "1999-1234"
        assert rec["publisher"] == "Springer Nature"
        assert rec["volume"] == "14"
        assert rec["issue"] == "2"
        assert rec["pages"] == "88-104"


class TestBriefReferencingDetection:
    def test_detects_apa7_cleanly_without_unsupported_notice(self) -> None:
        from essay_writer.brief.assignment_gate import (
            detect_referencing_styles,
            referencing_style_notice,
        )

        brief = (
            "Genre: essay\nQuestion: Evaluate clinical adherence.\nReferencing: APA 7th edition.\n"
        )
        det = detect_referencing_styles(brief)
        assert det["supported_styles"] == ["apa7"]
        assert det["choice_required"] is False
        assert det["unsupported_styles"] == []
        assert det["edition_mismatch"] is None
        assert det["recommended_style"] == "apa7"
        assert det["recommended_display_name"] == "APA 7th Edition"
        assert referencing_style_notice(brief) is None

    def test_detects_harvard_cleanly(self) -> None:
        from essay_writer.brief.assignment_gate import (
            detect_referencing_styles,
            referencing_style_notice,
        )

        brief = "Genre: report\nQuestion: Evaluate firm strategy.\nUse Cite Them Right Harvard referencing.\n"
        det = detect_referencing_styles(brief)
        assert det["supported_styles"] == ["harvard_ctr"]
        assert det["choice_required"] is False
        assert det["unsupported_styles"] == []
        assert det["edition_mismatch"] is None
        assert det["recommended_style"] == "harvard_ctr"
        assert det["recommended_display_name"] == "Harvard (Cite Them Right, UK)"
        assert referencing_style_notice(brief) is None

    @pytest.mark.parametrize(
        "brief",
        [
            "Referencing: Harvard or APA 7th.\n",
            "Use Harvard / APA referencing throughout.\n",
            "Use Harvard/APA referencing.\n",
        ],
    )
    def test_mixed_harvard_and_apa_sets_choice_required(self, brief: str) -> None:
        from essay_writer.brief.assignment_gate import (
            detect_referencing_styles,
            referencing_style_notice,
        )

        det = detect_referencing_styles(brief)
        assert det["choice_required"] is True
        assert det["supported_styles"] == ["harvard_ctr", "apa7"]
        assert det["unsupported_styles"] == []
        assert det["edition_mismatch"] is None
        assert referencing_style_notice(brief) is None

    @pytest.mark.parametrize(
        ("brief", "expected_edition"),
        [
            (
                "Genre: essay\nQuestion: Evaluate therapy outcomes.\nReferencing: APA 6th edition.\n",
                "APA 6th",
            ),
            (
                "Genre: essay\nQuestion: Evaluate therapy outcomes.\nReferencing: APA 9th edition.\n",
                "APA 9th",
            ),
            (
                "Genre: essay\nQuestion: Evaluate therapy outcomes.\nUse APA 9 for all citations.\n",
                "APA 9th",
            ),
        ],
    )
    def test_non_7th_apa_edition_triggers_edition_mismatch_warning(
        self, brief: str, expected_edition: str
    ) -> None:
        from essay_writer.brief.assignment_gate import (
            detect_referencing_styles,
            referencing_style_notice,
        )

        det = detect_referencing_styles(brief)
        assert det["edition_mismatch"] == expected_edition
        assert det["recommended_style"] == "apa7"
        assert det["recommended_display_name"] == "APA 7th Edition"
        notice = referencing_style_notice(brief)
        assert notice is not None
        assert expected_edition in notice
        assert "APA 7th Edition" in notice

    @pytest.mark.parametrize(
        ("brief", "expected_style"),
        [
            ("Follow OSCOLA for legal citations.", "OSCOLA"),
            ("Referencing: Vancouver.", "Vancouver"),
            ("Referencing style: Chicago.", "Chicago"),
            ("Use IEEE referencing throughout.", "IEEE"),
            ("All citations must follow MLA 9th edition.", "MLA"),
        ],
    )
    def test_unsupported_styles_warn_honestly(self, brief: str, expected_style: str) -> None:
        from essay_writer.brief.assignment_gate import (
            detect_referencing_styles,
            referencing_style_notice,
        )

        det = detect_referencing_styles(brief)
        assert any(expected_style.casefold() in s.casefold() for s in det["unsupported_styles"])
        notice = referencing_style_notice(brief)
        assert notice is not None
        assert expected_style.casefold() in notice.casefold()
        assert "Harvard (Cite Them Right, UK)" in notice
        assert "APA 7th Edition" in notice

    def test_negative_guards_hbr_negation_and_cities(self) -> None:
        from essay_writer.brief.assignment_gate import (
            detect_referencing_styles,
            referencing_style_notice,
        )

        # HBR guard: Harvard Business Review is NOT a Harvard referencing ask
        hbr = "Question: Analyse the Harvard Business Review case on Zara.\nReferencing: APA 7th.\n"
        det_hbr = detect_referencing_styles(hbr)
        assert det_hbr["supported_styles"] == ["apa7"]
        assert det_hbr["choice_required"] is False
        assert referencing_style_notice(hbr) is None

        # Negation guards in both directions
        neg_harvard = "Use APA 7th referencing, not Harvard."
        det_nh = detect_referencing_styles(neg_harvard)
        assert det_nh["supported_styles"] == ["apa7"]
        assert det_nh["choice_required"] is False

        neg_apa = "Use Harvard referencing, not APA."
        det_na = detect_referencing_styles(neg_apa)
        assert det_na["supported_styles"] == ["harvard_ctr"]
        assert det_na["choice_required"] is False

        neg_apa_after = "Harvard referencing is required; APA is not accepted."
        det_na2 = detect_referencing_styles(neg_apa_after)
        assert det_na2["supported_styles"] == ["harvard_ctr"]
        assert det_na2["choice_required"] is False

        # Trailing "not acceptable" guards
        det_not_acceptable_h = detect_referencing_styles("Harvard referencing is not acceptable.")
        assert det_not_acceptable_h["supported_styles"] == []
        assert det_not_acceptable_h["detected_styles"] == []

        det_not_acceptable_a = detect_referencing_styles(
            "Use Harvard referencing; APA is not acceptable."
        )
        assert det_not_acceptable_a["supported_styles"] == ["harvard_ctr"]
        assert det_not_acceptable_a["choice_required"] is False

        # City-name and technical standard guards
        cities = (
            "Compare retail growth in Chicago and Vancouver. "
            "References should include market data from Vancouver and firms in Chicago. "
            "Evaluate IEEE 802.11 adoption."
        )
        det_cities = detect_referencing_styles(cities)
        assert det_cities["detected_styles"] == []
        assert det_cities["unsupported_styles"] == []
        assert referencing_style_notice(cities) is None

    def test_brief_style_detection_linear_time_redos_safety(self) -> None:
        import time

        from essay_writer.brief.assignment_gate import detect_referencing_styles

        adversarial = ("Referencing: " + "APA " * 400 + "not " * 400 + "Harvard " * 400 + "\n") * 5
        t0 = time.process_time()
        res = detect_referencing_styles(adversarial)
        elapsed = time.process_time() - t0
        assert elapsed < 1.0, f"detect_referencing_styles took {elapsed:.2f}s on adversarial input"
        assert isinstance(res["detected_styles"], list)

        # Possessive whitespace guard against quadratic backtracking after style name
        t1 = time.process_time()
        res_ws = detect_referencing_styles("Harvard" + " " * 100000 + "x")
        elapsed_ws = time.process_time() - t1
        assert elapsed_ws < 1.0, (
            f"detect_referencing_styles took {elapsed_ws:.3f}s on 100k spaces (ReDoS)"
        )
        assert res_ws["supported_styles"] == ["harvard_ctr"]


class TestWriterMarkersApa:
    def test_accepts_both_cited_in_and_as_cited_in_markers(self) -> None:
        from essay_writer.citations.writer_markers import check_writer_text, parse_markers
        from essay_writer.domain.manuscript_codec import extract_citation_anchors

        sources = [{"short_id": "S1", "author": "Smith, Alice", "year": "2020"}]
        text_harvard = "Earlier models predicted this [Primary, 1995, cited in @S1, p. 12]."
        text_apa = "Earlier models predicted this [Primary, 1995, as cited in @S1, p. 12]."

        for text in (text_harvard, text_apa):
            scan = parse_markers(text)
            assert scan.broken == ()
            assert len(scan.spans) == 1
            item = scan.spans[0].items[0]
            assert item.source_id == "S1"
            assert item.page == "12"
            assert item.primary_author == "Primary"
            assert item.primary_year == "1995"
            assert check_writer_text(text, sources) is None

            anchors = extract_citation_anchors(text)
            assert len(anchors) == 1
            assert anchors[0].source_id == "S1"
            assert anchors[0].primary_author == "Primary"
            assert anchors[0].primary_year == "1995"

    @pytest.mark.parametrize(
        "leaked_text",
        [
            "Resilience improved significantly (Smith & Jones, 2020).",
            "Policy guidance remains clear (Smith, n.d.).",
            "Policy guidance remains clear (Smith, n.d.-a).",
            "Forthcoming evidence confirms this (Smith, in press).",
            "Earlier work predicted this (Primary, 1995, as cited in Smith, 2020).",
            "Smith, A. (2020, May 14). Urban policy update. https://doi.org/10.1234/abc",
        ],
    )
    def test_refuses_leaked_raw_apa_citations_and_references(self, leaked_text: str) -> None:
        from essay_writer.citations.writer_markers import check_writer_text

        sources = [{"short_id": "S1", "author": "Smith, Alice; Jones, Brian", "year": "2020"}]
        issue = check_writer_text(leaked_text, sources)
        assert issue is not None
        assert issue.code in {"author-year", "references-from-model"}

    def test_negative_context_prose_does_not_trigger_writer_markers(self) -> None:
        from essay_writer.citations.writer_markers import check_writer_text, is_reference_line

        sources = [{"short_id": "S1", "author": "Smith, Alice", "year": "2020"}]
        prose_samples = (
            "The book is currently in press and forthcoming next spring.",
            "The note marked n.d.-a was ignored as cited in the memo.",
            "The manual (2022) describes policy.",
        )
        for sample in prose_samples:
            assert check_writer_text(sample, sources) is None
            assert is_reference_line(sample) is False

    def test_writer_markers_linear_time_redos_safety(self) -> None:
        import time

        from essay_writer.citations.writer_markers import check_writer_text, parse_markers

        adversarial = "[" + "Primary, 1995, " * 200 + "as cited in @S1]"
        t0 = time.process_time()
        scan = parse_markers(adversarial)
        _ = check_writer_text(adversarial, [{"short_id": "S1"}])
        elapsed = time.process_time() - t0
        assert elapsed < 2.0, f"writer_markers took {elapsed:.2f}s"
        assert scan.broken


class TestApa7WordCompilationAndLayout:
    def test_apa7_docx_compilation_runs_italics_and_layout_boundary(self) -> None:
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Inches, Pt

        from essay_writer.word.docx_primitives import open_docx_safe, paragraph_text
        from essay_writer.word.render import render_word_document

        sources = [
            {
                "short_id": "S1",
                "source_id": "S1",
                "title": "Urban transit resilience under stress",
                "authors": ["Smith, Alice", "Jones, Brian"],
                "year": "2020",
                "journal": "Journal of Urban Policy",
                "volume": "12",
                "issue": "3",
                "pages": "45-60",
                "doi": "10.1234/jup.2020.01",
                "source_type": "journal_article",
            },
            {
                "short_id": "S2",
                "source_id": "S2",
                "title": "Multi-author transit study",
                "authors": ["Alpha, A.", "Beta, B.", "Gamma, C."],
                "year": "2021",
                "journal": "Transport Review",
                "volume": "8",
                "issue": "2",
                "pages": "10-25",
                "source_type": "journal_article",
            },
            {
                "short_id": "S3",
                "source_id": "S3",
                "title": "Global health transit report",
                "authors": ["World Health Organization"],
                "organisation_abbreviation": "WHO",
                "year": "2023",
                "publisher": "World Health Organization",
                "url": "https://www.who.int/transit-report",
                "source_type": "report",
            },
            {
                "short_id": "S4",
                "source_id": "S4",
                "title": "Earlier urban study",
                "authors": ["Smith, Alice"],
                "year": "2018",
                "publisher": "Academic Press",
                "place": "London",
                "source_type": "book",
            },
            {
                "short_id": "S5",
                "source_id": "S5",
                "title": "Later urban study",
                "authors": ["Smith, Alice"],
                "year": "2020",
                "publisher": "Academic Press",
                "place": "London",
                "source_type": "book",
            },
            {
                "short_id": "S6",
                "source_id": "S6",
                "title": "Anonymous policy manual",
                "authors": [],
                "year": "2022",
                "publisher": "Policy Press",
                "source_type": "book",
            },
        ]
        draft = {
            "title": "Urban Transit Resilience",
            "sections": [
                {
                    "heading": "Introduction",
                    "paragraphs": [
                        (
                            "Resilience improves with corridor redundancy [@S1, p. 12]. "
                            "@S1 also report lower downtime. "
                            "Three-author teams note similar effects [@S2]. "
                            "International guidance stresses preparedness [@S3], and subsequent updates confirm this [@S3]. "
                            "Longitudinal work concurs [@S4; @S5]. "
                            "Earlier theory applies [Primary, 1995, cited in @S1, p. 12]. "
                            "Manual guidance applies [@S6]."
                        ),
                    ],
                }
            ],
        }

        # 1. Silent brief -> APA 7th BibliographyLayout defaults apply
        apa_bytes, apa_words = render_word_document(
            draft,
            sources,
            {"module_code": "PSY2001", "referencing_style": "apa7"},
        )
        assert apa_words > 0
        doc = open_docx_safe(apa_bytes)
        all_texts = [paragraph_text(p) for p in doc.paragraphs]
        body_para = next(t for t in all_texts if "corridor redundancy" in t)

        assert "(Smith & Jones, 2020, p. 12)" in body_para
        assert "Smith and Jones (2020)" in body_para
        assert "(Alpha et al., 2021)" in body_para
        assert "(World Health Organization [WHO], 2023)" in body_para
        assert "(WHO, 2023)" in body_para
        assert "(Smith, 2018, 2020)" in body_para
        assert "(Primary, 1995, as cited in Smith & Jones, 2020, p. 12)" in body_para
        assert (
            "(Anonymous Policy Manual, 2022)" in body_para
            or "(Anonymous policy manual, 2022)" in body_para
        )

        # Verify italic inline run on anonymous APA book title, and upright "et al." in APA 7th
        body_para_obj = next(
            p for p in doc.paragraphs if "corridor redundancy" in paragraph_text(p)
        )
        assert any(run.italic and "Anonymous" in run.text for run in body_para_obj.runs), (
            "APA 7th anonymous book title in-text citation must be italicized"
        )
        assert any((not run.italic) and "et al." in run.text for run in body_para_obj.runs), (
            "APA 7th 'et al.' must remain upright"
        )

        # Verify Harvard CTR italicizes "et al." on 4+ authors in inline Word runs
        harvard_four_sources = [
            {
                "short_id": "S1",
                "source_id": "S1",
                "title": "Four-author transit study",
                "authors": ["Alpha, A.", "Beta, B.", "Gamma, C.", "Delta, D."],
                "year": "2021",
                "journal": "Transport Review",
                "source_type": "journal_article",
            }
        ]
        harvard_bytes, _ = render_word_document(
            {
                "title": "Harvard Inline Italics",
                "sections": [
                    {
                        "heading": "Introduction",
                        "paragraphs": ["Four-author teams concur [@S1]."],
                    }
                ],
            },
            harvard_four_sources,
            {"module_code": "BUS2001", "referencing_style": "harvard_ctr"},
        )
        harvard_doc = open_docx_safe(harvard_bytes)
        h_body = next(p for p in harvard_doc.paragraphs if "Four-author teams" in paragraph_text(p))
        assert any(run.italic and "et al." in run.text for run in h_body.runs)

        # Verify APA 7th References layout defaults (centered bold heading, page break before, double-spaced, hanging indent)
        ref_idx = next(i for i, p in enumerate(doc.paragraphs) if paragraph_text(p) == "References")
        ref_heading = doc.paragraphs[ref_idx]
        assert ref_heading.alignment == WD_ALIGN_PARAGRAPH.CENTER
        assert ref_heading.paragraph_format.page_break_before is True
        assert ref_heading.paragraph_format.line_spacing == 2.0

        ref_paras = doc.paragraphs[ref_idx + 1 :]
        assert len(ref_paras) == 6
        ref_texts = [paragraph_text(p) for p in ref_paras]
        smith_jones_para = next(p for p in ref_paras if "10.1234/jup.2020.01" in paragraph_text(p))
        sj_text = paragraph_text(smith_jones_para)
        assert "https://doi.org/10.1234/jup.2020.01" in sj_text
        assert "Available at:" not in sj_text
        assert "12(3), 45–60" in sj_text or "12(3), 45-60" in sj_text
        assert smith_jones_para.paragraph_format.line_spacing == 2.0
        assert smith_jones_para.paragraph_format.left_indent == Inches(0.5)
        assert smith_jones_para.paragraph_format.first_line_indent == Inches(-0.5)
        assert smith_jones_para.paragraph_format.space_after == Pt(0)
        # Italic volume run and upright issue run
        assert any(run.italic and "12" in run.text for run in smith_jones_para.runs)
        assert any((not run.italic) and "(3)" in run.text for run in smith_jones_para.runs)
        # APA 7th omits publisher_place ("London") for books
        assert all("London:" not in t for t in ref_texts)

        # 2. Brief layout overrides ALWAYS WIN over APA 7th defaults
        override_bytes, _ = render_word_document(
            draft,
            sources,
            {
                "module_code": "PSY2001",
                "referencing_style": "apa7",
                "references_layout": {
                    "heading_alignment": "left",
                    "line_spacing": 1.5,
                    "page_break_before": False,
                },
            },
        )
        override_doc = open_docx_safe(override_bytes)
        ov_ref_idx = next(
            i for i, p in enumerate(override_doc.paragraphs) if paragraph_text(p) == "References"
        )
        ov_heading = override_doc.paragraphs[ov_ref_idx]
        assert ov_heading.alignment == WD_ALIGN_PARAGRAPH.LEFT
        assert not ov_heading.paragraph_format.page_break_before
        assert ov_heading.paragraph_format.line_spacing == 1.5
        assert override_doc.paragraphs[ov_ref_idx + 1].paragraph_format.line_spacing == 1.5


class TestPhase1IntakeAndStyleSwitch:
    def test_read_brief_surfaces_detection_and_save_contract_reports_style_switch_delta(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from essay_writer.domain.ir import (
            ClaimGraph,
            ClaimNode,
            EvidenceSpanRef,
            ManuscriptIR,
        )
        from essay_writer.domain.manuscript_codec import parse_section_markdown
        from essay_writer.mcp.server_vnext import dispatch_writer_tool
        from essay_writer.store.sequence_db import SequenceStore
        from essay_writer.workspace.paths import work_dir

        ws = tmp_path / "ws"
        ws.mkdir()
        monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))

        seq_id = "PSY2001-1"
        folder = work_dir(seq_id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "brief.md").write_text(
            "Genre: essay\nQuestion: Evaluate transit stress.\nReferencing: Harvard or APA 7th.\n",
            encoding="utf-8",
        )

        read_res = dispatch_writer_tool(
            "essay_intake", {"action": "read_brief", "essay_id": seq_id}
        )
        assert not read_res.is_error
        assert isinstance(read_res.structured_content, dict)
        det = read_res.structured_content["data"]["referencing_style_detection"]
        assert det["choice_required"] is True
        assert det["supported_styles"] == ["harvard_ctr", "apa7"]
        assert det["supported_style_options"] == [
            {"style_id": "harvard_ctr", "display_name": "Harvard (Cite Them Right, UK)"},
            {"style_id": "apa7", "display_name": "APA 7th Edition"},
        ]

        # Save contract initially as Harvard CTR
        save_h = dispatch_writer_tool(
            "essay_intake",
            {
                "action": "save_contract",
                "essay_id": seq_id,
                "question": "Evaluate transit stress.",
                "genre": "essay",
                "min_words": 500,
                "max_words": 2000,
                "target_words": 1000,
                "referencing_style": "harvard_ctr",
            },
        )
        assert not save_h.is_error
        assert save_h.structured_content["data"]["referencing_style"] == "harvard_ctr"
        assert (
            save_h.structured_content["data"]["referencing_style_display_name"]
            == "Harvard (Cite Them Right, UK)"
        )

        # Save a 3-author source + draft citing it (Harvard lists all 3 authors = 4 words; APA uses et al. = 3 words)
        store = SequenceStore(seq_id)
        ev = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Three-author transit paper",
                    authors=("Alpha, A.", "Beta, B.", "Gamma, C."),
                    year="2021",
                    journal="Transport Review",
                    source_type="journal_article",
                ),
            )
        )
        store.save_evidence(ev)
        store.save_claim_graph(
            ClaimGraph(
                thesis_or_purpose="Transit systems need redundancy.",
                nodes=(
                    ClaimNode(
                        claim_id="C1",
                        section_id="sec-1",
                        claim_text="Redundancy lowers delays.",
                        rhetorical_move="argument",
                        evidence_refs=(EvidenceSpanRef("S1", "12", "Redundancy"),),
                    ),
                ),
            )
        )
        sec = parse_section_markdown(
            "sec-1",
            "Introduction",
            "Redundancy lowers transit delays across corridors [@S1].",
        )
        contract_now = store.load_contract()
        assert contract_now is not None
        store.save_manuscript(
            ManuscriptIR(
                sequence_id=seq_id,
                revision=1,
                contract_sha256=contract_now.content_sha256(),
                evidence_sha256=ev.catalog_sha256,
                title="Transit Stress",
                sections=(sec,),
            )
        )

        # Switch contract to APA 7th -> must compute and return rendered word-count impact!
        save_apa = dispatch_writer_tool(
            "essay_intake",
            {
                "action": "save_contract",
                "essay_id": seq_id,
                "question": "Evaluate transit stress.",
                "genre": "essay",
                "min_words": 500,
                "max_words": 2000,
                "target_words": 1000,
                "referencing_style": "APA 7th",
            },
        )
        assert not save_apa.is_error
        data = save_apa.structured_content["data"]
        assert data["referencing_style"] == "apa7"
        assert data["referencing_style_display_name"] == "APA 7th Edition"
        wc_shift = data["style_switch_word_count"]
        assert wc_shift["previous_style"] == "harvard_ctr"
        assert wc_shift["new_style"] == "apa7"
        # Harvard: "(Alpha, Beta and Gamma, 2021)" -> 5 words; APA: "(Alpha et al., 2021)" -> 4 words
        assert wc_shift["before_words"] > wc_shift["after_words"]
        assert wc_shift["delta_words"] == wc_shift["after_words"] - wc_shift["before_words"]
        assert wc_shift["delta_words"] < 0

        # Invalid referencing_style must refuse cleanly without stack trace
        bad_style = dispatch_writer_tool(
            "essay_intake",
            {
                "action": "save_contract",
                "essay_id": seq_id,
                "question": "Evaluate transit stress.",
                "genre": "essay",
                "min_words": 500,
                "max_words": 2000,
                "target_words": 1000,
                "referencing_style": "chicago",
            },
        )
        assert bad_style.is_error
        assert isinstance(bad_style.structured_content, dict)
        assert bad_style.structured_content["ok"] is False
        assert "Traceback" not in str(bad_style.structured_content["summary"])


class TestPhase1To5Apa7CompileAndWordImportRoundTrip:
    def test_full_phase1_to_phase5_apa7_compile_deliverables(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from helpers import make_standard_pdf

        from essay_writer.domain.ir import (
            ClaimGraph,
            ClaimNode,
            EvidenceSpanRef,
            ManuscriptIR,
        )
        from essay_writer.domain.manuscript_codec import parse_section_markdown
        from essay_writer.engine.compiler import compile_deliverables
        from essay_writer.engine.reviewer import (
            build_review_verdict,
            inspect_for_review,
            record_review_verdict,
        )
        from essay_writer.store.sequence_db import SequenceStore
        from essay_writer.word.docx_primitives import (
            open_docx_safe,
            paragraph_text,
            validate_docx_archive,
        )
        from essay_writer.workspace.fingerprint import file_sha256
        from essay_writer.workspace.paths import work_dir

        ws = tmp_path / "ws"
        ws.mkdir()
        monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))

        seq_id = "PSY3001-1"
        folder = work_dir(seq_id)
        folder.mkdir(parents=True, exist_ok=True)
        pdf_path = folder / "smith2020.pdf"
        pdf_path.write_bytes(
            make_standard_pdf(
                [
                    ["Urban transit resilience improves when corridor redundancy is funded early."],
                    ["Page 2: Redundant transit corridors cut post-storm downtime by half."],
                ]
            )
        )

        contract = AssignmentContract(
            brief_sha256="c" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Evaluate urban transit resilience.",
            word_band=WordBand(min_words=10, max_words=500, target_words=100),
            cover_spec=CoverSpec(
                required_fields=("Module code",),
                field_values=(("Module code", "PSY3001"),),
            ),
            required_headings=("Introduction",),
            rubric_criteria=(RubricRow("Analysis", 100.0, "Strong critical synthesis."),),
            gather_floor=1,
            referencing_style="apa7",
        )
        evidence = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban transit resilience under climate stress",
                    authors=("Smith, Alice", "Jones, Brian"),
                    year="2020",
                    doi="10.1234/utr.2020.11",
                    locator="smith2020.pdf",
                    printed_pages=("1", "2"),
                    key_findings=("Redundant transit corridors cut post-storm downtime by half.",),
                    file_sha256=file_sha256(pdf_path),
                    journal="Journal of Urban Policy",
                    volume="12",
                    issue="3",
                    pages="45-60",
                    source_type="journal_article",
                ),
            )
        )
        claim_graph = ClaimGraph(
            thesis_or_purpose="Redundant corridors improve resilience.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Redundant transit corridors halve downtime.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef("S1", "2", "cut post-storm downtime"),),
                ),
            ),
        )
        sec = parse_section_markdown(
            "sec-1",
            "Introduction",
            (
                "Urban transit networks recover faster when corridor redundancy is funded early "
                "[@S1, p. 2]. @S1 show that post-storm downtime drops sharply across dense routes."
            ),
        )
        manuscript = ManuscriptIR(
            sequence_id=seq_id,
            revision=1,
            contract_sha256=contract.content_sha256(),
            evidence_sha256=evidence.catalog_sha256,
            title="Urban Transit Resilience",
            sections=(sec,),
        )

        store = SequenceStore(seq_id)
        store.save_contract(contract)
        store.save_evidence(evidence)
        store.save_claim_graph(claim_graph)
        store.approve_plan()
        store.save_manuscript(manuscript)
        review_ctx = inspect_for_review(seq_id)
        verdict = build_review_verdict(
            review_ctx,
            passed=True,
            rubric_rows=contract.rubric_criteria,
            examiner_summary="Clear argument supported by verified evidence.",
        )
        record_review_verdict(seq_id, verdict)
        store.approve_draft_for_compile(manuscript.ir_sha256)

        result = compile_deliverables(seq_id, store=store)
        raw_bytes = result.docx_path.read_bytes()
        validate_docx_archive(raw_bytes)
        doc = open_docx_safe(raw_bytes)
        texts = [paragraph_text(p) for p in doc.paragraphs]
        body = next(t for t in texts if "corridor redundancy" in t)
        assert "(Smith & Jones, 2020, p. 2)" in body
        assert "Smith and Jones (2020)" in body

        ref_idx = next(i for i, p in enumerate(doc.paragraphs) if paragraph_text(p) == "References")
        assert doc.paragraphs[ref_idx].alignment == WD_ALIGN_PARAGRAPH.CENTER
        ref_line = paragraph_text(doc.paragraphs[ref_idx + 1])
        assert "https://doi.org/10.1234/utr.2020.11" in ref_line
        assert "Available at:" not in ref_line

    def test_apa7_compile_edit_relink_roundtrip_all_forms(self, tmp_path: Path) -> None:
        from essay_writer.engine.word_import import import_edited_word_manuscript
        from essay_writer.word.docx_primitives import open_docx_safe
        from essay_writer.word.render import render_word_document

        contract = AssignmentContract(
            brief_sha256="d" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Evaluate urban transit resilience.",
            word_band=WordBand(min_words=100, max_words=2000, target_words=1000),
            cover_spec=CoverSpec(
                required_fields=("Module code",),
                field_values=(("Module code", "PSY3001"),),
            ),
            required_headings=("Introduction", "Discussion"),
            rubric_criteria=(RubricRow("Analysis", 100.0, "Strong"),),
            gather_floor=4,
            referencing_style="apa7",
        )
        evidence = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban transit resilience",
                    authors=("Smith, Alice", "Jones, Brian"),
                    year="2020",
                    journal="Journal of Urban Policy",
                    volume="12",
                    issue="3",
                    pages="45-60",
                    doi="10.1234/jup.2020.01",
                    source_type="journal_article",
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Multi-author network reliability",
                    authors=("Alpha, A.", "Beta, B.", "Gamma, C."),
                    year="2021",
                    journal="Transport Review",
                    volume="8",
                    issue="2",
                    pages="10-25",
                    source_type="journal_article",
                ),
                EvidenceRecord(
                    source_id="S3",
                    title="Early transit baseline",
                    authors=("Smith, Alice",),
                    year="2018",
                    publisher="Academic Press",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S4",
                    title="Updated transit baseline",
                    authors=("Smith, Alice",),
                    year="2020",
                    publisher="Academic Press",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S5",
                    title="Alpha paper same year",
                    authors=("Lee, David",),
                    year="2018",
                    publisher="Metro Press",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S6",
                    title="Beta paper same year",
                    authors=("Lee, David",),
                    year="2018",
                    publisher="Metro Press",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S7",
                    title="Undated transit primer",
                    authors=("Brown, Clara",),
                    year="",
                    publisher="Civic Press",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S8",
                    title="Alpha undated briefing",
                    authors=("Clark, Eve",),
                    year="",
                    publisher="Civic Press",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S9",
                    title="Beta undated briefing",
                    authors=("Clark, Eve",),
                    year="",
                    publisher="Civic Press",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S10",
                    title="Forthcoming grid study",
                    authors=("Davis, Frank",),
                    year="in press",
                    journal="Future Transit",
                    source_type="journal_article",
                ),
                EvidenceRecord(
                    source_id="S11",
                    title="Global health transit report",
                    authors=("World Health Organization",),
                    organisation_abbreviation="WHO",
                    year="2023",
                    publisher="World Health Organization",
                    url="https://www.who.int/transit-report",
                    source_type="report",
                ),
            )
        )

        # Step 1: Compile a real APA 7th .docx via render_word_document
        word_sources = [
            {
                **rec.to_dict(),
                "short_id": rec.source_id,
                "id": rec.source_id,
            }
            for rec in evidence.records
        ]

        compiled_bytes, _ = render_word_document(
            {
                "title": "Urban Transit Resilience",
                "sections": [
                    {
                        "heading": "Introduction",
                        "paragraphs": [
                            (
                                "Compiled fields work for dual authors [@S1, p. 12], "
                                "collapsed years [@S3; @S4], same-year suffixes [@S5; @S6], "
                                "and group authors [@S11] followed by [@S11]."
                            ),
                        ],
                    },
                    {
                        "heading": "Discussion",
                        "paragraphs": [
                            "Secondary citations compile cleanly [Primary, 1995, as cited in @S1, p. 12].",
                        ],
                    },
                ],
            },
            word_sources,
            {"module_code": "PSY3001", "referencing_style": "apa7"},
        )

        # Step 2: Simulate student edits in Word (adding plain-text typed APA 7th citations!)
        doc = open_docx_safe(compiled_bytes)
        ref_heading_para = next(p for p in doc.paragraphs if p.text.strip() == "References")
        ref_heading_para.insert_paragraph_before(
            "Student edit parenthetical ampersand (Smith & Jones, 2020, p. 12). "
            "Narrative Smith and Jones (2020) confirm this. "
            "Three authors concur (Alpha et al., 2021). "
            "Collapsed years (Smith, 2018, 2020) and same-year (Lee, 2018a, 2018b) hold. "
            "Undated (Brown, n.d.), suffixed undated (Clark, n.d.-a), and (Davis, in press) align. "
            "Group first (World Health Organization [WHO], 2023) and later (WHO, 2023) match. "
            "Narrative group World Health Organization (WHO, 2023) and WHO (2023) agree. "
            "Secondary (Primary, 1995, as cited in Smith & Jones, 2020, p. 12) matches. "
            "Unknown work (Unknown & Nobody, 2024) stays flagged."
        )
        edited_path = tmp_path / "edited-apa7.docx"
        doc.save(edited_path)

        # Step 3: Re-import into Version 2 via word_import.py
        imported = import_edited_word_manuscript(
            edited_path,
            sequence_id="PSY3001-2",
            contract=contract,
            evidence=evidence,
            parent_manuscript=None,
        )
        assert imported.stripped_reference_lines >= 1
        assert imported.relinked_citations >= 12
        assert any("Unknown & Nobody" in u for u in imported.unrecognized_citations)

        all_body = "\n".join(
            unit.text
            for sec in imported.manuscript.sections
            for para in sec.paragraphs
            for unit in para
        )
        # Verify zero reference lines leaked into body prose
        assert "https://doi.org/10.1234/jup.2020.01" not in all_body
        assert "https://www.who.int/transit-report" not in all_body

        # Verify every APA 7th citation form re-linked cleanly back to @S#
        assert "[@S1, p. 12]" in all_body
        assert "Narrative @S1 confirm this." in all_body
        assert "[@S2]" in all_body
        assert "[@S3; @S4]" in all_body
        assert "[@S5; @S6]" in all_body
        assert "[@S7]" in all_body
        assert "[@S8]" in all_body
        assert "[@S10]" in all_body
        assert "Group first [@S11] and later [@S11] match." in all_body
        assert "Narrative group @S11 and @S11 agree." in all_body
        assert "[Primary, 1995, cited in @S1, p. 12]" in all_body
        # Unrecognized stays untouched
        assert "(Unknown & Nobody, 2024)" in all_body

    def test_apa7_word_import_strips_headingless_trailing_references_and_stays_linear(
        self, tmp_path: Path
    ) -> None:
        import time

        from docx import Document

        from essay_writer.engine.word_import import import_edited_word_manuscript
        from essay_writer.word.docx_primitives import open_docx_safe, paragraph_text
        from essay_writer.word.render import render_word_document

        contract = AssignmentContract(
            brief_sha256="e" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Evaluate urban transit resilience.",
            word_band=WordBand(min_words=100, max_words=2000, target_words=1000),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Introduction",),
            rubric_criteria=(),
            gather_floor=1,
            referencing_style="apa7",
        )
        evidence = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban transit resilience",
                    authors=("Smith, Alice", "Jones, Brian"),
                    year="2020",
                    journal="Journal of Urban Policy",
                    volume="12",
                    issue="3",
                    pages="45-60",
                    doi="10.1234/jup.2020.01",
                    source_type="journal_article",
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Anonymous policy manual",
                    authors=(),
                    year="2022",
                    publisher="Policy Press",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S3",
                    title="Global health transit report",
                    authors=("World Health Organization",),
                    organisation_abbreviation="WHO",
                    year="2023",
                    publisher="World Health Organization",
                    source_type="report",
                ),
            )
        )

        # 1. Student deleted "References" heading, leaving both authored and anonymous APA refs;
        #    ordinary narrative prose containing keywords ("in press", "forthcoming", "n.d.-a",
        #    "as cited in", "The manual (2022) describes policy.") must survive untouched.
        doc = Document()
        doc.add_heading("Introduction", level=1)
        doc.add_paragraph("Urban transit recovers quickly with redundancy (Smith & Jones, 2020).")
        doc.add_paragraph("The book is currently in press and forthcoming next spring.")
        doc.add_paragraph("The note marked n.d.-a was ignored as cited in the memo.")
        doc.add_paragraph("The manual (2022) describes policy.")
        doc.add_paragraph(
            "Smith, A., & Jones, B. (2020). Urban transit resilience. "
            "Journal of Urban Policy, 12(3), 45–60. https://doi.org/10.1234/jup.2020.01"
        )
        doc.add_paragraph("Anonymous policy manual. (2022). Policy Press.")
        doc.add_paragraph("Undated policy manual. (n.d.). Policy Press.")
        path = tmp_path / "headingless-refs.docx"
        doc.save(path)

        imported = import_edited_word_manuscript(
            path,
            sequence_id="PSY3002-2",
            contract=contract,
            evidence=evidence,
            parent_manuscript=None,
        )
        assert imported.stripped_reference_lines == 3
        assert imported.unrecognized_citations == ()
        body = "\n".join(
            unit.text
            for sec in imported.manuscript.sections
            for para in sec.paragraphs
            for unit in para
        )
        assert "[@S1]" in body
        assert "The book is currently in press and forthcoming next spring." in body
        assert "The note marked n.d.-a was ignored as cited in the memo." in body
        assert "The manual (2022) describes policy." in body
        assert "https://doi.org/10.1234/jup.2020.01" not in body
        assert "Anonymous policy manual. (2022). Policy Press." not in body
        assert "Undated policy manual. (n.d.). Policy Press." not in body

        # 2. End-to-end compile -> re-import -> re-compile for narrative group-author + page locator
        #    covering both "(WHO, 2023, p. 5)" and "[WHO] (2023, p. 5)" variants
        for variant_text in (
            "World Health Organization (WHO, 2023, p. 5) emphasizes corridor safety. "
            "Later WHO (2023, p. 9) repeats this point.",
            "World Health Organization [WHO] (2023, p. 5) emphasizes corridor safety. "
            "Later WHO (2023, p. 9) repeats this point.",
        ):
            group_doc = Document()
            group_doc.add_heading("Introduction", level=1)
            group_doc.add_paragraph(variant_text)
            group_path = tmp_path / "group-page.docx"
            group_doc.save(group_path)

            group_imp = import_edited_word_manuscript(
                group_path,
                sequence_id="PSY3003-2",
                contract=contract,
                evidence=evidence,
                parent_manuscript=None,
            )
            recompiled_bytes, _ = render_word_document(
                {
                    "title": "Group Page Roundtrip",
                    "sections": [
                        {
                            "heading": sec.heading,
                            "paragraphs": [
                                " ".join(u.text for u in para) for para in sec.paragraphs
                            ],
                        }
                        for sec in group_imp.manuscript.sections
                    ],
                },
                [
                    {
                        "short_id": "S3",
                        "source_id": "S3",
                        "title": "Global health transit report",
                        "authors": ["World Health Organization"],
                        "organisation_abbreviation": "WHO",
                        "year": "2023",
                        "publisher": "World Health Organization",
                        "source_type": "report",
                    }
                ],
                {"module_code": "PSY3003", "referencing_style": "apa7"},
            )
            recompiled_doc = open_docx_safe(recompiled_bytes)
            recompiled_body = next(
                paragraph_text(p)
                for p in recompiled_doc.paragraphs
                if "corridor safety" in paragraph_text(p)
            )
            assert "World Health Organization (WHO, 2023, p. 5)" in recompiled_body
            assert "World Health Organization (World Health Organization" not in recompiled_body
            assert "WHO (2023, p. 9)" in recompiled_body

        # 3. ReDoS / linear-time safety through public import_edited_word_manuscript
        adv_doc = Document()
        adv_doc.add_heading("Introduction", level=1)
        adv_doc.add_paragraph(("(" + "Smith, " * 50 + "2020, " * 30 + "n.d.-a) ") * 10)
        adv_path = tmp_path / "adversarial.docx"
        adv_doc.save(adv_path)

        t0 = time.process_time()
        import_edited_word_manuscript(
            adv_path,
            sequence_id="PSY3004-2",
            contract=contract,
            evidence=evidence,
            parent_manuscript=None,
        )
        elapsed = time.process_time() - t0
        assert elapsed < 2.0, f"import_edited_word_manuscript took {elapsed:.2f}s"

    def test_word_import_relinks_apa_and_harvard_non_page_and_roman_locators(
        self, tmp_path: Path
    ) -> None:
        from docx import Document

        from essay_writer.citations.writer_markers import check_writer_text, parse_markers
        from essay_writer.domain.manuscript_codec import extract_citation_anchors
        from essay_writer.engine.word_import import import_edited_word_manuscript
        from essay_writer.word.docx_primitives import open_docx_safe, paragraph_text
        from essay_writer.word.render import render_word_document, sanitize_citation_page

        contract = AssignmentContract(
            brief_sha256="f" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Evaluate coastal resilience.",
            word_band=WordBand(min_words=100, max_words=2000, target_words=1000),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Introduction",),
            rubric_criteria=(),
            gather_floor=2,
            referencing_style="apa7",
        )
        evidence = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Coastal engineering manual",
                    authors=("Smith, Alice", "Jones, Brian"),
                    year="2020",
                    publisher="Marine Press",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S8",
                    title="Oceanic Climate Assessment",
                    authors=("Oceanic Climate Agency",),
                    organisation_abbreviation="OCA",
                    year="2022",
                    publisher="Oceanic Climate Agency",
                    source_type="report",
                ),
            )
        )

        doc = Document()
        doc.add_heading("Introduction", level=1)
        doc.add_paragraph(
            "Chapter evidence (OCA, 2022, Chapter 4) and section evidence (Smith & Jones, 2020, Section 2.1). "
            "Paragraph (Smith & Jones, 2020, para. 3), table (Smith & Jones, 2020, Table 1), "
            "figure (Smith & Jones, 2020, Figure 2), part (Smith & Jones, 2020, Part 2), "
            "slide (Smith & Jones, 2020, Slide 5), line (Smith & Jones, 2020, line 12), "
            "and timestamp (Smith & Jones, 2020, 1:23:45). "
            "Harvard forms (OCA, 2022, ch. 4; Smith and Jones, 2020, sec. 2.1). "
            "Roman folios (Smith & Jones, 2020, p. vii) and (Smith & Jones, 2020, pp. xi\u2013xiv). "
            "Narrative Smith and Jones (2020, Chapter 4) and OCA (2022, p. vii) concur. "
            "Unmatched non-page (Ghost, 2022, Chapter 9) stays reported."
        )
        docx_path = tmp_path / "non-page-locators.docx"
        doc.save(docx_path)

        imported = import_edited_word_manuscript(
            docx_path,
            sequence_id="PSY3005-2",
            contract=contract,
            evidence=evidence,
            parent_manuscript=None,
        )
        body = "\n".join(
            unit.text
            for sec in imported.manuscript.sections
            for para in sec.paragraphs
            for unit in para
        )
        assert "[@S8, Chapter 4]" in body
        assert "[@S1, Section 2.1]" in body
        assert "[@S1, para. 3]" in body
        assert "[@S1, Table 1]" in body
        assert "[@S1, Figure 2]" in body
        assert "[@S1, Part 2]" in body
        assert "[@S1, Slide 5]" in body
        assert "[@S1, line 12]" in body
        assert "[@S1, 1:23:45]" in body
        assert "[@S8, ch. 4; @S1, sec. 2.1]" in body
        assert "[@S1, p. vii]" in body
        assert "[@S1, pp. xi-xiv]" in body
        assert "Smith and Jones [@S1, Chapter 4]" in body
        assert "OCA [@S8, p. vii]" in body
        # Unrecognized non-page citation stays in prose AND is reported honestly
        assert "(Ghost, 2022, Chapter 9)" in body
        assert any("Ghost" in u and "Chapter 9" in u for u in imported.unrecognized_citations)

        # Sibling checks: parse_markers, check_writer_text, extract_citation_anchors, and re-compile
        clean_prose = body.replace("(Ghost, 2022, Chapter 9)", "other work")
        scan = parse_markers(clean_prose)
        assert scan.broken == ()
        assert (
            check_writer_text(
                clean_prose,
                [
                    {"short_id": "S1", "author": "Smith, Alice; Jones, Brian", "year": "2020"},
                    {"short_id": "S8", "author": "Oceanic Climate Agency", "year": "2022"},
                ],
            )
            is None
        )
        anchors = extract_citation_anchors(clean_prose)
        assert any(a.source_id == "S8" and a.page == "Chapter 4" for a in anchors)
        assert any(a.source_id == "S1" and a.page == "vii" for a in anchors)

        recompiled_bytes, _ = render_word_document(
            {
                "title": "Locator Roundtrip",
                "sections": [{"heading": "Introduction", "paragraphs": [clean_prose]}],
            },
            [
                {**rec.to_dict(), "short_id": rec.source_id, "id": rec.source_id}
                for rec in evidence.records
            ],
            {"module_code": "PSY3005", "referencing_style": "apa7"},
        )
        recompiled_doc = open_docx_safe(recompiled_bytes)
        recompiled_body = "\n".join(paragraph_text(p) for p in recompiled_doc.paragraphs)
        assert "Chapter 4" in recompiled_body
        assert "Section 2.1" in recompiled_body
        assert "1:23:45" in recompiled_body
        assert "p. vii" in recompiled_body

        # Security: hostile non-page locators remain rejected
        for bad in ("Chapter 4] [@S1", "Chapter 4\u202e", "Chapter 4\n5", "Chapter 4 extra words"):
            assert sanitize_citation_page(bad) is None

        # Negative-context prose guard (CODING_STANDARDS §2):
        # ordinary prose containing locator keywords outside citation syntax is never treated as citations
        prose_doc = Document()
        prose_doc.add_heading("Introduction", level=1)
        prose_sentence = (
            "In Chapter 4 and Section 2.1, Table 1 and Figure 2 discuss para. 3, Part 2, "
            "Slide 5, line 12, p. vii, and the 1:23:45 video recording (2022). "
            "Summary metrics in (Table 1, 2022) and (Section 2.1, 2022) stayed stable."
        )
        prose_doc.add_paragraph(prose_sentence)
        prose_path = tmp_path / "prose-neg-locators.docx"
        prose_doc.save(prose_path)
        prose_imp = import_edited_word_manuscript(
            prose_path,
            sequence_id="PSY3007-2",
            contract=contract,
            evidence=evidence,
            parent_manuscript=None,
        )
        prose_body = "\n".join(
            unit.text
            for sec in prose_imp.manuscript.sections
            for para in sec.paragraphs
            for unit in para
        )
        assert prose_imp.relinked_citations == 0
        assert prose_imp.unrecognized_citations == ()
        assert extract_citation_anchors(prose_body) == ()
        assert "Chapter 4" in prose_body
        assert "1:23:45" in prose_body

        # Adversarial locator tail completes cleanly without false relinks
        adv_doc = Document()
        adv_doc.add_heading("Introduction", level=1)
        adv_doc.add_paragraph("(OCA, 2022, Chapter " + "1." * 100 + " " * 200 + ") " * 10)
        adv_path = tmp_path / "adv-loc.docx"
        adv_doc.save(adv_path)
        adv_imp = import_edited_word_manuscript(
            adv_path,
            sequence_id="PSY3006-2",
            contract=contract,
            evidence=evidence,
            parent_manuscript=None,
        )
        assert adv_imp.relinked_citations == 0

    def test_compile_deliverables_preserves_original_date_and_title_end_to_end(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from helpers import make_standard_pdf

        from essay_writer.domain.ir import (
            ClaimGraph,
            ClaimNode,
            EvidenceSpanRef,
            ManuscriptIR,
        )
        from essay_writer.domain.manuscript_codec import parse_section_markdown
        from essay_writer.engine.compiler import compile_deliverables
        from essay_writer.engine.reviewer import (
            build_review_verdict,
            inspect_for_review,
            record_review_verdict,
        )
        from essay_writer.store.sequence_db import SequenceStore
        from essay_writer.word.docx_primitives import open_docx_safe, paragraph_text
        from essay_writer.workspace.fingerprint import file_sha256
        from essay_writer.workspace.paths import work_dir

        ws = tmp_path / "ws_orig"
        ws.mkdir()
        monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))

        seq_id = "PSY3008-1"
        folder = work_dir(seq_id)
        folder.mkdir(parents=True, exist_ok=True)
        pdf_path = folder / "freud2021.pdf"
        pdf_path.write_bytes(
            make_standard_pdf([["Classical dream theory frames unconscious conflict."]])
        )

        contract = AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Evaluate classical theory.",
            word_band=WordBand(min_words=5, max_words=500, target_words=50),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Introduction",),
            rubric_criteria=(RubricRow("Analysis", 100.0, "Strong"),),
            gather_floor=1,
            referencing_style="apa7",
        )
        evidence = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="The interpretation of dreams",
                    authors=("Freud, Sigmund",),
                    year="2021",
                    original_date="1908",
                    original_title="Die Traumdeutung",
                    publisher="Academic Press",
                    locator="freud2021.pdf",
                    printed_pages=("1",),
                    key_findings=("Classical dream theory frames unconscious conflict.",),
                    file_sha256=file_sha256(pdf_path),
                    source_type="book",
                ),
            )
        )
        claim_graph = ClaimGraph(
            thesis_or_purpose="Classical theory underpins modern models.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Dream theory frames unconscious conflict.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef("S1", "1", "unconscious conflict"),),
                ),
            ),
        )
        sec = parse_section_markdown(
            "sec-1",
            "Introduction",
            "Classical dream theory frames unconscious conflict in early psychology [@S1].",
        )
        manuscript = ManuscriptIR(
            sequence_id=seq_id,
            revision=1,
            contract_sha256=contract.content_sha256(),
            evidence_sha256=evidence.catalog_sha256,
            title="Classical Theory",
            sections=(sec,),
        )
        store = SequenceStore(seq_id)
        store.save_contract(contract)
        store.save_evidence(evidence)
        store.save_claim_graph(claim_graph)
        store.approve_plan()
        store.save_manuscript(manuscript)
        review_ctx = inspect_for_review(seq_id)
        record_review_verdict(
            seq_id,
            build_review_verdict(
                review_ctx,
                passed=True,
                rubric_rows=contract.rubric_criteria,
                examiner_summary="Clear synthesis.",
            ),
        )
        store.approve_draft_for_compile(manuscript.ir_sha256)

        result = compile_deliverables(seq_id, store=store)
        doc = open_docx_safe(result.docx_path.read_bytes())
        full_text = "\n".join(paragraph_text(p) for p in doc.paragraphs)
        assert "(Freud, 1908/2021)" in full_text
        assert "1908" in full_text
        assert "Die Traumdeutung" in full_text
