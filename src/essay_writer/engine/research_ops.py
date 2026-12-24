"""Zero-MCP Phase 2 research, evidence verification, claim-graph audit, and snowball engine.

Owns the deterministic Phase 2 workflow behind a single typed ``ResearchProviders``
port so ``mcp/tool_research.py`` stays a thin transport adapter with zero direct
``engine.evidence_verify``, ``research.*``, or ``inspect.signature`` coupling.
"""

from __future__ import annotations

import inspect
from collections.abc import Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol

from essay_writer.decisions import adapter as decision_client
from essay_writer.decisions.plan_audit import audit_plan_evidence, eligible_plan_pairs
from essay_writer.decisions.provenance_store import record_decision_provenance_run
from essay_writer.domain.claim_audit import (
    PLAN_AUDIT_SKIPPED_MOVES,
    build_semantic_plan_warnings,
    extract_source_disagreements,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    EvidenceRecord,
    GateFinding,
    lint_claim_graph,
)
from essay_writer.domain.manuscript_codec import collect_manuscript_cited_source_ids
from essay_writer.domain.source_relevance import (
    RelevanceContext,
    audit_claim_graph_evidence,
    normalized_title_key,
    score_candidate_relevance,
)
from essay_writer.domain.study_quality import assess_study_quality
from essay_writer.engine.evidence_verify import (
    LoadedEvidenceTexts,
    build_source_provenance_badge,
    check_downloaded_pdfs,
    evidence_files_fingerprint,
    inspect_downloaded_source,
    load_verified_source_texts,
    verify_and_open_evidence,
)
from essay_writer.engine.fsm import compute_phase
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.research import safe_url
from essay_writer.research.download_state import load_download_state
from essay_writer.research.downloads import essay_download_leftovers
from essay_writer.research.min_sources import cap_for_words
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.research.resolvers import (
    check_two_registry_existence,
    openalex_snowball,
)
from essay_writer.research.search import essay_dig
from essay_writer.research.search_state import (
    index_search_card_metadata,
    is_retracted_in_index,
    retracted_dois_in_search_card,
    retracted_titles_in_search_card,
)
from essay_writer.research.sources import canonical_doi, valid_doi
from essay_writer.store.sequence_db import SequenceStore


class EssayDigFn(Protocol):
    """Port signature for Phase 2 academic search."""

    def __call__(
        self,
        *,
        essay_id: str,
        query: str,
        step: str | None = None,
        previewFingerprint: str | None = None,
        smallerQuestions: list[str] | None = None,
        question: str | None = None,
        target_words: int | None = None,
        gather_floor: int | None = None,
        relevance_context: RelevanceContext | None = None,
        backfill_abstracts: bool = True,
    ) -> Mapping[str, Any]: ...


class DownloadLeftoversFn(Protocol):
    """Port signature for downloading remaining open-access papers."""

    def __call__(
        self,
        *,
        essay_id: str,
        step: str | None = None,
        extra_candidates: Sequence[Mapping[str, Any]] | None = None,
        relevance_context: RelevanceContext | None = None,
    ) -> Mapping[str, Any]: ...


class ResearchSummaryFn(Protocol):
    """Port signature for saving research summaries."""

    def __call__(
        self,
        *,
        essay_id: str,
        topic: str | None = None,
        step: str | None = None,
        sources: list[Any] | None = None,
        claims: list[Any] | None = None,
        previewFingerprint: str | None = None,
    ) -> Mapping[str, Any]: ...


class ResearchFullFn(Protocol):
    """Port signature for saving critical reviews."""

    def __call__(
        self,
        *,
        essay_id: str,
        topic: str | None = None,
        step: str | None = None,
        sources: list[Any] | None = None,
        claims: list[Any] | None = None,
        reviews: list[Any] | None = None,
        previewFingerprint: str | None = None,
    ) -> Mapping[str, Any]: ...


class SnowballFn(Protocol):
    """Port signature for OpenAlex backward/forward citation snowballing."""

    def __call__(
        self,
        seed_dois: Sequence[str],
        *,
        max_prior: int = 8,
        max_later: int = 8,
        seed_titles: Sequence[Mapping[str, Any]] | None = None,
        relevance_context: RelevanceContext | None = None,
        exclude_dois: Collection[str] = (),
        exclude_titles: Collection[str] = (),
    ) -> Mapping[str, Any]: ...


class RegistryCheckFn(Protocol):
    """Port signature for two-registry existence and retraction checking."""

    def __call__(
        self,
        *,
        doi: str | None = None,
        title: str | None = None,
        year: str | int | None = None,
    ) -> Mapping[str, Any]: ...


@dataclass(frozen=True, slots=True)
class ResearchProviders:
    """Single typed port over external research, download, snowball, and registry adapters."""

    essay_dig: EssayDigFn = essay_dig
    essay_download_leftovers: DownloadLeftoversFn = essay_download_leftovers
    essay_research_summary: ResearchSummaryFn = essay_research_summary
    essay_research_full: ResearchFullFn = essay_research_full
    openalex_snowball: SnowballFn = openalex_snowball
    check_two_registry_existence: RegistryCheckFn = check_two_registry_existence


