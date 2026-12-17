"""Regression tests for 6 bugs caught during a live end-to-end Essay Writer run."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from docx import Document
from helpers import make_standard_pdf

from essay_writer.citations.cite_open import (
    _edge_folio_tokens,
    _extract_acm_edge_folio,
    _extract_page_of,
    _printed_numbers,
    open_for_citation,
)
from essay_writer.domain.claim_audit import find_unanchored_citations
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    RubricRow,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.engine.compiler import CompileError, compile_deliverables
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.engine.fsm import commit_section, skip_micro_writing_sheet
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.install.antigravity_plugin import render_plugin_skill
from essay_writer.mcp.schemas import WRITER_TOOL_SPECS, vnext_instructions
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.student_voice import prose_for_surface
from essay_writer.workspace.paths import sequence_dir


def _setup_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))
    return root


def _write_pdf(folder: Path, rel: str, pages: list[list[str]]) -> Path:
    dest = folder / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(make_standard_pdf(pages))
    return dest


def _make_evidence_records(folder: Path, count: int) -> EvidenceCatalog:
    records: list[EvidenceRecord] = []
    for idx in range(1, count + 1):
        rel = f"sources/author{idx}-2023.pdf"
        _write_pdf(
            folder,
            rel,
            [
                [
                    "7",
                    f"Study {idx} on Adaptive Learning",
                    f"Evidence from study {idx} shows adaptive models can improve engagement across schools.",
                ],
                [
                    "8",
                    f"Further evaluation from study {idx} confirms measurable gains in retention.",
                ],
            ],
        )
        records.append(
            EvidenceRecord(
                source_id=f"S{idx}",
                title=f"Study {idx} on Adaptive Learning",
                authors=(f"Author{idx}, A.",),
                year="2023",
                locator=rel,
                printed_pages=("7", "8"),
                quotes=("improve engagement",),
                key_findings=(f"Study {idx} confirms measurable gains in retention.",),
                journal="Journal of Learning Analytics",
                volume="10",
                pages="7-8",
            )
        )
    return EvidenceCatalog(records=tuple(records))


def _seed_drafted_and_reviewed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str,
    source_count: int = 4,
    body_markdown: str | None = None,
) -> tuple[str, Path, SequenceStore, AssignmentContract]:
    _setup_workspace(tmp_path, monkeypatch)
    seq_id = f"{module}-1"
    folder = sequence_dir(module, 1)
    folder.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)

    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Evaluate how adaptive learning models affect classroom engagement.",
        word_band=WordBand(min_words=10, max_words=1000, target_words=200),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=100.0,
                top_band_description="Grounds claims accurately in opened papers.",
            ),
        ),
        gather_floor=1,
    )
    store.save_contract(contract, actor="student")

    verified = verify_and_open_evidence(
        seq_id,
        _make_evidence_records(folder, source_count),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="assistant")

    graph = ClaimGraph(
        thesis_or_purpose="Adaptive models improve classroom engagement when paired with teacher oversight.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-intro",
                claim_text="Adaptive systems lift student participation across cohorts.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="7"),),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store, actor="student")

    section_body = body_markdown or (
        'Adaptive learning models can "improve engagement" across diverse schools [@S1, p. 7]. '
        "Multi-site evaluations also report steady gains in learner retention across cohorts [@S2, p. 8]. "
        "Teacher guidance remains essential to interpret automated dashboards accurately [@S3, p. 7]. "
        "Longitudinal follow-up confirms sustained classroom participation over a full term [@S4, p. 8]."
    )
    commit_section(
        store,
        "sec-intro",
        "Introduction",
        section_body,
        title="Adaptive Learning and Classroom Engagement",
    )

    ctx = inspect_for_review(seq_id)
    assert ctx.gate_report.passed, [b.message for b in ctx.gate_report.blockers]
    verdict = build_review_verdict(ctx, passed=True)
    record_review_verdict(seq_id, verdict)
    store.approve_draft_for_compile(ctx.manuscript.ir_sha256, actor="student")
    return seq_id, folder, store, contract


# ---------------------------------------------------------------------------
# Bug 1: save_evidence & save_contract after drafting sync manuscript bindings
# ---------------------------------------------------------------------------


def test_save_evidence_after_drafting_rebinds_manuscript_and_unblocks_rereview_and_compile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Adding extra verified PDFs after drafting invalidates old review, then allows re-review & compile."""
    seq_id, folder, store, _contract = _seed_drafted_and_reviewed(
        tmp_path, monkeypatch, module="EDU1001", source_count=4
    )
    before_ms = store.load_latest_manuscript()
    assert before_ms is not None
    assert store.is_draft_approved_for_compile(before_ms.ir_sha256) is True

    # Add 3 more verified PDFs (4 -> 7 sources) after drafting & review.
    expanded_verified = verify_and_open_evidence(
        seq_id,
        _make_evidence_records(folder, 7),
        base_dir=folder,
    )
    new_digest = store.save_evidence(expanded_verified.catalog, actor="assistant")

    after_ms = store.load_latest_manuscript()
    assert after_ms is not None
    assert after_ms.revision == before_ms.revision + 1
    assert after_ms.evidence_sha256 == new_digest
    assert after_ms.ir_sha256 != before_ms.ir_sha256

    # Security invariant: prior passing review & student approval are automatically invalid.
    assert store.load_passing_verdict_for(after_ms.ir_sha256) is None
    assert store.is_draft_approved_for_compile(after_ms.ir_sha256) is False
    assert store.is_draft_approved_for_compile(before_ms.ir_sha256) is False

    preview_before = dispatch_writer_tool(
        "essay_compile", {"action": "preview", "essay_id": seq_id}
    )
    assert preview_before.is_error is False
    assert preview_before.structured_content["data"]["review_passed"] is False  # type: ignore[index]
    assert preview_before.structured_content["data"]["ready"] is False  # type: ignore[index]

    approve_blocked = dispatch_writer_tool(
        "essay_compile", {"action": "approve_draft", "essay_id": seq_id}
    )
    assert approve_blocked.is_error is True
    assert approve_blocked.structured_content["error_code"] == "unreviewed-manuscript"  # type: ignore[index]

    with pytest.raises(CompileError) as exc_info:
        compile_deliverables(seq_id, store=store)
    assert exc_info.value.code == "unreviewed-manuscript"

    # Re-saving identical evidence catalog is a no-op (does not bump revision again).
    store.save_evidence(expanded_verified.catalog, actor="assistant")
    same_ms = store.load_latest_manuscript()
    assert same_ms is not None
    assert same_ms.revision == after_ms.revision
    assert same_ms.ir_sha256 == after_ms.ir_sha256

    # Re-run independent review on the new ir_sha256 -> approve_draft & compile now succeed!
    fresh_ctx = inspect_for_review(seq_id)
    assert fresh_ctx.manuscript.ir_sha256 == after_ms.ir_sha256
    assert fresh_ctx.gate_report.passed, [b.message for b in fresh_ctx.gate_report.blockers]
    fresh_verdict = build_review_verdict(fresh_ctx, passed=True)
    record_review_verdict(seq_id, fresh_verdict)

    approve_ok = dispatch_writer_tool(
        "essay_compile", {"action": "approve_draft", "essay_id": seq_id}
    )
    assert approve_ok.is_error is False, approve_ok.structured_content
    assert approve_ok.structured_content["data"]["student_approved"] is True  # type: ignore[index]

    compile_ok = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id})
    assert compile_ok.is_error is False, compile_ok.structured_content
    docx_path = Path(compile_ok.structured_content["data"]["deliverables"]["docx_path"])  # type: ignore[index]
    assert docx_path.is_file()


