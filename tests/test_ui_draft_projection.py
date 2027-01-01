"""Pure in-memory characterization and purity tests for Draft tab projection."""

from __future__ import annotations

import ast
from pathlib import Path

from essay_writer.domain.ir import (
    AssignmentContract,
    CitationAnchor,
    ClaimGraph,
    ClaimNode,
    ClaimSupportNote,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    ManuscriptIR,
    ReviewVerdict,
    RevisionTicket,
    RubricRow,
    SectionIR,
    SentenceUnit,
    WordBand,
)
from essay_writer.engine.ui_draft import scrub_opt
from essay_writer.engine.ui_draft_projection import (
    MAX_FILTERED_SENTENCES,
    DraftProjectionInput,
    project_draft_state,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

_FORBIDDEN_IMPORT_ROOTS = frozenset(
    {
        "io",
        "os",
        "pathlib",
        "sqlite3",
        "subprocess",
    }
)
_FORBIDDEN_MODULE_PARTS = frozenset(
    {
        "decisions",
        "evidence_verify",
        "sequence_db",
        "store",
        "ui_access",
        "ui_draft_guard",
        "workspace",
    }
)
_FORBIDDEN_SYMBOL_NAMES = frozenset(
    {
        "load_ui_language",
        "load_verified_pdf_ui_page_maps",
        "select_project",
        "summarize_decision_check_details",
    }
)


def _make_contract(*, title_localized: str = "") -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban greening policy.",
        referencing_style="apa7",
        word_band=WordBand(min_words=800, target_words=1000, max_words=1200),
        cover_spec=CoverSpec(required_fields=("module_code",), optional_fields=()),
        required_headings=("Introduction", "Analysis"),
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=50.0,
                top_band_description="Uses peer-reviewed sources accurately.",
            ),
        ),
        gather_floor=1,
        title_localized=title_localized,
    )


def _make_evidence(*records: EvidenceRecord) -> EvidenceCatalog:
    return EvidenceCatalog(records=tuple(records))


def _make_record(
    source_id: str = "S1",
    *,
    title: str = "Urban Canopy Cooling",
    translated_title: str = "",
    summary_localized: str = "",
    quotes: tuple[str, ...] = ("Tree canopy lowers afternoon air temperatures.",),
    key_findings: tuple[str, ...] = ("Urban canopies reduce peak heat.",),
) -> EvidenceRecord:
    return EvidenceRecord(
        source_id=source_id,
        title=title,
        authors=("Chen, Lin",),
        year="2022",
        journal="Urban Studies",
        doi="10.1000/canopy.2022",
        locator="10.1000/canopy.2022",
        printed_pages=("44", "45"),
        quotes=quotes,
        key_findings=key_findings,
        retracted=False,
        translated_title=translated_title,
        summary_localized=summary_localized,
    )


def _make_section(
    section_id: str,
    heading: str,
    paragraphs: tuple[tuple[SentenceUnit, ...], ...],
) -> SectionIR:
    return SectionIR(
        section_id=section_id,
        heading=heading,
        heading_locked_by_outline=False,
        paragraphs=paragraphs,
    )


def _make_manuscript(
    sections: tuple[SectionIR, ...],
    *,
    title: str = "Urban Greening Policy",
) -> ManuscriptIR:
    return ManuscriptIR(
        sequence_id="URB7010-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title=title,
        sections=sections,
    )


