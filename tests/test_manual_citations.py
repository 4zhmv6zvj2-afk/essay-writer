"""Tests for manual citation sidecar, double-locked Lean partitioning, gates, and MCP app tool."""

from __future__ import annotations

from pathlib import Path

import pytest
from helpers import setup_workspace

from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    ReviewVerdict,
    SectionIR,
    SentenceUnit,
    WordBand,
)
from essay_writer.engine.research_ops import prune_unused_evidence
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import SequenceStore


def _make_contract(referencing_style: str = "apa7") -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="How does climate policy evolve?",
        word_band=WordBand(min_words=10, max_words=500, target_words=200),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(),
        gather_floor=1,
        referencing_style=referencing_style,
    )


def _make_records() -> tuple[EvidenceRecord, EvidenceRecord]:
    s1 = EvidenceRecord(
        source_id="S1",
        title="Climate Governance",
        authors=("Jones, Alice",),
        year="2020",
        journal="Policy Review",
        source_type="journal_article",
        doi="10.1000/jones.2020",
    )
    s2 = EvidenceRecord(
        source_id="S2",
        title="Beck Depression Inventory",
        authors=("Beck, Aaron T.",),
        year="1996",
        publisher="Psychological Corporation",
        source_type="other",
    )
    return s1, s2


def test_normalize_manual_citation_sanitization_limits_and_rejections() -> None:
    from essay_writer.domain.manual_citation_codec import normalize_manual_citation

    cleaned = normalize_manual_citation(
        "  (\u202eBeck,\n\t 1996\u200b)\x00  ",
        "  Beck, A. T. (1996).\r\nBeck Depression Inventory\u200f.\rPsychological Corporation.  ",
    )
    assert cleaned == (
        "(Beck, 1996)",
        "Beck, A. T. (1996).\nBeck Depression Inventory.\nPsychological Corporation.",
    )

    assert normalize_manual_citation("   ", "\n\t  ") is None
    assert normalize_manual_citation("ignored", "ignored", clear=True) is None

    with pytest.raises(ValueError, match="both"):
        normalize_manual_citation("(Beck, 1996)", "   ")
    with pytest.raises(ValueError, match="both"):
        normalize_manual_citation("  ", "Beck, A. T. (1996).")

    assert normalize_manual_citation("a" * 200, "b" * 2000) == ("a" * 200, "b" * 2000)
    with pytest.raises(ValueError, match="200"):
        normalize_manual_citation("a" * 201, "Valid ref.")
    with pytest.raises(ValueError, match="2,000"):
        normalize_manual_citation("(A, 2020)", "b" * 2001)

    for bad_in, bad_ref in (
        ("(@S1)", "Valid ref."),
        ("(Beck, 1996)", "See @S2 for details."),
        ("[@S1]", "Valid ref."),
        ("[Beck, 1996]", "Valid ref."),
        ("(Beck, 1996)", "Beck [1996]."),
        ("<w:t>Beck</w:t>", "Valid ref."),
        ("(Beck, 1996)", "Beck <W:r>1996</W:r>."),
    ):
        with pytest.raises(ValueError):
            normalize_manual_citation(bad_in, bad_ref)


def test_sqlite_manual_citations_sidecar_compatibility_lifecycle_and_seals(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path / "mc_store", monkeypatch, isolate_home=True)
    essay_id = "MC1001-1"
    store = SequenceStore(essay_id)
    c_sha = store.save_contract(_make_contract("apa7"))
    s1, s2 = _make_records()
    catalog = EvidenceCatalog(records=(s1, s2))
    orig_catalog_sha = catalog.catalog_sha256
    store.save_evidence(catalog)
    store.save_tutor_comments([{"comment_text": "Keep this sibling comment."}])

    ms = ManuscriptIR(
        sequence_id=essay_id,
        revision=1,
        contract_sha256=c_sha,
        evidence_sha256=orig_catalog_sha,
        title="Climate Policy",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Introduction",
                heading_locked_by_outline=False,
                paragraphs=(
                    (SentenceUnit(sentence_id="s1", text="Analysis [@S1].", origin="assistant"),),
                ),
            ),
        ),
    )
    saved_ms = store.save_manuscript(ms)
    verdict = ReviewVerdict(
        ir_sha256=saved_ms.ir_sha256,
        passed=True,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        reviewer_seat="reviewer",
        examiner_summary="Solid draft.",
    )
    store.save_review_verdict(verdict)
    store.approve_draft_for_compile(saved_ms.ir_sha256)

    assert store.load_manual_citations() == {}
    assert store.load_passing_verdict_for(saved_ms.ir_sha256) is not None
    assert store.is_draft_approved_for_compile(saved_ms.ir_sha256) is True

    updated = store.set_manual_citation(
        "S2",
        "apa7",
        in_text="(Beck, 1996)",
        reference_text="Beck, A. T. (1996). Beck Depression Inventory. Psychological Corporation.",
    )
    assert updated["S2"]["apa7"]["in_text"] == "(Beck, 1996)"
    assert store.load_evidence() is not None
    assert store.load_evidence().catalog_sha256 == orig_catalog_sha  # type: ignore[union-attr]
    assert len(store.load_tutor_comments()) == 1
    ms_after_set = store.load_latest_manuscript()
    assert ms_after_set is not None
    assert ms_after_set.ir_sha256 != saved_ms.ir_sha256
    assert store.load_passing_verdict_for(saved_ms.ir_sha256) is None
    assert store.is_draft_approved_for_compile(saved_ms.ir_sha256) is False
    prov_types = [ev["event_type"] for ev in store.list_provenance()]
    assert "manual_citation_saved" in prov_types

    verdict_after_set = ReviewVerdict(
        ir_sha256=ms_after_set.ir_sha256,
        passed=True,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        reviewer_seat="reviewer",
        examiner_summary="Solid draft.",
    )
    store.save_review_verdict(verdict_after_set)
    store.approve_draft_for_compile(ms_after_set.ir_sha256)
    assert store.load_passing_verdict_for(ms_after_set.ir_sha256) is not None
    assert store.is_draft_approved_for_compile(ms_after_set.ir_sha256) is True

    cleared = store.set_manual_citation("S2", "apa7", clear=True)
    assert cleared == {}
    assert store.load_passing_verdict_for(ms_after_set.ir_sha256) is None
    assert store.is_draft_approved_for_compile(ms_after_set.ir_sha256) is False
    assert "manual_citation_cleared" in [ev["event_type"] for ev in store.list_provenance()]

    store.set_manual_citation(
        "S2",
        "apa7",
        in_text="(Beck, 1996)",
        reference_text="Beck, A. T. (1996). Beck Depression Inventory.",
    )
    pruned = prune_unused_evidence(store, ["S2"])
    assert pruned.ok is True
    assert store.load_manual_citations() == {}