def test_save_contract_after_drafting_rebinds_manuscript_and_unblocks_rereview_and_compile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Updating the brief via save_contract after drafting forces re-approval + re-review, then compiles cleanly."""
    seq_id, _folder, store, old_contract = _seed_drafted_and_reviewed(
        tmp_path, monkeypatch, module="EDU1002", source_count=4
    )
    before_ms = store.load_latest_manuscript()
    assert before_ms is not None

    updated_contract = AssignmentContract(
        brief_sha256=old_contract.brief_sha256,
        rubric_sha256=old_contract.rubric_sha256,
        genre=old_contract.genre,
        question="Critically evaluate how adaptive learning models affect classroom engagement and retention.",
        word_band=old_contract.word_band,
        cover_spec=old_contract.cover_spec,
        required_headings=old_contract.required_headings,
        rubric_criteria=old_contract.rubric_criteria,
        gather_floor=old_contract.gather_floor,
    )
    new_contract_digest = store.save_contract(updated_contract, actor="student")

    after_ms = store.load_latest_manuscript()
    assert after_ms is not None
    assert after_ms.revision == before_ms.revision + 1
    assert after_ms.contract_sha256 == new_contract_digest
    assert after_ms.ir_sha256 != before_ms.ir_sha256

    # Security invariant: plan approval, review verdict, and draft approval are all invalidated.
    assert store.is_plan_approved() is False
    assert store.load_passing_verdict_for(after_ms.ir_sha256) is None
    assert store.is_draft_approved_for_compile(after_ms.ir_sha256) is False

    with pytest.raises(CompileError):
        compile_deliverables(seq_id, store=store)

    # Re-approve plan and re-run independent review -> approve_draft & compile succeed!
    store.approve_plan(actor="student")
    fresh_ctx = inspect_for_review(seq_id)
    assert fresh_ctx.manuscript.ir_sha256 == after_ms.ir_sha256
    assert fresh_ctx.gate_report.passed, [b.message for b in fresh_ctx.gate_report.blockers]
    record_review_verdict(seq_id, build_review_verdict(fresh_ctx, passed=True))

    approve_ok = dispatch_writer_tool(
        "essay_compile", {"action": "approve_draft", "essay_id": seq_id}
    )
    assert approve_ok.is_error is False, approve_ok.structured_content

    compile_ok = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id})
    assert compile_ok.is_error is False, compile_ok.structured_content
    docx_path = Path(compile_ok.structured_content["data"]["deliverables"]["docx_path"])  # type: ignore[index]
    assert docx_path.is_file()


# ---------------------------------------------------------------------------
# Bug 2: prose_for_surface preserves spaces around direct quotes on all surfaces
# ---------------------------------------------------------------------------


def test_prose_for_surface_preserves_quote_spacing_across_surfaces() -> None:
    """Direct quotes retain boundary whitespace without gluing words or spacing before punctuation."""
    assert (
        prose_for_surface('models can "improve engagement" across schools.', "word")
        == 'models can "improve engagement" across schools.'
    )
    assert (
        prose_for_surface("models can “improve engagement” across schools.", "word")
        == "models can “improve engagement” across schools."
    )
    assert (
        prose_for_surface('Smith argued "improve engagement".', "word")
        == 'Smith argued "improve engagement".'
    )
    assert (
        prose_for_surface('Smith argued "improve engagement" .', "word")
        == 'Smith argued "improve engagement".'
    )
    assert (
        prose_for_surface('Smith argued "improve engagement" [@S1, p. 7].', "word")
        == 'Smith argued "improve engagement" [@S1, p. 7].'
    )
    assert (
        prose_for_surface('Compare "first claim" and "second claim" closely.', "word")
        == 'Compare "first claim" and "second claim" closely.'
    )
    assert prose_for_surface('"first" "second"', "word") == '"first" "second"'
    assert (
        prose_for_surface('  Grok Build "improve engagement" Grok Build  ', "word")
        == '"improve engagement"'
    )
    assert (
        prose_for_surface('Models Grok Build "improve engagement" across schools.', "word")
        == 'Models "improve engagement" across schools.'
    )
    assert prose_for_surface('("improve engagement"), clearly.', "word") == (
        '("improve engagement"), clearly.'
    )

    # Sibling surfaces: annotation and review keep clean quote spacing AND run-boundary spaces.
    for surface in ("annotation", "review"):
        assert (
            prose_for_surface('models can "improve engagement" across schools.', surface)
            == 'models can "improve engagement" across schools.'
        )
        assert (
            prose_for_surface('Smith argued "improve engagement".', surface)
            == 'Smith argued "improve engagement".'
        )
        assert (
            prose_for_surface('Smith argued "improve engagement" .', surface)
            == 'Smith argued "improve engagement".'
        )
    # Styled citation runs rely on trailing/leading spaces being preserved on annotation surface.
    assert prose_for_surface("Smith, J. (2023) ", "annotation") == "Smith, J. (2023) "


def test_compiled_docx_preserves_spaces_around_direct_quotes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end Word compile keeps spaces around direct quotes inside the saved .docx."""
    seq_id, _folder, store, _contract = _seed_drafted_and_reviewed(
        tmp_path,
        monkeypatch,
        module="EDU2001",
        source_count=4,
        body_markdown=(
            'Adaptive models can "improve engagement" across schools when teachers guide tasks [@S1, p. 7]. '
            "Further trials confirm measurable retention gains across cohorts [@S2, p. 8]."
        ),
    )
    result = compile_deliverables(seq_id, store=store)
    doc = Document(str(result.docx_path))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert 'models can "improve engagement" across schools' in full_text
    assert 'can"improve engagement"across' not in full_text