def test_c1_decision_source_says_truncates_before_scrub_while_citation_excerpt_scrubs_first() -> (
    None
):
    """C1 (3060e2d1): decision source_says truncates raw text before scrubbing; citation excerpt scrubs first."""
    # Raw length: 20 BiDi chars + 24 path chars + 452 'a's + 9 tail chars = 505 (> 500).
    # Truncating raw text at 499 cuts TAIL_KEEP; scrubbing first strips 20 BiDi chars and
    # shortens /Users/alice to <home> (-6 chars), bringing scrubbed length to 479 (<= 500).
    raw_quote = ("\u202e" * 20) + "/Users/alice/secret.pdf " + ("a" * 452) + "TAIL_KEEP"
    assert len(raw_quote) == 505

    rec = _make_record("S1", quotes=(raw_quote,))
    sent = SentenceUnit(
        sentence_id="s1",
        text="Canopy cover lowers urban heat [@S1, p. 44].",
        origin="assistant",
        locked_citations=(CitationAnchor(source_id="S1", page="44", raw_marker="[@S1, p. 44]"),),
    )
    ms = _make_manuscript((_make_section("sec-1", "Introduction", ((sent,),)),))
    decision_details = {
        "draft_items": [
            {
                "section_id": "sec-1",
                "sentence_id": "s1",
                "verdict": "overclaims",
                "source_ids": ["S1"],
            }
        ]
    }

    state = project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=ms,
            contract=_make_contract(),
            evidence=_make_evidence(rec),
            decision_details=decision_details,
            scrub_text=scrub_opt,
        )
    )

    projected_sent = state.payload.paragraphs[0].sentences[0]
    assert len(projected_sent.citations) == 1
    assert len(projected_sent.notes) == 1

    citation_excerpt = projected_sent.citations[0].excerpt
    decision_source_says = projected_sent.notes[0].source_says

    assert citation_excerpt != ""
    assert decision_source_says != ""
    assert "<home>/secret.pdf" in citation_excerpt
    assert "<home>/secret.pdf" in decision_source_says
    assert "\u202e" not in citation_excerpt
    assert "\u202e" not in decision_source_says
    assert "/Users/alice" not in citation_excerpt
    assert "/Users/alice" not in decision_source_says

    # Citation excerpt scrubs first -> length drops to 479 <= 500 -> TAIL_KEEP survives untruncated.
    assert citation_excerpt.endswith("TAIL_KEEP")
    assert "…" not in citation_excerpt

    # Decision note truncates raw text at 500 BEFORE scrubbing -> TAIL_KEEP is cut off with ellipsis.
    assert decision_source_says.endswith("…")
    assert "TAIL_KEEP" not in decision_source_says


def test_c2_prose_and_display_text_strip_bidi_and_redact_posix_and_windows_paths() -> None:
    """C2 (4beec03e): prose_text and display_text strip BiDi overrides and redact host paths."""
    raw_sent = (
        "Data from \u202e/Users/alice/private/study.pdf and "
        r"C:\Users\bob\Desktop\notes.docx confirms cooling [@S1]."
    )
    sent = SentenceUnit(
        sentence_id="s1",
        text=raw_sent,
        origin="assistant",
        locked_citations=(CitationAnchor(source_id="S1", raw_marker="[@S1]"),),
    )
    ms = _make_manuscript((_make_section("sec-1", "Introduction", ((sent,),)),))

    state = project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=ms,
            contract=_make_contract(),
            evidence=_make_evidence(_make_record("S1")),
            scrub_text=scrub_opt,
        )
    )

    view = state.payload.paragraphs[0].sentences[0]
    for field_text in (view.prose_text, view.display_text, view.raw_text):
        assert "confirms cooling" in field_text
        assert "<home>/private/study.pdf" in field_text
        assert r"<home>\Desktop\notes.docx" in field_text
        assert "\u202e" not in field_text
        assert "/Users/alice" not in field_text
        assert r"C:\Users\bob" not in field_text

    # Default scrubber (scrub_text=None) still strips BiDi and control chars safely.
    default_state = project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=ms,
            contract=_make_contract(),
            evidence=_make_evidence(_make_record("S1")),
        )
    )
    default_view = default_state.payload.paragraphs[0].sentences[0]
    assert "confirms cooling" in default_view.prose_text
    assert "confirms cooling" in default_view.display_text
    assert "\u202e" not in default_view.prose_text
    assert "\u202e" not in default_view.display_text


def test_localized_zh_hk_titles_headings_and_citation_metadata() -> None:
    rec = _make_record(
        "S1",
        title="Urban Canopy Cooling",
        translated_title="城市樹冠降溫效應",
        summary_localized="研究指出樹冠能有效降低午後氣溫。",
    )
    sent = SentenceUnit(
        sentence_id="s1",
        text="Urban canopy reduces afternoon heat [@S1].",
        origin="assistant",
        locked_citations=(CitationAnchor(source_id="S1", raw_marker="[@S1]"),),
    )
    ms = _make_manuscript(
        (_make_section("sec-1", "Introduction", ((sent,),)),),
        title="Urban Greening Policy",
    )
    claim_graph = ClaimGraph(
        thesis_or_purpose="Urban trees cool cities.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                rhetorical_move="argument",
                claim_text="Tree cover reduces heat.",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S1", page="44", quote_or_fact="Cooling"),
                ),
                heading_localized="引言",
            ),
        ),
    )

    state = project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=ms,
            contract=_make_contract(title_localized="評估城市綠化政策"),
            evidence=_make_evidence(rec),
            claim_graph=claim_graph,
            ui_language="zh-HK",
            scrub_text=scrub_opt,
        )
    )

    assert state.payload.essay_title == "評估城市綠化政策"
    assert state.payload.essay_title_subtitle == "Urban Greening Policy"
    assert state.payload.sections[0].heading == "引言"
    assert state.payload.sections[0].heading_subtitle == "Introduction"
    cite = state.payload.paragraphs[0].sentences[0].citations[0]
    assert cite.title == "城市樹冠降溫效應"
    assert cite.summary == "研究指出樹冠能有效降低午後氣溫。"


