"""Pure, zero-I/O claim-to-source support and rubric examiner-briefing helpers.

Zero file I/O, zero network, zero MCP/engine imports — depends solely on stdlib,
``camp_cite.names``, and ``essay_writer.domain.*``.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any, Final, Literal

from camp_cite.names import is_organisation_name
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    ClaimSupportNote,
    EvidenceCatalog,
    EvidenceRecord,
    GateFinding,
    ManuscriptIR,
    ReviewVerdict,
    SectionIR,
)
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    find_quote_spans,
    format_roman_page,
    is_non_page_locator,
    parse_roman_page,
    strip_citation_markers,
)
from essay_writer.domain.source_relevance import (
    SourceGroundingIndex,
    extract_best_passage,
    extract_full_page_text,
    tokenize_academic_terms,
)

_QUOTE_SPAN_RE: Final[re.Pattern[str]] = re.compile(r'"[^"\n]{2,600}"|“[^”\n]{2,600}”')
_METHOD_CUE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:method\w*|sample|survey|interview\w*|regression|panel|dataset|trial|longitudinal|"
    r"qualitative|quantitative|limitation\w*|cohort|model\w*)\b",
    re.IGNORECASE,
)
_TENSION_CUE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:disagree\w*|contradict\w*|tension|however|whereas|contrast\w*|conversely|"
    r"despite|although|mixed|debate\w*|counter|caveat|limit\w*|oppos\w*|unlike)\b",
    re.IGNORECASE,
)
_PRIORITY_SUPPORT_SIGNALS: Final[frozenset[str]] = frozenset(
    {"number_mismatch", "no_overlap", "weak_overlap", "excerpt_unlocated"}
)
_HIGH_PRIORITY_SUPPORT_SIGNALS: Final[frozenset[str]] = frozenset({"number_mismatch", "no_overlap"})
_LOW_PRIORITY_SUPPORT_SIGNALS: Final[frozenset[str]] = frozenset(
    {"weak_overlap", "excerpt_unlocated"}
)
SemanticAuditFlag = Literal["contradicted", "not_addressed", "overclaims"]
VALID_SEMANTIC_AUDIT_FLAGS: Final[frozenset[str]] = frozenset(
    {"contradicted", "not_addressed", "overclaims"}
)
LEGACY_CLAIM_LABEL_ALIASES: Final[dict[str, str]] = {"extrapolatory": "overclaims"}
SemanticAdvisoryFlag = Literal["secondary_citation_risk", "close_paraphrase_verify"]
VALID_SEMANTIC_ADVISORY_FLAGS: Final[frozenset[str]] = frozenset(
    {"secondary_citation_risk", "close_paraphrase_verify"}
)
_SEMANTIC_ADVISORY_FLAG_ORDER: Final[tuple[str, ...]] = (
    "secondary_citation_risk",
    "close_paraphrase_verify",
)
ADVISORY_FLAG_THRESHOLD: Final[float] = 0.75
PATCHWRITE_MIN_PROSE_WORDS: Final[int] = 12
CLAIM_CHOICE_LABELS: Final[frozenset[str]] = frozenset(
    {"supported", "overclaims", "contradicted", "not_addressed"}
)
ClaimVerdictLabel = Literal["supported", "overclaims", "contradicted", "not_addressed", "uncertain"]
CLAIM_VERDICT_LABELS: Final[frozenset[str]] = frozenset(
    {"supported", "overclaims", "contradicted", "not_addressed", "uncertain"}
)
SemanticAuditStatus = Literal[
    "supported",
    "overclaims",
    "contradicted",
    "not_addressed",
    "uncertain",
    "skipped_cap",
    "skipped_provider_error",
    "skipped_refusal",
    "skipped_no_source_text",
    "skipped_unopted",
]
VALID_SEMANTIC_AUDIT_STATUSES: Final[frozenset[str]] = frozenset(
    {
        "supported",
        "overclaims",
        "contradicted",
        "not_addressed",
        "uncertain",
        "skipped_cap",
        "skipped_provider_error",
        "skipped_refusal",
        "skipped_no_source_text",
        "skipped_unopted",
    }
)


def normalize_claim_verdict_label(raw: object) -> str | None:
    """Normalize a claim verdict label, mapping legacy ``'extrapolatory'`` to ``'overclaims'``."""
    if not isinstance(raw, str):
        return None
    return LEGACY_CLAIM_LABEL_ALIASES.get(raw, raw)


_SKIPPED_STATUS_TO_REASON: Final[dict[str, str]] = {
    "skipped_cap": "cap",
    "skipped_provider_error": "provider_error",
    "skipped_refusal": "refusal",
    "skipped_no_source_text": "no_source_text",
    "skipped_unopted": "unopted",
}
_FRAMING_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[^\W\d_]+(?:[-'][^\W\d_]+)*", re.UNICODE)
INTEGRATED_QUOTE_MIN_FRAMING_WORDS: Final[int] = 5
_AUTHOR_ET_AL_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:,\s*|\s+)et\s+al\.?\Z", re.IGNORECASE
)
_CORP_AUTHOR_WORD_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:organi[sz]ation|association|institute|institution|university|college|department|"
    r"ministry|commission|committee|council|agency|authority|bureau|board|foundation|"
    r"society|federation|cent(?:er|re)|hospital|bank|fund|group|office|services?|administration|"
    r"parliament|government|congress|senate|court|academy|consortium|network|coalition|"
    r"alliance|program(?:me)?|project|trust|union|corporation|corp\.?|inc\.?|ltd\.?|llc|plc|"
    r"gmbh|press|panel|treasury|reserve|nations|statistics|audit|ombudsman|regulator|"
    r"inspectorate|executive|assembly|secretariat|directorate|library|museum|observatory|"
    r"laborator(?:y|ies)|clinic|school|faculty|nhs|who|oecd|unesco|unicef|imf|cdc|fda|"
    r"epa|ipcc|nice|ons|defra|ofcom|ofsted|hmrc)\b",
    re.IGNORECASE,
)
_SURNAME_PREFIX_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "al",
        "bin",
        "binti",
        "da",
        "das",
        "de",
        "del",
        "della",
        "den",
        "der",
        "des",
        "di",
        "do",
        "dos",
        "du",
        "el",
        "la",
        "le",
        "les",
        "los",
        "st",
        "st.",
        "ter",
        "van",
        "von",
        "wa",
    }
)
_CORP_CONNECTOR_TOKENS: Final[frozenset[str]] = frozenset(
    {"of", "for", "the", "and", "&", "on", "in", "at", "by", "to"}
)
_GENERATIONAL_SUFFIX_TOKENS: Final[frozenset[str]] = frozenset(
    {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv", "v"}
)
_IGNORED_AUTHOR_TOKENS: Final[frozenset[str]] = frozenset(
    {"", "unknown", "al", "al.", "et al", "et al."}
)
_SECONDARY_CITATION_CUE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:19|20)\d{2}[a-z]?\b"
    r"|\bet\s++al\.?(?!\w)"
    r"|\[\d{1,3}(?:[ \t]*+[-–—,][ \t]*+\d{1,3})*+\]"
    r"|\brefs?\.?[ \t]*+\d{1,3}\b"
    r"|\b(?:according\s++to|cited\s++in|as\s++cited|quoted\s++in|argued\s++by|"
    r"noted\s++by|reported\s++by|found\s++by|shown\s++by|demonstrated\s++by|"
    r"observed\s++by|reviewed\s++by)\b",
    re.IGNORECASE,
)
_PAGE_PREFIX_CLEAN_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:pp?\.|pages?)\s*", re.IGNORECASE
)
_PAGE_RANGE_PART_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*([0-9]{1,5}|[ivxlc]{1,9})(?:\s*[-–—]\s*([0-9]{1,5}|[ivxlc]{1,9}))?\s*$",
    re.IGNORECASE,
)

# Deterministic anti-score / anti-grade-prediction patterns.
# Legitimate rubric criterion weights (e.g. "Critical evaluation (30%)", "weight 40%",
# "Band: Distinction (75%)") and empirical percentages ("fell 18%") remain cleanly allowed.
_MARK_OUT_OF_100_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\d)(?:100|\d{1,2})\s*(?:/|out\s+of)\s*100\b"
    r"(?!\s+(?:participants?|patients?|respondents?|subjects?|cases?|people|individuals?|"
    r"schools?|firms?|households?|studies|papers?|trials?|doctors?|nurses?|workers?|"
    r"voters?|drivers?|residents?)\b)",
    re.IGNORECASE,
)
_PREDICTED_GRADE_OR_MARK_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:predicted|estimated|expected|projected|likely|provisional|indicative)\s+"
    r"(?:grade|mark|score|classification|band|result)s?\b"
    r"|\b(?:grade|mark|score)\s+prediction\b",
    re.IGNORECASE,
)
_EMPIRICAL_SCORE_MODIFIER_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:depression|anxiety|apgar|likert|credit|test|iq|z|t|f1|brier|propensity|"
    r"risk|pain|symptom|quality|readability|severity|composite|mean|median|average|"
    r"baseline|clinical|cognitive|wellbeing|satisfaction|mood|sleep|stress|mobility|"
    r"tumou?r|cancer|histologic(?:al)?|pathologic(?:al)?)\s*+[- ]?\s*+$",
    re.IGNORECASE,
)
_NUMERIC_SCORE_OR_MARK_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:(?:overall|final|total|essay|draft|estimated|predicted)\s+)?(?:score|mark)\s*"
    r"(?::|is|of|=|at|around|about)\s*(?:\d{1,3}(?:\.\d+)?\s*(?:/\s*\d{1,3}|%|out\s+of\s+\d{1,3})?)(?!\w)"
    r"|\b(?:score|mark)\s*:\s*\d{1,3}(?:\.\d+)?(?!\w)",
    re.IGNORECASE,
)
_GRADE_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:overall\s+|final\s+|estimated\s+|predicted\s+)?grade\s*(?::|is|of|=)\s*"
    r"(?:first(?:\s*+-?\s*+class)?|2:1|2:2|upper\s+second|lower\s+second|third(?:\s*+-?\s*+class)?|"
    r"distinction|merit|pass|fail|(?-i:[A-F][+-]?)|\d{1,3}\s*(?:%|/\s*100)?)(?!\w)",
    re.IGNORECASE,
)
_WOULD_SCORE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:would\s+(?:score|earn|receive|get)|earns?|scores?|deserves?)(?:\s+an?)?\s+"
    r"(?:\d{1,3}\s*(?:%|/\s*\d{1,3}|out\s+of\s+\d{1,3})|first(?:\s*+-?\s*+class)?|2:1|2:2|"
    r"upper\s+second|lower\s+second|distinction|merit|(?-i:[A-F][+-]?))(?!\w)",
    re.IGNORECASE,
)
_DEGREE_CLASS_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:2:1|2:2)\b", re.IGNORECASE)
_DEGREE_AFTER_CONTEXT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:grade|class|mark|score|essay|draft|level|band)\b",
    re.IGNORECASE,
)
_DEGREE_BEFORE_CONTEXT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:grade|class|mark|score)\b",
    re.IGNORECASE,
)


def _has_standalone_degree_class(text: str) -> bool:
    """Linear-time per-line check matching standalone UK degree class predictions."""
    for line in text.splitlines():
        first_deg = _DEGREE_CLASS_TOKEN_RE.search(line)
        if first_deg is None:
            continue
        if _DEGREE_AFTER_CONTEXT_RE.search(line, first_deg.end()) is not None:
            return True
        first_ctx = _DEGREE_BEFORE_CONTEXT_RE.search(line)
        if first_ctx is not None:
            last_deg = first_deg
            for match in _DEGREE_CLASS_TOKEN_RE.finditer(line, first_deg.end()):
                last_deg = match
            if first_ctx.end() <= last_deg.start():
                return True
    return False


def _extract_author_display_surname(raw_author: str) -> str:
    cleaned = " ".join(raw_author.split()).strip()
    if not cleaned:
        return ""
    cleaned = _AUTHOR_ET_AL_TAIL_RE.sub("", cleaned).strip().rstrip(",").strip()
    if not cleaned:
        return ""
    if is_organisation_name(cleaned):
        return cleaned
    if "," in cleaned:
        return cleaned.split(",", 1)[0].strip() or cleaned
    if _is_corporate_author(cleaned):
        return cleaned
    tokens = cleaned.split()
    while len(tokens) > 1 and tokens[-1].casefold() in _GENERATIONAL_SUFFIX_TOKENS:
        tokens.pop()
    if len(tokens) >= 3:
        prefix_start = len(tokens) - 1
        while prefix_start > 1 and tokens[prefix_start - 1].casefold() in _SURNAME_PREFIX_TOKENS:
            prefix_start -= 1
        return " ".join(tokens[prefix_start:])
    return tokens[-1]


def _surname(author: str) -> str:
    return _extract_author_display_surname(author) or "Unknown"


def _is_corporate_author(cleaned: str) -> bool:
    tokens = cleaned.split()
    if not tokens:
        return False
    letters = [ch for ch in cleaned if ch.isalpha()]
    if len(letters) >= 2 and all(ch.isupper() for ch in letters):
        return True
    if _CORP_AUTHOR_WORD_RE.search(cleaned) is not None:
        return True
    if len(tokens) >= 3 and any(tok in _CORP_CONNECTOR_TOKENS for tok in tokens[1:-1]):
        return True
    return False


def extract_source_author_surnames(
    authors: Sequence[str],
    *,
    max_names: int = 6,
) -> tuple[str, ...]:
    """Extract deduplicated author surnames or intact corporate/organization names.

    Handles trailing ``et al.``, preserves corporate/organization names unsplit rather than
    returning ``"Organization"``, and skips empty, ``"Unknown"``, or ``"al."`` tokens.
    """
    if max_names <= 0 or not authors or isinstance(authors, (str, bytes)):
        return ()
    out: list[str] = []
    seen_folded: set[str] = set()
    for raw in authors:
        raw_author: object = raw
        if not isinstance(raw_author, str):
            continue
        cleaned = " ".join(raw_author.split()).strip()
        if not cleaned:
            continue
        cleaned = _AUTHOR_ET_AL_TAIL_RE.sub("", cleaned).strip().rstrip(",").strip()
        if not cleaned or cleaned.casefold() in _IGNORED_AUTHOR_TOKENS:
            continue
        candidate = _extract_author_display_surname(cleaned).strip().rstrip(",").strip()
        folded = candidate.casefold()
        if not candidate or folded in _IGNORED_AUTHOR_TOKENS or folded in seen_folded:
            continue
        seen_folded.add(folded)
        out.append(candidate)
        if len(out) >= max_names:
            break
    return tuple(out)


def passage_has_secondary_citation_cue(passage_text: str) -> bool:
    """Return True when ``passage_text`` contains an inline secondary-citation cue."""
    if not isinstance(passage_text, str) or not passage_text:
        return False
    return _SECONDARY_CITATION_CUE_RE.search(passage_text) is not None


def _strip_double_quoted_spans(text: str) -> str:
    spans = find_quote_spans(text, include_delimiters=True)
    if not spans:
        return text
    parts: list[str] = []
    cursor = 0
    for start, end in spans:
        if start > cursor:
            parts.append(text[cursor:start])
        cursor = max(cursor, end)
    if cursor < len(text):
        parts.append(text[cursor:])
    return " ".join(parts)


def short_citation_for_record(record: EvidenceRecord | None, source_id: str) -> str:
    """Return a concise student-facing citation label such as ``Smith (2023)``."""
    if record is None:
        return f"@{source_id}"
    year = record.year.strip() or "n.d."
    authors = [a.strip() for a in record.authors if a.strip()]
    if not authors:
        title = record.title.strip()
        return f"{title[:40]} ({year})" if title else f"@{source_id}"
    if len(authors) == 1:
        who = _surname(authors[0])
    elif len(authors) == 2:
        who = f"{_surname(authors[0])} & {_surname(authors[1])}"
    else:
        who = f"{_surname(authors[0])} et al."
    return f"{who} ({year})"


def _content_tokens(text: str) -> set[str]:
    return set(tokenize_academic_terms(strip_citation_markers(text)))


def _extract_page_block(source_text: str, page: str) -> str | None:
    """Locate the opened text segment for a cited printed page number (up to 12,000 chars)."""
    raw = extract_full_page_text(source_text, page, max_page_chars=12_000)
    if raw is None:
        return None
    joined = " ".join(raw.split()).strip()
    return joined or None


def _extract_keyword_block(source_text: str, sentence_text: str) -> str | None:
    """Pick the highest keyword-overlapping window from ``source_text`` for ``sentence_text``."""
    cleaned = strip_citation_markers(sentence_text)
    if not tokenize_academic_terms(cleaned):
        return None
    passage = extract_best_passage(source_text, cleaned, page=None, max_chars=600)
    if not passage.matched_terms or not passage.text:
        return None
    return passage.text


def _has_direct_quote(sentence_text: str, origin: str) -> bool:
    if origin == "quote":
        return True
    return bool(_QUOTE_SPAN_RE.search(strip_citation_markers(sentence_text)))


def _methodology_notes_for(record: EvidenceRecord | None) -> list[str]:
    if record is None:
        return []
    explicit = getattr(record, "methodology_notes", ())
    if isinstance(explicit, Sequence) and not isinstance(explicit, (str, bytes)):
        out = [str(item).strip() for item in explicit if str(item).strip()]
        if out:
            return out
    return [f for f in record.key_findings if _METHOD_CUE_RE.search(f)][:3]


def extract_source_disagreements(
    evidence: EvidenceCatalog | None,
    claim_graph: ClaimGraph | None,
) -> list[dict[str, Any]]:
    """Build concise plain-English disagreement spotlights for Stop 1 (before plan approval)."""
    if claim_graph is None or not claim_graph.nodes:
        return []

    def _cite(sid: str) -> str:
        rec = evidence.get(sid) if evidence is not None else None
        return short_citation_for_record(rec, sid)

    argument_sids_by_section: dict[str, list[str]] = {}
    all_argument_sids: list[str] = []
    for node in claim_graph.nodes:
        if node.rhetorical_move in {"argument", "case_analysis", "synthesis"}:
            bucket = argument_sids_by_section.setdefault(node.section_id, [])
            for ref in node.evidence_refs:
                if ref.source_id not in bucket:
                    bucket.append(ref.source_id)
                if ref.source_id not in all_argument_sids:
                    all_argument_sids.append(ref.source_id)

    disagreements: list[dict[str, Any]] = []
    seen_keys: set[tuple[str | None, tuple[str, ...]]] = set()

    def _add_tension(
        *,
        node: ClaimNode,
        sids: Sequence[str],
        kind: str,
    ) -> None:
        unique_sids = tuple(dict.fromkeys(sids))
        if not unique_sids:
            return
        dedup_key = (node.section_id, tuple(sorted(unique_sids)))
        if dedup_key in seen_keys:
            return
        seen_keys.add(dedup_key)
        cites = [_cite(sid) for sid in unique_sids]
        claim_brief = node.claim_text.strip().rstrip(".")
        if len(claim_brief) > 120:
            claim_brief = claim_brief[:117].rstrip() + "..."
        if len(cites) >= 2:
            pair_label = f"{cites[0]} and {cites[1]}" if len(cites) == 2 else ", ".join(cites)
            summary = (
                f"{pair_label} pull in different directions on '{claim_brief}' — "
                f"Section {node.section_id} needs to weigh both and take a clear side."
            )
            prompt = (
                f"In Section {node.section_id}, which side should your essay back between "
                f"{pair_label}?"
            )
        else:
            summary = (
                f"{cites[0]} raises a counterweight ('{claim_brief}') — "
                f"Section {node.section_id} needs to weigh it directly against your main claim."
            )
            prompt = (
                f"How should Section {node.section_id} weigh {cites[0]} against your main thesis?"
            )
        disagreements.append(
            {
                "kind": kind,
                "section_id": node.section_id,
                "claim_id": node.claim_id,
                "source_ids": list(unique_sids),
                "citations": cites,
                "summary": summary,
                "prompt": prompt,
            }
        )

    # 1. Explicit counter_evidence and method_critique nodes.
    for node in claim_graph.nodes:
        if node.rhetorical_move not in {"counter_evidence", "method_critique"}:
            continue
        node_sids = [ref.source_id for ref in node.evidence_refs]
        contrasting = [
            sid for sid in argument_sids_by_section.get(node.section_id, ()) if sid not in node_sids
        ]
        if not contrasting:
            contrasting = [sid for sid in all_argument_sids if sid not in node_sids]
        involved = [*contrasting[:1], *node_sids[:2]] if contrasting else node_sids[:2]
        _add_tension(node=node, sids=involved, kind="counter_evidence")

    # 2. Multi-source tension / synthesis nodes comparing 2+ opened papers.
    for node in claim_graph.nodes:
        node_sids = list(dict.fromkeys(ref.source_id for ref in node.evidence_refs))
        if len(node_sids) < 2:
            continue
        if node.rhetorical_move == "synthesis" or _TENSION_CUE_RE.search(node.claim_text):
            _add_tension(node=node, sids=node_sids[:3], kind="multi_source_tension")

    return disagreements


def extract_claim_audit_items(
    manuscript: ManuscriptIR,
    evidence: EvidenceCatalog | None,
    source_texts_by_id: Mapping[str, str] | None = None,
    *,
    max_excerpt_chars: int = 600,
) -> list[dict[str, Any]]:
    """Pair every cited sentence (``@S#``) with bounded opened-paper excerpts for review."""
    if max_excerpt_chars <= 0:
        raise ValueError("max_excerpt_chars must be positive")
    grounding_index = SourceGroundingIndex(source_texts_by_id)
    items: list[dict[str, Any]] = []

    for section in manuscript.sections:
        for para in section.paragraphs:
            for unit in para:
                anchors = unit.locked_citations or extract_citation_anchors(unit.text)
                if not anchors:
                    continue

                has_quote = _has_direct_quote(unit.text, unit.origin)
                citations_payload: list[dict[str, Any]] = []
                for anchor, grounding in grounding_index.ground_sentence_anchors(
                    unit.text,
                    anchors,
                    include_excerpt=True,
                    max_excerpt_chars=max_excerpt_chars,
                ):
                    rec = evidence.get(anchor.source_id) if evidence is not None else None
                    citations_payload.append(
                        {
                            "source_id": anchor.source_id,
                            "page": anchor.page,
                            "short_citation": short_citation_for_record(rec, anchor.source_id),
                            "title": rec.title if rec is not None else "",
                            "printed_pages": list(rec.printed_pages) if rec is not None else [],
                            "key_findings": list(rec.key_findings) if rec is not None else [],
                            "methodology_notes": _methodology_notes_for(rec),
                            "verified_quotes": list(rec.quotes) if rec is not None else [],
                            "opened_excerpt": grounding.excerpt,
                            "excerpt_match_mode": grounding.match_mode,
                            "support_signal": grounding.support_signal,
                            "numeric_mismatches": list(grounding.numeric_mismatches),
                            "untrusted": True,
                        }
                    )

                items.append(
                    {
                        "section_id": section.section_id,
                        "section_heading": section.heading,
                        "sentence_id": unit.sentence_id,
                        "sentence_text": unit.text,
                        "has_direct_quote": has_quote,
                        "untrusted": True,
                        "citations": citations_payload,
                    }
                )

    return items


def priority_audit_sentence_ids(audit_items: Sequence[Mapping[str, Any]]) -> list[str]:
    """Return distinct ``sentence_id``s (in manuscript order) with non-grounded support signals."""
    flagged: list[str] = []
    seen: set[str] = set()
    for item in audit_items:
        sid = item.get("sentence_id")
        if not isinstance(sid, str) or not sid or sid in seen:
            continue
        citations = item.get("citations")
        if not isinstance(citations, Sequence) or isinstance(citations, (str, bytes)):
            continue
        if any(
            isinstance(c, Mapping) and c.get("support_signal") in _PRIORITY_SUPPORT_SIGNALS
            for c in citations
        ):
            seen.add(sid)
            flagged.append(sid)
    return flagged


def expand_bounded_page_tokens(page: str | None, *, max_pages: int = 3) -> tuple[str, ...]:
    """Parse a page citation or range (e.g. ``pp. 12-15``) into bounded leading page tokens."""
    if not isinstance(page, str) or not page.strip() or max_pages <= 0:
        return ()
    raw = page.strip()
    if is_non_page_locator(raw):
        return ()
    cleaned = _PAGE_PREFIX_CLEAN_RE.sub("", raw).strip()
    if not cleaned:
        return ()
    tokens: list[str] = []
    seen: set[str] = set()

    def _add(tok: str | None) -> None:
        if isinstance(tok, str) and tok and tok not in seen and len(tokens) < max_pages:
            seen.add(tok)
            tokens.append(tok)

    for segment in re.split(r"[,;]+", cleaned):
        if len(tokens) >= max_pages:
            break
        part = _PAGE_PREFIX_CLEAN_RE.sub("", segment).strip()
        if not part:
            continue
        match = _PAGE_RANGE_PART_RE.fullmatch(part)
        if match is None:
            continue
        start_tok = match.group(1)
        end_tok = match.group(2)
        if start_tok.isdigit():
            start_num = int(start_tok)
            if end_tok and end_tok.isdigit():
                end_num = int(end_tok)
                if end_num < start_num:
                    _add(str(start_num))
                else:
                    stop = min(end_num, start_num + max_pages - 1)
                    for num in range(start_num, stop + 1):
                        _add(str(num))
            else:
                _add(str(start_num))
        else:
            start_rom = parse_roman_page(start_tok)
            if start_rom is None:
                continue
            if end_tok and not end_tok.isdigit():
                end_rom = parse_roman_page(end_tok)
                if end_rom is None or end_rom < start_rom:
                    _add(format_roman_page(start_rom))
                else:
                    stop = min(end_rom, start_rom + max_pages - 1)
                    for num in range(start_rom, stop + 1):
                        _add(format_roman_page(num))
            else:
                _add(format_roman_page(start_rom))
    return tuple(tokens)


def is_standalone_quote_sentence(sentence_text: str, origin: str) -> bool:
    """True when ``origin == 'quote'`` has <= 4 non-quote framing words (skip standalone quotes).

    Integrated quotes with > 4 framing words (e.g. interpretive framing around a quoted phrase)
    return ``False`` so they are audited by claim grounding.
    """
    if origin != "quote":
        return False
    cleaned = strip_citation_markers(sentence_text)
    if not cleaned:
        return True
    if not find_quote_spans(cleaned, include_delimiters=True):
        return True
    framing_text = _strip_double_quoted_spans(cleaned)
    framing_words = _FRAMING_WORD_RE.findall(framing_text)
    return len(framing_words) < INTEGRATED_QUOTE_MIN_FRAMING_WORDS


def is_patchwrite_eligible(
    sentence_text: str,
    origin: str,
    *,
    has_passage_text: bool,
) -> bool:
    """True when a cited non-standalone-quote sentence has >= 12 non-quoted prose words and passage text."""
    if not has_passage_text or is_standalone_quote_sentence(sentence_text, origin):
        return False
    cleaned = strip_citation_markers(sentence_text)
    if not cleaned:
        return False
    prose_only = _strip_double_quoted_spans(cleaned)
    return len(_FRAMING_WORD_RE.findall(prose_only)) >= PATCHWRITE_MIN_PROSE_WORDS


def select_ranked_page_tokens(
    tokens: Sequence[str],
    *,
    claim_text: str,
    page_text_lookup: Callable[[str], str | None],
    max_pages: int = 3,
) -> list[str]:
    """Select up to ``max_pages`` tokens; when ``len(tokens) > max_pages``, rank by lexical overlap."""
    if max_pages <= 0 or not tokens:
        return []
    deduped = list(dict.fromkeys(tokens))
    if len(deduped) <= max_pages:
        return deduped
    claim_terms = set(tokenize_academic_terms(strip_citation_markers(claim_text)))
    scored: list[tuple[int, int, str]] = []
    for order_idx, tok in enumerate(deduped):
        page_txt = page_text_lookup(tok)
        overlap = (
            len(claim_terms & set(tokenize_academic_terms(page_txt)))
            if (claim_terms and isinstance(page_txt, str) and page_txt.strip())
            else 0
        )
        scored.append((-overlap, order_idx, tok))
    scored.sort()
    top = scored[:max_pages]
    top.sort(key=lambda item: item[1])
    return [tok for _neg_ov, _idx, tok in top]


def _valid_unit_probability(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    val = float(raw)
    if not math.isfinite(val) or val < 0.0 or val > 1.0:
        return None
    return val


def reduce_claim_grounding_answer(
    choice_answer: Any,
    reversal_answer: Any,
) -> ClaimVerdictLabel | None:
    """Fuse 4-way (or legacy 3-way) choice distribution + reversal ``noul`` into one qualitative label.

    Discards all floats immediately; normalises legacy ``'extrapolatory'`` to ``'overclaims'``;
    returns ``None`` only when ``choice_answer`` is missing or outside ``CLAIM_CHOICE_LABELS``.
    """
    if choice_answer is None:
        return None
    norm_choice = normalize_claim_verdict_label(getattr(choice_answer, "choice", None))
    if norm_choice is None or norm_choice not in CLAIM_CHOICE_LABELS:
        return None

    raw_rev = getattr(reversal_answer, "probability", None) if reversal_answer is not None else None
    p_rev = _valid_unit_probability(raw_rev)
    if p_rev is None:
        p_rev = 0.0

    raw_probs = getattr(choice_answer, "probabilities", None)
    parsed_probs: dict[str, float] | None = None
    if isinstance(raw_probs, Mapping) and raw_probs:
        candidate_probs: dict[str, float] = {}
        valid_dist = True
        for k, v in raw_probs.items():
            canon_k = normalize_claim_verdict_label(k)
            if canon_k is None or canon_k not in CLAIM_CHOICE_LABELS or canon_k in candidate_probs:
                valid_dist = False
                break
            prob_val = _valid_unit_probability(v)
            if prob_val is None:
                valid_dist = False
                break
            candidate_probs[canon_k] = prob_val
        if valid_dist and abs(sum(candidate_probs.values()) - 1.0) <= 0.02:
            parsed_probs = candidate_probs

    if parsed_probs is not None:
        p_con = parsed_probs.get("contradicted", 0.0)
        p_ovr = parsed_probs.get("overclaims", 0.0)
        p_na = parsed_probs.get("not_addressed", 0.0)
        p_sup = parsed_probs.get("supported", 0.0)
        if p_rev >= 0.70 or (p_con >= 0.55 and p_rev >= 0.35) or p_con >= 0.70:
            return "contradicted"
        if p_con < 0.40 and p_rev < 0.50:
            others: tuple[tuple[ClaimVerdictLabel, float], ...] = (
                ("overclaims", p_ovr),
                ("not_addressed", p_na),
                ("supported", p_sup),
            )
            best_lbl, best_p = max(others, key=lambda item: item[1])
            if (
                best_p >= 0.45
                and best_p > p_con
                and all(best_p > other_p for other_lbl, other_p in others if other_lbl != best_lbl)
            ):
                return best_lbl
        return "uncertain"

    if p_rev >= 0.70:
        return "contradicted"
    return "uncertain"


def reduce_claim_advisory_flags(
    secondary_answer: Any = None,
    patchwrite_answer: Any = None,
) -> tuple[str, ...]:
    """Reduce optional piggyback ``noul`` answers into canonical qualitative advisory flags.

    Accepts generic answer objects via ``getattr(..., 'probability', None)`` (zero ``research``
    imports). Discards all floats immediately; missing, refused, or invalid answers degrade
    cleanly to an empty tuple.
    """
    triggered: list[str] = []
    if secondary_answer is not None:
        p_sec = _valid_unit_probability(getattr(secondary_answer, "probability", None))
        if p_sec is not None and p_sec >= ADVISORY_FLAG_THRESHOLD:
            triggered.append("secondary_citation_risk")
    if patchwrite_answer is not None:
        p_pw = _valid_unit_probability(getattr(patchwrite_answer, "probability", None))
        if p_pw is not None and p_pw >= ADVISORY_FLAG_THRESHOLD:
            triggered.append("close_paraphrase_verify")
    return tuple(triggered)


def _canonical_advisory_flags(raw: object) -> list[str]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return []
    present = {
        item for item in raw if isinstance(item, str) and item in VALID_SEMANTIC_ADVISORY_FLAGS
    }
    if not present:
        return []
    return [flag for flag in _SEMANTIC_ADVISORY_FLAG_ORDER if flag in present]


def build_semantic_audit_coverage(
    semantic_statuses: Mapping[str, str],
    *,
    eligible_sentence_ids: Collection[str],
) -> dict[str, Any]:
    """Build zero-float integer coverage summary; omits ``skipped_by_reason`` when fully audited."""
    eligible = len(eligible_sentence_ids)
    audited = 0
    skipped_counts: dict[str, int] = {}
    for sid in eligible_sentence_ids:
        raw_status = semantic_statuses.get(sid, "skipped_unopted")
        status = normalize_claim_verdict_label(raw_status) or "skipped_unopted"
        if status in CLAIM_VERDICT_LABELS:
            audited += 1
        else:
            reason = _SKIPPED_STATUS_TO_REASON.get(status, "unopted")
            skipped_counts[reason] = skipped_counts.get(reason, 0) + 1
    if audited == eligible:
        return {"audited": audited, "eligible": eligible}
    return {
        "audited": audited,
        "eligible": eligible,
        "skipped_by_reason": {k: v for k, v in sorted(skipped_counts.items()) if v > 0},
    }


def attach_semantic_audit_flags(
    audit_items: Sequence[Mapping[str, Any]],
    semantic_flags: Mapping[str, str] | None,
    semantic_statuses: Mapping[str, str] | None = None,
    semantic_advisory_flags: Mapping[str, Sequence[str]] | None = None,
) -> list[dict[str, Any]]:
    """Attach qualitative-only ``semantic_audit_flag``, ``semantic_audit_status``, and ``semantic_advisory_flags``."""
    out: list[dict[str, Any]] = []
    for item in audit_items:
        copied = dict(item)
        sid = copied.get("sentence_id")
        norm_flag = normalize_claim_verdict_label(
            semantic_flags.get(sid) if (isinstance(sid, str) and semantic_flags) else None
        )
        flag: str | None = norm_flag if (norm_flag in VALID_SEMANTIC_AUDIT_FLAGS) else None
        norm_status = normalize_claim_verdict_label(
            semantic_statuses.get(sid) if (isinstance(sid, str) and semantic_statuses) else None
        )
        if norm_status is not None and norm_status in VALID_SEMANTIC_AUDIT_STATUSES:
            status: str = norm_status
        elif norm_flag is not None and norm_flag in CLAIM_VERDICT_LABELS:
            status = norm_flag
        else:
            status = "skipped_unopted"
        raw_advisory = (
            semantic_advisory_flags.get(sid)
            if (isinstance(sid, str) and semantic_advisory_flags and sid in semantic_advisory_flags)
            else item.get("semantic_advisory_flags")
        )
        copied["semantic_audit_flag"] = flag
        copied["semantic_audit_status"] = status
        copied["semantic_advisory_flags"] = _canonical_advisory_flags(raw_advisory)
        out.append(copied)
    return out


def merge_priority_audit_sentence_ids(
    audit_items: Sequence[Mapping[str, Any]],
    semantic_flags: Mapping[str, str] | None = None,
    semantic_advisory_flags: Mapping[str, Sequence[str]] | None = None,
) -> list[str]:
    """Merge semantic grounding & advisory flags with deterministic support signals in tiered manuscript order.

    Order:
    - Tier 0: semantic ``contradicted``
    - Tier 1: semantic ``not_addressed`` or deterministic ``number_mismatch`` / ``no_overlap``
    - Tier 2: semantic ``overclaims`` (or legacy ``extrapolatory``) or ``secondary_citation_risk``
    - Tier 3: ``close_paraphrase_verify`` or deterministic ``excerpt_unlocated`` first,
      followed by deterministic ``weak_overlap``.
    Deduplicated and restricted strictly to sentence IDs present in ``audit_items``.
    """
    tier0: list[str] = []
    tier1: list[str] = []
    tier2: list[str] = []
    tier3_primary: list[str] = []
    tier3_weak: list[str] = []
    seen_ids: set[str] = set()

    for item in audit_items:
        sid = item.get("sentence_id")
        if not isinstance(sid, str) or not sid or sid in seen_ids:
            continue
        seen_ids.add(sid)

        raw_flag: object = (
            semantic_flags.get(sid)
            if (semantic_flags and sid in semantic_flags)
            else item.get("semantic_audit_flag")
        )
        norm_flag = normalize_claim_verdict_label(raw_flag)
        sem_flag = norm_flag if (norm_flag in VALID_SEMANTIC_AUDIT_FLAGS) else None
        raw_advisory: object = (
            semantic_advisory_flags.get(sid)
            if (semantic_advisory_flags and sid in semantic_advisory_flags)
            else item.get("semantic_advisory_flags")
        )
        advisory_set = set(_canonical_advisory_flags(raw_advisory))

        citations = item.get("citations")
        signals: set[str] = set()
        if isinstance(citations, Sequence) and not isinstance(citations, (str, bytes)):
            for c in citations:
                if isinstance(c, Mapping):
                    sig = c.get("support_signal")
                    if isinstance(sig, str):
                        signals.add(sig)

        if sem_flag == "contradicted":
            tier0.append(sid)
        elif sem_flag == "not_addressed" or (signals & _HIGH_PRIORITY_SUPPORT_SIGNALS):
            tier1.append(sid)
        elif sem_flag == "overclaims" or "secondary_citation_risk" in advisory_set:
            tier2.append(sid)
        elif "close_paraphrase_verify" in advisory_set or "excerpt_unlocated" in signals:
            tier3_primary.append(sid)
        elif "weak_overlap" in signals:
            tier3_weak.append(sid)

    return [*tier0, *tier1, *tier2, *tier3_primary, *tier3_weak]


PLAN_AUDIT_SKIPPED_MOVES: Final[frozenset[str]] = frozenset({"counter_evidence", "method_critique"})
_PAGE_PREFIX_PRESENT_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:pp?\.|pages?|sec\.|s\.|para\.|ch\.|fig\.|table)\b",
    re.IGNORECASE,
)


