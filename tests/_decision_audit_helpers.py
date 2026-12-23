"""Shared offline fixtures and stubs for semantic decision audit test suites."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from decision_model.types import OPENROUTER_MODELS_URL
from essay_writer.research import safe_url

_DEFAULT_OR_CATALOG_MODELS: tuple[tuple[str, str, str], ...] = (
    ("perplexity/pplx-decider-v1.3:free", "0", "0"),
)


def _openrouter_catalog_resp(
    models: Sequence[tuple[str, str, str]] = _DEFAULT_OR_CATALOG_MODELS,
) -> safe_url.Response:
    return _resp(
        {
            "data": [
                {"id": mid, "pricing": {"prompt": p_in, "completion": p_out}}
                for mid, p_in, p_out in models
            ]
        }
    )


def _stub_openrouter_decision_url(
    monkeypatch: Any,
    handler: Callable[..., safe_url.Response],
    *,
    catalog_models: Sequence[tuple[str, str, str]] = _DEFAULT_OR_CATALOG_MODELS,
) -> None:
    def _wrapped(url: str, **kwargs: Any) -> safe_url.Response:
        if url == OPENROUTER_MODELS_URL:
            return _openrouter_catalog_resp(catalog_models)
        return handler(url, **kwargs)

    monkeypatch.setattr(safe_url, "open_url", _wrapped)


def _fake_or_key(tag: str) -> str:
    return "sk" + "-or-v1-" + f"{tag}-1234567890"


def _fake_gem_key(tag: str) -> str:
    return "AI" + "za" + f"Sy{tag}1234567890123456789"


def _resp(payload: dict[str, Any], status: int = 200) -> safe_url.Response:
    return safe_url.Response(
        status, {"Content-Type": "application/json"}, json.dumps(payload).encode("utf-8")
    )


def _no_floats_anywhere(obj: Any, path: str = "root") -> None:
    if isinstance(obj, float):
        raise AssertionError(f"Unexpected float {obj!r} at {path}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            _no_floats_anywhere(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _no_floats_anywhere(item, f"{path}[{idx}]")


def _build_minimal_plan_fixture(folder: Path) -> tuple[Any, Any, Any, dict[str, str]]:
    from helpers import make_standard_pdf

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
    from essay_writer.engine.evidence_verify import verify_and_open_evidence

    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing in Practice",
                    "Peak vehicle traffic dropped 18 percent and bus speeds increased in central lanes.",
                ],
                [
                    "13",
                    "Bus speeds rose 14 percent after tolling began.",
                ],
            ]
        )
    )
    (sources_dir / "jones-2024.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "6",
                    "Rural Commuter Equity Impacts",
                    "Outer commuters without rail faced higher weekly fares, though bus rebates eased costs.",
                ]
            ]
        )
    )
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does urban congestion pricing improve bus reliability fairly?",
        word_band=WordBand(min_words=20, max_words=2500, target_words=1500),
        cover_spec=CoverSpec(
            required_fields=("Module", "StudentID", "Title"),
            field_values=(
                ("Module", "URB9100"),
                ("StudentID", "SECRET-STUDENT-ID-9988"),
                ("Title", "PRIVATE-COVER-TITLE-TOKEN"),
            ),
        ),
        required_headings=("Analysis",),
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=100.0,
                top_band_description="Weigh empirical transport evidence accurately.",
            ),
        ),
        gather_floor=2,
    )
    raw_catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing in Practice",
                authors=("SecretAuthorSurnameOne, J.",),
                year="2023",
                doi="10.1000/example.s1",
                locator="sources/smith-2023.pdf",
                printed_pages=("12", "13"),
                key_findings=("Peak traffic fell 18 percent in central zones.",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Rural Commuter Equity Impacts",
                authors=("SecretAuthorSurnameTwo, A.",),
                year="2024",
                doi="10.1000/example.s2",
                locator="sources/jones-2024.pdf",
                printed_pages=("6",),
                key_findings=("Bus rebates eased commuter fare burdens.",),
            ),
        )
    )
    verified = verify_and_open_evidence("URB9100-1", raw_catalog, base_dir=folder)
    graph = ClaimGraph(
        thesis_or_purpose="Urban congestion pricing boosts bus reliability when paired with equity rebates.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                claim_text="Congestion pricing doubled inner-city traffic congestion.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                student_note="PRIVATE-STUDENT-NOTE-NEVER-SEND",
            ),
            ClaimNode(
                claim_id="C2",
                section_id="sec-1",
                claim_text="Targeted bus rebates reduced regressive commuter costs.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S2", page="6"),),
            ),
        ),
    )
    return contract, verified.catalog, graph, dict(verified.texts_by_source_id)


def _build_four_criteria_contract(
    *,
    criteria: tuple[Any, ...] | None = None,
    question: str = "Evaluate how urban congestion pricing affects bus reliability and equity.",
) -> Any:
    from essay_writer.domain.ir import AssignmentContract, CoverSpec, RubricRow, WordBand

    default_criteria = (
        RubricRow(
            criterion="Thesis and argument",
            weight_percent=25.0,
            top_band_description="Develops a clear, sustained thesis across sections.",
        ),
        RubricRow(
            criterion="Critical engagement with evidence",
            weight_percent=30.0,
            top_band_description="Weighs empirical studies and counter-evidence rigorously.",
        ),
        RubricRow(
            criterion="Methodological critique",
            weight_percent=25.0,
            top_band_description="Evaluates sample limits, identification, and measurement trade-offs.",
        ),
        RubricRow(
            criterion="Policy equity synthesis",
            weight_percent=20.0,
            top_band_description="Synthesizes distributional impacts and commuter rebate trade-offs.",
        ),
    )
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question=question,
        word_band=WordBand(min_words=20, max_words=3000, target_words=1500),
        cover_spec=CoverSpec(
            required_fields=("Module", "StudentID", "Title"),
            field_values=(
                ("Module", "URB9500"),
                ("StudentID", "SECRET-STUDENT-ID-7711"),
                ("Title", "PRIVATE-COVER-TITLE-RUBRIC"),
            ),
        ),
        required_headings=("Analysis",),
        rubric_criteria=default_criteria if criteria is None else criteria,
        gather_floor=1,
    )


def _build_manuscript(
    seq_id: str,
    sections: tuple[Any, ...],
    *,
    title: str = "PRIVATE-MANUSCRIPT-TITLE-RUBRIC",
    contract_sha256: str = "a" * 64,
    evidence_sha256: str = "c" * 64,
) -> Any:
    from essay_writer.domain.ir import ManuscriptIR

    return ManuscriptIR(
        sequence_id=seq_id,
        revision=1,
        contract_sha256=contract_sha256,
        evidence_sha256=evidence_sha256,
        title=title,
        sections=sections,
    )


def _build_bulk_grounding_fixture(
    sentence_count: int,
    *,
    source_count: int = 3,
    page_text_len: int = 900,
    multi_source_indices: set[int] | None = None,
    separate_sections: bool = False,
) -> tuple[Any, Any, dict[str, str]]:
    from essay_writer.domain.ir import (
        EvidenceCatalog,
        EvidenceRecord,
        ManuscriptIR,
        SectionIR,
        SentenceUnit,
    )

    records = tuple(
        EvidenceRecord(
            source_id=f"S{i}",
            title=f"Urban Policy Study {i}",
            authors=(f"Author{i}, A.",),
            year="2024",
            locator=f"sources/study-{i}.pdf",
            printed_pages=("1", "2"),
        )
        for i in range(1, source_count + 1)
    )
    catalog = EvidenceCatalog(records=records)
    texts: dict[str, str] = {}
    repeat_count = max(60, (page_text_len // 14) + 5)
    for i in range(1, source_count + 1):
        p1 = f"Source {i} page one empirical transit data. " + (f"Evidence S{i}P1. " * repeat_count)
        p2 = f"Source {i} page two complementary corridor findings. " + (
            f"Evidence S{i}P2. " * repeat_count
        )
        texts[f"S{i}"] = f"[p. 1]\n{p1[:page_text_len]}\n[p. 2]\n{p2[:page_text_len]}"

    ms_indices = multi_source_indices or set()
    units: list[SentenceUnit] = []
    for idx in range(1, sentence_count + 1):
        sid_num = ((idx - 1) % source_count) + 1
        if idx in ms_indices and source_count >= 2:
            other_num = (sid_num % source_count) + 1
            text = (
                f"Corridor observation number {idx} combines primary findings [@S{sid_num}, p. 1] "
                f"with secondary verification [@S{other_num}, p. 2]."
            )
        else:
            text = f"Corridor observation number {idx} reports empirical transit effects [@S{sid_num}, p. 1]."
        sec_tag = f"sec-{idx}" if separate_sections else "sec-1"
        units.append(
            SentenceUnit(
                sentence_id=f"{sec_tag}.p1.s{idx}",
                text=text,
                origin="assistant",
            )
        )

    if separate_sections:
        sections = tuple(
            SectionIR(
                section_id=f"sec-{idx}",
                heading=f"Section {idx}",
                heading_locked_by_outline=False,
                paragraphs=((unit,),),
            )
            for idx, unit in enumerate(units, start=1)
        )
    else:
        sections = (
            SectionIR(
                section_id="sec-1",
                heading="Analysis",
                heading_locked_by_outline=False,
                paragraphs=(tuple(units),),
            ),
        )

    manuscript = ManuscriptIR(
        sequence_id="URB9940-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256=catalog.catalog_sha256,
        title="Bulk Micro-Batch Test",
        sections=sections,
    )
    return catalog, manuscript, texts


def _write_authorized_user_adc(gcloud_dir: Path, *, refresh_token: str | None = None) -> None:
    gcloud_dir.mkdir(parents=True, exist_ok=True)
    (gcloud_dir / "application_default_credentials.json").write_text(
        json.dumps(
            {
                "type": "authorized_user",
                "client_id": "cid-test",
                "client_secret": "csec-test",
                "refresh_token": refresh_token or "rtok-test",
            }
        ),
        encoding="utf-8",
    )