def default_research_providers() -> ResearchProviders:
    """Return the default production ``ResearchProviders`` wired to ``essay_writer.research``."""
    return ResearchProviders()


@dataclass(frozen=True, slots=True)
class SearchParameters:
    """Resolved question, word/gather targets, and ``RelevanceContext`` for a search run."""

    question: str
    target_words: int | None
    gather_floor: int | None
    relevance_context: RelevanceContext


@dataclass(frozen=True, slots=True)
class ClaimGraphAuditResult:
    """Combined structural lint, evidence audit, and source disagreement analysis."""

    graph: ClaimGraph
    lint_warnings: tuple[GateFinding, ...]
    evidence_warnings: tuple[GateFinding, ...]
    source_disagreements: list[dict[str, Any]]
    semantic_plan_warnings: tuple[GateFinding, ...] = ()
    untrusted_source_warnings: tuple[str, ...] = ()
    decision_fallback: Mapping[str, Any] | None = None

    @property
    def all_warnings(self) -> tuple[GateFinding, ...]:
        """Structural lint warnings followed by deterministic evidence-audit warnings."""
        return (*self.lint_warnings, *self.evidence_warnings)


@dataclass(frozen=True, slots=True)
class SaveEvidenceResult:
    """Persisted verified evidence catalog with registry, quality, provenance, and relevance metadata."""

    catalog: EvidenceCatalog
    catalog_sha256: str
    phase: str
    study_quality_by_id: dict[str, dict[str, Any]]
    provenance_badges_by_id: dict[str, dict[str, Any]]
    source_relevance_by_id: dict[str, dict[str, Any]] | None
    registry_retracted_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PruneEvidenceResult:
    """Outcome of pruning unused sources from a sequence's saved ``EvidenceCatalog``."""

    ok: bool
    summary: str
    phase: str | None
    error_code: str | None = None
    next_step: str | None = None
    in_use_source_ids: tuple[str, ...] = ()
    dropped_source_ids: tuple[str, ...] = ()
    unknown_source_ids: tuple[str, ...] = ()
    remaining_source_count: int = 0
    remaining_source_ids: tuple[str, ...] = ()
    catalog_sha256: str | None = None
    re_review_required: bool = False


@dataclass(frozen=True, slots=True)
class SnowballSequenceResult:
    """Result of citation snowballing for a sequence."""

    idle: bool
    seed_dois: tuple[str, ...]
    seed_titles: tuple[dict[str, Any], ...]
    phase: str | None
    data: dict[str, Any]


@dataclass(frozen=True, slots=True)
class PdfCheckResult:
    """Downloaded PDF status and current workflow phase for a sequence."""

    status: dict[str, Any]
    phase: str | None


@dataclass(frozen=True, slots=True)
class OpenedSourceResult:
    """Opened source text slice enriched with study-quality assessment and current phase."""

    data: dict[str, Any]
    phase: str | None


def _rubric_criteria_texts(contract: AssignmentContract | None) -> tuple[str, ...]:
    if contract is None or not contract.rubric_criteria:
        return ()
    items: list[str] = []
    for row in contract.rubric_criteria:
        criterion = row.criterion.strip()
        desc = row.top_band_description.strip()
        if criterion and desc:
            items.append(f"{criterion}: {desc}")
        elif criterion:
            items.append(criterion)
        elif desc:
            items.append(desc)
    return tuple(items)


def _claim_graph_section_claims(graph: ClaimGraph | None) -> tuple[str, ...]:
    if graph is None:
        return ()
    return tuple(
        text.strip()
        for text in (
            graph.thesis_or_purpose,
            *(node.claim_text for node in graph.nodes),
        )
        if isinstance(text, str) and text.strip()
    )


def _resolve_targets(
    saved_contract: AssignmentContract | None,
    *,
    caller_target_words: int | None,
    caller_gather_floor: int | None,
) -> tuple[int | None, int | None]:
    effective_target_words = (
        caller_target_words
        if caller_target_words is not None
        else (saved_contract.word_band.target_words if saved_contract is not None else None)
    )
    if caller_gather_floor is not None:
        effective_gather_floor: int | None = caller_gather_floor
    elif caller_target_words is not None:
        effective_gather_floor = None
    elif saved_contract is not None:
        effective_gather_floor = saved_contract.gather_floor
    else:
        effective_gather_floor = None
    return effective_target_words, effective_gather_floor


