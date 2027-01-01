"""Pure draft-usage, claim-backing, review-note, and short-citation helpers."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final, Literal

from essay_ui._model_helpers import (
    as_mapping,
    as_seq,
    clean_opt_str,
    clean_str,
)
from essay_ui._sources_types import (
    SourceDraftCitation,
    SourceReviewNote,
    SourceStatus,
    SourceUsageClaim,
    SourceUsageSection,
    SourceVerificationStatus,
)

MAX_DRAFT_CITATIONS_PER_SOURCE: Final[int] = 12
MAX_DRAFT_CITATION_CHARS: Final[int] = 400

_SOURCE_ID_NUM_RE: Final[re.Pattern[str]] = re.compile(r"\AS([1-9]\d{0,9})\Z")
_MARKER_RE: Final[re.Pattern[str]] = re.compile(r"@(S[1-9]\d*)(?![0-9A-Za-z_])")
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
_KNOWN_ORGS: Final[frozenset[str]] = frozenset(
    {
        "amnesty international",
        "chatham house",
        "world bank",
        "the world bank",
        "world bank group",
    }
)
_CORP_CONNECTOR_TOKENS: Final[frozenset[str]] = frozenset(
    {"of", "for", "the", "and", "&", "on", "in", "at", "by", "to"}
)


def _is_obvious_corporate_author(cleaned: str) -> bool:
    tokens = cleaned.split()
    if not tokens:
        return False
    if cleaned.casefold() in _KNOWN_ORGS:
        return True
    letters = [ch for ch in cleaned if ch.isalpha()]
    if len(letters) >= 2 and all(ch.isupper() for ch in letters):
        return True
    if _CORP_AUTHOR_WORD_RE.search(cleaned) is not None:
        return True
    return len(tokens) >= 3 and any(
        tok.casefold() in _CORP_CONNECTOR_TOKENS for tok in tokens[1:-1]
    )


def _author_surname(author: str) -> str:
    cleaned = " ".join(author.split()).strip().rstrip(",").strip()
    if not cleaned:
        return ""
    if _is_obvious_corporate_author(cleaned):
        return cleaned
    if "," in cleaned:
        return cleaned.split(",", 1)[0].strip()
    parts = cleaned.split()
    return parts[-1] if parts else cleaned


def short_citation(source_id: str, authors: tuple[str, ...], year: str) -> str:
    surnames = [s for s in (_author_surname(a) for a in authors) if s]
    year_text = year.strip() or "n.d."
    if not surnames:
        return f"{source_id} ({year_text})"
    if len(surnames) == 1:
        lead = surnames[0]
    elif len(surnames) == 2:
        lead = f"{surnames[0]} & {surnames[1]}"
    else:
        lead = f"{surnames[0]} et al."
    return f"{lead} ({year_text})"


def source_sort_key(source_id: str) -> tuple[int, int, str]:
    match = _SOURCE_ID_NUM_RE.match(source_id)
    if match:
        return (0, int(match.group(1)), source_id)
    return (1, 0, source_id)


def _bound_citation_text(raw: str) -> str:
    collapsed = " ".join(raw.split())
    if len(collapsed) > MAX_DRAFT_CITATION_CHARS:
        return f"{collapsed[: MAX_DRAFT_CITATION_CHARS - 1]}…"
    return collapsed


def _record_page_order(pages_by_sid: dict[str, list[str]], sid: str, page: str | None) -> None:
    sid_pages = pages_by_sid.setdefault(sid, [])
    if page is not None and page not in sid_pages:
        sid_pages.append(page)


class _DraftUsageCollector:
    def __init__(self) -> None:
        self.section_headings: dict[str, str] = {}
        self._per_source: dict[str, dict[str, tuple[str, list[str], set[str], list[int]]]] = {}
        self._citations_by_source: dict[str, list[SourceDraftCitation]] = {}

    def _record(self, source_id: str, sec_id: str, heading: str, page: str | None) -> None:
        sec_map = self._per_source.setdefault(source_id, {})
        entry = sec_map.get(sec_id)
        if entry is None:
            entry = (heading, [], set(), [0])
            sec_map[sec_id] = entry
        _, pages, seen, counter = entry
        counter[0] += 1
        if page is not None and page not in seen:
            seen.add(page)
            pages.append(page)

    def _append_citation(
        self,
        source_id: str,
        sec_id: str,
        heading: str,
        sentence_id: str | None,
        text: str,
        pages: list[str],
        kind: Literal["sentence", "visual"],
    ) -> None:
        if not text:
            return
        bucket = self._citations_by_source.setdefault(source_id, [])
        if len(bucket) >= MAX_DRAFT_CITATIONS_PER_SOURCE:
            return
        bucket.append(
            SourceDraftCitation(
                section_id=sec_id,
                section_heading=heading,
                sentence_id=sentence_id,
                text=text,
                page=", ".join(pages) if pages else None,
                kind=kind,
            )
        )

    def _collect_anchors(
        self,
        raw_anchors: object,
        sec_id: str,
        heading: str,
        pages_by_sid: dict[str, list[str]],
    ) -> set[str]:
        anchor_ids: set[str] = set()
        for raw_anchor in as_seq(raw_anchors):
            anchor = as_mapping(raw_anchor)
            if anchor is None:
                continue
            sid = clean_str(anchor.get("source_id")).strip()
            if not sid:
                continue
            page = clean_opt_str(anchor.get("page"))
            anchor_ids.add(sid)
            self._record(sid, sec_id, heading, page)
            _record_page_order(pages_by_sid, sid, page)
        return anchor_ids

    def _collect_markers(
        self,
        text: str,
        already_locked: set[str],
        sec_id: str,
        heading: str,
        pages_by_sid: dict[str, list[str]],
    ) -> None:
        for match in _MARKER_RE.finditer(text):
            sid = match.group(1)
            if sid not in already_locked:
                self._record(sid, sec_id, heading, None)
                _record_page_order(pages_by_sid, sid, None)

    def _process_sentence_unit(self, raw_unit: object, sec_id: str, heading: str) -> None:
        unit = as_mapping(raw_unit)
        if unit is None:
            return
        pages_by_sid: dict[str, list[str]] = {}
        locked_ids = self._collect_anchors(
            unit.get("locked_citations"), sec_id, heading, pages_by_sid
        )
        text = clean_str(unit.get("text"))
        self._collect_markers(text, locked_ids, sec_id, heading, pages_by_sid)
        cleaned_text = _bound_citation_text(text)
        if not cleaned_text:
            return
        unit_id = clean_opt_str(unit.get("sentence_id"))
        for sid, sid_pages in pages_by_sid.items():
            self._append_citation(
                sid, sec_id, heading, unit_id, cleaned_text, sid_pages, "sentence"
            )

    def _process_visual(self, raw_visual: object, sec_id: str, heading: str) -> None:
        visual = as_mapping(raw_visual)
        if visual is None:
            return
        pages_by_sid: dict[str, list[str]] = {}
        label_ids = self._collect_anchors(
            visual.get("label_citations"), sec_id, heading, pages_by_sid
        )
        caption = clean_str(visual.get("caption"))
        label = clean_str(visual.get("label"))
        source_note = clean_str(visual.get("source_note"))
        self._collect_markers(
            " ".join((label, caption, source_note)), label_ids, sec_id, heading, pages_by_sid
        )
        chosen_raw = next((part for part in (caption, label, source_note) if part.strip()), "")
        cleaned_visual = _bound_citation_text(chosen_raw)
        if not cleaned_visual:
            return
        visual_id = clean_opt_str(visual.get("visual_id"))
        for sid, sid_pages in pages_by_sid.items():
            self._append_citation(
                sid, sec_id, heading, visual_id, cleaned_visual, sid_pages, "visual"
            )

    def process_section(self, raw_sec: object) -> None:
        sec = as_mapping(raw_sec)
        if sec is None:
            return
        sec_id = clean_str(sec.get("section_id")).strip()
        heading = clean_str(sec.get("heading")).strip()
        if sec_id:
            self.section_headings[sec_id] = heading
        for raw_para in as_seq(sec.get("paragraphs")):
            for raw_unit in as_seq(raw_para):
                self._process_sentence_unit(raw_unit, sec_id, heading)
        for raw_visual in as_seq(sec.get("visuals")):
            self._process_visual(raw_visual, sec_id, heading)

    def finalize(
        self,
    ) -> tuple[
        dict[str, tuple[SourceUsageSection, ...]],
        dict[str, str],
        dict[str, tuple[SourceDraftCitation, ...]],
    ]:
        sections_by_source: dict[str, tuple[SourceUsageSection, ...]] = {}
        for sid, sec_map in self._per_source.items():
            sections_by_source[sid] = tuple(
                SourceUsageSection(
                    section_id=sec_id,
                    heading=heading,
                    pages=tuple(pages),
                    citation_count=counter[0],
                )
                for sec_id, (heading, pages, _seen, counter) in sec_map.items()
            )
        citations_by_source = {
            sid: tuple(items) for sid, items in self._citations_by_source.items()
        }
        return sections_by_source, self.section_headings, citations_by_source


def collect_draft_usage(
    manuscript_map: Mapping[str, Any] | None,
) -> tuple[
    dict[str, tuple[SourceUsageSection, ...]],
    dict[str, str],
    dict[str, tuple[SourceDraftCitation, ...]],
]:
    if manuscript_map is None:
        return {}, {}, {}
    collector = _DraftUsageCollector()
    for raw_sec in as_seq(manuscript_map.get("sections")):
        collector.process_section(raw_sec)
    return collector.finalize()


def compute_verification_status(
    *,
    status: SourceStatus,
    review_notes: tuple[SourceReviewNote, ...],
    review_passed: bool | None,
    review_is_current: bool,
) -> SourceVerificationStatus | None:
    if review_notes:
        return "review_flagged"
    if status != "cited":
        return None
    if review_passed is None:
        return "unreviewed"
    if not review_is_current:
        return "review_outdated"
    if review_passed:
        return "reviewed_supported"
    return "review_no_flags"


def collect_planned_claims(
    claim_graph_map: Mapping[str, Any] | None,
    section_headings: Mapping[str, str],
    *,
    use_localized: bool = False,
) -> dict[str, tuple[SourceUsageClaim, ...]]:
    if claim_graph_map is None:
        return {}

    per_source: dict[str, list[SourceUsageClaim]] = {}
    for raw_node in as_seq(claim_graph_map.get("nodes")):
        node = as_mapping(raw_node)
        if node is None:
            continue
        claim_id = clean_str(node.get("claim_id")).strip()
        sec_id = clean_str(node.get("section_id")).strip()
        loc_heading = clean_str(node.get("heading_localized")).strip() if use_localized else ""
        heading = loc_heading or section_headings.get(sec_id, "")
        move = clean_str(node.get("rhetorical_move")).strip()
        loc_claim = clean_str(node.get("claim_text_localized")).strip() if use_localized else ""
        claim_text = loc_claim or clean_str(node.get("claim_text")).strip()
        for raw_ref in as_seq(node.get("evidence_refs")):
            ref = as_mapping(raw_ref)
            if ref is None:
                continue
            sid = clean_str(ref.get("source_id")).strip()
            if not sid:
                continue
            per_source.setdefault(sid, []).append(
                SourceUsageClaim(
                    claim_id=claim_id,
                    section_id=sec_id,
                    section_heading=heading,
                    rhetorical_move=move,
                    claim_text=claim_text,
                    page=clean_opt_str(ref.get("page")),
                    quote_or_fact=clean_str(ref.get("quote_or_fact")).strip(),
                )
            )
    return {sid: tuple(items) for sid, items in per_source.items()}


def collect_review_notes(
    verdict_map: Mapping[str, Any] | None,
) -> dict[str, tuple[SourceReviewNote, ...]]:
    if verdict_map is None:
        return {}

    per_source: dict[str, list[SourceReviewNote]] = {}
    for raw_note in as_seq(verdict_map.get("claim_support_notes")):
        note = as_mapping(raw_note)
        if note is None or clean_str(note.get("severity")).strip() == "supported":
            continue
        sid = clean_str(note.get("source_id")).strip()
        if not sid:
            continue
        per_source.setdefault(sid, []).append(
            SourceReviewNote(
                section_id=clean_str(note.get("section_id")).strip(),
                sentence_id=clean_opt_str(note.get("sentence_id")),
                severity=clean_str(note.get("severity"), "advisory").strip() or "advisory",
                essay_claim=clean_str(note.get("essay_claim")).strip(),
                source_says=clean_str(note.get("source_says")).strip(),
                suggested_fix=clean_str(note.get("suggested_fix")).strip(),
            )
        )
    return {sid: tuple(items) for sid, items in per_source.items()}


def _split_pages(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(token for part in raw.split(",") if (token := part.strip()))


def match_planned_claim_backing(
    cit: SourceDraftCitation,
    planned_claims: tuple[SourceUsageClaim, ...],
) -> tuple[str, str | None]:
    with_backing = [c for c in planned_claims if c.quote_or_fact.strip()]
    if not with_backing:
        return "", None
    in_section = [c for c in with_backing if cit.section_id and c.section_id == cit.section_id]
    cit_pages = _split_pages(cit.page)
    if cit_pages:
        cit_page_set = set(cit_pages)
        for claim in in_section:
            if cit_page_set.intersection(_split_pages(claim.page)):
                return claim.quote_or_fact.strip(), claim.page
        if len(in_section) == 1 and not _split_pages(in_section[0].page):
            return in_section[0].quote_or_fact.strip(), in_section[0].page
        if not in_section:
            by_page = [
                claim
                for claim in with_backing
                if cit_page_set.intersection(_split_pages(claim.page))
            ]
            if len(by_page) == 1:
                return by_page[0].quote_or_fact.strip(), by_page[0].page
        return "", None
    if len(in_section) == 1:
        return in_section[0].quote_or_fact.strip(), in_section[0].page
    return "", None


def attach_backing_quotes(
    raw_draft_citations: tuple[SourceDraftCitation, ...],
    planned_claims: tuple[SourceUsageClaim, ...],
) -> tuple[SourceDraftCitation, ...]:
    return tuple(
        SourceDraftCitation(
            section_id=cit.section_id,
            section_heading=cit.section_heading,
            sentence_id=cit.sentence_id,
            text=cit.text,
            page=cit.page,
            kind=cit.kind,
            backing_quote=backing_quote,
            backing_page=backing_page,
        )
        for cit in raw_draft_citations
        for backing_quote, backing_page in (match_planned_claim_backing(cit, planned_claims),)
    )