def plan_verdict_key(claim_id: str, source_id: str) -> str:
    """Return canonical ``claim_id::source_id`` verdict key for a Stop 1 audit pair."""
    return f"{claim_id}::{source_id}"


def parse_plan_verdict_key(key: str) -> tuple[str, str] | None:
    """Parse canonical ``claim_id::source_id`` verdict key back into ``(claim_id, source_id)``."""
    if not isinstance(key, str) or "::" not in key:
        return None
    claim_id, source_id = key.rsplit("::", 1)
    if not claim_id or not source_id:
        return None
    return claim_id, source_id


def _format_plan_page_label(page: str | None) -> str:
    if not isinstance(page, str):
        return ""
    cleaned = " ".join(page.split()).strip()
    if not cleaned:
        return ""
    if _PAGE_PREFIX_PRESENT_RE.match(cleaned):
        return cleaned
    return f"p. {cleaned}"


def build_semantic_plan_warnings(
    graph: ClaimGraph,
    semantic_verdicts: Mapping[str, str] | None,
    evidence: EvidenceCatalog | None = None,
) -> tuple[GateFinding, ...]:
    """Build advisory Stop 1 ``GateFinding``s for high-confidence per-(claim, source) contradictions."""
    if not semantic_verdicts or not graph.nodes:
        return ()

    findings: list[GateFinding] = []
    seen_pairs: set[tuple[str, str]] = set()
    for node in graph.nodes:
        if node.rhetorical_move in PLAN_AUDIT_SKIPPED_MOVES:
            continue
        claim_preview = " ".join(node.claim_text.split()).strip()
        if len(claim_preview) > 140:
            claim_preview = claim_preview[:137].rstrip() + "..."
        for ref in node.evidence_refs:
            pair = (node.claim_id, ref.source_id)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            verdict = semantic_verdicts.get(plan_verdict_key(node.claim_id, ref.source_id))
            if verdict != "contradicts_claim":
                continue
            cite_label = short_citation_for_record(
                evidence.get(ref.source_id) if evidence is not None else None,
                ref.source_id,
            )
            page_label = _format_plan_page_label(ref.page)
            source_pointer = (
                f"@{ref.source_id} ({cite_label}, {page_label})"
                if page_label
                else f"@{ref.source_id} ({cite_label})"
            )
            remediation_target = (
                f"@{ref.source_id} ({page_label})" if page_label else f"@{ref.source_id}"
            )
            findings.append(
                GateFinding(
                    code="plan-evidence-semantic-contradicts",
                    severity="advisory",
                    gate_group="claim_graph",
                    section_id=node.section_id,
                    message=(
                        f"Section {node.section_id}, claim {node.claim_id} ('{claim_preview}') "
                        f"may directly contradict {source_pointer}."
                    ),
                    excerpt=node.claim_text[:180],
                    remediation=(
                        f"Open {remediation_target} before drafting and explain the conflict to "
                        "the student; adjust the planned claim, frame it as counter-evidence, "
                        "or cite a paper that supports it."
                    ),
                )
            )
    return tuple(findings)