def build_relevance_context(
    store: SequenceStore,
    *,
    query: str | None = None,
    question: str | None = None,
    sub_questions: Sequence[str] | None = None,
    target_words: int | None = None,
    gather_floor: int | None = None,
    include_section_claims: bool = False,
    fallback_to_claim_graph: bool = False,
    include_max_downloads: bool = False,
    clamp_min_downloads: bool = False,
    skip_off_topic: bool = True,
    contract: AssignmentContract | None = None,
    claim_graph: ClaimGraph | None = None,
) -> RelevanceContext | None:
    """Build a unified ``RelevanceContext`` for search, download_remaining, snowball, or save_evidence."""
    store_exists = store.exists()
    saved_contract = (
        contract if contract is not None else (store.load_contract() if store_exists else None)
    )
    saved_graph = (
        claim_graph
        if claim_graph is not None
        else (
            store.load_claim_graph()
            if (include_section_claims or fallback_to_claim_graph) and store_exists
            else None
        )
    )
    section_claims = _claim_graph_section_claims(saved_graph) if include_section_claims else ()
    cleaned_sub_questions = tuple(
        item.strip() for item in (sub_questions or ()) if isinstance(item, str) and item.strip()
    )

    if query is not None or question is not None:
        contract_question = (
            saved_contract.question.strip()
            if saved_contract is not None and saved_contract.question.strip()
            else None
        )
        explicit_question = (
            question.strip() if isinstance(question, str) and question.strip() else None
        )
        fallback_query = query.strip() if isinstance(query, str) and query.strip() else ""
        effective_question = explicit_question or contract_question or fallback_query
        max_downloads: int | None = None
        if include_max_downloads:
            eff_words, eff_floor = _resolve_targets(
                saved_contract,
                caller_target_words=target_words,
                caller_gather_floor=gather_floor,
            )
            word_cap = cap_for_words(eff_words)
            if clamp_min_downloads:
                max_downloads = (
                    max(word_cap, eff_floor or 12) if word_cap is not None else eff_floor
                )
            else:
                max_downloads = word_cap
        return RelevanceContext(
            question=effective_question,
            sub_questions=cleaned_sub_questions,
            rubric_criteria=_rubric_criteria_texts(saved_contract),
            max_downloads=max_downloads,
            skip_off_topic=skip_off_topic,
            section_claims=section_claims,
        )

    if saved_contract is not None:
        max_downloads = (
            cap_for_words(saved_contract.word_band.target_words) if include_max_downloads else None
        )
        return RelevanceContext(
            question=saved_contract.question,
            sub_questions=cleaned_sub_questions,
            rubric_criteria=_rubric_criteria_texts(saved_contract),
            max_downloads=max_downloads,
            skip_off_topic=skip_off_topic,
            section_claims=section_claims,
        )

    if fallback_to_claim_graph and saved_graph is not None and section_claims:
        return RelevanceContext(
            question=saved_graph.thesis_or_purpose,
            sub_questions=cleaned_sub_questions,
            skip_off_topic=skip_off_topic,
            section_claims=section_claims[1:],
        )

    return None


def resolve_search_parameters(
    store: SequenceStore,
    *,
    query: str,
    question: str | None = None,
    sub_questions: Sequence[str] | None = None,
    target_words: int | None = None,
    gather_floor: int | None = None,
) -> SearchParameters:
    """Resolve effective search question, word/gather floors, and ``RelevanceContext``."""
    saved_contract = store.load_contract() if store.exists() else None
    contract_question = (
        saved_contract.question.strip()
        if saved_contract is not None and saved_contract.question.strip()
        else None
    )
    explicit_question = question.strip() if isinstance(question, str) and question.strip() else None
    effective_question = explicit_question or contract_question or query
    effective_target_words, effective_gather_floor = _resolve_targets(
        saved_contract,
        caller_target_words=target_words,
        caller_gather_floor=gather_floor,
    )
    relevance_ctx = build_relevance_context(
        store,
        query=query,
        question=effective_question,
        sub_questions=sub_questions,
        target_words=target_words,
        gather_floor=gather_floor,
        include_max_downloads=True,
        clamp_min_downloads=True,
        contract=saved_contract,
    )
    if relevance_ctx is None:
        relevance_ctx = RelevanceContext(question=effective_question)
    return SearchParameters(
        question=effective_question,
        target_words=effective_target_words,
        gather_floor=effective_gather_floor,
        relevance_context=relevance_ctx,
    )


def _load_plan_source_texts_best_effort(
    seq_id: str,
    graph: ClaimGraph,
    evidence: EvidenceCatalog | None,
    *,
    base_dir: Path | None = None,
) -> LoadedEvidenceTexts | None:
    if evidence is None or not evidence.records:
        return None
    has_explicit_quote = any(
        ('"' in ref.quote_or_fact or "\u201c" in ref.quote_or_fact)
        for node in graph.nodes
        for ref in node.evidence_refs
        if ref.quote_or_fact
    )
    if not has_explicit_quote:
        return None
    try:
        return load_verified_source_texts(seq_id, evidence, base_dir=base_dir, read_only=True)
    except (OSError, RuntimeError, ValueError):
        return None