def test_llm_inputs_reject_manual_citation_and_manual_unverified(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path / "mc_llm", monkeypatch, isolate_home=True)
    essay_id = "MC1002-1"
    store = SequenceStore(essay_id)
    store.save_contract(_make_contract("apa7"))

    with pytest.raises(ValueError, match="manual_citation"):
        EvidenceRecord.from_dict(
            {
                "source_id": "S1",
                "title": "Test",
                "authors": ["Smith, J."],
                "year": "2024",
                "manual_citation": {"in_text": "(Smith, 2024)", "reference_text": "Smith (2024)."},
            }
        )

    with pytest.raises(ValueError):
        EvidenceRecord(
            source_id="S1",
            title="Test",
            authors=("Smith, J.",),
            year="2024",
            source_origin="manual_unverified",  # type: ignore[arg-type]
        )

    res_save = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": essay_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Test",
                    "authors": ["Smith, J."],
                    "year": "2024",
                    "manual_citation": {"in_text": "(Smith, 2024)", "reference_text": "Smith."},
                }
            ],
        },
    )
    assert res_save.is_error is True

    res_pdf = dispatch_writer_tool(
        "essay_research",
        {
            "action": "add_pdf",
            "essay_id": essay_id,
            "source_path": "paper.pdf",
            "manual_citation": {"in_text": "(Smith, 2024)", "reference_text": "Smith."},
        },
    )
    assert res_pdf.is_error is True
    assert res_pdf.structured_content is not None
    assert res_pdf.structured_content["error_code"] == "invalid-input"

    res_pdf_origin = dispatch_writer_tool(
        "essay_research",
        {
            "action": "add_pdf",
            "essay_id": essay_id,
            "source_path": "paper.pdf",
            "source_origin": "manual_unverified",
        },
    )
    assert res_pdf_origin.is_error is True


def _patch_s2_unsupported(
    monkeypatch: pytest.MonkeyPatch,
    *,
    unsupported_styles: frozenset[str] = frozenset({"apa7"}),
    refused_source_ids: frozenset[str] = frozenset({"S2"}),
    refusal_code: str = "UNSUPPORTED_SECTION",
) -> None:
    """Wrap ``plan_document`` on all 3 style plugins so selected sources return Lean refusal."""
    from camp_cite.model import CheckIssue, DocumentCitationPlan
    from camp_cite.styles.apa7 import Apa7Plugin
    from camp_cite.styles.harvard_au import HarvardAuPlugin
    from camp_cite.styles.harvard_ctr import HarvardCtrPlugin

    for cls, style_id in (
        (Apa7Plugin, "apa7"),
        (HarvardCtrPlugin, "harvard_ctr"),
        (HarvardAuPlugin, "harvard_au"),
    ):
        orig = cls.plan_document

        def _wrapped(
            self: object,
            cards: object,
            clusters: object = (),
            *,
            _orig: object = orig,
            _style_id: str = style_id,
        ) -> DocumentCitationPlan:
            card_list = list(cards)  # type: ignore[call-overload]
            hit_ids = [
                c.source_id
                for c in card_list
                if _style_id in unsupported_styles and c.source_id in refused_source_ids
            ]
            if hit_ids:
                diags = tuple(
                    CheckIssue(
                        code=refusal_code,
                        severity="error",
                        message=f"Camp Cite has no checked rule for {sid} in {_style_id}.",
                        source_id=sid,
                    )
                    for sid in hit_ids
                )
                return DocumentCitationPlan(
                    style_id=_style_id,
                    cards={c.source_id: c for c in card_list},
                    bibliography_order=(),
                    extra={
                        "lean_verdict": "refused",
                        "lean_diagnostics": diags,
                        "lean_sections_by_id": {},
                    },
                )
            return _orig(self, card_list, clusters)  # type: ignore[operator]

        monkeypatch.setattr(cls, "plan_document", _wrapped)