def find_unanchored_citations(
    section: SectionIR,
    evidence: EvidenceCatalog | None,
) -> list[dict[str, Any]]:
    """Return non-blocking notes for paraphrased citations that omit a page anchor."""
    notes: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for para in section.paragraphs:
        for unit in para:
            if _has_direct_quote(unit.text, unit.origin):
                continue
            anchors = unit.locked_citations or extract_citation_anchors(unit.text)
            for anchor in anchors:
                if anchor.page and anchor.page.strip():
                    continue
                dedup = (unit.sentence_id, anchor.source_id)
                if dedup in seen:
                    continue
                seen.add(dedup)
                rec = evidence.get(anchor.source_id) if evidence is not None else None
                short_cite = short_citation_for_record(rec, anchor.source_id)
                avail_pages = list(rec.printed_pages) if rec is not None else []
                if rec is not None and not avail_pages:
                    continue
                sample_page = avail_pages[0] if avail_pages else "1"
                page_hint = (
                    f"from pp. {', '.join(avail_pages[:4])} (for example [@{anchor.source_id}, p. {sample_page}])"
                    if avail_pages
                    else f"(for example [@{anchor.source_id}, p. {sample_page}])"
                )
                notes.append(
                    {
                        "section_id": section.section_id,
                        "sentence_id": unit.sentence_id,
                        "source_id": anchor.source_id,
                        "short_citation": short_cite,
                        "available_pages": avail_pages,
                        "message": (
                            f"Sentence {unit.sentence_id} cites @{anchor.source_id} ({short_cite}) "
                            f"without a page number — add a page anchor {page_hint} while drafting "
                            "so the idea stays tied to a real page."
                        ),
                    }
                )
    return notes