def _run_semantic_plan_audit_best_effort(
    store: SequenceStore,
    graph: ClaimGraph,
    *,
    contract: AssignmentContract | None,
    evidence: EvidenceCatalog | None,
    existing_loaded: LoadedEvidenceTexts | None,
) -> tuple[tuple[GateFinding, ...], tuple[str, ...], dict[str, Any] | None]:
    if not decision_client.decision_audit_opted_in() or safe_url.resolver_mode() != "live":
        return (), (), None
    if evidence is None or not evidence.records or not graph.nodes:
        return (), (), None
    cited_ids = {
        ref.source_id
        for node in graph.nodes
        if node.rhetorical_move not in PLAN_AUDIT_SKIPPED_MOVES
        for ref in node.evidence_refs
    }
    cited_records = tuple(
        rec for rec in evidence.records if rec.source_id in cited_ids and not rec.retracted
    )
    if not cited_records:
        return (), (), None
    cited_catalog = EvidenceCatalog(records=cited_records)
    base_dir = store.db_path.parent
    sentinel_out: dict[str, bool] = {}
    fallback_out: dict[str, Any] = {}
    try:
        if existing_loaded is not None and all(
            rec.source_id in existing_loaded.texts_by_source_id for rec in cited_records
        ):
            plan_texts = existing_loaded.texts_by_source_id
            page_maps = existing_loaded.page_maps_by_source_id
        else:
            loaded_cited = load_verified_source_texts(
                store.essay_id, cited_catalog, base_dir=base_dir, read_only=True
            )
            plan_texts = loaded_cited.texts_by_source_id
            page_maps = loaded_cited.page_maps_by_source_id
        meta_index = index_search_card_metadata(store.essay_id)
        abstracts_by_id: dict[str, str] = {}
        for rec in cited_records:
            meta = meta_index.lookup(doi=rec.doi, title=rec.title)
            raw_abs = meta.get("abstract")
            if isinstance(raw_abs, str) and raw_abs.strip():
                abstracts_by_id[rec.source_id] = raw_abs.strip()
        files_fp = evidence_files_fingerprint(
            store.essay_id,
            cited_catalog,
            base_dir=base_dir,
        )
        verdicts = audit_plan_evidence(
            store.essay_id,
            graph,
            contract=contract,
            evidence=evidence,
            abstracts_by_source_id=abstracts_by_id,
            source_texts_by_id=plan_texts,
            page_maps_by_source_id=page_maps,
            cited_file_fingerprints=files_fp,
            cache_dir=base_dir,
            is_archived=store.is_version_archived(),
            sentinel_out=sentinel_out,
            fallback_out=fallback_out,
        )
    except Exception:
        return (), (), dict(fallback_out) if fallback_out else None
    untrusted_warnings: tuple[str, ...] = ()
    if sentinel_out.get(decision_client.SENTINEL_QUESTION_ID) is True:
        pairs = eligible_plan_pairs(
            graph,
            evidence,
            source_texts_by_id=plan_texts,
            page_maps_by_source_id=page_maps,
        )
        untrusted_warnings = tuple(sorted({ref.source_id for _node, ref in pairs}))
    return (
        build_semantic_plan_warnings(graph, verdicts, evidence),
        untrusted_warnings,
        dict(fallback_out) if fallback_out else None,
    )


def audit_claim_graph(
    store: SequenceStore,
    graph: ClaimGraph | None = None,
    *,
    contract: AssignmentContract | None = None,
    evidence: EvidenceCatalog | None = None,
) -> ClaimGraphAuditResult:
    """Run structural lint, evidence audit (with best-effort quote texts), and disagreement extraction."""
    store_exists = store.exists()
    resolved_graph = graph
    if resolved_graph is None:
        loaded = store.load_claim_graph() if store_exists else None
        if loaded is None:
            raise ValueError("No argument plan is saved yet. Save your section plan first.")
        resolved_graph = loaded

    resolved_evidence = (
        evidence if evidence is not None else (store.load_evidence() if store_exists else None)
    )
    resolved_contract = (
        contract if contract is not None else (store.load_contract() if store_exists else None)
    )
    structural_warnings = tuple(lint_claim_graph(resolved_graph))
    loaded_sources = _load_plan_source_texts_best_effort(
        store.essay_id,
        resolved_graph,
        resolved_evidence,
        base_dir=store.db_path.parent,
    )
    source_texts = loaded_sources.texts_by_source_id if loaded_sources is not None else None
    evidence_warnings = tuple(
        audit_claim_graph_evidence(
            resolved_graph,
            resolved_evidence,
            resolved_contract,
            source_texts_by_id=source_texts,
        )
    )
    disagreements = extract_source_disagreements(resolved_evidence, resolved_graph)
    semantic_warnings, untrusted_warnings, decision_fallback = _run_semantic_plan_audit_best_effort(
        store,
        resolved_graph,
        contract=resolved_contract,
        evidence=resolved_evidence,
        existing_loaded=loaded_sources,
    )
    return ClaimGraphAuditResult(
        graph=resolved_graph,
        lint_warnings=structural_warnings,
        evidence_warnings=evidence_warnings,
        source_disagreements=disagreements,
        semantic_plan_warnings=semantic_warnings,
        untrusted_source_warnings=untrusted_warnings,
        decision_fallback=decision_fallback,
    )


