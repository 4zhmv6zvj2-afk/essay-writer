"""Pure, zero-I/O public facade for source relevance scoring, passage extraction, and claim grounding.

Re-exports the public API and compatibility symbols from focused ``essay_writer.domain.*``
modules with zero file I/O, zero network, and zero sibling-package dependencies.
"""

from __future__ import annotations

import sys
from types import ModuleType
from typing import Any, Final

import essay_writer.domain.claim_graph_audit as _claim_graph_audit
import essay_writer.domain.grounding_index as _grounding_index
import essay_writer.domain.passage_extract as _passage_extract
import essay_writer.domain.relevance_models as _relevance_models
import essay_writer.domain.relevance_scoring as _relevance_scoring
from camp_cite.identifiers import canonical_doi as canonical_doi
from essay_writer.domain.claim_graph_audit import (
    audit_claim_graph_evidence as audit_claim_graph_evidence,
)
from essay_writer.domain.claim_graph_audit import (
    contract_rubric_criteria_texts as _contract_rubric_criteria_texts,  # noqa: F401
)
from essay_writer.domain.claim_graph_audit import (
    evidence_record_as_candidate as _evidence_record_as_candidate,  # noqa: F401
)
from essay_writer.domain.claim_graph_audit import (
    is_evidence_record_off_topic as is_evidence_record_off_topic,
)
from essay_writer.domain.grounding_index import (
    SourceGroundingIndex as SourceGroundingIndex,
)
from essay_writer.domain.manuscript_codec import (
    normalize_quote_text as normalize_quote_text,
)
from essay_writer.domain.passage_extract import (
    assess_claim_grounding as assess_claim_grounding,
)
from essay_writer.domain.passage_extract import (
    extract_best_passage as extract_best_passage,
)
from essay_writer.domain.passage_extract import (
    extract_key_numeric_facts as extract_key_numeric_facts,
)
from essay_writer.domain.relevance_decisions import (
    apply_decision_verdicts as apply_decision_verdicts,
)
from essay_writer.domain.relevance_decisions import (
    rank_snowball_candidates as rank_snowball_candidates,
)
from essay_writer.domain.relevance_decisions import (
    select_decision_batch_indices as select_decision_batch_indices,
)
from essay_writer.domain.relevance_lexicon import (
    ACADEMIC_BOILERPLATE_TERMS as _ACADEMIC_BOILERPLATE_TERMS,  # noqa: F401
)
from essay_writer.domain.relevance_lexicon import (
    DOUBLE_L_EXCEPTIONS as _DOUBLE_L_EXCEPTIONS,  # noqa: F401
)
from essay_writer.domain.relevance_lexicon import (
    ESSAY_TASK_VERBS as _ESSAY_TASK_VERBS,  # noqa: F401
)
from essay_writer.domain.relevance_lexicon import (
    ISE_EXCEPTIONS as _ISE_EXCEPTIONS,  # noqa: F401
)
from essay_writer.domain.relevance_lexicon import (
    OUR_EXCEPTIONS as _OUR_EXCEPTIONS,  # noqa: F401
)
from essay_writer.domain.relevance_lexicon import (
    SHORT_ACADEMIC_TOKENS as _SHORT_ACADEMIC_TOKENS,  # noqa: F401
)
from essay_writer.domain.relevance_lexicon import (
    STOPWORDS as _STOPWORDS,  # noqa: F401
)
from essay_writer.domain.relevance_lexicon import (
    UK_US_EXACT_MAP as _UK_US_EXACT_MAP,  # noqa: F401
)
from essay_writer.domain.relevance_models import (
    BLEND_LEXICAL_WEIGHT as BLEND_LEXICAL_WEIGHT,
)
from essay_writer.domain.relevance_models import (
    BLEND_SEMANTIC_WEIGHT as BLEND_SEMANTIC_WEIGHT,
)
from essay_writer.domain.relevance_models import (
    COUNTER_EVIDENCE_THRESHOLD as COUNTER_EVIDENCE_THRESHOLD,
)
from essay_writer.domain.relevance_models import (
    SEMANTIC_FIT_WEIGHT as SEMANTIC_FIT_WEIGHT,
)
from essay_writer.domain.relevance_models import (
    SEMANTIC_SUPPORT_WEIGHT as SEMANTIC_SUPPORT_WEIGHT,
)
from essay_writer.domain.relevance_models import (
    VALID_STUDY_TYPES as VALID_STUDY_TYPES,
)
from essay_writer.domain.relevance_models import (
    ClaimGroundingResult as ClaimGroundingResult,
)
from essay_writer.domain.relevance_models import (
    DecisionVerdict as DecisionVerdict,
)
from essay_writer.domain.relevance_models import (
    MatchMode as MatchMode,
)
from essay_writer.domain.relevance_models import (
    PassageExtract as PassageExtract,
)
from essay_writer.domain.relevance_models import (
    QualitativeDecision as QualitativeDecision,
)
from essay_writer.domain.relevance_models import (
    RelevanceBand as RelevanceBand,
)
from essay_writer.domain.relevance_models import (
    RelevanceContext as RelevanceContext,
)
from essay_writer.domain.relevance_models import (
    RelevanceVerdict as RelevanceVerdict,
)
from essay_writer.domain.relevance_models import (
    StudyType as StudyType,
)
from essay_writer.domain.relevance_models import (
    SupportSignal as SupportSignal,
)
from essay_writer.domain.relevance_models import (
    is_placeholder_abstract as is_placeholder_abstract,
)
from essay_writer.domain.relevance_models import (
    normalize_term as normalize_term,
)
from essay_writer.domain.relevance_models import (
    normalize_term_str as _normalize_term_str,  # noqa: F401
)
from essay_writer.domain.relevance_models import (
    normalized_title_key as normalized_title_key,
)
from essay_writer.domain.relevance_models import (
    prepare_context_profile as _prepare_context_profile,  # noqa: F401
)
from essay_writer.domain.relevance_models import (
    sanitize_evidence_text as sanitize_evidence_text,
)
from essay_writer.domain.relevance_models import (
    tokenize_academic_terms as tokenize_academic_terms,
)
from essay_writer.domain.relevance_scoring import (
    evaluate_candidate as _evaluate_candidate,  # noqa: F401
)
from essay_writer.domain.relevance_scoring import (
    find_uncovered_terms as find_uncovered_terms,
)
from essay_writer.domain.relevance_scoring import (
    rank_and_filter_candidates as rank_and_filter_candidates,
)
from essay_writer.domain.relevance_scoring import (
    score_candidate_relevance as score_candidate_relevance,
)
from essay_writer.domain.relevance_scoring import (
    summarize_candidates_for_host as summarize_candidates_for_host,
)
from essay_writer.domain.source_identity import (
    is_preprint_doi as is_preprint_doi,
)
from essay_writer.domain.source_identity import (
    is_retracted_source as is_retracted_source,
)
from essay_writer.domain.source_identity import (
    strip_jats_html as strip_jats_html,
)
from essay_writer.domain.source_identity import (
    transliterate_unicode as transliterate_unicode,
)
from essay_writer.domain.source_page_extract import (
    EXPLICIT_PAGE_HEADER_RE as _EXPLICIT_PAGE_HEADER_RE,  # noqa: F401
)
from essay_writer.domain.source_page_extract import (
    PAGE_RANGE_SEP_RE as _PAGE_RANGE_SEP_RE,  # noqa: F401
)
from essay_writer.domain.source_page_extract import (
    extract_full_page_text as extract_full_page_text,
)
from essay_writer.domain.source_page_extract import (
    extract_full_page_text_raw as _extract_full_page_text,  # noqa: F401
)
from essay_writer.domain.source_page_extract import (
    looks_like_non_page_standalone_digit as _looks_like_non_page_standalone_digit,  # noqa: F401
)
from essay_writer.domain.source_page_extract import (
    parse_page_targets as _parse_page_targets,  # noqa: F401
)
from essay_writer.domain.source_page_extract import (
    standalone_page_token as _standalone_page_token,  # noqa: F401
)

_PATCH_TARGETS: Final[dict[str, tuple[tuple[ModuleType, str], ...]]] = {
    "_evaluate_candidate": ((_relevance_scoring, "evaluate_candidate"),),
    "_extract_full_page_text": (
        (_passage_extract, "extract_full_page_text_raw"),
        (_grounding_index, "extract_full_page_text_raw"),
    ),
    "extract_key_numeric_facts": (
        (_passage_extract, "extract_key_numeric_facts"),
        (_grounding_index, "extract_key_numeric_facts"),
    ),
    "normalize_quote_text": (
        (_grounding_index, "normalize_quote_text"),
        (_claim_graph_audit, "normalize_quote_text"),
    ),
    "tokenize_academic_terms": (
        (_relevance_models, "tokenize_academic_terms"),
        (_relevance_scoring, "tokenize_academic_terms"),
        (_passage_extract, "tokenize_academic_terms"),
        (_grounding_index, "tokenize_academic_terms"),
    ),
}


class _SourceRelevanceModule(ModuleType):
    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, value)
        for target_mod, attr in _PATCH_TARGETS.get(name, ()):
            setattr(target_mod, attr, value)


sys.modules[__name__].__class__ = _SourceRelevanceModule
