"""Unified deterministic 4-group gate pipeline for essay-writer vNext.

Runs all 4 gate groups in a single pure, deterministic pass over ``ManuscriptIR``:
1. Citation & Source Integrity (``gate_group="citation"``)
2. Contract & Structure (``gate_group="contract"``)
3. Student-Voice & Anti-Inflation Guard (``gate_group="preservation"``)
4. Sliding-Window Stylometric & Anti-Template Audit (``gate_group="stylometry"``)

Zero I/O, zero MCP/server imports, zero LLM calls.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import islice
from typing import Any, Final

from essay_writer.brief.brief_checks import decorative_citations
from essay_writer.brief.cover_spec import blocked_identity_keys_from_record
from essay_writer.citations.textutil import count_words, is_reference_heading, sentences
from essay_writer.citations.writer_markers import check_writer_text, parse_markers
from essay_writer.domain.claim_audit import short_citation_for_record
from essay_writer.domain.consistency import audit_mechanical_consistency
from essay_writer.domain.ir import (
    MAX_CHART_ROWS,
    MAX_CHART_SERIES,
    AssignmentContract,
    CitationAnchor,
    ClaimGraph,
    CoverSpec,
    EvidenceCatalog,
    GateFinding,
    ManuscriptIR,
    SectionIR,
    StylometricProfile,
    VisualBlock,
    parse_chart_numeric_cell,
)
from essay_writer.domain.manuscript_codec import (
    LINEBREAK_HYPHEN_RE,
    MARGIN_LINE_NUM_RE,
    ZERO_WIDTH_TRANS,
    extract_citation_anchors,
    is_non_page_locator,
    missing_printed_pages,
    normalize_quote_text,
    normalize_quote_text_with_hyphen_wraps,
    quote_appears_in_normalized,
    strip_citation_markers,
    strip_punctuation_footnote_superscripts,
)
from essay_writer.domain.source_relevance import (
    assess_claim_grounding,
    is_evidence_record_off_topic,
)
from essay_writer.domain.stylometry import (
    audit_student_voice_preservation,
    audit_stylometry,
    standard_profile,
    top_polish_highlights,
)

_LEADING_HEADING_NUM_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:#{1,6}\s+)?(?:\d+(?:\.\d+){0,3}\.?[)\s]+)"
)
_DOTTED_ANY_RE: Final[re.Pattern[str]] = re.compile(r"(?i)\b(?:e\.\s+g|i\.\s+e)\.")
_DOTTED_PAIR: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"(?i)\be\.\s+g\."), "e.g."),
    (re.compile(r"(?i)\bi\.\s+e\."), "i.e."),
)
_FRAGMENT_SENTENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)^(?:[a-z]\.|e\.g\.|i\.e\.|etc\.|et\s+al\.|cf\.|vs\.)$"
)
_NON_LETTER_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z]+")
_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z]+(?:[-'][A-Za-z]+)*")
_COVER_KEY_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[\s_\-]+")
_EMAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}@(?:[A-Za-z0-9\-]{1,63}\.){1,8}[A-Za-z]{2,24}\b"
)
_ANON_HEADER_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?im)^\s*(?:student\s+name|author\s+name|full\s+name|your\s+name)\s*:\s*\S"
)
_ESSAY_ONLY_HEADINGS: Final[frozenset[str]] = frozenset({"introduction", "conclusion"})
_DIARY_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(?:entry|week|day|session|log|journal|diary|reflection|reflective|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec))\b"
)
_FIRST_PERSON_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:I|my|me|myself)\b")
_IDENTITY_NAME_KEYS: Final[frozenset[str]] = frozenset(
    {
        "student name",
        "name",
        "full name",
        "author",
        "author name",
        "student",
        "writer",
        "writer name",
        "candidate name",
    }
)
_IDENTITY_NUMBER_KEYS: Final[frozenset[str]] = frozenset(
    {
        "student number",
        "student no",
        "student id",
        "registration number",
        "registration no",
        "candidate number",
        "matriculation number",
        "enrolment number",
        "enrollment number",
    }
)
_IDENTITY_EMAIL_KEYS: Final[frozenset[str]] = frozenset(
    {"email", "e mail", "student email", "email address"}
)
_SECONDARY_OVERUSE_MIN_COUNT: Final[int] = 3
_SECONDARY_OVERUSE_MAX_RATIO: Final[float] = 0.25
_SECONDARY_ET_AL_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:,\s*|\s+)et\s+al\.?\Z", re.IGNORECASE
)
_SECONDARY_AUTHOR_SPLIT_RE: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:,\s*(?:and|&)\s+|,|\band\b|&)\s*", re.IGNORECASE
)
_SECONDARY_PARTICLE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:van\s+der|van\s+den|van\s+['\u2019]t|von\s+der|de\s+la|de\s+los|de\s+las|"
    r"van|von|de|del|della|da|di|du|dos|das|la|le|wa|bin)\s+",
    re.IGNORECASE,
)
_SURNAME_PUNCT_TRANS: Final[dict[int, int | None]] = str.maketrans(
    "\u2018\u2019\u201a\u201b\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u00a0\u202f",
    "''''-------  ",
    "\u00ad",
)
_LATIN_SINGLE_FOLD_TRANS: Final[dict[int, int]] = str.maketrans("øłđðı", "olddi")


@dataclass(frozen=True)
class GateReport:
    """Single-pass deterministic audit report for a ManuscriptIR."""

    ir_sha256: str
    passed: bool
    blockers: tuple[GateFinding, ...]
    advisories: tuple[GateFinding, ...]
    polish_highlights: tuple[GateFinding, ...]
    word_count: int
    cited_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ir_sha256": self.ir_sha256,
            "passed": self.passed,
            "blockers": [f.to_dict() for f in self.blockers],
            "advisories": [f.to_dict() for f in self.advisories],
            "polish_highlights": [f.to_dict() for f in self.polish_highlights],
            "word_count": self.word_count,
            "cited_ids": list(self.cited_ids),
        }


def _collect_para_entries(
    manuscript: ManuscriptIR,
) -> list[tuple[str, list[Any], str]]:
    para_entries: list[tuple[str, list[Any], str]] = []
    for section in manuscript.sections:
        for para in section.paragraphs:
            para_units = [u for u in para if u.text.strip()]
            if not para_units:
                continue
            para_text = " ".join(u.text.strip() for u in para_units)
            if para_text:
                para_entries.append((section.section_id, para_units, para_text))
    return para_entries


def _count_words_from_paras(
    para_entries: Sequence[tuple[str, Sequence[Any], str]],
    *,
    exclude_in_text_citations: bool = False,
) -> int:
    if not para_entries:
        return 0
    if not exclude_in_text_citations:
        return count_words(
            "\n".join(p_text for _, _, p_text in para_entries), exclude_citations=False
        )
    return sum(count_words(p_text, exclude_citations=True) for _, _, p_text in para_entries)


def count_manuscript_words(
    manuscript: ManuscriptIR,
    *,
    exclude_in_text_citations: bool = False,
) -> int:
    """Canonical body word counter for ManuscriptIR (excludes title and headings)."""
    return _count_words_from_paras(
        _collect_para_entries(manuscript),
        exclude_in_text_citations=exclude_in_text_citations,
    )


def _evidence_to_marker_sources(evidence: EvidenceCatalog | None) -> list[dict[str, Any]]:
    if evidence is None:
        return []
    rows: list[dict[str, Any]] = []
    for rec in evidence.records:
        author_str = "; ".join(rec.authors) if rec.authors else ""
        rows.append(
            {
                "short_id": rec.source_id,
                "author": author_str,
                "year": rec.year,
                "title": rec.title,
            }
        )
    return rows


def _collect_unit_anchors(
    locked: Sequence[CitationAnchor],
    text: str,
) -> list[CitationAnchor]:
    if "@S" not in text:
        if not locked:
            return []
        if len(locked) == 1:
            return [locked[0]]
        extracted: tuple[CitationAnchor, ...] = ()
    else:
        extracted = extract_citation_anchors(text)
        if not locked and len(extracted) == 1:
            return [extracted[0]]
    merged: list[CitationAnchor] = []
    seen: set[tuple[str, str | None, str | None, str | None]] = set()
    for anchor in (*locked, *extracted):
        key = (anchor.source_id, anchor.page, anchor.primary_author, anchor.primary_year)
        if key not in seen:
            seen.add(key)
            merged.append(anchor)
    return merged


def _collect_visual_anchors(visual: VisualBlock) -> list[CitationAnchor]:
    merged: list[CitationAnchor] = []
    seen: set[tuple[str, str | None, str | None, str | None]] = set()
    candidates: list[CitationAnchor] = [
        *visual.label_citations,
        *extract_citation_anchors(visual.label),
    ]
    for extra_text in (visual.caption, visual.source_note, visual.x_label, visual.y_label):
        if extra_text:
            candidates.extend(extract_citation_anchors(extra_text))
    for cell in visual.headers:
        candidates.extend(extract_citation_anchors(cell))
    for row in visual.rows:
        for cell in row:
            candidates.extend(extract_citation_anchors(cell))
    for anchor in candidates:
        key = (anchor.source_id, anchor.page, anchor.primary_author, anchor.primary_year)
        if key not in seen:
            seen.add(key)
            merged.append(anchor)
    return merged


def _pages_in_printed(page_spec: str, printed_pages: frozenset[str]) -> list[str]:
    """Return any cited page numbers not found in ``printed_pages``."""
    return missing_printed_pages(page_spec, printed_pages)


def _quote_spans(body: str) -> list[tuple[int, int]]:
    """Linear-time scan returning inner spans of straight and curly double quotes."""
    if '"' not in body and "\u201c" not in body:
        return []
    spans: list[tuple[int, int]] = []
    pos = 0
    n = len(body)
    while pos < n:
        q1 = body.find('"', pos)
        q2 = body.find("\u201c", pos)
        if q1 < 0:
            if q2 < 0:
                break
            open_pos = q2 + 1
            close_ch = "\u201d"
        elif q2 < 0 or q1 < q2:
            open_pos = q1 + 1
            close_ch = '"'
        else:
            open_pos = q2 + 1
            close_ch = "\u201d"
        close_pos = body.find(close_ch, open_pos)
        if close_pos < 0:
            break
        spans.append((open_pos, close_pos))
        pos = close_pos + 1
    return spans


def _inside_quote(spans: Sequence[tuple[int, int]], start: int, end: int) -> bool:
    return any(left <= start and end <= right for left, right in spans)


def _wrapped_in_quotes(body: str, start: int, end: int) -> bool:
    if start < 1 or end >= len(body):
        return False
    return body[start - 1] in '"“' and body[end] in '"”'


def _rejoin_dotted(text: str) -> str:
    if ("e." not in text and "E." not in text and "i." not in text and "I." not in text) or (
        _DOTTED_ANY_RE.search(text) is None
    ):
        return text
    for pat, repl in _DOTTED_PAIR:
        text = pat.sub(repl, text)
    return text


def _is_fragment_sentence(sentence: str) -> bool:
    text = sentence.strip()
    if _FRAGMENT_SENTENCE_RE.fullmatch(text):
        return True
    letters = _NON_LETTER_RE.sub("", text)
    return len(letters) <= 1


def _short_mid_token(body: str, start: int, end: int) -> bool:
    if end - start > 4:
        return False
    if start > 0 and (body[start - 1].isalnum() or body[start - 1] == "."):
        return True
    return end < len(body) and body[end].isalnum()


def _audit_unquoted_exact(
    manuscript: ManuscriptIR,
    gathered_texts: Sequence[str],
    *,
    para_entries: Sequence[tuple[str, Sequence[Any], str]] | None = None,
) -> list[GateFinding]:
    """Flag unquoted exact sentences copied from gathered PDF/brief texts."""
    if para_entries is None:
        para_entries = _collect_para_entries(manuscript)
    if not para_entries:
        return []

    all_paras_text = "\x00".join(p_text for _, _, p_text in para_entries)
    para_word_set = set(all_paras_text.replace("\x00", " ").split())

    gathered_sentences: list[str] = []
    seen_gathered: set[str] = set()
    seen_lines: set[str] = set()
    seen_raw: set[str] = set()
    for raw_text in gathered_texts:
        if not isinstance(raw_text, str) or not raw_text.strip():
            continue
        if raw_text in seen_raw:
            continue
        seen_raw.add(raw_text)
        rejoined = _rejoin_dotted(raw_text)
        for sent in sentences(rejoined):
            if sent in seen_gathered:
                continue
            ws = sent.split()
            if len(ws) >= 3:
                if ws[1] not in para_word_set or (len(ws) >= 4 and ws[-2] not in para_word_set):
                    continue
            elif "\x00" not in sent and sent not in all_paras_text:
                continue
            if _is_fragment_sentence(sent):
                continue
            seen_gathered.add(sent)
            gathered_sentences.append(sent)
        for line in raw_text.splitlines():
            stripped_line = line.strip()
            if (
                not stripped_line
                or len(stripped_line) < 7
                or (
                    "." not in stripped_line
                    and "!" not in stripped_line
                    and "?" not in stripped_line
                )
                or stripped_line in seen_lines
            ):
                continue
            seen_lines.add(stripped_line)
            if (
                stripped_line[-1] in ".!?"
                and "." not in stripped_line[:-1]
                and "!" not in stripped_line[:-1]
                and "?" not in stripped_line[:-1]
            ):
                ws_line = stripped_line.split()
                if len(ws_line) >= 3 and (
                    ws_line[1] not in para_word_set
                    or (len(ws_line) >= 4 and ws_line[-2] not in para_word_set)
                ):
                    continue
                line_sents = [stripped_line]
            else:
                line_sents = sentences(_rejoin_dotted(stripped_line))
            for sent in line_sents:
                if sent in seen_gathered or not sent.endswith((".", "!", "?")):
                    continue
                ws = sent.split()
                if len(ws) >= 3:
                    if ws[1] not in para_word_set or (len(ws) >= 4 and ws[-2] not in para_word_set):
                        continue
                elif "\x00" not in sent and sent not in all_paras_text:
                    continue
                if (
                    _is_fragment_sentence(sent)
                    or sum(1 for _ in islice(_WORD_RE.finditer(sent), 4)) < 4
                ):
                    continue
                seen_gathered.add(sent)
                gathered_sentences.append(sent)
    if not gathered_sentences:
        return []

    spans_cache: dict[int, list[tuple[int, int]]] = {}
    findings: list[GateFinding] = []
    flagged_sentences: set[str] = set()

    for g_sent in gathered_sentences:
        if g_sent in flagged_sentences:
            continue
        if "\x00" not in g_sent and g_sent not in all_paras_text:
            continue
        for para_idx, (sec_id, para_units, para_text) in enumerate(para_entries):
            cursor = 0
            matched_para = False
            while True:
                at = para_text.find(g_sent, cursor)
                if at < 0:
                    break
                spans = spans_cache.get(para_idx)
                if spans is None:
                    spans = _quote_spans(para_text)
                    spans_cache[para_idx] = spans
                end = at + len(g_sent)
                if (
                    not _inside_quote(spans, at, end)
                    and not _wrapped_in_quotes(para_text, at, end)
                    and not _short_mid_token(para_text, at, end)
                ):
                    flagged_sentences.add(g_sent)
                    hit_unit = next(
                        (u for u in para_units if g_sent in u.text),
                        para_units[0],
                    )
                    findings.append(
                        GateFinding(
                            code="citation-unquoted-exact",
                            severity="blocker",
                            gate_group="citation",
                            section_id=sec_id,
                            sentence_id=hit_unit.sentence_id,
                            message=(
                                "Unquoted verbatim sentence copied from a gathered source or brief."
                            ),
                            excerpt=g_sent[:180],
                            remediation=(
                                "Paraphrase the point in your own words with an @S# marker, "
                                "or wrap an exact quotation in double quotation marks with a page citation."
                            ),
                        )
                    )
                    matched_para = True
                    break
                cursor = at + 1
            if matched_para:
                break
    return findings


def _check_writer_marker_scan(
    text: str,
    marker_sources: Sequence[dict[str, Any]],
    *,
    section_id: str,
    sentence_id: str | None,
) -> tuple[list[GateFinding], bool]:
    findings: list[GateFinding] = []
    scan = parse_markers(text)
    if scan.broken:
        findings.append(
            GateFinding(
                code="citation-broken-marker",
                severity="blocker",
                gate_group="citation",
                section_id=section_id,
                sentence_id=sentence_id,
                message=f"Malformed citation marker(s): {', '.join(scan.broken[:4])}.",
                excerpt=text[:180],
                remediation="Use strict 1-based source markers such as [@S1] or [@S1, p. 12].",
            )
        )
        return findings, scan.has_markers

    issue = check_writer_text(
        text,
        marker_sources,
        require_known_ids=False,
        forbid_author_year=True,
        precomputed_scan=scan,
    )
    if issue is not None:
        code_map = {
            "references-from-model": "citation-references-from-model",
            "author-year": "citation-raw-author-year",
            "source-marker": "citation-broken-marker",
        }
        findings.append(
            GateFinding(
                code=code_map.get(issue.code, "citation-marker-issue"),
                severity="blocker",
                gate_group="citation",
                section_id=section_id,
                sentence_id=sentence_id,
                message=issue.reason,
                excerpt=", ".join(issue.found[:4]) if issue.found else text[:180],
                remediation=(
                    "Use @S# markers only; never type raw author-year citations or reference lists."
                ),
            )
        )
    return findings, scan.has_markers


def _check_writer_marker_text(
    text: str,
    marker_sources: Sequence[dict[str, Any]],
    *,
    section_id: str,
    sentence_id: str | None,
) -> list[GateFinding]:
    findings, _ = _check_writer_marker_scan(
        text, marker_sources, section_id=section_id, sentence_id=sentence_id
    )
    return findings


def _strip_combining_marks(text: str) -> str:
    if text.isascii():
        return text
    decomposed = "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    )
    folded = decomposed.translate(_LATIN_SINGLE_FOLD_TRANS)
    if "æ" in folded or "œ" in folded or "þ" in folded:
        folded = folded.replace("æ", "ae").replace("œ", "oe").replace("þ", "th")
    return folded


def _normalize_surname_haystack(text: str) -> tuple[str, str, str, str]:
    demargined = MARGIN_LINE_NUM_RE.sub("", text).translate(ZERO_WIDTH_TRANS)
    base = unicodedata.normalize("NFC", demargined).translate(_SURNAME_PUNCT_TRANS)
    joined = " ".join(LINEBREAK_HYPHEN_RE.sub("", base).split()).casefold()
    kept = " ".join(LINEBREAK_HYPHEN_RE.sub("-", base).split()).casefold()
    return joined, kept, _strip_combining_marks(joined), _strip_combining_marks(kept)


def _extract_primary_author_candidates(primary_author: str) -> list[str]:
    stripped = _SECONDARY_ET_AL_TAIL_RE.sub("", primary_author.strip()).strip()
    if not stripped:
        return []
    return [part.strip() for part in _SECONDARY_AUTHOR_SPLIT_RE.split(stripped) if part.strip()]


def _primary_author_in_source_text(
    primary_author: str,
    source_text: str,
    *,
    haystack_cache: dict[str, tuple[str, str, str, str]] | None = None,
    source_id: str | None = None,
) -> bool:
    """Return True when every primary author surname appears as a word match in ``source_text``."""
    if not isinstance(source_text, str) or not source_text.strip():
        return False
    candidates = _extract_primary_author_candidates(primary_author)
    if not candidates:
        return False
    haystack = haystack_cache.get(source_id) if (haystack_cache is not None and source_id) else None
    if haystack is None:
        haystack = _normalize_surname_haystack(source_text)
        if haystack_cache is not None and source_id:
            haystack_cache[source_id] = haystack
    joined, kept, ascii_joined, ascii_kept = haystack
    for raw_name in candidates:
        variants = [raw_name]
        stripped_particle = _SECONDARY_PARTICLE_PREFIX_RE.sub("", raw_name).strip()
        if stripped_particle and stripped_particle != raw_name and len(stripped_particle) >= 3:
            variants.append(stripped_particle)
        matched = False
        for variant in variants:
            norm = " ".join(
                unicodedata.normalize("NFC", variant)
                .translate(ZERO_WIDTH_TRANS)
                .translate(_SURNAME_PUNCT_TRANS)
                .split()
            ).casefold()
            if not norm:
                continue
            pat = re.compile(rf"(?<!\w){re.escape(norm)}(?!\w)")
            if pat.search(joined) is not None or pat.search(kept) is not None:
                matched = True
                break
            ascii_norm = _strip_combining_marks(norm)
            if ascii_norm:
                ascii_pat = re.compile(rf"(?<!\w){re.escape(ascii_norm)}(?!\w)")
                if (
                    ascii_pat.search(ascii_joined) is not None
                    or ascii_pat.search(ascii_kept) is not None
                ):
                    matched = True
                    break
        if not matched:
            return False
    return True


def _audit_anchor(
    anchor: CitationAnchor,
    *,
    evidence: EvidenceCatalog | None,
    rejected_ids: frozenset[str],
    source_texts_by_id: Mapping[str, str] | None = None,
    section_id: str,
    sentence_id: str | None,
    excerpt: str,
    printed_sets_cache: dict[str, frozenset[str]] | None = None,
    surname_haystack_cache: dict[str, tuple[str, str, str, str]] | None = None,
) -> list[GateFinding]:
    findings: list[GateFinding] = []
    sid = anchor.source_id
    if sid in rejected_ids:
        findings.append(
            GateFinding(
                code="citation-rejected-source",
                severity="blocker",
                gate_group="citation",
                section_id=section_id,
                sentence_id=sentence_id,
                message=f"Rejected source @{sid} is still cited in {section_id}.",
                excerpt=excerpt[:180],
                remediation=f"Remove @{sid} and support the claim with an accepted source.",
            )
        )
    rec = evidence.get(sid) if evidence is not None else None
    if evidence is not None:
        if rec is None:
            findings.append(
                GateFinding(
                    code="citation-unknown-source",
                    severity="blocker",
                    gate_group="citation",
                    section_id=section_id,
                    sentence_id=sentence_id,
                    message=f"Cited source @{sid} does not exist in the verified EvidenceCatalog.",
                    excerpt=excerpt[:180],
                    remediation=f"Replace @{sid} with a verified source ID from the opened catalog.",
                )
            )
        else:
            if rec.retracted:
                findings.append(
                    GateFinding(
                        code="citation-retracted-source",
                        severity="blocker",
                        gate_group="citation",
                        section_id=section_id,
                        sentence_id=sentence_id,
                        message=f"Cited source @{sid} ({rec.title}) is flagged as retracted.",
                        excerpt=excerpt[:180],
                        remediation=f"Remove retracted source @{sid} and replace it with an unretracted source.",
                    )
                )
            if anchor.page and not is_non_page_locator(anchor.page):
                printed_set = (
                    printed_sets_cache.get(sid) if printed_sets_cache is not None else None
                )
                if printed_set is None:
                    printed_set = frozenset(p.strip() for p in rec.printed_pages if p.strip())
                    if printed_sets_cache is not None:
                        printed_sets_cache[sid] = printed_set
                if not printed_set:
                    findings.append(
                        GateFinding(
                            code="citation-page-unverified",
                            severity="blocker",
                            gate_group="citation",
                            section_id=section_id,
                            sentence_id=sentence_id,
                            message=(
                                f"Page citation p. {anchor.page} for @{sid} cannot be verified "
                                "because no printed page numbers were extracted from the opened source."
                            ),
                            excerpt=excerpt[:180],
                            remediation=(
                                "Open the full-text PDF to verify its printed page numbers, or "
                                "remove the unverified page citation."
                            ),
                        )
                    )
                else:
                    missing_pages = _pages_in_printed(anchor.page, printed_set)
                    if missing_pages:
                        findings.append(
                            GateFinding(
                                code="citation-unprinted-page",
                                severity="blocker",
                                gate_group="citation",
                                section_id=section_id,
                                sentence_id=sentence_id,
                                message=(
                                    f"Page citation p. {anchor.page} for @{sid} is not among its "
                                    f"verified printed pages ({', '.join(rec.printed_pages[:8])})."
                                ),
                                excerpt=excerpt[:180],
                                remediation="Cite only printed page numbers verified in the opened PDF.",
                            )
                        )
    if (
        anchor.primary_author is not None
        and sid not in rejected_ids
        and (
            (evidence is not None and rec is not None and not rec.retracted)
            or (evidence is None and source_texts_by_id is not None)
        )
    ):
        src_text = (source_texts_by_id or {}).get(sid, "")
        if not _primary_author_in_source_text(
            anchor.primary_author,
            src_text,
            haystack_cache=surname_haystack_cache,
            source_id=sid,
        ):
            findings.append(
                GateFinding(
                    code="citation-secondary-unverified",
                    severity="blocker",
                    gate_group="citation",
                    section_id=section_id,
                    sentence_id=sentence_id,
                    message=(
                        f"Secondary citation ({anchor.primary_author}, {anchor.primary_year}, "
                        f"cited in @{sid}) could not be verified: primary author "
                        f"{anchor.primary_author!r} does not appear in the opened PDF text for @{sid}."
                    ),
                    excerpt=excerpt[:180],
                    remediation=(
                        f"Verify that @{sid}'s opened PDF actually cites {anchor.primary_author} "
                        f"({anchor.primary_year}), or remove the unverified 'cited in' attribution."
                    ),
                )
            )
    return findings


def _secondary_quote_sources(
    src_text: str,
    norm_src: str,
    norm_margin: str | None,
    edge_stripped_text: str,
) -> tuple[str, ...]:
    """Build deduplicated secondary normalized haystacks (hyphen wraps, edge-stripped, footnotes)."""
    seen: set[str] = {norm_src}
    if norm_margin is not None:
        seen.add(norm_margin)
    out: list[str] = []

    def _add(candidate: str) -> None:
        if candidate and candidate not in seen:
            seen.add(candidate)
            out.append(candidate)

    def _add_with_footnotes(raw: str) -> None:
        stripped_fn = strip_punctuation_footnote_superscripts(raw)
        if stripped_fn != raw:
            _add(normalize_quote_text(stripped_fn))
            _add(normalize_quote_text_with_hyphen_wraps(stripped_fn))

    _add(normalize_quote_text_with_hyphen_wraps(src_text))
    _add_with_footnotes(src_text)
    if norm_margin is not None:
        stripped_margin = MARGIN_LINE_NUM_RE.sub("", src_text)
        _add(normalize_quote_text_with_hyphen_wraps(stripped_margin))
        _add_with_footnotes(stripped_margin)
    if edge_stripped_text:
        _add(normalize_quote_text(edge_stripped_text))
        _add(normalize_quote_text_with_hyphen_wraps(edge_stripped_text))
        _add_with_footnotes(edge_stripped_text)
        edge_margin = MARGIN_LINE_NUM_RE.sub("", edge_stripped_text)
        if edge_margin != edge_stripped_text:
            _add(normalize_quote_text(edge_margin))
            _add(normalize_quote_text_with_hyphen_wraps(edge_margin))
            _add_with_footnotes(edge_margin)
    return tuple(out)


def _audit_unit_quotes(
    text: str,
    anchors: Sequence[CitationAnchor],
    source_texts_by_id: Mapping[str, str] | None,
    *,
    section_id: str,
    sentence_id: str,
    norm_quote_source_cache: dict[str, tuple[str, str | None]] | None = None,
    edge_stripped_source_texts_by_id: Mapping[str, str] | None = None,
    secondary_quote_source_cache: dict[str, tuple[str, ...]] | None = None,
) -> list[GateFinding]:
    if not anchors or not source_texts_by_id:
        return []
    spans = _quote_spans(text)
    if not spans:
        return []
    cited_sids = [
        a.source_id
        for a in anchors
        if a.source_id in source_texts_by_id and source_texts_by_id[a.source_id].strip()
    ]
    if not cited_sids:
        return []
    findings: list[GateFinding] = []
    for start, end in spans:
        quoted = text[start:end].strip()
        if len(_WORD_RE.findall(quoted)) < 4:
            continue
        norm_quote = normalize_quote_text(quoted)
        if not norm_quote:
            continue
        found_match = False
        for sid in cited_sids:
            cached = (
                norm_quote_source_cache.get(sid) if norm_quote_source_cache is not None else None
            )
            if cached is None:
                src_text = source_texts_by_id[sid]
                norm_src = normalize_quote_text(src_text)
                stripped_margin = MARGIN_LINE_NUM_RE.sub("", src_text)
                norm_margin = (
                    normalize_quote_text(stripped_margin) if stripped_margin != src_text else None
                )
                cached = (norm_src, norm_margin)
                if norm_quote_source_cache is not None:
                    norm_quote_source_cache[sid] = cached
            if quote_appears_in_normalized(norm_quote, cached[0], cached[1]):
                found_match = True
                break
            secondary = (
                secondary_quote_source_cache.get(sid)
                if secondary_quote_source_cache is not None
                else None
            )
            if secondary is None:
                edge_text = (
                    edge_stripped_source_texts_by_id.get(sid, "")
                    if edge_stripped_source_texts_by_id is not None
                    else ""
                )
                secondary = _secondary_quote_sources(
                    source_texts_by_id[sid],
                    cached[0],
                    cached[1],
                    edge_text,
                )
                if secondary_quote_source_cache is not None:
                    secondary_quote_source_cache[sid] = secondary
            if secondary and quote_appears_in_normalized(
                norm_quote, "", extra_norm_sources=secondary
            ):
                found_match = True
                break
        if not found_match:
            cited_labels = ", ".join(dict.fromkeys(f"@{a.source_id}" for a in anchors))
            findings.append(
                GateFinding(
                    code="citation-quote-not-in-source",
                    severity="blocker",
                    gate_group="citation",
                    section_id=section_id,
                    sentence_id=sentence_id,
                    message=(
                        f"Direct quotation does not appear in the opened file(s) for {cited_labels}."
                    ),
                    excerpt=quoted[:180],
                    remediation=(
                        "Copy the quotation verbatim from the opened source file with its printed "
                        "page number, or paraphrase in your own words without quotation marks."
                    ),
                )
            )
    return findings


def _run_gate1_citations(
    manuscript: ManuscriptIR,
    *,
    contract: AssignmentContract | None = None,
    evidence: EvidenceCatalog | None,
    claim_graph: ClaimGraph | None = None,
    gathered_texts: Sequence[str] | None,
    source_texts_by_id: Mapping[str, str] | None = None,
    edge_stripped_source_texts_by_id: Mapping[str, str] | None = None,
    disk_blockers: Sequence[GateFinding] = (),
    para_entries: Sequence[tuple[str, Sequence[Any], str]] | None = None,
) -> tuple[list[GateFinding], tuple[str, ...]]:
    findings: list[GateFinding] = list(disk_blockers)
    cited_order: list[str] = []
    cited_seen: set[str] = set()
    rejected_ids = frozenset(manuscript.rejected_source_ids)
    marker_sources = _evidence_to_marker_sources(evidence)

    section_claims_map: dict[str, list[str]] = {}
    if claim_graph is not None:
        for node in claim_graph.nodes:
            if node.claim_text.strip():
                section_claims_map.setdefault(node.section_id, []).append(node.claim_text)
    checked_off_topic: set[tuple[str, str]] = set()

    def _record_cited(source_id: str) -> None:
        if source_id not in cited_seen:
            cited_seen.add(source_id)
            cited_order.append(source_id)

    def _maybe_emit_off_topic(
        section_id: str,
        source_id: str,
        sentence_id: str | None,
        excerpt: str,
    ) -> None:
        if contract is None or evidence is None:
            return
        dedup_key = (section_id, source_id)
        if dedup_key in checked_off_topic:
            return
        checked_off_topic.add(dedup_key)
        if source_id in rejected_ids:
            return
        rec = evidence.get(source_id)
        if rec is None or rec.retracted:
            return
        sec_claims = section_claims_map.get(section_id, ())
        if is_evidence_record_off_topic(rec, contract, section_claims=sec_claims):
            short_cite = short_citation_for_record(rec, source_id)
            findings.append(
                GateFinding(
                    code="citation-off-topic-source",
                    severity="advisory",
                    gate_group="citation",
                    section_id=section_id,
                    sentence_id=sentence_id,
                    message=(
                        f"Cited source @{source_id} ({short_cite}) appears off-topic for both "
                        "the assignment question and this section's planned claims."
                    ),
                    excerpt=excerpt[:180],
                    remediation=(
                        f"Check whether @{source_id} directly supports your point in this "
                        "section, or replace it with a closer opened source."
                    ),
                )
            )

    total_citations = 0
    secondary_citations = 0
    printed_sets_cache: dict[str, frozenset[str]] = {}
    surname_haystack_cache: dict[str, tuple[str, str, str, str]] = {}
    norm_quote_source_cache: dict[str, tuple[str, str | None]] = {}
    secondary_quote_source_cache: dict[str, tuple[str, ...]] = {}
    source_numeric_cache: dict[str, frozenset[str]] = {}
    source_token_cache: dict[str, frozenset[str]] = {}

    for section in manuscript.sections:
        if section.heading.strip():
            if is_reference_heading(section.heading):
                findings.append(
                    GateFinding(
                        code="citation-references-heading",
                        severity="blocker",
                        gate_group="citation",
                        section_id=section.section_id,
                        message=(
                            f"Writer-supplied References heading {section.heading!r} is forbidden; "
                            "references are compiled deterministically."
                        ),
                        excerpt=section.heading[:180],
                        remediation="Remove the writer-typed References section.",
                    )
                )
            else:
                findings.extend(
                    _check_writer_marker_text(
                        section.heading,
                        marker_sources,
                        section_id=section.section_id,
                        sentence_id=None,
                    )
                )
                for anchor in extract_citation_anchors(section.heading):
                    total_citations += 1
                    if anchor.primary_author is not None:
                        secondary_citations += 1
                    _record_cited(anchor.source_id)
                    findings.extend(
                        _audit_anchor(
                            anchor,
                            evidence=evidence,
                            rejected_ids=rejected_ids,
                            source_texts_by_id=source_texts_by_id,
                            section_id=section.section_id,
                            sentence_id=None,
                            excerpt=section.heading,
                            printed_sets_cache=printed_sets_cache,
                            surname_haystack_cache=surname_haystack_cache,
                        )
                    )
                    _maybe_emit_off_topic(
                        section.section_id,
                        anchor.source_id,
                        None,
                        section.heading,
                    )

        for para in section.paragraphs:
            for unit in para:
                u_text = unit.text
                marker_findings, unit_has_markers = _check_writer_marker_scan(
                    u_text,
                    marker_sources,
                    section_id=section.section_id,
                    sentence_id=unit.sentence_id,
                )
                findings.extend(marker_findings)
                anchors = _collect_unit_anchors(unit.locked_citations, u_text)
                for anchor in anchors:
                    total_citations += 1
                    if anchor.primary_author is not None:
                        secondary_citations += 1
                    _record_cited(anchor.source_id)
                    findings.extend(
                        _audit_anchor(
                            anchor,
                            evidence=evidence,
                            rejected_ids=rejected_ids,
                            source_texts_by_id=source_texts_by_id,
                            section_id=section.section_id,
                            sentence_id=unit.sentence_id,
                            excerpt=u_text,
                            printed_sets_cache=printed_sets_cache,
                            surname_haystack_cache=surname_haystack_cache,
                        )
                    )
                    _maybe_emit_off_topic(
                        section.section_id,
                        anchor.source_id,
                        unit.sentence_id,
                        u_text,
                    )
                if source_texts_by_id and anchors:
                    unique_unit_anchors: list[CitationAnchor] = []
                    seen_unit_pairs: set[tuple[str, str | None]] = set()
                    for anchor in anchors:
                        pair = (anchor.source_id, anchor.page)
                        if pair not in seen_unit_pairs:
                            seen_unit_pairs.add(pair)
                            unique_unit_anchors.append(anchor)
                    for anchor in unique_unit_anchors:
                        sid = anchor.source_id
                        if sid in rejected_ids:
                            continue
                        rec = evidence.get(sid) if evidence is not None else None
                        if evidence is not None and (rec is None or rec.retracted):
                            continue
                        src_text = source_texts_by_id.get(sid)
                        if not isinstance(src_text, str) or not src_text.strip():
                            continue
                        peer_texts = tuple(
                            (other_sid, source_texts_by_id.get(other_sid))
                            for other_sid in dict.fromkeys(
                                other.source_id
                                for other in unique_unit_anchors
                                if other.source_id != sid
                            )
                        )
                        grounding = assess_claim_grounding(
                            u_text,
                            src_text,
                            page=anchor.page,
                            secondary_primary_author=anchor.primary_author,
                            peer_source_texts=peer_texts,
                            include_excerpt=False,
                            source_id=sid,
                            source_numeric_cache=source_numeric_cache,
                            source_token_cache=source_token_cache,
                        )
                        short_cite = short_citation_for_record(rec, sid)
                        if grounding.support_signal == "no_overlap":
                            findings.append(
                                GateFinding(
                                    code="citation-no-evidence-overlap",
                                    severity="advisory",
                                    gate_group="citation",
                                    section_id=section.section_id,
                                    sentence_id=unit.sentence_id,
                                    message=(
                                        f"This sentence cites @{sid} ({short_cite}), but none of "
                                        "its key terms were found in the opened source text."
                                    ),
                                    excerpt=u_text[:180],
                                    remediation=(
                                        f"Check the cited passage in @{sid} to confirm it "
                                        "supports this point, or cite a closer page or paper."
                                    ),
                                )
                            )
                        elif grounding.support_signal == "number_mismatch":
                            figs = ", ".join(grounding.numeric_mismatches[:4])
                            findings.append(
                                GateFinding(
                                    code="citation-number-mismatch",
                                    severity="advisory",
                                    gate_group="citation",
                                    section_id=section.section_id,
                                    sentence_id=unit.sentence_id,
                                    message=(
                                        f"This sentence cites @{sid} ({short_cite}) with figure(s) "
                                        f"({figs}) not found on the cited page or opened source text."
                                    ),
                                    excerpt=u_text[:180],
                                    remediation=(
                                        f"Re-check the exact figures in @{sid} so your sentence "
                                        "matches the opened paper."
                                    ),
                                )
                            )
                findings.extend(
                    _audit_unit_quotes(
                        u_text,
                        anchors,
                        source_texts_by_id,
                        section_id=section.section_id,
                        sentence_id=unit.sentence_id,
                        norm_quote_source_cache=norm_quote_source_cache,
                        edge_stripped_source_texts_by_id=edge_stripped_source_texts_by_id,
                        secondary_quote_source_cache=secondary_quote_source_cache,
                    )
                )
                if unit_has_markers:
                    for parked in decorative_citations(u_text):
                        findings.append(
                            GateFinding(
                                code="citation-decorative",
                                severity="blocker",
                                gate_group="citation",
                                section_id=section.section_id,
                                sentence_id=unit.sentence_id,
                                message=(
                                    "Decorative citation parked on a vague or general sentence."
                                ),
                                excerpt=parked[:180],
                                remediation=(
                                    "Tie the @S# citation to a specific finding, argument, or method "
                                    "from the opened source."
                                ),
                            )
                        )

        for visual in section.visuals:
            findings.extend(
                _check_writer_marker_text(
                    visual.label,
                    marker_sources,
                    section_id=section.section_id,
                    sentence_id=None,
                )
            )
            for extra_text in (visual.caption, visual.source_note, visual.x_label, visual.y_label):
                if extra_text.strip():
                    findings.extend(
                        _check_writer_marker_text(
                            extra_text,
                            marker_sources,
                            section_id=section.section_id,
                            sentence_id=None,
                        )
                    )
            for header in visual.headers:
                if header.strip():
                    findings.extend(
                        _check_writer_marker_text(
                            header,
                            marker_sources,
                            section_id=section.section_id,
                            sentence_id=None,
                        )
                    )
            for row in visual.rows:
                for cell in row:
                    if cell.strip():
                        findings.extend(
                            _check_writer_marker_text(
                                cell,
                                marker_sources,
                                section_id=section.section_id,
                                sentence_id=None,
                            )
                        )
            for anchor in _collect_visual_anchors(visual):
                total_citations += 1
                if anchor.primary_author is not None:
                    secondary_citations += 1
                _record_cited(anchor.source_id)
                findings.extend(
                    _audit_anchor(
                        anchor,
                        evidence=evidence,
                        rejected_ids=rejected_ids,
                        source_texts_by_id=source_texts_by_id,
                        section_id=section.section_id,
                        sentence_id=None,
                        excerpt=visual.label,
                        printed_sets_cache=printed_sets_cache,
                        surname_haystack_cache=surname_haystack_cache,
                    )
                )
                _maybe_emit_off_topic(
                    section.section_id,
                    anchor.source_id,
                    None,
                    visual.label,
                )

    if secondary_citations > 0 and total_citations > 0:
        secondary_ratio = secondary_citations / total_citations
        if (
            secondary_citations >= _SECONDARY_OVERUSE_MIN_COUNT
            or secondary_ratio > _SECONDARY_OVERUSE_MAX_RATIO
        ):
            findings.append(
                GateFinding(
                    code="citation-secondary-overuse",
                    severity="advisory",
                    gate_group="citation",
                    message=(
                        f"This draft uses {secondary_citations} secondary ('cited in') "
                        f"citation(s) out of {total_citations} total citations "
                        f"({secondary_ratio * 100:.0f}%). UK universities advise consulting "
                        "and citing primary sources directly whenever accessible."
                    ),
                    remediation=(
                        "Where the original primary source is accessible, open and cite it "
                        "directly rather than relying on secondary referencing."
                    ),
                )
            )

    if gathered_texts:
        findings.extend(
            _audit_unquoted_exact(manuscript, gathered_texts, para_entries=para_entries)
        )

    return findings, tuple(cited_order)


def _normalize_heading_key(heading: str) -> str:
    collapsed = " ".join(heading.strip().split())
    stripped = _LEADING_HEADING_NUM_RE.sub("", collapsed).strip()
    return (stripped or collapsed).casefold()


_VISUAL_REF_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(table|figure|fig\.?)\s+(\d+[A-Za-z]?)\b",
    re.IGNORECASE,
)
_VISUAL_LABEL_STRIP_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:table|figure|fig\.?)\s+\d+[A-Za-z]?\s*[.:–—-]?\s*",
    re.IGNORECASE,
)
_VISUAL_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "about",
        "across",
        "after",
        "before",
        "between",
        "chart",
        "comparison",
        "data",
        "during",
        "figure",
        "from",
        "graph",
        "into",
        "over",
        "overview",
        "results",
        "summary",
        "table",
        "that",
        "their",
        "these",
        "this",
        "those",
        "under",
        "with",
    }
)


def _collect_chart_renderable_anchors(visual: VisualBlock) -> list[CitationAnchor]:
    """Collect @S# anchors from visual surfaces rendered as Word CITATION fields (excluding chart axes)."""
    merged: list[CitationAnchor] = []
    seen: set[tuple[str, str | None, str | None, str | None]] = set()
    candidates: list[CitationAnchor] = [
        *visual.label_citations,
        *extract_citation_anchors(visual.label),
    ]
    for extra_text in (visual.caption, visual.source_note):
        if extra_text:
            candidates.extend(extract_citation_anchors(extra_text))
    for cell in visual.headers:
        candidates.extend(extract_citation_anchors(cell))
    for row in visual.rows:
        for cell in row:
            candidates.extend(extract_citation_anchors(cell))
    for anchor in candidates:
        key = (anchor.source_id, anchor.page, anchor.primary_author, anchor.primary_year)
        if key not in seen:
            seen.add(key)
            merged.append(anchor)
    return merged