def test_double_locked_e3_partitioning_and_style_switching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.citations.camp_cite_adapter import (
        evidence_record_to_source_card,
        get_essay_style,
    )
    from essay_writer.citations.manual_citations import (
        manual_reference_sort_key,
        plan_document_with_manual_partition,
    )

    _patch_s2_unsupported(monkeypatch, unsupported_styles=frozenset({"apa7"}))
    s1, s2 = _make_records()
    cards = [evidence_record_to_source_card(s1), evidence_record_to_source_card(s2)]
    stored_manual = {
        "S1": {"apa7": {"in_text": "(Fake, 1900)", "reference_text": "Fake (1900)."}},
        "S2": {
            "apa7": {
                "in_text": "(Beck, 1996)",
                "reference_text": "Beck, A. T. (1996). Beck Depression Inventory.",
            }
        },
    }

    apa_part = plan_document_with_manual_partition(
        get_essay_style("apa7"),
        cards,
        (),
        style_id="apa7",
        manual_citations=stored_manual,
    )
    assert "S1" not in apa_part.active_manual_by_id
    assert "S2" in apa_part.active_manual_by_id
    assert apa_part.refused_without_manual_ids == frozenset()
    assert apa_part.lean_plan is not None
    assert "S1" in apa_part.lean_plan.cards
    assert "S2" not in apa_part.lean_plan.cards

    ctr_part = plan_document_with_manual_partition(
        get_essay_style("harvard_ctr"),
        cards,
        (),
        style_id="harvard_ctr",
        manual_citations=stored_manual,
    )
    assert ctr_part.active_manual_by_id == {}
    assert ctr_part.refused_unsupported_ids == frozenset()

    _patch_s2_unsupported(monkeypatch, unsupported_styles=frozenset({"apa7", "harvard_au"}))
    au_part = plan_document_with_manual_partition(
        get_essay_style("harvard_au"),
        cards,
        (),
        style_id="harvard_au",
        manual_citations=stored_manual,
    )
    assert au_part.active_manual_by_id == {}
    assert au_part.refused_without_manual_ids == frozenset({"S2"})

    _patch_s2_unsupported(
        monkeypatch,
        unsupported_styles=frozenset({"apa7"}),
        refusal_code="INVALID_DATE",
    )
    other_refusal = plan_document_with_manual_partition(
        get_essay_style("apa7"),
        cards,
        (),
        style_id="apa7",
        manual_citations=stored_manual,
    )
    assert other_refusal.active_manual_by_id == {}

    raw_refs = [
        "World Health Organization. (2022). Mental health report.",
        "Jones, A. (2020). Climate governance. Policy Review.",
        "Beck, A. T. (1996). Beck Depression Inventory. Psychological Corporation.",
        "van der Berg, L. (2019). Coastal adaptation. North Press.",
        "Adams, K. (2021). Urban policy. City Press.",
        "Beck, A. T. (1993). Earlier scale. Psychological Corporation.",
    ]
    ordered = sorted(raw_refs, key=manual_reference_sort_key)
    assert ordered == [
        "Adams, K. (2021). Urban policy. City Press.",
        "Beck, A. T. (1993). Earlier scale. Psychological Corporation.",
        "Beck, A. T. (1996). Beck Depression Inventory. Psychological Corporation.",
        "Jones, A. (2020). Climate governance. Policy Review.",
        "van der Berg, L. (2019). Coastal adaptation. North Press.",
        "World Health Organization. (2022). Mental health report.",
    ]


def test_render_word_mixed_clusters_reference_sort_scrub_and_relink(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import zipfile

    from docx import Document
    from lxml import etree

    from essay_writer.engine.gate_render_bridge import evidence_to_word_sources
    from essay_writer.engine.word_import import import_edited_word_manuscript
    from essay_writer.word.render import render_word_document

    _patch_s2_unsupported(monkeypatch, unsupported_styles=frozenset({"apa7"}))
    s1, s2 = _make_records()
    catalog = EvidenceCatalog(records=(s1, s2))
    manual_citations = {
        "S2": {
            "apa7": {
                "in_text": "(Beck, 1996)",
                "reference_text": (
                    "Beck, A. T. (1996). Beck Depression Inventory. "
                    "Local /Users/student/private.pdf https://doi.org/10.1037/t00742-000"
                ),
            }
        }
    }
    draft = {
        "title": "Climate and Assessment",
        "referencing_style": "apa7",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Introduction",
                "paragraphs": [
                    "First point [@S2]. Combined point [@S1; @S2, p. 4].",
                ],
            }
        ],
    }
    word_sources = evidence_to_word_sources(catalog)
    docx_bytes, word_count = render_word_document(
        draft,
        word_sources,
        {"referencing_style": "apa7", "manual_citations": manual_citations},
    )
    assert word_count > 0

    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
        doc_xml = etree.fromstring(zf.read("word/document.xml"))
    instr_texts = [
        "".join(el.itertext())
        for el in doc_xml.iter(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}instrText"
        )
    ]
    assert any('CITATION "S2"' in txt for txt in instr_texts)
    assert any('CITATION "S1"' in txt and '\\m "S2" \\p "4"' in txt for txt in instr_texts)

    parsed_doc = Document(io.BytesIO(docx_bytes))
    paras = [p.text for p in parsed_doc.paragraphs if p.text.strip()]
    body_para = next(p for p in paras if "Combined point" in p)
    assert "(Beck, 1996)" in body_para
    assert "Jones, 2020; Beck, 1996, p. 4" in body_para

    ref_idx = next(i for i, p in enumerate(paras) if p.strip() == "References")
    ref_lines = paras[ref_idx + 1 :]
    assert len(ref_lines) == 2
    assert ref_lines[0].startswith("Beck, A. T. (1996)")
    assert "/Users/student/private.pdf" not in ref_lines[0]
    assert "https://doi.org/10.1037/t00742-000" in ref_lines[0]
    assert ref_lines[1].startswith("Jones,")

    out_docx = tmp_path / "mixed.docx"
    out_docx.write_bytes(docx_bytes)
    relinked = import_edited_word_manuscript(
        out_docx,
        sequence_id="MC2001-2",
        contract=_make_contract("apa7"),
        evidence=catalog,
        parent_manuscript=None,
        referencing_style="apa7",
        manual_citations=manual_citations,
    )
    assert relinked.unrecognized_citations == ()
    assert relinked.relinked_citations >= 2


