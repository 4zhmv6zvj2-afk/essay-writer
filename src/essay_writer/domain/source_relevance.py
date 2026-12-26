"""Pure, zero-I/O public facade for source relevance scoring, passage extraction, and claim grounding.

Re-exports the public API from focused ``essay_writer.domain.*`` modules with zero file I/O,
zero network, and zero sibling-package dependencies.
"""

from __future__ import annotations

from camp_cite.identifiers import canonical_doi as canonical_doi
from essay_writer.domain.claim_graph_audit import (
    audit_claim_graph_evidence as audit_claim_graph_evidence,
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
    normalized_title_key as normalized_title_key,
)
from essay_writer.domain.relevance_models import (
    sanitize_evidence_text as sanitize_evidence_text,
)
from essay_writer.domain.relevance_models import (
    tokenize_academic_terms as tokenize_academic_terms,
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
    extract_full_page_text as extract_full_page_text,
)