def _has_non_empirical_match(pattern: re.Pattern[str], text: str) -> bool:
    for m in pattern.finditer(text):
        prefix = text[max(0, m.start() - 32) : m.start()]
        if _EMPIRICAL_SCORE_MODIFIER_RE.search(prefix) is not None:
            continue
        return True
    return False


def contains_numeric_grade_prediction(text: str) -> bool:
    """Return True if ``text`` contains marks out of 100, predicted grades, or numeric score labels.

    Cleanly allows legitimate rubric criterion weight labels (such as
    ``Critical evaluation (30%)``, ``weight 40%``, or ``Band: Distinction (75%)``)
    and empirical percentages or clinical/survey scores in academic prose.
    """
    if not isinstance(text, str) or not text.strip():
        return False
    return bool(
        _MARK_OUT_OF_100_RE.search(text)
        or _PREDICTED_GRADE_OR_MARK_RE.search(text)
        or _has_non_empirical_match(_NUMERIC_SCORE_OR_MARK_LABEL_RE, text)
        or _has_non_empirical_match(_GRADE_LABEL_RE, text)
        or _WOULD_SCORE_RE.search(text)
        or _has_standalone_degree_class(text)
    )


def format_claim_support_note(
    note: ClaimSupportNote,
    *,
    short_citation: str | None = None,
) -> str:
    """Format one ``ClaimSupportNote`` into a concise plain-English student sentence."""
    cite = (
        short_citation.strip()
        if isinstance(short_citation, str) and short_citation.strip()
        else f"@{note.source_id}"
    )
    essay_claim = note.essay_claim.strip().rstrip(".")
    source_says = note.source_says.strip().rstrip(".")
    fix = (
        note.suggested_fix.strip().rstrip(".")
        if note.suggested_fix.strip()
        else "change the sentence or cite a different paper"
    )
    return (
        f"Section {note.section_id} ({cite}): This sentence says {essay_claim}, "
        f"but the opened paper says {source_says} — {fix}."
    )