def save_verified_evidence(
    store: SequenceStore,
    catalog: EvidenceCatalog,
    *,
    providers: ResearchProviders | None = None,
    base_dir: Path | None = None,
) -> SaveEvidenceResult:
    """Verify opened sources on disk, enrich from search card, check registries, score, and persist."""
    active_providers = providers or default_research_providers()
    verified = verify_and_open_evidence(
        store.essay_id,
        catalog,
        base_dir=base_dir,
    )
    meta_index = index_search_card_metadata(store.essay_id)
    card_retracted_dois = retracted_dois_in_search_card(store.essay_id)
    card_retracted_titles = retracted_titles_in_search_card(store.essay_id)
    saved_contract = store.load_contract() if store.exists() else None
    relevance_ctx = build_relevance_context(store, contract=saved_contract)

    updated_records: list[EvidenceRecord] = []
    study_quality_by_id: dict[str, dict[str, Any]] = {}
    provenance_badges_by_id: dict[str, dict[str, Any]] = {}
    source_relevance_by_id: dict[str, dict[str, Any]] = {}
    registry_retracted_ids: list[str] = []

    def _run_registry_check(
        key: tuple[str | None, str, str],
    ) -> Mapping[str, Any] | None:
        doi, title, year = key
        try:
            return active_providers.check_two_registry_existence(
                doi=doi,
                title=title,
                year=year,
            )
        except Exception:
            return None

    unique_keys: list[tuple[str | None, str, str]] = list(
        dict.fromkeys((rec.doi, rec.title, rec.year) for rec in verified.catalog.records)
    )
    registry_checks_by_key: dict[tuple[str | None, str, str], Mapping[str, Any] | None] = {}
    if len(unique_keys) == 1:
        only_key = unique_keys[0]
        registry_checks_by_key[only_key] = _run_registry_check(only_key)
    elif len(unique_keys) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(unique_keys))) as pool:
            futures = {key: pool.submit(_run_registry_check, key) for key in unique_keys}
            for key in unique_keys:
                try:
                    registry_checks_by_key[key] = futures[key].result()
                except Exception:
                    registry_checks_by_key[key] = None

    for rec in verified.catalog.records:
        registry_check = registry_checks_by_key.get((rec.doi, rec.title, rec.year))

        final_rec = rec
        rec_probe: dict[str, Any] = {
            "doi": rec.doi,
            "title": rec.title,
            "retracted": rec.retracted,
        }
        retracted_in_card = is_retracted_in_index(
            rec_probe, card_retracted_dois, card_retracted_titles
        )
        retracted_in_registry = (
            isinstance(registry_check, Mapping)
            and registry_check.get("retracted_by_registry") is True
        )
        if retracted_in_registry or retracted_in_card:
            if not final_rec.retracted:
                final_rec = replace(final_rec, retracted=True)
            if retracted_in_registry:
                registry_retracted_ids.append(final_rec.source_id)
        updated_records.append(final_rec)

        provenance_badges_by_id[final_rec.source_id] = build_source_provenance_badge(
            final_rec,
            registry_check,
        )
        meta = meta_index.lookup(doi=final_rec.doi, title=final_rec.title)
        raw_cited = meta.get("cited_by_count")
        cited_by_count = (
            raw_cited
            if isinstance(raw_cited, int) and not isinstance(raw_cited, bool) and raw_cited >= 0
            else None
        )
        notes_text = "\n".join([*final_rec.key_findings, *final_rec.quotes]).strip()
        opened_text = str(verified.texts_by_source_id.get(final_rec.source_id) or "")
        combined_text = f"{notes_text}\n{opened_text}".strip() if notes_text else opened_text
        study_quality_by_id[final_rec.source_id] = assess_study_quality(
            title=final_rec.title,
            text=combined_text,
            year=final_rec.year,
            cited_by_count=cited_by_count,
        )
        if relevance_ctx is not None:
            meta_abstract = str(meta.get("abstract") or "").strip()
            meta_topic = str(meta.get("primary_topic") or "").strip()
            cand_abstract = (
                f"{meta_abstract}\n{notes_text}".strip()
                if meta_abstract and notes_text
                else (meta_abstract or notes_text)
            )
            cand_topic = meta_topic or " ".join(
                d.strip() for d in final_rec.descriptors if isinstance(d, str) and d.strip()
            )
            cand_title = final_rec.title.strip()
            if final_rec.subtitle.strip():
                cand_title = (
                    f"{cand_title}: {final_rec.subtitle.strip()}"
                    if cand_title
                    else final_rec.subtitle.strip()
                )
            verdict = score_candidate_relevance(
                {
                    "title": cand_title,
                    "abstract": cand_abstract,
                    "primary_topic": cand_topic,
                    "journal": final_rec.journal or "",
                },
                relevance_ctx,
            )
            source_relevance_by_id[final_rec.source_id] = {
                "band": verdict.band,
                "matched_terms": list(verdict.matched_terms),
                "title_only": verdict.title_only,
                "reason": verdict.reason,
            }

    saved_catalog = EvidenceCatalog(records=tuple(updated_records))
    digest = store.save_evidence(saved_catalog, actor="assistant")
    phase = compute_phase(store).value
    return SaveEvidenceResult(
        catalog=saved_catalog,
        catalog_sha256=digest,
        phase=phase,
        study_quality_by_id=study_quality_by_id,
        provenance_badges_by_id=provenance_badges_by_id,
        source_relevance_by_id=source_relevance_by_id if relevance_ctx is not None else None,
        registry_retracted_ids=tuple(registry_retracted_ids),
    )