# ---------------------------------------------------------------------------
# Bug 3: Real publisher PDF page-number parsing (PLOS, Elsevier/LaTeX, ACM)
# ---------------------------------------------------------------------------


def test_plos_digital_health_slash_folios_including_page_one_banner(tmp_path: Path) -> None:
    """PLOS '1 / 12' inside page 1 metadata banner and 'N / 12' footers parse cleanly without body noise."""
    pages = [
        # Page 1: PLOS metadata banner appears mid-page (not an edge line) + spurious body number 3356
        (
            "RESEARCH ARTICLE\n"
            "Performance of ChatGPT on USMLE\n"
            "Tiffany H. Kung et al.\n"
            "Abstract\n"
            "Large language models achieved passing thresholds across exams.\n"
            "3356\n"
            "PLOS Digital Health | https://doi.org/10.1371/journal.pdig.0000198 February 9, 2023 1 / 12\n"
            "Funding: The authors received no specific funding for this work.\n"
            "Competing interests: The authors have declared no competing interests.\n"
            "Introduction\n"
            "Clinical reasoning benchmarks evaluate diagnostic synthesis.\n"
            "End of page one body text."
        ),
        *[
            (
                f"Results section text for page {n}.\n"
                "3356\n"
                f"PLOS Digital Health | https://doi.org/10.1371/journal.pdig.0000198 February 9, 2023 {n} / 12"
            )
            for n in range(2, 13)
        ],
    ]
    assert _printed_numbers(pages, None) == tuple(str(n) for n in range(1, 13))

    # End-to-end on real generated PDF via open_for_citation
    pdf_path = _write_pdf(
        tmp_path,
        "Kung_2023_4.pdf",
        [page.splitlines() for page in pages],
    )
    opened = open_for_citation(pdf_path)
    assert opened.printed_pages == tuple(str(n) for n in range(1, 13))