def test_gate1_blocker_advisory_preview_findings_and_reviewer_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from docx import Document
    from helpers import write_standard_pdf

    from essay_writer.domain.ir import ClaimGraph, ClaimNode, EvidenceSpanRef
    from essay_writer.engine.compiler import (
        CompileError,
        compile_deliverables,
        verify_ready_for_compile,
    )
    from essay_writer.engine.evidence_verify import verify_and_open_evidence
    from essay_writer.engine.reviewer import (
        build_review_verdict,
        inspect_for_review,
        record_review_verdict,
    )
    from essay_writer.engine.sequence_eval import evaluate_sequence
    from essay_writer.workspace.paths import work_dir

    _patch_s2_unsupported(monkeypatch, unsupported_styles=frozenset({"apa7"}))
    setup_workspace(tmp_path / "mc_gates", monkeypatch, isolate_home=True)
    essay_id = "MC3001-1"
    folder = work_dir(essay_id)
    folder.mkdir(parents=True, exist_ok=True)
    write_standard_pdf(
        folder,
        "sources/jones-2020.pdf",
        [
            [
                "1",
                "Climate Governance",
                "Policy evidence shows steady institutional adaptation across cities.",
            ]
        ],
    )
    write_standard_pdf(
        folder,
        "sources/beck-1996.pdf",
        [
            [
                "4",
                "Beck Depression Inventory",
                "Assessment scales measure symptom severity reliably across adult populations.",
            ]
        ],
    )
    store = SequenceStore(essay_id)
    c_sha = store.save_contract(_make_contract("apa7"))
    s1_raw, s2_raw = _make_records()
    s1 = EvidenceRecord(
        **{**s1_raw.to_dict(), "locator": "sources/jones-2020.pdf"},
    )
    s2 = EvidenceRecord(
        **{**s2_raw.to_dict(), "locator": "sources/beck-1996.pdf"},
    )
    verified = verify_and_open_evidence(essay_id, EvidenceCatalog(records=(s1, s2)))
    catalog = verified.catalog
    store.save_evidence(catalog)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Climate policy and assessment both matter.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Policy and assessment findings.",
                    rhetorical_move="argument",
                    evidence_refs=(
                        EvidenceSpanRef(source_id="S1"),
                        EvidenceSpanRef(source_id="S2"),
                    ),
                ),
            ),
        )
    )
    store.approve_plan()
    store.set_writing_sheet_status("skipped")

    store.save_manuscript(
        ManuscriptIR(
            sequence_id=essay_id,
            revision=1,
            contract_sha256=c_sha,
            evidence_sha256=catalog.catalog_sha256,
            title="Climate Policy and Assessment",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Introduction",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="s1",
                                text="Policy evidence shows steady institutional adaptation across cities [@S1].",
                                origin="assistant",
                            ),
                            SentenceUnit(
                                sentence_id="s2",
                                text="Assessment scales measure symptom severity reliably across adult populations [@S2].",
                                origin="assistant",
                            ),
                        ),
                    ),
                ),
            ),
        )
    )

    eval_blocked = evaluate_sequence(store)
    assert eval_blocked.gate_report is not None
    assert eval_blocked.gate_report.passed is False
    assert any(b.code == "citation-refused-unsupported" for b in eval_blocked.gate_report.blockers)

    approve_blocked = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": essay_id, "step": "save"},
    )
    assert approve_blocked.is_error is True

    store.set_manual_citation(
        "S2",
        "apa7",
        in_text="(Beck, 1996)",
        reference_text="Beck, A. T. (1996). Beck Depression Inventory. Psychological Corporation.",
    )
    eval_manual = evaluate_sequence(store)
    assert eval_manual.gate_report is not None
    assert eval_manual.gate_report.passed is True
    assert any(a.code == "citation-manual-unverified" for a in eval_manual.gate_report.advisories)

    preview = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": essay_id})
    assert preview.is_error is False
    assert preview.structured_content is not None
    pdata = preview.structured_content["data"]
    assert pdata["manual_citation_count"] == 1
    assert pdata["manual_citation_note"] == "1 citation entered manually, not checked."
    assert "1 citation entered manually, not checked." in pdata["two_line_check"]["file_check"]

    ctx = inspect_for_review(essay_id)
    ctx_dict = ctx.to_dict()
    assert any(
        item.get("source_id") == "S2" and "Manual / unverified" in item.get("label", "")
        for item in ctx_dict.get("manual_citations", [])
    )
    verdict = build_review_verdict(
        ctx,
        passed=True,
        examiner_summary="Clear argument with one student-entered manual citation noted.",
    )
    record_review_verdict(essay_id, verdict)

    store.approve_draft_for_compile(ctx.manuscript.ir_sha256)
    compiled = compile_deliverables(essay_id, store=store)
    findings_text = "\n".join(p.text for p in Document(compiled.findings_path).paragraphs)
    assert "manual" in findings_text.casefold()
    assert compiled.ai_use_declaration is not None
    assert compiled.ai_use_declaration["unverified_citations_exported"] == 1
    assert "zero unverified citations" not in compiled.ai_use_declaration["statement"].casefold()

    ui_compiled = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": essay_id})
    assert ui_compiled.is_error is False
    assert ui_compiled.structured_content is not None
    ui_decl = ui_compiled.structured_content["data"]["ai_use_declaration"]
    assert ui_decl is not None
    assert ui_decl["unverified_citations_exported"] == 1
    assert "zero unverified citations" not in ui_decl["statement"].casefold()

    essay_id_2 = "MC3002-1"
    folder2 = work_dir(essay_id_2)
    folder2.mkdir(parents=True, exist_ok=True)
    write_standard_pdf(
        folder2,
        "sources/jones-2020.pdf",
        [
            [
                "1",
                "Climate Governance",
                "Policy evidence shows steady institutional adaptation across cities.",
            ]
        ],
    )
    write_standard_pdf(
        folder2,
        "sources/beck-1996.pdf",
        [
            [
                "4",
                "Beck Depression Inventory",
                "Assessment scales measure symptom severity reliably across adult populations.",
            ]
        ],
    )
    store2 = SequenceStore(essay_id_2)
    c_sha2 = store2.save_contract(_make_contract("apa7"))
    verified2 = verify_and_open_evidence(essay_id_2, EvidenceCatalog(records=(s1, s2)))
    store2.save_evidence(verified2.catalog)
    store2.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Policy and assessment.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Policy and assessment findings.",
                    rhetorical_move="argument",
                    evidence_refs=(
                        EvidenceSpanRef(source_id="S1"),
                        EvidenceSpanRef(source_id="S2"),
                    ),
                ),
            ),
        )
    )
    store2.approve_plan()
    store2.set_writing_sheet_status("skipped")
    store2.save_manuscript(
        ManuscriptIR(
            sequence_id=essay_id_2,
            revision=1,
            contract_sha256=c_sha2,
            evidence_sha256=verified2.catalog.catalog_sha256,
            title="Mutation Kill Check",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Introduction",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="s1",
                                text="Policy evidence shows steady institutional adaptation across cities [@S1].",
                                origin="assistant",
                            ),
                            SentenceUnit(
                                sentence_id="s2",
                                text="Assessment scales measure symptom severity reliably across adult populations [@S2].",
                                origin="assistant",
                            ),
                        ),
                    ),
                ),
            ),
        )
    )
    store2.set_manual_citation(
        "S2",
        "apa7",
        in_text="(Beck, 1996)",
        reference_text="Beck, A. T. (1996). Beck Depression Inventory. Psychological Corporation.",
    )
    ctx2 = inspect_for_review(essay_id_2)
    record_review_verdict(
        essay_id_2,
        build_review_verdict(
            ctx2,
            passed=True,
            examiner_summary="Reviewed with manual citation.",
        ),
    )
    store2.approve_draft_for_compile(ctx2.manuscript.ir_sha256)
    readiness_before = verify_ready_for_compile(store2, require_student_approval=True)
    assert readiness_before.manuscript.ir_sha256 == ctx2.manuscript.ir_sha256

    store2.set_manual_citation(
        "S2",
        "apa7",
        in_text="(Beck, 1996b)",
        reference_text="Beck, A. T. (1996b). Revised Beck Depression Inventory.",
    )
    with pytest.raises(CompileError) as exc_mut:
        verify_ready_for_compile(store2, require_student_approval=True)
    assert exc_mut.value.code == "unreviewed-manuscript"
    with pytest.raises(CompileError) as exc_compile:
        compile_deliverables(essay_id_2, store=store2)
    assert exc_compile.value.code == "unreviewed-manuscript"