def prune_unused_evidence(
    store: SequenceStore,
    drop_source_ids: Any,
) -> PruneEvidenceResult:
    """Remove unused sources from ``store``'s saved ``EvidenceCatalog`` after citation checks."""
    requested_ids: list[str] = []
    seen_req: set[str] = set()
    valid_list = False
    if (
        isinstance(drop_source_ids, Sequence)
        and not isinstance(drop_source_ids, (str, bytes))
        and len(drop_source_ids) > 0
    ):
        valid_list = True
        for item in drop_source_ids:
            if not isinstance(item, str):
                valid_list = False
                break
            cleaned = item.strip().lstrip("@")
            if not cleaned:
                valid_list = False
                break
            if cleaned not in seen_req:
                seen_req.add(cleaned)
                requested_ids.append(cleaned)

    current_phase = compute_phase(store).value if store.exists() else None
    if not valid_list or not requested_ids:
        return PruneEvidenceResult(
            ok=False,
            error_code="invalid-input",
            summary="Provide a non-empty list of source IDs to remove (for example, ['S3']).",
            next_step=(
                "Choose one or more unused source IDs from your saved source list and try again."
            ),
            phase=current_phase,
        )

    catalog = store.load_evidence() if store.exists() else None
    if catalog is None:
        return PruneEvidenceResult(
            ok=False,
            error_code="not-found",
            summary=f"No saved source list exists for {store.essay_id} yet.",
            next_step="Save your verified sources first before removing unused ones.",
            phase=current_phase,
        )

    cited_ids: set[str] = set()
    graph = store.load_claim_graph()
    if graph is not None:
        for node in graph.nodes:
            for ref in node.evidence_refs:
                cited_ids.add(ref.source_id)

    manuscript = store.load_latest_manuscript()
    if manuscript is not None:
        cited_ids.update(collect_manuscript_cited_source_ids(manuscript))

    in_use = [sid for sid in requested_ids if sid in cited_ids]
    if in_use:
        listed = ", ".join(in_use)
        return PruneEvidenceResult(
            ok=False,
            error_code="evidence-source-in-use",
            summary=(
                f"Could not remove {listed} because it is still cited in your argument plan "
                "or saved draft. Your saved source list was not changed."
            ),
            phase=compute_phase(store).value,
            in_use_source_ids=tuple(in_use),
        )

    existing_ids = {rec.source_id for rec in catalog.records}
    dropped_source_ids = [sid for sid in requested_ids if sid in existing_ids]
    unknown_source_ids = [sid for sid in requested_ids if sid not in existing_ids]

    if dropped_source_ids:
        drop_set = set(dropped_source_ids)
        kept = tuple(rec for rec in catalog.records if rec.source_id not in drop_set)
        updated_catalog = EvidenceCatalog(records=kept)
        digest = store.save_evidence(
            updated_catalog,
            actor="assistant",
            summary=f"Pruned {len(dropped_source_ids)} unused source(s) from saved sources",
        )
        re_review_required = manuscript is not None
        remaining_ids = tuple(updated_catalog.source_ids())
        remaining_count = len(updated_catalog.records)
        summary = (
            f"Removed {len(dropped_source_ids)} unused source(s) ({', '.join(dropped_source_ids)}) "
            f"from {store.essay_id}; {remaining_count} source(s) remain."
        )
        if re_review_required:
            summary += " Run independent review again before exporting the final Word draft."
    else:
        digest = catalog.catalog_sha256
        re_review_required = False
        remaining_ids = tuple(catalog.source_ids())
        remaining_count = len(catalog.records)
        summary = (
            f"None of the requested source IDs ({', '.join(unknown_source_ids)}) were in "
            f"{store.essay_id}'s saved source list; {remaining_count} source(s) remain unchanged."
        )

    return PruneEvidenceResult(
        ok=True,
        summary=summary,
        phase=compute_phase(store).value,
        dropped_source_ids=tuple(dropped_source_ids),
        unknown_source_ids=tuple(unknown_source_ids),
        remaining_source_count=remaining_count,
        remaining_source_ids=remaining_ids,
        catalog_sha256=digest,
        re_review_required=re_review_required,
    )