def test_elsevier_latex_preprint_slash_folios_and_spurious_body_number_excluded() -> None:
    """Elsevier/LaTeX 'Title — 2/13' headers backfill unnumbered page 1 and drop spurious body numbers like 3356."""
    pages = [
        # Page 1: unnumbered title page with a standalone body number 3356
        (
            "ChatGPT for Good? On Opportunities and Challenges of Large Language Models for Education\n"
            "Enkelejda Kasneci et al.\n"
            "Abstract\n"
            "3356\n"
            "Large language models create opportunities and challenges for educators.\n"
            "Keywords: Large language models, Education"
        ),
        *[
            (
                f"ChatGPT for Good? On Opportunities and Challenges — {n}/13\n"
                f"Section prose on page {n}.\n"
                "3356\n"
                "Concluding line of page."
            )
            for n in range(2, 14)
        ],
    ]
    assert _printed_numbers(pages, None) == tuple(str(n) for n in range(1, 14))


def test_acm_journal_article_colon_page_folios_huang_and_chang() -> None:
    """ACM leading ('1:2 Huang, et al.') and trailing ('Title 1:3', 'Title 111:3') folios backfill page 1 cleanly."""
    # Huang et al. pattern (58 pages, article 1)
    huang_pages = [
        "A Survey on Hallucination in Large Language Models\nLei Huang et al.\nAbstract\n3356\nIntroductory prose.",
        *[
            (
                f"1:{n} Huang, et al.\nBody prose on even page {n}.\n3356"
                if n % 2 == 0
                else f"A Survey on Hallucination in Large Language Models 1:{n}\nBody prose on odd page {n}.\n3356"
            )
            for n in range(2, 59)
        ],
    ]
    assert _printed_numbers(huang_pages, None) == tuple(str(n) for n in range(1, 59))

    # Chang et al. pattern (45 pages, article 111)
    chang_pages = [
        "A Survey on Evaluation of Large Language Models\nYupeng Chang et al.\nAbstract\n3356\nIntroductory prose.",
        *[
            (
                f"111:{n} Chang et al.\nBody prose on even page {n}.\n3356"
                if n % 2 == 0
                else f"A Survey on Evaluation of Large Language Model 111:{n}\nBody prose on odd page {n}.\n3356"
            )
            for n in range(2, 46)
        ],
    ]
    assert _printed_numbers(chang_pages, None) == tuple(str(n) for n in range(1, 46))


