"""Pure, zero-I/O claim-to-source support and rubric examiner-briefing helpers.

Zero file I/O, zero network, zero MCP/engine imports — depends solely on stdlib
and ``essay_writer.domain.*``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    ClaimSupportNote,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    ReviewVerdict,
    SectionIR,
)
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    strip_citation_markers,
)

_QUOTE_SPAN_RE: Final[re.Pattern[str]] = re.compile(r'"[^"\n]{2,600}"|“[^”\n]{2,600}”')
_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)*")
_PAGE_NUMBER_START_RE: Final[re.Pattern[str]] = re.compile(r"\d+")
_STANDALONE_PAGE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(\d{1,5})\s*$")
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

_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "about",
        "after",
        "again",
        "against",
        "also",
        "been",
        "before",
        "being",
        "between",
        "both",
        "could",
        "does",
        "during",
        "from",
        "have",
        "into",
        "more",
        "most",
        "much",
        "only",
        "other",
        "over",
        "same",
        "should",
        "some",
        "such",
        "than",
        "that",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "under",
        "very",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "with",
        "would",
    }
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
    r"tumou?r|cancer|histologic(?:al)?|pathologic(?:al)?)\s*[- ]?\s*$",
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
    r"(?:first(?:\s*-?\s*class)?|2:1|2:2|upper\s+second|lower\s+second|third(?:\s*-?\s*class)?|"
    r"distinction|merit|pass|fail|(?-i:[A-F][+-]?)|\d{1,3}\s*(?:%|/\s*100)?)(?!\w)",
    re.IGNORECASE,
)
_WOULD_SCORE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:would\s+(?:score|earn|receive|get)|earns?|scores?|deserves?)(?:\s+an?)?\s+"
    r"(?:\d{1,3}\s*(?:%|/\s*\d{1,3}|out\s+of\s+\d{1,3})|first(?:\s*-?\s*class)?|2:1|2:2|"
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


def _surname(author: str) -> str:
    cleaned = author.strip()
    if not cleaned:
        return "Unknown"
    if "," in cleaned:
        return cleaned.split(",", 1)[0].strip() or cleaned
    parts = cleaned.split()
    return parts[-1] if parts else cleaned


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


def _clamp_excerpt(text: str, max_chars: int) -> str:
    normalized = " ".join(text.split()).strip()
    if len(normalized) <= max_chars:
        return normalized
    if max_chars <= 3:
        return normalized[:max_chars]
    return normalized[: max_chars - 3].rstrip() + "..."


def _content_tokens(text: str) -> set[str]:
    cleaned = strip_citation_markers(text).casefold()
    tokens: set[str] = set()
    for word in _WORD_RE.findall(cleaned):
        if len(word) < 3 or word in _STOPWORDS:
            continue
        tokens.add(word[:6] if len(word) >= 6 else word)
    return tokens


_EXPLICIT_PAGE_BOUNDARY_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:---\s*)?\[?\s*pages?\s+(\d{1,5})\b",
    re.IGNORECASE,
)
_LINEBREAK_HYPHEN_RE: Final[re.Pattern[str]] = re.compile(r"([A-Za-z])-\r?\n([a-z])")


def _extract_page_block(source_text: str, page: str) -> str | None:
    """Locate the opened text segment for a cited printed page number."""
    match = _PAGE_NUMBER_START_RE.search(page)
    if match is None:
        return None
    target_page = match.group(0)
    target_int = int(target_page)
    lines = source_text.splitlines()
    if not lines:
        return None

    def _is_nearby_page(num_str: str) -> bool:
        try:
            diff = abs(int(num_str) - target_int)
        except ValueError:
            return False
        return 1 <= diff <= 5

    # 1. Explicit page boundary headers (e.g. "--- Page 12 ---", "[Page 12]", "Page 12").
    explicit_idx: int | None = None
    for idx, line in enumerate(lines):
        m = _EXPLICIT_PAGE_BOUNDARY_RE.match(line.strip())
        if m is not None and m.group(1) == target_page:
            explicit_idx = idx
            break
    if explicit_idx is not None:
        collected: list[str] = []
        for idx in range(explicit_idx + 1, len(lines)):
            stripped = lines[idx].strip()
            if not stripped:
                continue
            if _EXPLICIT_PAGE_BOUNDARY_RE.match(stripped):
                break
            m_num = _STANDALONE_PAGE_RE.match(stripped)
            if m_num is not None and _is_nearby_page(m_num.group(1)):
                break
            collected.append(stripped)
            if sum(len(part) for part in collected) >= 1200:
                break
        joined = " ".join(collected).strip()
        if joined:
            return joined

    # 2. Standalone numeric page lines, detecting footer vs header orientation.
    standalone_idx: int | None = None
    for idx, line in enumerate(lines):
        m_num = _STANDALONE_PAGE_RE.match(line)
        if m_num is not None and m_num.group(1) == target_page:
            standalone_idx = idx
            break

    if standalone_idx is not None:
        non_empty = [(idx, line.strip()) for idx, line in enumerate(lines) if line.strip()]
        last_is_standalone = bool(non_empty and _STANDALONE_PAGE_RE.match(non_empty[-1][1]))
        first_is_standalone = bool(non_empty and _STANDALONE_PAGE_RE.match(non_empty[0][1]))
        is_footer = last_is_standalone and (not first_is_standalone or len(non_empty) >= 2)
        # If there is no prose before standalone_idx at all, it must be a header.
        has_prose_before = any(
            not _STANDALONE_PAGE_RE.match(text) for idx, text in non_empty if idx < standalone_idx
        )
        has_prose_after = any(
            not _STANDALONE_PAGE_RE.match(text) for idx, text in non_empty if idx > standalone_idx
        )
        if is_footer and has_prose_before:
            collected_rev: list[str] = []
            for idx in range(standalone_idx - 1, -1, -1):
                stripped = lines[idx].strip()
                if not stripped:
                    continue
                m_num = _STANDALONE_PAGE_RE.match(stripped)
                if m_num is not None and _is_nearby_page(m_num.group(1)):
                    break
                if _EXPLICIT_PAGE_BOUNDARY_RE.match(stripped):
                    break
                collected_rev.append(stripped)
                if sum(len(part) for part in collected_rev) >= 1200:
                    break
            joined = " ".join(reversed(collected_rev)).strip()
            if joined:
                return joined
        elif has_prose_after:
            collected = []
            for idx in range(standalone_idx + 1, len(lines)):
                stripped = lines[idx].strip()
                if not stripped:
                    continue
                m_num = _STANDALONE_PAGE_RE.match(stripped)
                if m_num is not None and _is_nearby_page(m_num.group(1)):
                    break
                if _EXPLICIT_PAGE_BOUNDARY_RE.match(stripped):
                    break
                collected.append(stripped)
                if sum(len(part) for part in collected) >= 1200:
                    break
            joined = " ".join(collected).strip()
            if joined:
                return joined

    # 3. Fallback: inline "Page N" or "p. N" marker only when no standalone page markers exist.
    has_any_standalone = any(_STANDALONE_PAGE_RE.match(line) for line in lines)
    if has_any_standalone:
        return None
    fallback_re = re.compile(
        rf"(?:\bpages?\s++{re.escape(target_page)}\b|\bp\.\s*+{re.escape(target_page)}\b)",
        re.IGNORECASE,
    )
    start_idx: int | None = None
    for idx, line in enumerate(lines):
        if fallback_re.search(line):
            start_idx = idx
            break
    if start_idx is None:
        return None
    collected = [lines[start_idx].strip()]
    for idx in range(start_idx + 1, len(lines)):
        stripped = lines[idx].strip()
        if not stripped:
            continue
        if _EXPLICIT_PAGE_BOUNDARY_RE.match(stripped):
            break
        collected.append(stripped)
        if sum(len(part) for part in collected) >= 1200:
            break
    joined = " ".join(collected).strip()
    return joined or None


def _extract_keyword_block(source_text: str, sentence_text: str) -> str | None:
    """Pick the highest keyword-overlapping window from ``source_text`` for ``sentence_text``."""
    sent_tokens = _content_tokens(sentence_text)
    if not sent_tokens:
        return None

    dehyphenated = _LINEBREAK_HYPHEN_RE.sub(r"\1\2", source_text)
    lines = [line.strip() for line in dehyphenated.splitlines() if line.strip()]
    if not lines:
        return None

    best_score = 0
    best_idx = -1
    for idx, line in enumerate(lines):
        if _STANDALONE_PAGE_RE.match(line):
            continue
        line_tokens = _content_tokens(line)
        overlap = len(sent_tokens & line_tokens)
        if overlap > best_score:
            best_score = overlap
            best_idx = idx
    if best_idx < 0 or best_score == 0:
        return None

    window_start = max(0, best_idx - 1)
    window_end = min(len(lines), best_idx + 2)
    while sum(len(lines[i]) for i in range(window_start, window_end)) < 240 and window_end < len(
        lines
    ):
        window_end += 1
    while (
        sum(len(lines[i]) for i in range(window_start, window_end)) < 160
        and window_start > 0
        and (sent_tokens & _content_tokens(lines[window_start - 1]))
    ):
        window_start -= 1
    window = [
        lines[i] for i in range(window_start, window_end) if not _STANDALONE_PAGE_RE.match(lines[i])
    ]
    joined = " ".join(window).strip()
    return joined or None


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

    all_graph_sids: list[str] = list(
        dict.fromkeys(ref.source_id for node in claim_graph.nodes for ref in node.evidence_refs)
    )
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

    # 3. Flag multi-source plans (2+ sources) that contain zero counter-evidence or tension.
    evidence_count = len(evidence.active_records()) if evidence is not None else 0
    if not disagreements and (len(all_graph_sids) >= 2 or evidence_count >= 2):
        sids_to_show = (
            all_graph_sids[:4]
            if all_graph_sids
            else (
                [r.source_id for r in evidence.active_records()[:4]] if evidence is not None else []
            )
        )
        cites = [_cite(sid) for sid in sids_to_show]
        cite_list = ", ".join(cites) if cites else "your opened papers"
        disagreements.append(
            {
                "kind": "missing_counter_evidence",
                "section_id": None,
                "claim_id": None,
                "source_ids": list(sids_to_show),
                "citations": cites,
                "summary": (
                    f"Your plan uses {max(len(all_graph_sids), evidence_count)} opened papers "
                    f"({cite_list}) without any counter-evidence or source disagreement yet — "
                    "decide which section should weigh opposing findings and take a clear side."
                ),
                "prompt": (
                    "Where do your opened papers disagree or qualify one another, and which "
                    "section should weigh both sides?"
                ),
            }
        )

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
    texts_map = source_texts_by_id or {}
    items: list[dict[str, Any]] = []

    for section in manuscript.sections:
        for para in section.paragraphs:
            for unit in para:
                anchors = unit.locked_citations or extract_citation_anchors(unit.text)
                if not anchors:
                    continue

                has_quote = _has_direct_quote(unit.text, unit.origin)
                citations_payload: list[dict[str, Any]] = []
                seen_pairs: set[tuple[str, str | None]] = set()

                for anchor in anchors:
                    pair = (anchor.source_id, anchor.page)
                    if pair in seen_pairs:
                        continue
                    seen_pairs.add(pair)

                    rec = evidence.get(anchor.source_id) if evidence is not None else None
                    source_text = str(texts_map.get(anchor.source_id) or "")

                    excerpt = ""
                    match_mode = "none"
                    if source_text.strip():
                        page_hit = (
                            _extract_page_block(source_text, anchor.page) if anchor.page else None
                        )
                        if page_hit:
                            excerpt = _clamp_excerpt(page_hit, max_excerpt_chars)
                            match_mode = "page"
                        else:
                            kw_hit = _extract_keyword_block(source_text, unit.text)
                            if kw_hit:
                                excerpt = _clamp_excerpt(kw_hit, max_excerpt_chars)
                                match_mode = "keyword"
                            else:
                                excerpt = _clamp_excerpt(source_text, max_excerpt_chars)
                                match_mode = "leading"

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
                            "opened_excerpt": excerpt,
                            "excerpt_match_mode": match_mode,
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
            f"Claim check: your sentences match what those opened papers say, with "
            f"{len(advisory_notes)} small precision {noun} — {formatted}"
        )
        claim_passed = True
    elif verdict.passed:
        claim_line = "Claim check: your sentences match what those opened papers say."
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
            sentences.append(
                f"Your draft addresses the saved marking criteria ({joined}) across its sections."
            )
        else:
            sentences.append(
                f"Against your saved marking criteria ({joined}), this draft still needs revision before approval."
            )
    else:
        if verdict.passed:
            sentences.append(
                "Your draft passed independent review with its argument and opened sources aligned."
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
        else:
            sentences.append(
                "No major rubric gaps remain; read the draft once and approve it when you are ready to export to Word."
            )

    return " ".join(sentences[:4])