def test_app_tool_set_manual_citation_double_lock_projection_and_e3_style_switch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.mcp.schemas import ALL_WRITER_TOOL_SPECS, WRITER_TOOL_SPECS

    _patch_s2_unsupported(monkeypatch, unsupported_styles=frozenset({"apa7"}))
    setup_workspace(tmp_path / "mc_tool", monkeypatch, isolate_home=True)
    essay_id = "MC4001-1"
    store = SequenceStore(essay_id)
    store.save_contract(_make_contract("apa7"))
    s1, s2 = _make_records()
    store.save_evidence(EvidenceCatalog(records=(s1, s2)))

    by_name = {t.name: t for t in ALL_WRITER_TOOL_SPECS}
    assert "essay_ui_source_set_manual_citation" in by_name
    assert all(t.name != "essay_ui_source_set_manual_citation" for t in WRITER_TOOL_SPECS)
    assert by_name["essay_ui_source_set_manual_citation"].meta == {"ui": {"visibility": ["app"]}}

    refused_s1 = dispatch_writer_tool(
        "essay_ui_source_set_manual_citation",
        {
            "essay_id": essay_id,
            "source_id": "S1",
            "in_text": "(Jones, 2020)",
            "reference_text": "Jones, A. (2020). Climate Governance.",
        },
    )
    assert refused_s1.is_error is True
    assert refused_s1.structured_content is not None
    assert refused_s1.structured_content["error_code"] == "manual-citation-not-refused"

    bad_syntax = dispatch_writer_tool(
        "essay_ui_source_set_manual_citation",
        {
            "essay_id": essay_id,
            "source_id": "S2",
            "in_text": "[@S2]",
            "reference_text": "Beck, A. T. (1996).",
        },
    )
    assert bad_syntax.is_error is True
    assert bad_syntax.structured_content is not None
    assert bad_syntax.structured_content["error_code"] == "invalid-input"

    saved = dispatch_writer_tool(
        "essay_ui_source_set_manual_citation",
        {
            "essay_id": essay_id,
            "source_id": "S2",
            "in_text": "(Beck, 1996)",
            "reference_text": "Beck, A. T. (1996). Beck Depression Inventory. /Users/student/secret.pdf",
        },
    )
    assert saved.is_error is False, saved.structured_content
    assert saved.structured_content is not None
    sources = {s["source_id"]: s for s in saved.structured_content["data"]["sources"]}
    assert sources["S2"]["citation_verdict"] == "manual_unverified"
    assert sources["S2"]["manual_citation"] is not None
    assert sources["S2"]["manual_citation"]["in_text"] == "(Beck, 1996)"
    assert "/Users/student/secret.pdf" not in sources["S2"]["manual_citation"]["reference_text"]
    assert sources["S1"]["manual_citation"] is None

    store.save_contract(_make_contract("harvard_ctr"))
    ctr_state = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": essay_id})
    assert ctr_state.is_error is False
    assert ctr_state.structured_content is not None
    ctr_sources = {s["source_id"]: s for s in ctr_state.structured_content["data"]["sources"]}
    assert ctr_sources["S2"]["citation_verdict"] != "manual_unverified"
    assert ctr_sources["S2"]["manual_citation"] is None

    store.save_contract(_make_contract("apa7"))
    apa_restored = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": essay_id})
    assert apa_restored.is_error is False
    assert apa_restored.structured_content is not None
    apa_sources = {s["source_id"]: s for s in apa_restored.structured_content["data"]["sources"]}
    assert apa_sources["S2"]["citation_verdict"] == "manual_unverified"
    assert apa_sources["S2"]["manual_citation"]["in_text"] == "(Beck, 1996)"

    cleared = dispatch_writer_tool(
        "essay_ui_source_set_manual_citation",
        {"essay_id": essay_id, "source_id": "S2", "clear": True},
    )
    assert cleared.is_error is False
    assert cleared.structured_content is not None
    clr_sources = {s["source_id"]: s for s in cleared.structured_content["data"]["sources"]}
    assert clr_sources["S2"]["citation_verdict"] == "refused"
    assert clr_sources["S2"]["manual_citation"] is None

    store.mark_version_archived("a" * 64, reason="compiled")
    arch_res = dispatch_writer_tool(
        "essay_ui_source_set_manual_citation",
        {
            "essay_id": essay_id,
            "source_id": "S2",
            "in_text": "(Beck, 1996)",
            "reference_text": "Beck, A. T. (1996).",
        },
    )
    assert arch_res.is_error is True
    assert arch_res.structured_content is not None
    assert arch_res.structured_content["error_code"] == "version-archived-readonly"