def test_publisher_folio_negative_guards_and_redos_safety() -> None:
    """Dates, ratios, timestamps, year:page cites, and out-of-range folios never become printed pages."""
    # Date 2/12 in a 30-page PDF must NOT match (total_num=12 != total_pages=30)
    thirty_pages = [f"Published 2/12\nBody prose on page {i}." for i in range(1, 31)]
    assert _printed_numbers(thirty_pages, None) == ()

    # Full slash date 2/12/2023 on a 12-page PDF must NOT match
    twelve_date_pages = [f"Date 2/12/2023\nBody prose on page {i}." for i in range(1, 13)]
    assert _printed_numbers(twelve_date_pages, None) == ()

    # Body prose fraction '1/12' on page 1 of a 12-page PDF (non-edge, non-banner) must NOT match
    twelve_prose_pages = [
        "Title\nAuthor\nAbstract\nMethods\nWe observed a ratio of 1/12\nResults\nDiscussion\nSummary\nClosing remark.",
        *[f"Body prose on page {i}." for i in range(2, 13)],
    ]
    assert _printed_numbers(twelve_prose_pages, None) == ()

    # Timestamps, ratios, year:page citations, and out-of-range ACM pages must NOT match
    false_acm_pages = [
        "Downloaded at 14:25\nBody text.",
        "Scale ratio 1:2\nBody text.",
        "Smith 2024:3\nBody text.",
        "Running Title 1:99\nBody text.",
    ]
    assert _printed_numbers(false_acm_pages, None) == ()

    # Edge-line AND mid-page 'Published 2023 2/12', 'Received 2023 3/12', and 'ratio 2/12' must NOT match
    twelve_published_pages = [
        "Published 2023 1/12\nAbstract\nMethods\nResults\nDiscussion\nPublished 2023 1/12",
        "Received 2023 2/12\nAbstract\nMethods\nPublished 2023 2/12\nResults\nDiscussion\nratio 2/12",
        *[
            f"Received 2023 {i}/12\nBody prose on page {i}.\nPublished 2023 {i}/12"
            for i in range(3, 13)
        ],
    ]
    assert _printed_numbers(twelve_published_pages, None) == ()

    # ReDoS timing checks on adversarial inputs (including 50k-space O(n^2) trap on _extract_acm_edge_folio)
    t_acm = time.process_time()
    adversarial_spaces = "a" + " " * 50_000 + "a"
    assert _extract_acm_edge_folio(adversarial_spaces, total_pages=12) is None
    assert _printed_numbers([adversarial_spaces], None) == ()
    assert time.process_time() - t_acm < 0.5

    n = 10_000
    t0 = time.process_time()
    for payload in ("a" + " " * n + "a", "1 / " * (n // 4), "111:2 " * (n // 6)):
        _extract_page_of(payload, is_edge=True, total_pages=12)
        _edge_folio_tokens(payload, total_pages=12)
        _extract_acm_edge_folio(payload, total_pages=12)
    elapsed = time.process_time() - t0
    assert elapsed < 0.5, f"Folio parsing too slow on adversarial input: {elapsed:.3f}s"


def test_mixed_structured_page_one_and_plain_folios_keeps_all_pages_and_drops_spurious_body() -> (
    None
):
    """A 12-page PDF with page-1 '1 / 12' and plain folios 2..12 drops 3356 and unconnected 1002..1012."""
    pages = [
        (
            "Title of Study\n"
            "Author Name\n"
            "Abstract\n"
            "3356\n"
            "Journal | https://doi.org/10.1000/example.1 1 / 12\n"
            "Introductory prose.\n"
            "Closing line."
        ),
        *[f"{1000 + n}\nBody prose on page {n}.\n3356\n{n}" for n in range(2, 13)],
    ]
    assert _printed_numbers(pages, None) == tuple(str(n) for n in range(1, 13))


# ---------------------------------------------------------------------------
# Bug 4: find_unanchored_citations skips unpaginated PDFs
# ---------------------------------------------------------------------------


def test_find_unanchored_citations_skips_unpaginated_pdf_but_keeps_paginated_and_missing() -> None:
    """Unpaginated sources (printed_pages=()) never receive a bogus 'p. 1' anchor nag."""
    section = parse_section_markdown(
        "sec-1",
        "Analysis",
        (
            "Unpaginated report notes rapid adoption [@S4]. "
            "Paginated journal paper reports 18 percent gains [@S1]. "
            "Unknown source is also cited without a page [@S9]."
        ),
    )
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Paginated Paper",
                authors=("Smith, A.",),
                year="2023",
                locator="sources/smith.pdf",
                printed_pages=("7", "8"),
            ),
            EvidenceRecord(
                source_id="S4",
                title="Unpaginated Web PDF",
                authors=("Brown, B.",),
                year="2024",
                locator="sources/brown.pdf",
                printed_pages=(),
            ),
        )
    )
    notes = find_unanchored_citations(section, evidence)
    by_sid = {n["source_id"]: n for n in notes}
    assert "S4" not in by_sid
    assert "S1" in by_sid
    assert "p. 7" in by_sid["S1"]["message"]
    assert "S9" in by_sid