def test_exact_hash_reviewer_and_decision_note_attachment() -> None:
    rec = _make_record("S1")
    s1 = SentenceUnit(
        sentence_id="s1",
        text="First drafted claim about canopy cooling [@S1].",
        origin="assistant",
        locked_citations=(CitationAnchor(source_id="S1", raw_marker="[@S1]"),),
    )
    s2 = SentenceUnit(
        sentence_id="s2",
        text="Second claim with unsupported assertion.",
        origin="assistant",
    )
    ms = _make_manuscript((_make_section("sec-1", "Introduction", ((s1, s2),)),))
    verdict = ReviewVerdict(
        ir_sha256=ms.ir_sha256,
        passed=False,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(
            RevisionTicket(
                ticket_id="T1",
                section_id="sec-1",
                sentence_id="s2",
                reason="Missing peer-reviewed citation.",
                excerpt="Second claim",
                suggested_action="Add a verified source.",
                status="open",
            ),
            RevisionTicket(
                ticket_id="T2",
                section_id="sec-1",
                sentence_id="s1",
                reason="Already resolved ticket.",
                excerpt="First drafted",
                suggested_action="None",
                status="resolved",
            ),
        ),
        claim_support_notes=(
            ClaimSupportNote(
                section_id="sec-1",
                sentence_id="s1",
                source_id="S1",
                essay_claim="Canopy cooling doubles rainfall.",
                source_says="Source discusses temperature only.",
                suggested_fix="Limit claim to afternoon air temperature.",
                severity="blocker",
            ),
        ),
    )
    decision_details = {
        "draft_items": [
            {
                "section_id": "sec-1",
                "sentence_id": "s1",
                "verdict": "supported",
                "source_ids": ["S1"],
            },
            {
                "section_id": "sec-1",
                "sentence_id": "s2",
                "verdict": "contradicted",
                "source_ids": ["S1"],
            },
        ]
    }

    matched = project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=ms,
            contract=_make_contract(),
            evidence=_make_evidence(rec),
            verdict=verdict,
            decision_details=decision_details,
            scrub_text=scrub_opt,
        )
    )
    assert matched.payload.review_state == "flagged"
    assert matched.payload.reviewer_note_count == 2
    assert matched.payload.decision_note_count == 1
    assert matched.payload.total_note_count == 3
    sents = matched.payload.paragraphs[0].sentences
    assert [n.source_kind for n in sents[0].notes] == ["reviewer"]
    assert [n.source_kind for n in sents[1].notes] == ["reviewer", "decision_model"]
    assert sents[1].notes[1].severity == "blocker"

    stale_verdict = ReviewVerdict(
        ir_sha256="0" * 64,
        passed=False,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=verdict.revision_tickets,
        claim_support_notes=verdict.claim_support_notes,
    )
    mismatched = project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=ms,
            contract=_make_contract(),
            evidence=_make_evidence(rec),
            verdict=stale_verdict,
            scrub_text=scrub_opt,
        )
    )
    assert mismatched.payload.review_state == "unreviewed"
    assert mismatched.payload.reviewer_note_count == 0
    assert mismatched.payload.total_note_count == 0


def test_flagged_only_query_and_max_filtered_sentences_truncation() -> None:
    s1 = SentenceUnit(sentence_id="s1", text="Alpha canopy finding.", origin="assistant")
    s2 = SentenceUnit(sentence_id="s2", text="Beta transit analysis.", origin="assistant")
    ms = _make_manuscript(
        (
            _make_section("sec-1", "Intro", ((s1,),)),
            _make_section("sec-2", "Analysis", ((s2,),)),
        )
    )
    decision_details = {
        "draft_items": [
            {
                "section_id": "sec-2",
                "sentence_id": "s2",
                "verdict": "uncertain",
                "source_ids": [],
            }
        ]
    }

    flagged = project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=ms,
            decision_details=decision_details,
            flagged_only=True,
        )
    )
    assert flagged.payload.filter_mode == "flagged"
    assert flagged.payload.truncated is False
    assert [s.sentence_id for p in flagged.payload.paragraphs for s in p.sentences] == ["s2"]

    searched = project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=ms,
            query="ALPHA",
        )
    )
    assert searched.payload.filter_mode == "search"
    assert [s.sentence_id for p in searched.payload.paragraphs for s in p.sentences] == ["s1"]

    many_sents = tuple(
        SentenceUnit(sentence_id=f"s{i}", text=f"Needle sentence {i}.", origin="assistant")
        for i in range(MAX_FILTERED_SENTENCES + 5)
    )
    big_ms = _make_manuscript((_make_section("sec-1", "Intro", (many_sents,)),))
    truncated_state = project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=big_ms,
            query="needle",
        )
    )
    returned_sents = [s for p in truncated_state.payload.paragraphs for s in p.sentences]
    assert truncated_state.payload.truncated is True
    assert len(returned_sents) == MAX_FILTERED_SENTENCES


