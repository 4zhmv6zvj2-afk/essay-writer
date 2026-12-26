from __future__ import annotations

from pathlib import Path

import pytest
from helpers import make_standard_pdf, setup_workspace

from essay_writer.decisions import audit_cache
from essay_writer.domain import source_relevance as source_relevance_mod
from essay_writer.domain.claim_audit import extract_claim_audit_items
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    RubricRow,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.domain.page_map_lookup import lookup_page_map_text
from essay_writer.domain.source_relevance import SourceGroundingIndex, assess_claim_grounding
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.engine.gates import run_gate1_citations, run_unified_gates
from essay_writer.engine.reviewer import inspect_for_review
from essay_writer.engine.sequence_eval import evaluate_sequence
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir

_IOP_RAW_TEXT = (
    "IOP Conf. Series: Earth and Environmental Science 123 (2024)\n"
    "12\n"
    "Solar adoption reduced baseline grid stress by 42% in coastal districts.\n"
    "IOP Conf. Series: Earth and Environmental Science 123 (2024)\n"
    "13\n"
    "Battery storage cut evening peak demand by 17% across island grids.\n"
    "Footnote 1: see appendix.\n"
)

_IOP_PAGE_MAP = {
    "12": "Solar adoption reduced baseline grid stress by 42% in coastal districts.",
    "13": "Battery storage cut evening peak demand by 17% across island grids.",
}

_MISSLICE_RAW_TEXT = (
    "12\n"
    "Solar adoption reduced baseline grid stress by 42% in coastal districts.\n"
    "Battery storage cut evening peak demand by 17% across island grids.\n"
    "13\n"
    "Header line misplaced after page break.\n"
)


def _evidence() -> EvidenceCatalog:
    return EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Island Grid Storage",
                authors=("Smith, J.",),
                year="2024",
                locator="sources/iop-2024.pdf",
                printed_pages=("12", "13"),
            ),
        )
    )


def _manuscript(body_markdown: str) -> ManuscriptIR:
    section = parse_section_markdown("sec-1", "Analysis", body_markdown)
    return ManuscriptIR(
        sequence_id="GRID101-1",
        revision=1,
        contract_sha256="b" * 64,
        evidence_sha256="e" * 64,
        title="Grid Essay",
        sections=(section,),
    )


def test_lookup_page_map_text_single_roman_spans_and_audit_cache_reuse() -> None:
    assert audit_cache.lookup_page_map_text is lookup_page_map_text

    pmap = {
        "1": "First page content.",
        "12": "Page twelve data.",
        "13": "Page thirteen findings.",
        "iv": "Preface roman four.",
        "v": "Preface roman five.",
        "13a": "Supplement thirteen A.",
        "14": "   ",
    }
    assert lookup_page_map_text(pmap, "1") == "First page content."
    assert lookup_page_map_text(pmap, "13") == "Page thirteen findings."
    assert lookup_page_map_text(pmap, "p. 13") == "Page thirteen findings."
    assert lookup_page_map_text(pmap, "IV") == "Preface roman four."
    assert lookup_page_map_text(pmap, "12-13") == "Page twelve data.\nPage thirteen findings."
    assert lookup_page_map_text(pmap, "12–13") == "Page twelve data.\nPage thirteen findings."
    assert lookup_page_map_text(pmap, "pp. iv–v") == "Preface roman four.\nPreface roman five."
    assert lookup_page_map_text(pmap, "13a") == "Supplement thirteen A."
    assert lookup_page_map_text(pmap, "13b") is None
    assert lookup_page_map_text(pmap, "14") is None
    assert lookup_page_map_text(pmap, "12-14") is None
    assert lookup_page_map_text(pmap, "1-20") is None
    assert lookup_page_map_text(pmap, "12, 13") is None
    assert lookup_page_map_text(None, "13") is None
    assert lookup_page_map_text(pmap, "") is None