def _resolve_snowball_seeds(
    *,
    seed_dois: Sequence[Any] | None,
    source_ids: Sequence[Any] | None,
    evidence: EvidenceCatalog | None,
) -> tuple[list[str], list[dict[str, Any]]]:
    if isinstance(seed_dois, Sequence) and not isinstance(seed_dois, (str, bytes)):
        cleaned_direct: list[str] = []
        seen_direct: set[str] = set()
        for item in seed_dois:
            cleaned = valid_doi(item)
            if not cleaned or cleaned in seen_direct:
                continue
            seen_direct.add(cleaned)
            cleaned_direct.append(cleaned)
            if len(cleaned_direct) >= 3:
                break
        if cleaned_direct or len(seed_dois) > 0:
            return cleaned_direct, []

    if evidence is None or not evidence.records:
        return [], []

    wanted_ids: set[str] | None = None
    if isinstance(source_ids, Sequence) and not isinstance(source_ids, (str, bytes)):
        normalized_ids = {
            item.strip().lstrip("@").casefold()
            for item in source_ids
            if isinstance(item, str) and item.strip().lstrip("@")
        }
        if normalized_ids:
            wanted_ids = normalized_ids

    matching_records = [
        rec
        for rec in evidence.records
        if not rec.retracted
        and (wanted_ids is None or rec.source_id.strip().casefold() in wanted_ids)
    ]

    resolved_dois: list[str] = []
    seen_dois: set[str] = set()
    for rec in matching_records:
        cleaned = valid_doi(rec.doi)
        if not cleaned or cleaned in seen_dois:
            continue
        seen_dois.add(cleaned)
        resolved_dois.append(cleaned)
        if len(resolved_dois) >= 3:
            break

    resolved_titles: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    remaining_slots = 3 - len(resolved_dois)
    if remaining_slots > 0:
        for rec in matching_records:
            if valid_doi(rec.doi):
                continue
            raw_title = rec.title.strip() if isinstance(rec.title, str) else ""
            title_key = normalized_title_key(raw_title)
            if not raw_title or not title_key or title_key in seen_titles:
                continue
            seen_titles.add(title_key)
            entry: dict[str, Any] = {"title": raw_title}
            year_str = rec.year.strip() if isinstance(rec.year, str) else ""
            if year_str:
                entry["year"] = year_str
            resolved_titles.append(entry)
            if len(resolved_titles) >= remaining_slots:
                break

    return resolved_dois, resolved_titles


def run_snowball_for_sequence(
    store: SequenceStore,
    *,
    seed_dois: Sequence[Any] | None = None,
    source_ids: Sequence[Any] | None = None,
    max_prior: int = 8,
    max_later: int = 8,
    providers: ResearchProviders | None = None,
) -> SnowballSequenceResult:
    """Resolve DOI/title seeds, build saved/downloaded exclusions, and run citation snowballing."""
    active_providers = providers or default_research_providers()
    store_exists = store.exists()
    phase = compute_phase(store).value if store_exists else None

    saved_contract = store.load_contract() if store_exists else None
    saved_graph = store.load_claim_graph() if store_exists else None
    saved_evidence = store.load_evidence() if store_exists else None
    try:
        download_state = load_download_state(store.essay_id)
    except Exception:
        download_state = None

    resolved_dois, resolved_titles = _resolve_snowball_seeds(
        seed_dois=seed_dois,
        source_ids=source_ids,
        evidence=saved_evidence,
    )
    if not resolved_dois and not resolved_titles:
        return SnowballSequenceResult(
            idle=True,
            seed_dois=(),
            seed_titles=(),
            phase=phase,
            data={
                "mode": "idle",
                "seed_dois": [],
                "seeds": [],
                "prior_classics": [],
                "later_responses": [],
                "requests_made": 0,
                "errors": [],
                "untrusted": True,
                "untrusted_notice": UNTRUSTED_FENCE,
            },
        )

    relevance_context = build_relevance_context(
        store,
        include_section_claims=True,
        skip_off_topic=False,
        contract=saved_contract,
        claim_graph=saved_graph,
    )

    exclude_dois: set[str] = set()
    exclude_titles: set[str] = set()
    if saved_evidence is not None:
        for rec in saved_evidence.records:
            doi_key = canonical_doi(rec.doi)
            if doi_key:
                exclude_dois.add(doi_key)
            if isinstance(rec.title, str) and rec.title.strip():
                exclude_titles.add(rec.title.strip())
    if isinstance(download_state, Mapping):
        for paper in download_state.get("papers") or ():
            if not isinstance(paper, Mapping):
                continue
            doi_key = canonical_doi(paper.get("doi"))
            if doi_key:
                exclude_dois.add(doi_key)
            paper_title = paper.get("title")
            if isinstance(paper_title, str) and paper_title.strip():
                exclude_titles.add(paper_title.strip())

    snowball_kwargs: dict[str, Any] = {
        "max_prior": max_prior,
        "max_later": max_later,
        "seed_titles": resolved_titles or None,
        "relevance_context": relevance_context,
        "exclude_dois": exclude_dois,
        "exclude_titles": exclude_titles,
    }
    provenance_out: dict[str, Any] = {}
    snowball_fn = active_providers.openalex_snowball
    if snowball_fn is openalex_snowball:
        snowball_kwargs["provenance_out"] = provenance_out
    else:
        sig = inspect.signature(snowball_fn)
        if "provenance_out" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        ):
            snowball_kwargs["provenance_out"] = provenance_out
    snowball_res = dict(snowball_fn(resolved_dois, **snowball_kwargs))
    if provenance_out:
        try:
            record_decision_provenance_run(
                store.db_path.parent,
                stage="discovery_rerank",
                providers_used=provenance_out.get("providers_used") or (),
                fallback_hops=provenance_out.get("fallback_hops") or (),
                items_checked=provenance_out.get("items_checked"),
                is_archived=store.is_version_archived(),
                essay_id=store.essay_id,
            )
        except (OSError, ValueError):
            pass
    snowball_res["untrusted"] = True
    snowball_res["untrusted_notice"] = UNTRUSTED_FENCE
    return SnowballSequenceResult(
        idle=False,
        seed_dois=tuple(resolved_dois),
        seed_titles=tuple(resolved_titles),
        phase=phase,
        data=snowball_res,
    )


