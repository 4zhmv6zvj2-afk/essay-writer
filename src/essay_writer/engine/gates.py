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
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from essay_writer.citations.textutil import count_words, is_reference_heading, sentences
from essay_writer.citations.writer_markers import check_writer_text, parse_markers
from essay_writer.domain.ir import (
    AssignmentContract,
    CitationAnchor,
    EvidenceCatalog,
    GateFinding,
    ManuscriptIR,
    SectionIR,
    StylometricProfile,
    VisualBlock,
)
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.domain.stylometry import (
    audit_student_voice_preservation,
    audit_stylometry,
    standard_profile,
    top_polish_highlights,
)

_PAGE_RANGE_SEP_RE: Final[re.Pattern[str]] = re.compile(r"\s*[-–—]\s*")
_LEADING_HEADING_NUM_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:#{1,6}\s+)?(?:\d+(?:\.\d+){0,3}\.?[)\s]+)"
)
_DOTTED_PAIR: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"(?i)\be\.\s+g\."), "e.g."),
    (re.compile(r"(?i)\bi\.\s+e\."), "i.e."),
)
_FRAGMENT_SENTENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)^(?:[a-z]\.|e\.g\.|i\.e\.|etc\.|et\s+al\.|cf\.|vs\.)$"
)
_NON_LETTER_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z]+")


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


def count_manuscript_words(
    manuscript: ManuscriptIR,
    *,
    exclude_in_text_citations: bool = False,
) -> int:
    """Canonical body word counter for ManuscriptIR (excludes title and headings)."""
    total = 0
    for section in manuscript.sections:
        for para in section.paragraphs:
            para_text = " ".join(unit.text.strip() for unit in para if unit.text.strip())
            if para_text:
                total += count_words(para_text, exclude_citations=exclude_in_text_citations)
    return total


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
    merged: list[CitationAnchor] = []
    seen: set[tuple[str, str | None]] = set()
    for anchor in (*locked, *extract_citation_anchors(text)):
        key = (anchor.source_id, anchor.page)
        if key not in seen:
            seen.add(key)
            merged.append(anchor)
    return merged


def _collect_visual_anchors(visual: VisualBlock) -> list[CitationAnchor]:
    merged: list[CitationAnchor] = []
    seen: set[tuple[str, str | None]] = set()
    candidates: list[CitationAnchor] = [
        *visual.label_citations,
        *extract_citation_anchors(visual.label),
    ]
    for cell in visual.headers:
        candidates.extend(extract_citation_anchors(cell))
    for row in visual.rows:
        for cell in row:
            candidates.extend(extract_citation_anchors(cell))
    for anchor in candidates:
        key = (anchor.source_id, anchor.page)
        if key not in seen:
            seen.add(key)
            merged.append(anchor)
    return merged


def _pages_in_printed(page_spec: str, printed_pages: frozenset[str]) -> list[str]:
    """Return any cited page numbers not found in ``printed_pages``."""
    raw = page_spec.strip()
    if not raw:
        return []
    if raw in printed_pages:
        return []
    parts = [p.strip() for p in _PAGE_RANGE_SEP_RE.split(raw) if p.strip()]
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        start_num, end_num = int(parts[0]), int(parts[1])
        if start_num <= end_num and (end_num - start_num) <= 50:
            missing = [str(n) for n in range(start_num, end_num + 1) if str(n) not in printed_pages]
            return missing
        return [p for p in parts if p not in printed_pages]
    return [p for p in parts if p not in printed_pages]


def _quote_spans(body: str) -> list[tuple[int, int]]:
    """Linear-time scan returning inner spans of straight and curly double quotes."""
    spans: list[tuple[int, int]] = []
    open_pos: int | None = None
    expected_close: str | None = None
    for idx, ch in enumerate(body):
        if open_pos is None:
            if ch == '"':
                open_pos = idx + 1
                expected_close = '"'
            elif ch == "“":
                open_pos = idx + 1
                expected_close = "”"
        elif ch == expected_close:
            spans.append((open_pos, idx))
            open_pos = None
            expected_close = None
    return spans


def _inside_quote(spans: Sequence[tuple[int, int]], start: int, end: int) -> bool:
    return any(left <= start and end <= right for left, right in spans)


def _wrapped_in_quotes(body: str, start: int, end: int) -> bool:
    if start < 1 or end >= len(body):
        return False
    return body[start - 1] in '"“' and body[end] in '"”'


