"""Citation-to-reference matching, enrichment, and text replacement helpers for Camp Cite convert()."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Final

from camp_cite._docx_csl_json import (
    enrich_card_from_csl_json,
    resolve_unparsed_reference_from_csl_json,
)
from camp_cite.coerce import normalize_source_type
from camp_cite.docx_io import DocxSpanReplacement
from camp_cite.identifiers import canonical_doi
from camp_cite.model import (
    MetadataResolver,
    ParseCandidate,
    ReferenceEntry,
    SourceCard,
    SourceType,
    TextRun,
)
from camp_cite.names import fold_sort_text, is_organisation_name
from camp_cite.styles._parse_common import lead_author_key, org_acronym
from camp_cite.styles.base import StylePlugin

_ET_AL_RE: Final[re.Pattern[str]] = re.compile(r"\bet\s++al\.?", re.IGNORECASE)
_INIT_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[\s.\-\u2010\u2011\u2012\u2013]+")
_STACKED_CAPS_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z]{2,5}$")
_LEADING_INIT_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:[A-Z\u00C0-\u00D6\u00D8-\u00DE]\.(?:[-\u2010\u2011][A-Z\u00C0-\u00D6\u00D8-\u00DE]\.)?\s++)+(?=[A-Za-z\u00C0-\u024F])"
    r"|(?:[A-Z\u00C0-\u00D6\u00D8-\u00DE](?:[-\u2010\u2011][A-Z\u00C0-\u00D6\u00D8-\u00DE])?\s++)+(?=(?:[a-z\u00DF-\u00FF]{1,6}\s++)*+[A-Z\u00C0-\u024F][a-z\u00C0-\u024F'\u2019-]))"
)
_INVERTED_INITS_ONLY_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:[A-Z\u00C0-\u00D6\u00D8-\u00DE]\.?(?:[-\u2010\u2011][A-Z\u00C0-\u00D6\u00D8-\u00DE]\.?)?\s*+){1,5}$"
)
_PLAIN_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9\u00C0-\u024F']+")


def _card_all_surnames_folded(card: SourceCard) -> tuple[str, ...]:
    creators = card.authors if card.authors else card.editors
    out: list[str] = []
    for c in creators:
        name = c.literal.strip() if c.is_organisation else c.family.strip()
        key = lead_author_key(name)
        if key:
            out.append(key)
    return tuple(out)


def _citation_named_surnames_folded(author_text: str) -> tuple[str, ...]:
    cleaned = _ET_AL_RE.sub("", author_text).strip(" ,.;:")
    if not cleaned:
        return ()
    if is_organisation_name(cleaned):
        return (lead_author_key(cleaned),)
    parts = [p.strip() for p in re.split(r",?\s++(?:&|and)\s++|,\s++", cleaned) if p.strip()]
    out: list[str] = []
    for p in parts:
        if _INVERTED_INITS_ONLY_RE.fullmatch(p):
            continue
        k = lead_author_key(p)
        if k:
            out.append(k)
    return tuple(out)


def _extract_citation_lead_initials_folded(author_text: str) -> str:
    """Extract folded lead-author initials from inverted or leading citation forms."""
    cleaned = _ET_AL_RE.sub("", author_text).strip(" ,.;:")
    if not cleaned or is_organisation_name(cleaned):
        return ""
    first = re.split(r",?\s++(?:&|and)\s++", cleaned, maxsplit=1)[0].strip(" ,.;:")
    if "," in first:
        after_comma = first.split(",", 1)[1].strip()
        if _INVERTED_INITS_ONLY_RE.fullmatch(after_comma) is not None:
            return "".join(ch.lower() for ch in after_comma if ch.isalpha())
    lead_m = _LEADING_INIT_PREFIX_RE.match(first)
    if lead_m is not None:
        return "".join(ch.lower() for ch in lead_m.group(0) if ch.isalpha())
    return ""


def _folded_given_initials(given: str) -> str:
    """Extract folded lower-case initial letters from a personal given-name or initials string."""
    letters: list[str] = []
    for tok in _INIT_SPLIT_RE.split(given.strip()):
        cleaned = tok.strip(",")
        if not cleaned:
            continue
        if _STACKED_CAPS_RE.fullmatch(cleaned):
            letters.extend(ch.lower() for ch in cleaned)
        else:
            for ch in cleaned:
                if ch.isalpha():
                    letters.append(ch.lower())
                    break
    return "".join(letters)


def _card_lead_initials_folded(card: SourceCard) -> str:
    creators = card.authors if card.authors else card.editors
    if not creators:
        return ""
    lead = creators[0]
    if lead.is_organisation or lead.is_mononym or lead.static_ordering:
        return ""
    return _folded_given_initials(lead.given)


def match_item_to_references(
    meta: Mapping[str, Any],
    ref_records: Sequence[tuple[SourceCard, str, str]],
    *,
    source_et_al_from: int,
    target_et_al_from: int,
) -> tuple[str, str]:
    """Match one parsed citation item to parsed references.

    Returns ``(status, detail)`` where ``status`` is one of ``"linked"``,
    ``"ambiguous"``, ``"ambiguous-et-al"``, or ``"orphan"``.
    """
    lead_key = str(meta.get("lead_key", ""))
    year_norm = str(meta.get("year_norm", ""))
    year_suffix = str(meta.get("year_suffix", ""))
    author_text = str(meta.get("author_text", ""))
    has_et_al = bool(meta.get("has_et_al", False))
    named_surnames = _citation_named_surnames_folded(author_text)
    et_al_expands = 0 < source_et_al_from < target_et_al_from

    if not lead_key:
        return ("orphan", "")

    candidates: list[SourceCard] = []
    for card, ref_year_norm, _ref_suf in ref_records:
        creators = card.authors if card.authors else card.editors
        if not creators:
            title_key = lead_author_key(card.title)
            author_ok = bool(title_key and title_key == lead_key)
            if not author_ok and title_key and len(year_norm) >= 4 and year_norm[:4].isdigit():
                embedded_prefix = f"{lead_key} {year_norm[:4]}"
                author_ok = title_key == embedded_prefix or title_key.startswith(
                    f"{embedded_prefix}/"
                )
        else:
            first = creators[0]
            first_raw = (first.literal or first.family) if first.is_organisation else first.family
            ref_lead = lead_author_key(first_raw)
            ref_abbr = (
                (first.organisation_abbreviation or "").casefold() if first.is_organisation else ""
            )
            ref_acr = org_acronym(first_raw) if first.is_organisation else ""
            author_ok = (
                ref_lead == lead_key
                or (bool(ref_abbr) and ref_abbr == lead_key)
                or (bool(ref_acr) and ref_acr == lead_key)
            )
        if not author_ok:
            continue

        if year_norm and ref_year_norm:
            if year_suffix:
                if ref_year_norm != year_norm:
                    continue
            else:
                if ref_year_norm[:4].isdigit():
                    ref_base = re.sub(r"[a-z]$", "", ref_year_norm)
                elif ref_year_norm.startswith("nd") and len(ref_year_norm) == 3:
                    ref_base = "nd"
                elif ref_year_norm.startswith("inpress") and len(ref_year_norm) == 8:
                    ref_base = "inpress"
                else:
                    ref_base = ref_year_norm
                if ref_year_norm != year_norm and ref_base != year_norm:
                    continue
        candidates.append(card)

    if not candidates:
        if et_al_expands and has_et_al:
            return ("ambiguous-et-al", "")
        return ("orphan", "")

    if len(candidates) > 1:
        cit_inits = _extract_citation_lead_initials_folded(author_text)
        if cit_inits:
            exact_inits = [c for c in candidates if _card_lead_initials_folded(c) == cit_inits]
            if exact_inits and len(exact_inits) < len(candidates):
                candidates = exact_inits
            elif not exact_inits:
                prefix_inits = [
                    c for c in candidates if _card_lead_initials_folded(c).startswith(cit_inits)
                ]
                if prefix_inits and len(prefix_inits) < len(candidates):
                    candidates = prefix_inits

    if len(candidates) > 1 and not has_et_al and named_surnames:
        exact_author_matches = [
            c for c in candidates if _card_all_surnames_folded(c) == named_surnames
        ]
        if len(exact_author_matches) == 1:
            candidates = exact_author_matches
    elif len(candidates) > 1 and has_et_al:
        multi_author_matches = [
            c for c in candidates if len(c.authors or c.editors) >= 3 or c.has_et_al
        ]
        if len(multi_author_matches) == 1:
            candidates = multi_author_matches

    if len(candidates) > 1:
        return ("ambiguous", "")

    matched = candidates[0]
    if et_al_expands and has_et_al:
        total_listed = len(matched.authors or matched.editors)
        if matched.has_et_al and total_listed < target_et_al_from:
            return ("ambiguous-et-al", matched.source_id)

    return ("linked", matched.source_id)


def _resolver_matches_card(original: SourceCard, resolved: SourceCard) -> bool:
    """Verify a resolver candidate genuinely matches ``original`` before merging missing fields."""
    if original.doi.strip() and resolved.doi.strip():
        return canonical_doi(original.doi) == canonical_doi(resolved.doi)
    orig_title = fold_sort_text(original.title)
    res_title = fold_sort_text(resolved.title)
    if not orig_title or not res_title:
        return False
    orig_words = set(orig_title.split())
    res_words = set(res_title.split())
    if not orig_words:
        return False
    overlap = len(orig_words & res_words) / len(orig_words)
    if overlap < 0.7:
        return False
    if (
        original.published_date
        and original.published_date.year is not None
        and resolved.published_date
        and resolved.published_date.year is not None
        and original.published_date.year != resolved.published_date.year
    ):
        return False
    return True


def enrich_missing_target_fields(
    card: SourceCard,
    *,
    target_plugin: StylePlugin,
    resolver: MetadataResolver,
    merge_resolved_card: Callable[[SourceCard, SourceCard], SourceCard],
    non_registry_title_types: frozenset[SourceType],
) -> tuple[SourceCard, int]:
    """Enrich missing target-style fields via ``resolver`` using metadata-only queries."""
    missing, _chk = target_plugin.check_missing_fields(
        card,
        was_bare_offline=False,
        ignore_explicit_no_date=True,
    )
    if not missing:
        return (card, 0)

    resolved: SourceCard | None = None
    stype_card = normalize_source_type(card.source_type)
    if card.doi.strip():
        resolved = resolver.resolve_doi(card.doi.strip())
    elif card.title.strip() and stype_card not in non_registry_title_types:
        lead = card.authors[0].family if card.authors else ""
        yr = card.published_date.year if card.published_date else None
        matches = resolver.resolve_query(title=card.title.strip(), author=lead, year=yr)
        if matches:
            resolved = matches[0]

    if resolved is None or not _resolver_matches_card(card, resolved):
        return (card, 0)

    merged = merge_resolved_card(card, resolved)
    filled = 0
    for fld in (
        "authors",
        "editors",
        "published_date",
        "title",
        "container_title",
        "volume",
        "issue",
        "pages",
        "publisher",
        "publisher_place",
        "institution",
        "doi",
        "url",
    ):
        if not getattr(card, fld) and getattr(merged, fld):
            filled += 1
    return (merged, filled)


def resolve_convert_reference_candidate(
    orig_text: str,
    cand: ParseCandidate,
    *,
    idx: int,
    embedded_csl_cards: Sequence[SourceCard],
    target_plugin: StylePlugin,
    resolver: MetadataResolver | None,
    merge_resolved_card: Callable[[SourceCard, SourceCard], SourceCard],
    non_registry_title_types: frozenset[SourceType],
    extended_parsed_types: frozenset[SourceType],
    is_unparsed_extended: Callable[[str], bool],
) -> tuple[SourceCard, str, str, bool, int, bool] | None:
    """Resolve and enrich one parsed reference candidate; returns ``None`` when unparseable."""
    year_norm = str(cand.extra.get("year_norm", ""))
    year_suffix = str(cand.extra.get("year_suffix", ""))
    is_elided = False
    if cand.card is None or cand.confidence == "low":
        recovered = resolve_unparsed_reference_from_csl_json(
            orig_text, embedded_csl_cards, source_id=f"R{idx + 1}"
        )
        if recovered is None:
            return None
        card, year_norm = recovered
        year_suffix = ""
    else:
        if normalize_source_type(
            cand.card.source_type
        ) not in extended_parsed_types and is_unparsed_extended(orig_text):
            return None
        card = cand.card
        is_elided = "elided-author-list" in cand.warnings

    if embedded_csl_cards:
        card = enrich_card_from_csl_json(card, embedded_csl_cards)
    filled_now = 0
    used_online = False
    if resolver is not None:
        missing_before, _ = target_plugin.check_missing_fields(
            card,
            was_bare_offline=False,
            ignore_explicit_no_date=True,
        )
        if missing_before:
            used_online = True
            card, filled_now = enrich_missing_target_fields(
                card,
                target_plugin=target_plugin,
                resolver=resolver,
                merge_resolved_card=merge_resolved_card,
                non_registry_title_types=non_registry_title_types,
            )
    return (card, year_norm, year_suffix, is_elided, filled_now, used_online)


def apply_text_replacements(
    text: str,
    replacements: Sequence[DocxSpanReplacement],
) -> tuple[str, int]:
    """Apply non-overlapping span replacements and return ``(new_text, prose_words_changed)``."""
    if not replacements:
        return (text, 0)
    ordered = sorted(replacements, key=lambda r: r.start)
    before_prose_chunks: list[str] = []
    after_chunks: list[str] = []
    after_prose_chunks: list[str] = []
    cursor = 0
    for rep in ordered:
        if rep.start < cursor or rep.end > len(text):
            continue
        if text[rep.start : rep.end] != rep.expected_text:
            continue
        prose_slice = text[cursor : rep.start]
        before_prose_chunks.append(prose_slice)
        after_prose_chunks.append(prose_slice)
        after_chunks.append(prose_slice)
        after_chunks.append("".join(r.text for r in rep.replacement_runs))
        cursor = rep.end
    tail = text[cursor:]
    before_prose_chunks.append(tail)
    after_prose_chunks.append(tail)
    after_chunks.append(tail)

    before_words = _PLAIN_WORD_RE.findall(" ".join(before_prose_chunks))
    after_words = _PLAIN_WORD_RE.findall(" ".join(after_prose_chunks))
    diff_count = 0 if before_words == after_words else abs(len(before_words) - len(after_words)) + 1
    return ("".join(after_chunks), diff_count)


def attach_narrative_possessive(
    runs: tuple[TextRun, ...],
    possessive_suffix: str,
) -> tuple[TextRun, ...]:
    """Re-attach a narrative possessive suffix before `` (Year)``."""
    if not possessive_suffix or not runs:
        return runs
    out: list[TextRun] = []
    inserted = False
    for run in runs:
        if not inserted and " (" in run.text:
            pos = run.text.index(" (")
            if not run.italic:
                out.append(replace(run, text=run.text[:pos] + possessive_suffix + run.text[pos:]))
            else:
                if pos > 0:
                    out.append(replace(run, text=run.text[:pos]))
                out.append(TextRun(possessive_suffix))
                out.append(replace(run, text=run.text[pos:]))
            inserted = True
        else:
            out.append(run)
    return tuple(out)


def strip_placeholder_entry(
    entry: ReferenceEntry,
    *,
    placeholder_re: re.Pattern[str],
) -> ReferenceEntry:
    if not placeholder_re.search(entry.text):
        return entry
    cleaned_runs = tuple(
        replace(r, text=placeholder_re.sub("", r.text))
        for r in entry.runs
        if placeholder_re.sub("", r.text)
    )
    cleaned_text = "".join(r.text for r in cleaned_runs).strip()
    return replace(entry, text=cleaned_text, runs=cleaned_runs)