def check_sequence_pdfs(
    store: SequenceStore,
    *,
    candidate_papers: Sequence[Mapping[str, Any]] = (),
    base_dir: Path | None = None,
) -> PdfCheckResult:
    """Check downloaded PDFs for ``store`` against the saved contract and candidate papers."""
    store_exists = store.exists()
    contract = store.load_contract() if store_exists else None
    pdf_status = check_downloaded_pdfs(
        store.essay_id,
        contract=contract,
        candidate_papers=list(candidate_papers),
        base_dir=base_dir,
    )
    phase = compute_phase(store).value if store_exists else None
    return PdfCheckResult(status=pdf_status, phase=phase)


def _resolve_open_source_locator(
    store: SequenceStore,
    locator: str,
) -> tuple[str, EvidenceCatalog | None]:
    """Resolve a saved source ID or DOI to its recorded relative file locator."""
    cleaned = locator.strip()
    saved_evidence = store.load_evidence() if store.exists() else None
    if cleaned and saved_evidence is not None:
        cleaned_folded = cleaned.casefold()
        for rec in saved_evidence.records:
            if rec.source_id.strip().casefold() == cleaned_folded and rec.locator.strip():
                return rec.locator.strip(), saved_evidence
    target_doi = canonical_doi(cleaned)
    if target_doi and saved_evidence is not None:
        for rec in saved_evidence.records:
            if canonical_doi(rec.doi) == target_doi and rec.locator.strip():
                return rec.locator.strip(), saved_evidence
    if target_doi:
        try:
            download_state = load_download_state(store.essay_id)
        except Exception:
            download_state = None
        if isinstance(download_state, Mapping):
            for paper in download_state.get("papers") or ():
                if not isinstance(paper, Mapping):
                    continue
                if canonical_doi(paper.get("doi")) != target_doi:
                    continue
                path = paper.get("path")
                if isinstance(path, str) and path.strip():
                    return path.strip(), saved_evidence
    return locator, saved_evidence


def open_sequence_source(
    store: SequenceStore,
    locator: str,
    *,
    offset: int = 0,
    max_chars: int = 12000,
    base_dir: Path | None = None,
) -> OpenedSourceResult:
    """Inspect a downloaded source slice and attach study-quality metadata."""
    resolved_locator, saved_evidence = _resolve_open_source_locator(store, locator)
    opened = inspect_downloaded_source(
        store.essay_id,
        resolved_locator,
        base_dir=base_dir,
        offset=offset,
        max_chars=max_chars,
    )
    phase = compute_phase(store).value if store.exists() else None
    matched_title = ""
    matched_year: str | None = None
    if saved_evidence is not None:
        opened_loc = str(opened["locator"]).strip().replace("\\", "/")
        for rec in saved_evidence.records:
            if rec.locator.strip().replace("\\", "/") == opened_loc:
                matched_title = rec.title
                matched_year = rec.year
                break
    study_quality = assess_study_quality(
        title=matched_title,
        text=str(opened.get("text") or ""),
        year=matched_year,
    )
    opened_data = dict(opened)
    opened_data["study_quality"] = study_quality
    return OpenedSourceResult(data=opened_data, phase=phase)