# ---------------------------------------------------------------------------
# UX Polish 5: essay_research schema item properties & instructions budget
# ---------------------------------------------------------------------------


def test_essay_research_schema_documents_records_and_nodes_items_under_budget() -> None:
    """essay_research advertises item properties on records & nodes while instructions stay <6 KB."""
    spec = next(tool for tool in WRITER_TOOL_SPECS if tool.name == "essay_research")
    props = spec.input_schema["properties"]

    records_items = props["records"]["items"]
    assert records_items["type"] == "object"
    assert records_items["additionalProperties"] is True
    for field in (
        "source_id",
        "title",
        "authors",
        "year",
        "locator",
        "quotes",
        "key_findings",
        "doi",
        "journal",
    ):
        assert field in records_items["properties"], f"records.items missing {field}"
    assert records_items["properties"]["quotes"]["type"] == "array"
    assert records_items["properties"]["key_findings"]["type"] == "array"

    nodes_items = props["nodes"]["items"]
    assert nodes_items["type"] == "object"
    assert nodes_items["additionalProperties"] is True
    for field in (
        "claim_id",
        "section_id",
        "claim_text",
        "rhetorical_move",
        "evidence_refs",
        "student_note",
    ):
        assert field in nodes_items["properties"], f"nodes.items missing {field}"
    assert nodes_items["properties"]["rhetorical_move"]["enum"] == [
        "argument",
        "case_analysis",
        "counter_evidence",
        "method_critique",
        "synthesis",
    ]
    ref_items = nodes_items["properties"]["evidence_refs"]["items"]
    assert ref_items["type"] == "object"
    for ref_field in ("source_id", "page", "quote_or_fact"):
        assert ref_field in ref_items["properties"]

    assert len(vnext_instructions().encode("utf-8")) < 6_000


# ---------------------------------------------------------------------------
# UX Polish 6: Antigravity skill staged:true fallback guidance
# ---------------------------------------------------------------------------


def test_antigravity_skill_documents_staged_confirm_action_fallback() -> None:
    """antigravity_skill.md tells the host to immediately finalize staged:true checkpoints."""
    skill = render_plugin_skill()
    assert "staged: true" in skill
    assert "tx_id" in skill
    assert 'essay_draft(action="confirm_action"' in skill
    assert "approve_plan" in skill
    assert "writing_sheet_skip" in skill
    assert "approve_draft" in skill