def test_e8_filtered_scrubbed_activity_tutor_comments_parity_and_privacy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import zipfile

    from docx import Document

    from essay_writer.engine.roll_forward import roll_forward_sequence
    from essay_writer.word.docx_primitives import extract_docx_comments_from_bytes
    from essay_writer.workspace.paths import sequence_dir

    setup_workspace(tmp_path / "mc_e8", monkeypatch, isolate_home=True)
    module = "MC5001"
    v1_id = f"{module}-1"
    folder = sequence_dir(module, 1)
    folder.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(v1_id)
    c_sha = store.save_contract(_make_contract("apa7"))
    s1, _s2 = _make_records()
    store.save_evidence(EvidenceCatalog(records=(s1,)))
    store.save_manuscript(
        ManuscriptIR(
            sequence_id=v1_id,
            revision=1,
            contract_sha256=c_sha,
            evidence_sha256=EvidenceCatalog(records=(s1,)).catalog_sha256,
            title="Transit Policy",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Introduction",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="s1",
                                text="Transit policy reduces urban congestion.",
                                origin="assistant",
                            ),
                        ),
                    ),
                ),
            ),
        )
    )

    doc = Document()
    doc.add_heading("Introduction", level=1)
    doc.add_paragraph("Transit policy reduces urban congestion.")
    base_buf = io.BytesIO()
    doc.save(base_buf)

    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    w14_ns = "http://schemas.microsoft.com/office/word/2010/wordml"
    w15_ns = "http://schemas.microsoft.com/office/word/2012/wordml"
    comments_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <w:comments xmlns:w="{w_ns}" xmlns:w14="{w14_ns}">
      <w:comment w:id="1" w:author="Dr. Chan" w:date="2026-03-14T10:00:00Z">
        <w:p w14:paraId="11111111"><w:r><w:t>Top-level comment with /Users/alice/private.docx path.</w:t></w:r></w:p>
      </w:comment>
      <w:comment w:id="2" w:author="Student Reply" w:date="2026-03-14T11:00:00Z">
        <w:p w14:paraId="22222222"><w:r><w:t>Reply that must be dropped in v1.</w:t></w:r></w:p>
      </w:comment>
      <w:comment w:id="3" w:author="Dr. Chan" w:date="2026-03-14T12:00:00Z">
        <w:p w14:paraId="33333333"><w:r><w:t>Resolved comment that must be dropped in v1.</w:t></w:r></w:p>
      </w:comment>
    </w:comments>""".encode()
    comments_ext_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <w15:commentsEx xmlns:w15="{w15_ns}">
      <w15:commentEx w15:paraId="11111111" w15:done="0"/>
      <w15:commentEx w15:paraId="22222222" w15:paraIdParent="11111111" w15:done="0"/>
      <w15:commentEx w15:paraId="33333333" w15:done="1"/>
    </w15:commentsEx>""".encode()

    out_buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(base_buf.getvalue()), "r") as zin:
        with zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            zout.writestr("word/comments.xml", comments_xml)
            zout.writestr("word/commentsExtended.xml", comments_ext_xml)
    docx_bytes = out_buf.getvalue()

    raw_extracted = extract_docx_comments_from_bytes(docx_bytes)
    assert len(raw_extracted) == 3
    assert raw_extracted[0].is_reply is False and raw_extracted[0].resolved is False
    assert raw_extracted[1].is_reply is True and raw_extracted[1].resolved is False
    assert raw_extracted[2].is_reply is False and raw_extracted[2].resolved is True

    edited_docx = tmp_path / "tutor-feedback.docx"
    edited_docx.write_bytes(docx_bytes)
    rf = roll_forward_sequence(v1_id, target_stage=4, edited_docx_path=edited_docx)
    v2_id = rf["essay_id"]
    assert rf["tutor_comment_count"] == 1
    assert len(rf["tutor_comments"]) == 1
    assert "Top-level comment" in rf["tutor_comments"][0]["comment_text"]

    ui_res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": v2_id})
    assert ui_res.is_error is False
    assert ui_res.structured_content is not None
    activity = ui_res.structured_content["data"]["activity"]
    assert activity["tutor_comment_count"] == 1
    assert len(activity["tutor_comments"]) == 1
    tc = activity["tutor_comments"][0]
    assert tc["author"] == "Dr. Chan"
    assert "/Users/alice/private.docx" not in tc["comment_text"]
    assert "Dr. Chan" not in str(activity.get("readiness"))
    assert "Dr. Chan" not in str(activity.get("decision_checks"))

    rf3 = roll_forward_sequence(v2_id, target_stage=4)
    v3_id = rf3["essay_id"]
    assert rf3["tutor_comment_count"] == 0
    ui_v3 = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": v3_id})
    assert ui_v3.is_error is False
    assert ui_v3.structured_content is not None
    assert ui_v3.structured_content["data"]["activity"]["tutor_comment_count"] == 0
    assert ui_v3.structured_content["data"]["activity"]["tutor_comments"] == []