def format_claim_support_notes_payload(
    notes: Sequence[ClaimSupportNote],
    evidence: EvidenceCatalog | None = None,
) -> list[dict[str, Any]]:
    """Serialize ``ClaimSupportNote`` objects with short citations and plain-English lines."""
    out: list[dict[str, Any]] = []
    for note in notes:
        rec = evidence.get(note.source_id) if evidence is not None else None
        short_cite = short_citation_for_record(rec, note.source_id)
        item = note.to_dict()
        item["short_citation"] = short_cite
        item["plain_english"] = format_claim_support_note(note, short_citation=short_cite)
        out.append(item)
    return out


def format_two_line_verification_note(
    gate_report: Any,
    verdict: ReviewVerdict | None,
    evidence: EvidenceCatalog | None = None,
) -> dict[str, Any]:
    """Return an honest two-line split separating mechanical file checks from claim checks."""
    blockers = tuple(getattr(gate_report, "blockers", ()) or ())
    gate_passed = bool(getattr(gate_report, "passed", False))
    citation_blockers = [b for b in blockers if getattr(b, "gate_group", None) == "citation"]

    if gate_passed:
        file_line = (
            "File check: opened PDFs, real page numbers, and word-for-word direct quotes "
            "all check out."
        )
    elif citation_blockers:
        first_msg = str(getattr(citation_blockers[0], "message", "citation check failed")).strip()
        noun = "check" if len(citation_blockers) == 1 else "checks"
        file_line = (
            f"File check: {len(citation_blockers)} source or citation {noun} still need fixing "
            f"({first_msg})."
        )
    else:
        first_msg = (
            str(getattr(blockers[0], "message", "assignment check failed")).strip()
            if blockers
            else "assignment check failed"
        )
        noun = "check" if len(blockers) == 1 else "checks"
        file_line = (
            "File check: opened PDFs, real page numbers, and direct quotes check out, "
            f"but {len(blockers)} assignment {noun} still need fixing ({first_msg})."
        )

    blocker_notes = (
        tuple(n for n in verdict.claim_support_notes if n.severity == "blocker")
        if verdict is not None
        else ()
    )
    advisory_notes = (
        tuple(n for n in verdict.claim_support_notes if n.severity == "advisory")
        if verdict is not None
        else ()
    )

    if verdict is None:
        claim_line = (
            "Claim check: waiting for independent review to verify that your paraphrased "
            "sentences match what the opened papers say."
        )
        claim_passed = False
    elif blocker_notes:
        first_note = blocker_notes[0]
        rec = evidence.get(first_note.source_id) if evidence is not None else None
        formatted = format_claim_support_note(
            first_note,
            short_citation=short_citation_for_record(rec, first_note.source_id),
        )
        extra = f" (+{len(blocker_notes) - 1} more mismatch(es))." if len(blocker_notes) > 1 else ""
        claim_line = f"Claim check: {formatted}{extra}"
        claim_passed = False
    elif advisory_notes and verdict.passed:
        first_note = advisory_notes[0]
        rec = evidence.get(first_note.source_id) if evidence is not None else None
        formatted = format_claim_support_note(
            first_note,
            short_citation=short_citation_for_record(rec, first_note.source_id),
        )
        noun = "note" if len(advisory_notes) == 1 else "notes"
        claim_line = (
            f"Claim check: independent review did not flag a contradiction, with "
            f"{len(advisory_notes)} small precision {noun} — {formatted}"
        )
        claim_passed = True
    elif verdict.passed:
        claim_line = (
            "Claim check: independent review did not flag a mismatch between "
            "your sentences and the opened papers."
        )
        claim_passed = True
    else:
        claim_line = (
            "Claim check: independent review requested revisions before approval "
            "(no paper contradictions were flagged)."
        )
        claim_passed = False

    return {
        "file_check": file_line,
        "claim_check": claim_line,
        "file_check_passed": gate_passed,
        "claim_check_passed": claim_passed,
        "lines": [file_line, claim_line],
    }