def test_assess_claim_grounding_uses_page_map_strictly_without_regex_split(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fail_extract(*_args: object, **_kwargs: object) -> tuple[None, None, bool, bool]:
        raise AssertionError("_extract_full_page_text should not run when page_map resolves page")

    monkeypatch.setattr(source_relevance_mod, "_extract_full_page_text", _fail_extract)

    ok = assess_claim_grounding(
        "Battery storage cut evening peak demand by 17% across island grids [@S1, p. 13].",
        _MISSLICE_RAW_TEXT,
        page="13",
        page_map=_IOP_PAGE_MAP,
        source_id="S1",
    )
    assert ok.match_mode == "page"
    assert ok.support_signal == "grounded"
    assert ok.numeric_mismatches == ()
    assert "17%" in ok.excerpt

    wrong_page = assess_claim_grounding(
        "Solar adoption reduced baseline grid stress by 42% in coastal districts [@S1, p. 13].",
        _MISSLICE_RAW_TEXT,
        page="13",
        page_map=_IOP_PAGE_MAP,
        source_id="S1",
    )
    assert wrong_page.match_mode == "page"
    assert wrong_page.support_signal == "number_mismatch"
    assert "42%" in wrong_page.numeric_mismatches

    span_ok = assess_claim_grounding(
        "Solar adoption hit 42% and battery storage cut demand by 17% [@S1, pp. 12–13].",
        _MISSLICE_RAW_TEXT,
        page="12–13",
        page_map=_IOP_PAGE_MAP,
        source_id="S1",
    )
    assert span_ok.match_mode == "page"
    assert span_ok.support_signal == "grounded"
    assert span_ok.numeric_mismatches == ()


def test_assess_claim_grounding_falls_back_when_page_map_missing_page() -> None:
    res = assess_claim_grounding(
        "Battery storage cut evening peak demand by 17% across island grids [@S1, p. 13].",
        _IOP_RAW_TEXT,
        page="13",
        page_map={"12": _IOP_PAGE_MAP["12"]},
        source_id="S1",
    )
    assert res.support_signal == "grounded"
    assert res.numeric_mismatches == ()


def test_index_claim_audit_and_gates_wire_page_maps_strictly() -> None:
    page_maps = {"S1": _IOP_PAGE_MAP}
    idx = SourceGroundingIndex({"S1": _MISSLICE_RAW_TEXT}, page_maps_by_source_id=page_maps)
    assert (
        idx.contains_quote_on_page("S1", "13", "Battery storage cut evening peak demand by 17%")
        is True
    )
    assert (
        idx.contains_quote_on_page("S1", "13", "Solar adoption reduced baseline grid stress by 42%")
        is False
    )

    ms_ok = _manuscript(
        "Battery storage cut evening peak demand by 17% across island grids [@S1, p. 13]."
    )
    ms_bad = _manuscript(
        "Solar adoption reduced baseline grid stress by 42% in coastal districts [@S1, p. 13]."
    )
    evidence = _evidence()

    items_ok = extract_claim_audit_items(
        ms_ok, evidence, {"S1": _MISSLICE_RAW_TEXT}, page_maps_by_source_id=page_maps
    )
    assert items_ok[0]["citations"][0]["excerpt_match_mode"] == "page"
    assert items_ok[0]["citations"][0]["support_signal"] == "grounded"

    items_bad = extract_claim_audit_items(
        ms_bad, evidence, {"S1": _MISSLICE_RAW_TEXT}, page_maps_by_source_id=page_maps
    )
    assert items_bad[0]["citations"][0]["excerpt_match_mode"] == "page"
    assert items_bad[0]["citations"][0]["support_signal"] == "number_mismatch"
    assert "42%" in items_bad[0]["citations"][0]["numeric_mismatches"]

    gate_ok = run_unified_gates(
        ms_ok,
        evidence=evidence,
        source_texts_by_id={"S1": _MISSLICE_RAW_TEXT},
        page_maps_by_source_id=page_maps,
    )
    assert not any(
        f.code == "citation-number-mismatch" for f in (*gate_ok.blockers, *gate_ok.advisories)
    )

    gate_bad = run_unified_gates(
        ms_bad,
        evidence=evidence,
        source_texts_by_id={"S1": _MISSLICE_RAW_TEXT},
        page_maps_by_source_id=page_maps,
    )
    assert any(
        f.code == "citation-number-mismatch" for f in (*gate_bad.blockers, *gate_bad.advisories)
    )

    g1_bad, _cited = run_gate1_citations(
        ms_bad,
        evidence=evidence,
        source_texts_by_id={"S1": _MISSLICE_RAW_TEXT},
        page_maps_by_source_id=page_maps,
    )
    assert any(f.code == "citation-number-mismatch" for f in g1_bad)


def test_evaluate_sequence_and_reviewer_pass_loaded_page_maps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "GRID101-1"
    folder = sequence_dir("GRID101", 1)
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "iop-2024.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "IOP Conf. Series: Earth and Environmental Science 123 (2024)",
                    "12",
                    "Solar adoption reduced baseline grid stress by 42% in coastal districts.",
                ],
                [
                    "IOP Conf. Series: Earth and Environmental Science 123 (2024)",
                    "13",
                    "Battery storage cut evening peak demand by 17% across island grids.",
                ],
            ]
        )
    )
    store = SequenceStore(seq_id)
    contract = AssignmentContract(
        brief_sha256="b" * 64,
        rubric_sha256=None,
        genre="essay",
        question="How does battery storage affect island grids?",
        word_band=WordBand(min_words=5, max_words=2000, target_words=400),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Analysis",),
        rubric_criteria=(RubricRow("Evidence", 100.0, "Cite exact pages accurately."),),
        gather_floor=1,
    )
    store.save_contract(contract, actor="student")
    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Island Grid Storage",
                    authors=("Smith, J.",),
                    year="2024",
                    locator="sources/iop-2024.pdf",
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="student")
    ms = _manuscript(
        "Solar adoption reduced baseline grid stress by 42% in coastal districts [@S1, p. 13]."
    )
    store.save_manuscript(ms, actor="student")

    evaluation = evaluate_sequence(store)
    assert evaluation.loaded_evidence is not None
    assert "S1" in evaluation.loaded_evidence.page_maps_by_source_id
    assert "13" in evaluation.loaded_evidence.page_maps_by_source_id["S1"]
    assert evaluation.gate_report is not None
    assert any(
        f.code == "citation-number-mismatch"
        for f in (*evaluation.gate_report.blockers, *evaluation.gate_report.advisories)
    )

    review = inspect_for_review(seq_id, db_path=store.db_path)
    cite = review.claim_audit_items[0]["citations"][0]
    assert cite["excerpt_match_mode"] == "page"
    assert cite["support_signal"] == "number_mismatch"
    assert "42%" in cite["numeric_mismatches"]