def _validate_visual_grid(
    section: SectionIR,
    visual: VisualBlock,
    *,
    sec_prose: str | None = None,
    prose_stems_cache: list[frozenset[str] | None] | None = None,
) -> list[GateFinding]:
    findings: list[GateFinding] = []
    if visual.kind == "table":
        if not visual.headers and not visual.rows:
            findings.append(
                GateFinding(
                    code="contract-invalid-visual-grid",
                    severity="blocker",
                    gate_group="contract",
                    section_id=section.section_id,
                    message=f"Table {visual.visual_id!r} has neither headers nor rows.",
                    excerpt=visual.label[:180],
                    remediation="Populate table headers and matching data rows, or remove the empty table.",
                )
            )
            return findings
        expected = len(visual.headers) if visual.headers else len(visual.rows[0])
        for idx, row in enumerate(visual.rows):
            if len(row) != expected:
                findings.append(
                    GateFinding(
                        code="contract-invalid-visual-grid",
                        severity="blocker",
                        gate_group="contract",
                        section_id=section.section_id,
                        message=(
                            f"Table {visual.visual_id!r} row {idx + 1} has {len(row)} columns, "
                            f"expected {expected}."
                        ),
                        excerpt=visual.label[:180],
                        remediation="Ensure every table row matches the header column count.",
                    )
                )
    elif visual.kind == "figure" and visual.chart_type:
        issues: list[str] = []
        if len(visual.headers) < 2:
            issues.append("at least 2 column headers (category + one or more numeric series)")
        elif len(visual.headers) - 1 > MAX_CHART_SERIES:
            issues.append(
                f"at most {MAX_CHART_SERIES} numeric series (got {len(visual.headers) - 1})"
            )
        if len(visual.rows) < 2:
            issues.append("at least 2 data rows")
        elif len(visual.rows) > MAX_CHART_ROWS:
            issues.append(f"at most {MAX_CHART_ROWS} data rows (got {len(visual.rows)})")
        bad_cells: list[str] = []
        for r_idx, row in enumerate(visual.rows, start=1):
            if len(row) < 2:
                bad_cells.append(f"row {r_idx} missing data value")
                continue
            for c_idx, cell in enumerate(row[1:], start=2):
                if parse_chart_numeric_cell(cell) is None:
                    bad_cells.append(f"row {r_idx} col {c_idx} ({cell!r})")
        if bad_cells:
            shown = ", ".join(bad_cells[:3])
            issues.append(f"finite numeric values in every series cell (invalid: {shown})")
        if not _collect_chart_renderable_anchors(visual):
            issues.append(
                "at least one @S# citation anchor in label, caption, source_note, or cells"
            )
        if issues:
            findings.append(
                GateFinding(
                    code="visual-chart-invalid-data",
                    severity="blocker",
                    gate_group="contract",
                    section_id=section.section_id,
                    message=(
                        f"Chart {visual.visual_id!r} ({visual.chart_type}) requires "
                        + "; ".join(issues)
                        + "."
                    ),
                    excerpt=visual.label[:180],
                    remediation=(
                        "Provide 2 to 13 headers (1 category + up to 12 numeric series), "
                        "2 to 100 rows with finite numeric values, and at least one verified "
                        "@S# citation in the label, caption, source_note, or cells."
                    ),
                )
            )

    if visual.label.strip() and visual.caption.strip():
        cap_low = visual.caption.strip().casefold()
        norm_label = " ".join(visual.label.split()).strip(" .:").casefold()
        norm_cap = " ".join(visual.caption.split()).strip(" .:").casefold()
        mismatch_reason = ""
        if visual.kind == "figure" and cap_low.startswith("table "):
            mismatch_reason = "caption starts with 'Table ' on a figure"
        elif visual.kind == "table" and (
            cap_low.startswith("figure ") or cap_low.startswith("fig. ")
        ):
            mismatch_reason = "caption starts with 'Figure ' on a table"
        elif norm_cap == norm_label:
            mismatch_reason = "caption duplicates the visual label verbatim"
        if mismatch_reason:
            findings.append(
                GateFinding(
                    code="visual-figure-title-mismatch",
                    severity="advisory",
                    gate_group="contract",
                    section_id=section.section_id,
                    message=f"Visual {visual.visual_id!r} has a title/caption conflict ({mismatch_reason}).",
                    excerpt=f"{visual.label} | {visual.caption}"[:180],
                    remediation="Give the caption a concise explanatory note that matches the visual kind without repeating the label.",
                )
            )

    if sec_prose is None:
        sec_prose = " ".join(
            unit.text.strip() for para in section.paragraphs for unit in para if unit.text.strip()
        )
    prefix_match = _VISUAL_REF_PREFIX_RE.match(visual.label)
    referenced = False
    if prefix_match is not None and sec_prose:
        kind_word = prefix_match.group(1).casefold()
        num_token = re.escape(prefix_match.group(2))
        if kind_word.startswith("tab"):
            ref_re = re.compile(rf"\btable\s+{num_token}\b", re.IGNORECASE)
        else:
            ref_re = re.compile(rf"\b(?:figure|fig\.?)\s+{num_token}\b", re.IGNORECASE)
        if ref_re.search(sec_prose) is not None:
            referenced = True
    if not referenced:
        stripped_label = strip_citation_markers(_VISUAL_LABEL_STRIP_RE.sub("", visual.label))
        label_stems = {
            w.lower()[:5]
            for w in _WORD_RE.findall(stripped_label)
            if len(w) >= 4 and w.lower() not in _VISUAL_STOPWORDS
        }
        if label_stems and sec_prose:
            if prose_stems_cache is not None and prose_stems_cache[0] is not None:
                prose_stems = prose_stems_cache[0]
            else:
                prose_stems = frozenset(
                    w.lower()[:5]
                    for w in _WORD_RE.findall(strip_citation_markers(sec_prose))
                    if len(w) >= 4
                )
                if prose_stems_cache is not None:
                    prose_stems_cache[0] = prose_stems
            overlap = len(label_stems & prose_stems)
            needed = 1 if len(label_stems) <= 2 else 2
            if overlap >= needed:
                referenced = True
        elif not label_stems and prefix_match is None:
            referenced = True
    if not referenced:
        findings.append(
            GateFinding(
                code="visual-not-referenced-in-prose",
                severity="advisory",
                gate_group="contract",
                section_id=section.section_id,
                message=(
                    f"Visual {visual.label!r} in section {section.section_id} is not referenced "
                    "in that section's prose."
                ),
                excerpt=visual.label[:180],
                remediation="Reference the table or figure explicitly in the surrounding section prose and explain what it shows.",
            )
        )
    return findings