def test_cwe367_inspect_mutate_manual_citation_record_verdict_fails_stale(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from helpers import write_standard_pdf

    from essay_writer.domain.ir import ClaimGraph, ClaimNode, EvidenceSpanRef
    from essay_writer.engine.evidence_verify import verify_and_open_evidence
    from essay_writer.mcp.server_vnext import dispatch_reviewer_tool
    from essay_writer.workspace.paths import work_dir

    _patch_s2_unsupported(monkeypatch, unsupported_styles=frozenset({"apa7"}))
    setup_workspace(tmp_path / "mc_cwe367", monkeypatch, isolate_home=True)
    essay_id = "MC6001-1"
    folder = work_dir(essay_id)
    folder.mkdir(parents=True, exist_ok=True)
    write_standard_pdf(
        folder,
        "sources/jones-2020.pdf",
        [
            [
                "1",
                "Climate Governance",
                "Policy evidence shows steady institutional adaptation across cities.",
            ]
        ],
    )
    write_standard_pdf(
        folder,
        "sources/beck-1996.pdf",
        [
            [
                "4",
                "Beck Depression Inventory",
                "Assessment scales measure symptom severity reliably across adult populations.",
            ]
        ],
    )
    store = SequenceStore(essay_id)
    c_sha = store.save_contract(_make_contract("apa7"))
    s1_raw, s2_raw = _make_records()
    verified = verify_and_open_evidence(
        essay_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(**{**s1_raw.to_dict(), "locator": "sources/jones-2020.pdf"}),
                EvidenceRecord(**{**s2_raw.to_dict(), "locator": "sources/beck-1996.pdf"}),
            )
        ),
    )
    orig_catalog_sha = verified.catalog.catalog_sha256
    store.save_evidence(verified.catalog)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Policy and assessment.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Policy and assessment.",
                    rhetorical_move="argument",
                    evidence_refs=(
                        EvidenceSpanRef(source_id="S1"),
                        EvidenceSpanRef(source_id="S2"),
                    ),
                ),
            ),
        )
    )
    store.approve_plan()
    store.set_writing_sheet_status("skipped")
    store.save_manuscript(
        ManuscriptIR(
            sequence_id=essay_id,
            revision=1,
            contract_sha256=c_sha,
            evidence_sha256=orig_catalog_sha,
            title="Stale Verdict Guard",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Introduction",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="s1",
                                text="Policy evidence shows steady institutional adaptation across cities [@S1].",
                                origin="assistant",
                            ),
                            SentenceUnit(
                                sentence_id="s2",
                                text="Assessment scales measure symptom severity reliably across adult populations [@S2].",
                                origin="assistant",
                            ),
                        ),
                    ),
                ),
            ),
        )
    )
    store.set_manual_citation(
        "S2",
        "apa7",
        in_text="(Beck, 1996)",
        reference_text="Beck, A. T. (1996). Beck Depression Inventory.",
    )

    inspected = dispatch_reviewer_tool(
        "essay_review",
        {"action": "inspect", "essay_id": essay_id},
    )
    assert inspected.is_error is False
    assert inspected.structured_content is not None
    inspected_ir = inspected.structured_content["data"]["ir_sha256"]

    mutated = dispatch_writer_tool(
        "essay_ui_source_set_manual_citation",
        {
            "essay_id": essay_id,
            "source_id": "S2",
            "in_text": "(Uninspected, 2099)",
            "reference_text": "Uninspected, X. (2099). Altered after inspect.",
        },
    )
    assert mutated.is_error is False
    ev_after = store.load_evidence()
    assert ev_after is not None
    assert ev_after.catalog_sha256 == orig_catalog_sha

    stale_verdict = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": essay_id,
            "ir_sha256": inspected_ir,
            "passed": True,
            "examiner_summary": "Attempted stale pass after manual citation mutation.",
        },
    )
    assert stale_verdict.is_error is True
    assert stale_verdict.structured_content is not None
    assert stale_verdict.structured_content["error_code"] == "review-stale-draft"


def test_cwe200_local_paths_redacted_in_inline_docx_evidence_map_and_reviewer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from docx import Document
    from helpers import write_standard_pdf

    from essay_writer.domain.ir import ClaimGraph, ClaimNode, EvidenceSpanRef
    from essay_writer.engine.compiler import compile_deliverables
    from essay_writer.engine.evidence_verify import verify_and_open_evidence
    from essay_writer.engine.reviewer import build_review_verdict, record_review_verdict
    from essay_writer.mcp.server_vnext import dispatch_reviewer_tool
    from essay_writer.workspace.paths import work_dir

    _patch_s2_unsupported(monkeypatch, unsupported_styles=frozenset({"apa7"}))
    setup_workspace(tmp_path / "mc_cwe200", monkeypatch, isolate_home=True)
    essay_id = "MC6002-1"
    folder = work_dir(essay_id)
    folder.mkdir(parents=True, exist_ok=True)
    write_standard_pdf(
        folder,
        "sources/jones-2020.pdf",
        [
            [
                "1",
                "Climate Governance",
                "Policy evidence shows steady institutional adaptation across cities.",
            ]
        ],
    )
    write_standard_pdf(
        folder,
        "sources/beck-1996.pdf",
        [
            [
                "4",
                "Beck Depression Inventory",
                "Assessment scales measure symptom severity reliably across adult populations.",
            ]
        ],
    )
    store = SequenceStore(essay_id)
    c_sha = store.save_contract(_make_contract("apa7"))
    s1_raw, s2_raw = _make_records()
    verified = verify_and_open_evidence(
        essay_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(**{**s1_raw.to_dict(), "locator": "sources/jones-2020.pdf"}),
                EvidenceRecord(**{**s2_raw.to_dict(), "locator": "sources/beck-1996.pdf"}),
            )
        ),
    )
    store.save_evidence(verified.catalog)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Policy and assessment.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Policy and assessment.",
                    rhetorical_move="argument",
                    evidence_refs=(
                        EvidenceSpanRef(source_id="S1"),
                        EvidenceSpanRef(source_id="S2"),
                    ),
                ),
            ),
        )
    )
    store.approve_plan()
    store.set_writing_sheet_status("skipped")
    store.save_manuscript(
        ManuscriptIR(
            sequence_id=essay_id,
            revision=1,
            contract_sha256=c_sha,
            evidence_sha256=verified.catalog.catalog_sha256,
            title="Path Redaction Check",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Introduction",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="s1",
                                text="Policy evidence shows steady institutional adaptation across cities [@S1; @S2].",
                                origin="assistant",
                            ),
                        ),
                    ),
                ),
            ),
        )
    )
    store.set_manual_citation(
        "S2",
        "apa7",
        in_text="(Beck /Users/alice/notes.pdf, 1996)",
        reference_text=(
            "Beck, A. T. (1996). Beck Depression Inventory. "
            "/Users/alice/secret.pdf https://doi.org/10.1037/t00742-000"
        ),
    )

    inspected = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": essay_id})
    assert inspected.is_error is False
    assert inspected.structured_content is not None
    rev_manual = inspected.structured_content["data"]["review_context"]["manual_citations"]
    assert len(rev_manual) == 1
    assert "/Users/alice/notes.pdf" not in rev_manual[0]["in_text"]
    assert "/Users/alice/secret.pdf" not in rev_manual[0]["reference_text"]
    assert "https://doi.org/10.1037/t00742-000" in rev_manual[0]["reference_text"]

    from essay_writer.engine.reviewer import inspect_for_review

    ctx = inspect_for_review(essay_id)
    record_review_verdict(
        essay_id,
        build_review_verdict(ctx, passed=True, examiner_summary="Reviewed."),
    )
    store.approve_draft_for_compile(ctx.manuscript.ir_sha256)
    compiled = compile_deliverables(essay_id, store=store)

    docx_text = "\n".join(p.text for p in Document(compiled.docx_path).paragraphs)
    assert "/Users/alice/notes.pdf" not in docx_text
    assert "/Users/alice/secret.pdf" not in docx_text
    assert "https://doi.org/10.1037/t00742-000" in docx_text

    assert compiled.evidence_map_path is not None
    ev_map_html = compiled.evidence_map_path.read_text(encoding="utf-8")
    assert "/Users/alice/secret.pdf" not in ev_map_html
    assert "https://doi.org/10.1037/t00742-000" in ev_map_html