def _criterion_label(criterion: str, weight_percent: float) -> str:
    if weight_percent > 0:
        pct = int(weight_percent) if weight_percent.is_integer() else round(weight_percent, 1)
        return f"{criterion} ({pct}%)"
    return criterion


def build_examiner_briefing(
    contract: AssignmentContract | None,
    verdict: ReviewVerdict | None,
) -> str:
    """Build a concise 2-4 sentence qualitative examiner briefing tied to saved rubric criteria.

    Never emits numeric marks out of 100 or predicted grades.
    """
    criteria = contract.rubric_criteria if contract is not None else ()
    criterion_labels = [_criterion_label(row.criterion, row.weight_percent) for row in criteria]

    if verdict is None:
        if criterion_labels:
            joined = ", ".join(criterion_labels[:4])
            return (
                f"Your saved marking criteria focus on {joined}. "
                "Run independent review to get qualitative feedback on which area is weakest "
                "and what to strengthen first."
            )
        return (
            "Independent review has not run on the current draft yet. "
            "Run independent review to verify claim support and get qualitative feedback before approval."
        )

    custom_summary = verdict.examiner_summary.strip()
    if custom_summary and not contains_numeric_grade_prediction(custom_summary):
        return custom_summary

    # Synthesize a crisp 2-3 sentence qualitative briefing from rubric_rows & contract criteria.
    weak_parts: list[str] = []
    fix_parts: list[str] = []
    for row in verdict.rubric_rows:
        desc = row.top_band_description.strip()
        lower = desc.casefold()
        if any(
            cue in lower
            for cue in (
                "weakness:",
                "fix first:",
                "needs_work",
                "needs work",
                "weak",
                "gap",
                "partial",
            )
        ):
            label = _criterion_label(row.criterion, row.weight_percent)
            weak_parts.append(f"{label} ({desc})")
        match_fix = re.search(r"fix\s+first\s*:\s*([^|\]]+)", desc, re.IGNORECASE)
        if match_fix:
            fix_parts.append(match_fix.group(1).strip().rstrip("."))

    blocker_notes = [n for n in verdict.claim_support_notes if n.severity == "blocker"]
    sentences: list[str] = []

    if blocker_notes:
        first_b = blocker_notes[0]
        sentences.append(
            f"Fix first: Section {first_b.section_id} states a claim that does not match "
            f"opened source @{first_b.source_id}; revise that sentence or cite a different paper."
        )

    if weak_parts:
        sentences.append(
            f"Against your saved rubric, the main area to strengthen is {weak_parts[0]}."
        )
        if fix_parts:
            sentences.append(f"Start by tackling this first: {fix_parts[0]}.")
    elif criterion_labels:
        joined = ", ".join(criterion_labels[:4])
        if verdict.passed:
            if verdict.rubric_rows:
                sentences.append(
                    f"Independent review did not flag a weak area against your saved marking criteria ({joined})."
                )
            else:
                sentences.append(
                    "Independent review passed without recording criterion-by-criterion notes "
                    f"against your saved marking criteria ({joined})."
                )
        else:
            sentences.append(
                f"Against your saved marking criteria ({joined}), this draft still needs revision before approval."
            )
    else:
        if verdict.passed:
            sentences.append(
                "Independent review passed without flagging contradictions or revision blockers."
            )
        else:
            sentences.append(
                "Independent review flagged revisions to address before approving the draft."
            )

    if verdict.revision_tickets:
        first_ticket = verdict.revision_tickets[0]
        sentences.append(
            f"Top priority to tighten in Section {first_ticket.section_id}: "
            f"{first_ticket.suggested_action.strip().rstrip('.')}."
        )
    elif verdict.passed and not weak_parts and not blocker_notes:
        advisory_notes = [n for n in verdict.claim_support_notes if n.severity == "advisory"]
        if advisory_notes:
            first_adv = advisory_notes[0]
            sentences.append(
                f"Optional polish before export: tighten precision in Section {first_adv.section_id} "
                f"({first_adv.suggested_fix.strip().rstrip('.') or 'align wording tightly with the opened paper'})."
            )
        elif verdict.rubric_rows:
            sentences.append(
                "No major rubric gaps were flagged; read the draft once and approve it when you are ready to export to Word."
            )
        else:
            sentences.append(
                "Read the draft once and approve it when you are ready to export to Word."
            )

    return " ".join(sentences[:4])