def _normalize_cover_key(key: str) -> str:
    cleaned = key.strip().rstrip(":").strip()
    return _COVER_KEY_SEP_RE.sub(" ", cleaned).casefold()


def blocked_cover_field_keys(cover: CoverSpec) -> list[str]:
    """Return raw cover field keys that violate anonymous marking rules."""
    if not cover.anonymous_marking or not cover.field_values:
        return []
    record: dict[str, Any] = {
        "mapped": True,
        "title_page": {
            "name": "banned",
            "registration": cover.registration_required,
        },
    }
    blocked: list[str] = []
    for raw_key, raw_val in cover.field_values:
        if not raw_val.strip():
            continue
        norm = _normalize_cover_key(raw_key)
        if norm in _IDENTITY_EMAIL_KEYS or _EMAIL_RE.search(raw_val):
            blocked.append(raw_key)
            continue
        mapped_pack: dict[str, Any] = {}
        if norm in _IDENTITY_NAME_KEYS:
            mapped_pack["student_name"] = raw_val
        elif norm in _IDENTITY_NUMBER_KEYS:
            mapped_pack["registration_number"] = raw_val
        if mapped_pack and blocked_identity_keys_from_record(record, mapped_pack):
            blocked.append(raw_key)
    return blocked


def _run_gate2_contract(
    manuscript: ManuscriptIR,
    *,
    contract: AssignmentContract | None,
    evidence: EvidenceCatalog | None,
    word_count: int,
    word_count_acknowledged: bool,
) -> list[GateFinding]:
    findings: list[GateFinding] = []

    if not manuscript.title.strip():
        findings.append(
            GateFinding(
                code="contract-empty-title",
                severity="blocker",
                gate_group="contract",
                message="Manuscript title is empty.",
                remediation="Provide a clear assignment title matching the brief.",
            )
        )

    if not manuscript.sections:
        findings.append(
            GateFinding(
                code="contract-empty-sections",
                severity="blocker",
                gate_group="contract",
                message="Manuscript contains no sections.",
                remediation="Add at least one drafted section before compiling.",
            )
        )
    elif word_count == 0:
        findings.append(
            GateFinding(
                code="contract-empty-body",
                severity="blocker",
                gate_group="contract",
                message="Manuscript body has zero words.",
                remediation="Draft body prose inside the manuscript sections.",
            )
        )

    for section in manuscript.sections:
        if section.heading_locked_by_outline and not section.heading.strip():
            findings.append(
                GateFinding(
                    code="contract-locked-heading-empty",
                    severity="blocker",
                    gate_group="contract",
                    section_id=section.section_id,
                    message=f"Locked outline section {section.section_id} is missing its heading.",
                    remediation="Restore the locked heading from the student outline.",
                )
            )
        if section.visuals:
            sec_prose = " ".join(
                unit.text.strip()
                for para in section.paragraphs
                for unit in para
                if unit.text.strip()
            )
            prose_stems_cache: list[frozenset[str] | None] = [None]
            for visual in section.visuals:
                findings.extend(
                    _validate_visual_grid(
                        section,
                        visual,
                        sec_prose=sec_prose,
                        prose_stems_cache=prose_stems_cache,
                    )
                )

    if contract is not None:
        band = contract.word_band
        if word_count < band.min_words:
            if word_count_acknowledged:
                findings.append(
                    GateFinding(
                        code="contract-word-count-acknowledged",
                        severity="advisory",
                        gate_group="contract",
                        message=(
                            f"Word count ({word_count}) is below minimum ({band.min_words}) "
                            "and was explicitly acknowledged."
                        ),
                    )
                )
            else:
                findings.append(
                    GateFinding(
                        code="contract-word-count-low",
                        severity="blocker",
                        gate_group="contract",
                        message=(
                            f"Word count ({word_count}) is below the contract minimum "
                            f"({band.min_words} words; target {band.target_words})."
                        ),
                        remediation="Expand analytical sections with verified evidence to enter the word band.",
                    )
                )
        elif word_count > band.max_words:
            if word_count_acknowledged:
                findings.append(
                    GateFinding(
                        code="contract-word-count-acknowledged",
                        severity="advisory",
                        gate_group="contract",
                        message=(
                            f"Word count ({word_count}) exceeds maximum ({band.max_words}) "
                            "and was explicitly acknowledged."
                        ),
                    )
                )
            else:
                findings.append(
                    GateFinding(
                        code="contract-word-count-high",
                        severity="blocker",
                        gate_group="contract",
                        message=(
                            f"Word count ({word_count}) exceeds the contract maximum "
                            f"({band.max_words} words; target {band.target_words})."
                        ),
                        remediation="Tighten repetitive prose so the body fits inside the word band.",
                    )
                )

        if contract.required_headings:
            present_exact = {
                " ".join(s.heading.split()).casefold()
                for s in manuscript.sections
                if s.heading.strip()
            }
            present_norm = {
                _normalize_heading_key(s.heading) for s in manuscript.sections if s.heading.strip()
            }
            for req in contract.required_headings:
                req_exact = " ".join(req.split()).casefold()
                req_norm = _normalize_heading_key(req)
                if req_exact not in present_exact and req_norm not in present_norm:
                    findings.append(
                        GateFinding(
                            code="contract-missing-heading",
                            severity="blocker",
                            gate_group="contract",
                            message=f"Required heading {req!r} is missing from the manuscript.",
                            remediation=f"Add a section headed {req!r} as required by the assignment contract.",
                        )
                    )

        # Minimum verified active sources floor
        if word_count > 0:
            active_count = len(evidence.active_records()) if evidence is not None else 0
            if active_count < contract.gather_floor:
                findings.append(
                    GateFinding(
                        code="contract-insufficient-sources",
                        severity="blocker",
                        gate_group="contract",
                        message=(
                            f"Only {active_count} active verified source(s) are recorded, "
                            f"below the contract minimum of {contract.gather_floor}."
                        ),
                        remediation=(
                            f"Download, open, and verify at least {contract.gather_floor} "
                            "non-retracted sources before compiling."
                        ),
                    )
                )

        # Genre structural sanity
        if manuscript.sections and word_count > 0:
            headings = [s.heading.strip() for s in manuscript.sections if s.heading.strip()]
            lowered_headings = {_normalize_heading_key(h) for h in headings}
            if contract.genre == "report":
                if not headings or (
                    len(headings) == 2 and lowered_headings <= _ESSAY_ONLY_HEADINGS
                ):
                    findings.append(
                        GateFinding(
                            code="contract-genre-structure",
                            severity="blocker",
                            gate_group="contract",
                            message=(
                                "Report genre requires structured analytical report headings rather "
                                "than essay-only Introduction/Conclusion headings."
                            ),
                            remediation=(
                                "Add analytical report section headings matching the assignment brief."
                            ),
                        )
                    )
            elif contract.genre == "reflective_diary":
                body_text = " ".join(
                    unit.text
                    for sec in manuscript.sections
                    for para in sec.paragraphs
                    for unit in para
                    if unit.text.strip()
                )
                has_diary_heading = any(_DIARY_HEADING_RE.search(h) for h in headings)
                has_first_person = bool(_FIRST_PERSON_RE.search(body_text))
                if not has_diary_heading and not has_first_person:
                    findings.append(
                        GateFinding(
                            code="contract-genre-structure",
                            severity="blocker",
                            gate_group="contract",
                            message=(
                                "Reflective diary genre requires dated/numbered reflective entries "
                                "or first-person reflective prose."
                            ),
                            remediation=(
                                "Structure the draft as reflective diary entries with first-person "
                                "reflection matching the brief."
                            ),
                        )
                    )

        # Cover-page required fields & anonymous marking
        cover = contract.cover_spec
        if cover.required_fields:
            provided_map = {
                _normalize_cover_key(k): v.strip() for k, v in cover.field_values if v.strip()
            }
            for req_field in cover.required_fields:
                req_key = _normalize_cover_key(req_field)
                if not provided_map.get(req_key):
                    findings.append(
                        GateFinding(
                            code="contract-missing-cover-field",
                            severity="blocker",
                            gate_group="contract",
                            message=(
                                f"Required cover-page field {req_field!r} has no value in the "
                                "assignment contract."
                            ),
                            remediation=(
                                f"Provide a value for {req_field!r} on the cover specification "
                                "before compiling."
                            ),
                        )
                    )

        if cover.anonymous_marking:
            for bad_key in blocked_cover_field_keys(cover):
                findings.append(
                    GateFinding(
                        code="contract-anonymous-marking-violation",
                        severity="blocker",
                        gate_group="contract",
                        message=(
                            f"Cover-page field {bad_key!r} is forbidden under anonymous marking."
                        ),
                        remediation=(
                            "Remove identifying personal details (such as name or email) from "
                            "the cover page for anonymous marking."
                        ),
                    )
                )
            front_chunks: list[str] = []
            if manuscript.title.strip():
                front_chunks.append(manuscript.title)
            if manuscript.sections:
                first_sec = manuscript.sections[0]
                if first_sec.paragraphs:
                    front_chunks.append(
                        " ".join(u.text for u in first_sec.paragraphs[0] if u.text.strip())
                    )
            front_text = "\n".join(front_chunks)
            if _ANON_HEADER_LINE_RE.search(front_text) or _EMAIL_RE.search(front_text):
                findings.append(
                    GateFinding(
                        code="contract-anonymous-marking-violation",
                        severity="blocker",
                        gate_group="contract",
                        message=(
                            "Manuscript opening or title contains personal identifying information "
                            "forbidden under anonymous marking."
                        ),
                        remediation=(
                            "Remove student name headers or email addresses from the title and "
                            "opening lines."
                        ),
                    )
                )

    return findings