def test_legacy_db_roll_forward_pruning_and_validation_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import contextlib
    import json
    import sqlite3

    from helpers import write_standard_pdf

    from essay_writer.domain.ir import ClaimGraph, ClaimNode, EvidenceSpanRef
    from essay_writer.domain.manual_citation_codec import (
        DRAFT_APPROVED_MANUAL_DIGEST_KEY,
        MANUAL_CITATIONS_META_KEY,
        REVIEW_MANUAL_CITATIONS_DIGEST_KEY,
    )
    from essay_writer.engine.compiler import verify_ready_for_compile
    from essay_writer.engine.evidence_verify import verify_and_open_evidence
    from essay_writer.engine.reviewer import (
        build_review_verdict,
        inspect_for_review,
        record_review_verdict,
    )
    from essay_writer.engine.roll_forward import roll_forward_sequence
    from essay_writer.workspace.paths import work_dir

    setup_workspace(tmp_path / "mc_legacy", monkeypatch, isolate_home=True)
    essay_id = "MC7001-1"
    folder = work_dir(essay_id)
    folder.mkdir(parents=True, exist_ok=True)
    write_standard_pdf(
        folder,
        "sources/jones-2020.pdf",
        [
            [
                "1",
                "Climate Governance",
                "Policy evidence shows steady institutional adaptation across cities.",
            ]
        ],
    )
    write_standard_pdf(
        folder,
        "sources/beck-1996.pdf",
        [
            [
                "4",
                "Beck Depression Inventory",
                "Assessment scales measure symptom severity reliably across adult populations.",
            ]
        ],
    )
    store = SequenceStore(essay_id)
    c_sha = store.save_contract(_make_contract("apa7"))
    s1_raw, s2_raw = _make_records()
    verified = verify_and_open_evidence(
        essay_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(**{**s1_raw.to_dict(), "locator": "sources/jones-2020.pdf"}),
                EvidenceRecord(**{**s2_raw.to_dict(), "locator": "sources/beck-1996.pdf"}),
            )
        ),
    )
    store.save_evidence(verified.catalog)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Policy evolution.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Policy evolution.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1"),),
                ),
            ),
        )
    )
    store.approve_plan()
    store.set_writing_sheet_status("skipped")
    ms = store.save_manuscript(
        ManuscriptIR(
            sequence_id=essay_id,
            revision=1,
            contract_sha256=c_sha,
            evidence_sha256=verified.catalog.catalog_sha256,
            title="Legacy DB Compatibility",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Introduction",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="s1",
                                text="Policy evidence shows steady institutional adaptation across cities [@S1].",
                                origin="assistant",
                            ),
                        ),
                    ),
                ),
            ),
        )
    )
    ctx = inspect_for_review(essay_id)
    record_review_verdict(
        essay_id,
        build_review_verdict(ctx, passed=True, examiner_summary="Legacy-compatible review."),
    )
    store.approve_draft_for_compile(ms.ir_sha256)

    with contextlib.closing(sqlite3.connect(store.db_path)) as conn:
        conn.execute(
            "DELETE FROM meta WHERE key IN (?, ?, ?)",
            (
                MANUAL_CITATIONS_META_KEY,
                REVIEW_MANUAL_CITATIONS_DIGEST_KEY,
                DRAFT_APPROVED_MANUAL_DIGEST_KEY,
            ),
        )
        conn.commit()

    readiness = verify_ready_for_compile(store, require_student_approval=True)
    assert readiness.manuscript.ir_sha256 == ms.ir_sha256
    assert store.load_passing_verdict_for(ms.ir_sha256) is not None
    assert store.is_draft_approved_for_compile(ms.ir_sha256) is True

    with contextlib.closing(sqlite3.connect(store.db_path)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            (
                MANUAL_CITATIONS_META_KEY,
                json.dumps(
                    {
                        "S2": {
                            "apa7": {
                                "in_text": "(Beck, 1996)",
                                "reference_text": "Beck, A. T. (1996). Inventory.",
                            }
                        },
                        "S99": {
                            "apa7": {
                                "in_text": "(Orphan, 2001)",
                                "reference_text": "Orphan (2001). Missing source.",
                            }
                        },
                    }
                ),
            ),
        )
        conn.commit()

    rf = roll_forward_sequence(essay_id, target_stage=4)
    child_store = SequenceStore(rf["essay_id"])
    child_manual = child_store.load_manual_citations()
    assert "S2" in child_manual
    assert "S99" not in child_manual

    for bad_args in (
        {"essay_id": rf["essay_id"], "source_id": "S2", "clear": "yes"},
        {"essay_id": rf["essay_id"], "source_id": "S2", "in_text": 123, "reference_text": "Ref."},
        {
            "essay_id": rf["essay_id"],
            "source_id": "S2",
            "in_text": "(A, 2020)",
            "reference_text": 99,
        },
        {"essay_id": rf["essay_id"], "source_id": "bad", "clear": True},
        {"essay_id": rf["essay_id"], "source_id": "S0", "clear": True},
    ):
        res = dispatch_writer_tool("essay_ui_source_set_manual_citation", bad_args)
        assert res.is_error is True, bad_args
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "invalid-input"

    with pytest.raises(ValueError):
        child_store.set_manual_citation("S0", "apa7", clear=True)
    with pytest.raises(ValueError):
        child_store.set_manual_citation("S2", "apa7", clear="true")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        child_store.set_manual_citation(
            "S2",
            "apa7",
            in_text=123,
            reference_text="Ref.",  # type: ignore[arg-type]
        )