def _rejoin_dotted(text: str) -> str:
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
) -> list[GateFinding]:
    """Flag unquoted exact sentences copied from gathered PDF/brief texts."""
    gathered_sentences: list[str] = []
    seen_gathered: set[str] = set()
    for raw_text in gathered_texts:
        if not isinstance(raw_text, str) or not raw_text.strip():
            continue
        for sent in sentences(_rejoin_dotted(raw_text)):
            if sent in seen_gathered or _is_fragment_sentence(sent):
                continue
            seen_gathered.add(sent)
            gathered_sentences.append(sent)
    if not gathered_sentences:
        return []

    findings: list[GateFinding] = []
    flagged_sentences: set[str] = set()

    for section in manuscript.sections:
        for para in section.paragraphs:
            non_quote_units = [u for u in para if u.origin != "quote"]
            if not non_quote_units:
                continue
            para_text = " ".join(u.text.strip() for u in non_quote_units if u.text.strip())
            if not para_text:
                continue
            spans = _quote_spans(para_text)
            for g_sent in gathered_sentences:
                if g_sent in flagged_sentences:
                    continue
                cursor = 0
                while True:
                    at = para_text.find(g_sent, cursor)
                    if at < 0:
                        break
                    end = at + len(g_sent)
                    if (
                        not _inside_quote(spans, at, end)
                        and not _wrapped_in_quotes(para_text, at, end)
                        and not _short_mid_token(para_text, at, end)
                    ):
                        flagged_sentences.add(g_sent)
                        hit_unit = next(
                            (u for u in non_quote_units if g_sent in u.text),
                            non_quote_units[0],
                        )
                        findings.append(
                            GateFinding(
                                code="citation-unquoted-exact",
                                severity="blocker",
                                gate_group="citation",
                                section_id=section.section_id,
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
                        break
                    cursor = at + 1
    return findings


def _check_writer_marker_text(
    text: str,
    marker_sources: Sequence[dict[str, Any]],
    *,
    section_id: str,
    sentence_id: str | None,
) -> list[GateFinding]:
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
        return findings

    issue = check_writer_text(
        text,
        marker_sources,
        require_known_ids=False,
        forbid_author_year=True,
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
    return findings


def _audit_anchor(
    anchor: CitationAnchor,
    *,
    evidence: EvidenceCatalog | None,
    rejected_ids: frozenset[str],
    section_id: str,
    sentence_id: str | None,
    excerpt: str,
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
    if evidence is not None:
        rec = evidence.get(sid)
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
            if anchor.page and rec.printed_pages:
                printed_set = frozenset(p.strip() for p in rec.printed_pages if p.strip())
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
    return findings


def _run_gate1_citations(
    manuscript: ManuscriptIR,
    *,
    evidence: EvidenceCatalog | None,
    gathered_texts: Sequence[str] | None,
) -> tuple[list[GateFinding], tuple[str, ...]]:
    findings: list[GateFinding] = []
    cited_order: list[str] = []
    cited_seen: set[str] = set()
    rejected_ids = frozenset(manuscript.rejected_source_ids)
    marker_sources = _evidence_to_marker_sources(evidence)

    def _record_cited(source_id: str) -> None:
        if source_id not in cited_seen:
            cited_seen.add(source_id)
            cited_order.append(source_id)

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

        for para in section.paragraphs:
            for unit in para:
                findings.extend(
                    _check_writer_marker_text(
                        unit.text,
                        marker_sources,
                        section_id=section.section_id,
                        sentence_id=unit.sentence_id,
                    )
                )
                anchors = _collect_unit_anchors(unit.locked_citations, unit.text)
                for anchor in anchors:
                    _record_cited(anchor.source_id)
                    findings.extend(
                        _audit_anchor(
                            anchor,
                            evidence=evidence,
                            rejected_ids=rejected_ids,
                            section_id=section.section_id,
                            sentence_id=unit.sentence_id,
                            excerpt=unit.text,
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
            for anchor in _collect_visual_anchors(visual):
                _record_cited(anchor.source_id)
                findings.extend(
                    _audit_anchor(
                        anchor,
                        evidence=evidence,
                        rejected_ids=rejected_ids,
                        section_id=section.section_id,
                        sentence_id=None,
                        excerpt=visual.label,
                    )
                )

    if gathered_texts:
        findings.extend(_audit_unquoted_exact(manuscript, gathered_texts))

    return findings, tuple(cited_order)


def _normalize_heading_key(heading: str) -> str:
    collapsed = " ".join(heading.strip().split())
    stripped = _LEADING_HEADING_NUM_RE.sub("", collapsed).strip()
    return (stripped or collapsed).casefold()


def _validate_visual_grid(section: SectionIR, visual: VisualBlock) -> list[GateFinding]:
    findings: list[GateFinding] = []
    if visual.kind != "table":
        return findings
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
    return findings


def _run_gate2_contract(
    manuscript: ManuscriptIR,
    *,
    contract: AssignmentContract | None,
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
        for visual in section.visuals:
            findings.extend(_validate_visual_grid(section, visual))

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
    profile: StylometricProfile | None = None,
    gathered_texts: Sequence[str] | None = None,
    word_count_acknowledged: bool = False,
    use_default_stylometry_profile: bool = False,
) -> GateReport:
    """Run all 4 deterministic gate groups in a single pass on ``manuscript``."""
    exclude_cites = contract.word_band.exclude_in_text_citations if contract is not None else False
    word_count = count_manuscript_words(manuscript, exclude_in_text_citations=exclude_cites)

    # Gate 1 — Citation & Source Integrity
    gate1_findings, cited_ids = _run_gate1_citations(
        manuscript,
        evidence=evidence,
        gathered_texts=gathered_texts,
    )

    # Gate 2 — Contract & Structure
    gate2_findings = _run_gate2_contract(
        manuscript,
        contract=contract,
        word_count=word_count,
        word_count_acknowledged=word_count_acknowledged,
    )

    # Gate 3 — Student-Voice & Anti-Inflation Guard
    gate3_findings: list[GateFinding] = []
    if profile is not None or _has_student_source_notes(manuscript):
        voice_profile = profile if profile is not None else standard_profile()
        gate3_findings = audit_student_voice_preservation(manuscript, voice_profile)

    # Gate 4 — Sliding-Window Stylometric & Anti-Template Audit
    gate4_findings: list[GateFinding] = []
    if profile is not None:
        gate4_findings = audit_stylometry(manuscript, profile)
    elif use_default_stylometry_profile:
        gate4_findings = audit_stylometry(manuscript, standard_profile())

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