def _has_student_source_notes(manuscript: ManuscriptIR) -> bool:
    if manuscript.seed_notes:
        return True
    for section in manuscript.sections:
        for para in section.paragraphs:
            for unit in para:
                if unit.source_note_text and unit.source_note_text.strip():
                    return True
    return False


def run_unified_gates(
    manuscript: ManuscriptIR,
    *,
    contract: AssignmentContract | None = None,
    evidence: EvidenceCatalog | None = None,
    claim_graph: ClaimGraph | None = None,
    profile: StylometricProfile | None = None,
    gathered_texts: Sequence[str] | None = None,
    source_texts_by_id: Mapping[str, str] | None = None,
    edge_stripped_source_texts_by_id: Mapping[str, str] | None = None,
    disk_blockers: Sequence[GateFinding] = (),
    word_count_acknowledged: bool = False,
    use_default_stylometry_profile: bool = True,
) -> GateReport:
    """Run all 4 deterministic gate groups in a single pass on ``manuscript``."""
    exclude_cites = contract.word_band.exclude_in_text_citations if contract is not None else False
    para_entries = _collect_para_entries(manuscript)
    word_count = _count_words_from_paras(para_entries, exclude_in_text_citations=exclude_cites)

    # Gate 1 — Citation & Source Integrity
    gate1_findings, cited_ids = _run_gate1_citations(
        manuscript,
        contract=contract,
        evidence=evidence,
        claim_graph=claim_graph,
        gathered_texts=gathered_texts,
        source_texts_by_id=source_texts_by_id,
        edge_stripped_source_texts_by_id=edge_stripped_source_texts_by_id,
        disk_blockers=disk_blockers,
        para_entries=para_entries,
    )

    # Gate 2 — Contract & Structure
    gate2_findings = _run_gate2_contract(
        manuscript,
        contract=contract,
        evidence=evidence,
        word_count=word_count,
        word_count_acknowledged=word_count_acknowledged,
    )

    # Gate 3 — Student-Voice & Anti-Inflation Guard
    gate3_findings: list[GateFinding] = []
    if profile is not None or _has_student_source_notes(manuscript):
        voice_profile = profile if profile is not None else standard_profile()
        gate3_findings = audit_student_voice_preservation(manuscript, voice_profile)

    # Gate 4 — Sliding-Window Stylometric, Anti-Template & Mechanical Consistency Audit
    # Always runs whenever the manuscript has prose (falling back to standard_profile()
    # when no student voice profile is saved).
    gate4_findings: list[GateFinding] = []
    if word_count > 0 and (profile is not None or use_default_stylometry_profile):
        gate4_findings = list(
            audit_stylometry(
                manuscript,
                profile if profile is not None else standard_profile(),
            )
        )
    if word_count > 0:
        gate4_findings.extend(audit_mechanical_consistency(manuscript))

    all_findings = [*gate1_findings, *gate2_findings, *gate3_findings, *gate4_findings]
    blockers = tuple(f for f in all_findings if f.severity == "blocker")
    advisories = tuple(f for f in all_findings if f.severity == "advisory")
    polish_highlights = tuple(top_polish_highlights([*gate3_findings, *gate4_findings], limit=5))

    return GateReport(
        ir_sha256=manuscript.ir_sha256,
        passed=len(blockers) == 0,
        blockers=blockers,
        advisories=advisories,
        polish_highlights=polish_highlights,
        word_count=word_count,
        cited_ids=cited_ids,
    )