def test_optional_pdf_page_map_loader_purity_and_lazy_invocation() -> None:
    rec = _make_record("S1")
    unpaged_sent = SentenceUnit(
        sentence_id="s1",
        text="General canopy claim [@S1].",
        origin="assistant",
        locked_citations=(CitationAnchor(source_id="S1", raw_marker="[@S1]"),),
    )
    paged_sent = SentenceUnit(
        sentence_id="s2",
        text="Specific page claim [@S1, p. 44].",
        origin="assistant",
        locked_citations=(CitationAnchor(source_id="S1", page="44", raw_marker="[@S1, p. 44]"),),
    )
    ms_unpaged = _make_manuscript((_make_section("sec-1", "Intro", ((unpaged_sent,),)),))
    ms_paged = _make_manuscript((_make_section("sec-1", "Intro", ((paged_sent,),)),))

    # load_pdf_page_maps=None succeeds purely with None PDF page metadata.
    no_loader = project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=ms_paged,
            evidence=_make_evidence(rec),
            load_pdf_page_maps=None,
        )
    )
    cite_none = no_loader.payload.paragraphs[0].sentences[0].citations[0]
    assert cite_none.pdf_page_index is None
    assert cite_none.pdf_total_pages is None

    # Callback is skipped when no selected sentence cites a page.
    called_with: list[set[str]] = []

    def _loader(source_ids: set[str]) -> tuple[dict[str, dict[str, int]], dict[str, int]]:
        called_with.append(set(source_ids))
        return {"S1": {"44": 3}}, {"S1": 12}

    project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=ms_unpaged,
            evidence=_make_evidence(rec),
            load_pdf_page_maps=_loader,
        )
    )
    assert called_with == []

    # Callback runs lazily when a paged citation is selected.
    with_loader = project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=ms_paged,
            evidence=_make_evidence(rec),
            load_pdf_page_maps=_loader,
        )
    )
    assert called_with == [{"S1"}]
    cite_resolved = with_loader.payload.paragraphs[0].sentences[0].citations[0]
    assert cite_resolved.pdf_page_index == 3
    assert cite_resolved.pdf_total_pages == 12


def test_empty_manuscript_projects_cleanly_in_memory() -> None:
    state = project_draft_state(
        DraftProjectionInput(
            essay_id="URB7010-1",
            manuscript=None,
            contract=_make_contract(title_localized="評估城市綠化政策"),
            ui_language="zh-HK",
            phase="research",
            read_only=True,
        )
    )
    assert state.active_essay_id == "URB7010-1"
    assert state.phase == "research"
    assert state.payload.read_only is True
    assert state.payload.essay_title == "評估城市綠化政策"
    assert state.payload.paragraphs == ()
    assert "No drafted sections exist yet for URB7010-1." in state.summary


def test_pure_projection_modules_import_zero_io_or_db_dependencies() -> None:
    """AST purity guard: ui_draft_projection.py and ui_draft_notes.py never import I/O/DB modules."""
    target_paths = (
        REPO_ROOT / "src" / "essay_writer" / "engine" / "ui_draft_projection.py",
        REPO_ROOT / "src" / "essay_writer" / "engine" / "ui_draft_notes.py",
    )
    violations: list[str] = []
    parsed_files = 0
    for path in target_paths:
        assert path.is_file(), f"Missing pure projection module: {path}"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        parsed_files += 1
        rel = path.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    if parts[0] in _FORBIDDEN_IMPORT_ROOTS or any(
                        part in _FORBIDDEN_MODULE_PARTS for part in parts
                    ):
                        violations.append(f"{rel}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                parts = mod.split(".") if mod else []
                if parts and (
                    parts[0] in _FORBIDDEN_IMPORT_ROOTS
                    or any(part in _FORBIDDEN_MODULE_PARTS for part in parts)
                ):
                    violations.append(f"{rel}: from {mod} import ...")
                for alias in node.names:
                    if alias.name in _FORBIDDEN_SYMBOL_NAMES:
                        violations.append(f"{rel}: from {mod} import {alias.name}")
    assert parsed_files == len(target_paths)
    assert violations == []
