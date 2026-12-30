"""Hardened untrusted CSL-JSON extraction and enrichment for Zotero/Mendeley Word fields."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, Final, NoReturn

from camp_cite._docx_csl_coerce import (
    ENRICH_STR_FIELDS,
    clean_csl_doi,
    csl_item_data_to_card,
)
from camp_cite.coerce import normalize_source_type
from camp_cite.model import FieldProvenance, PartialDate, SourceCard, SourceType
from camp_cite.names import fold_sort_text

MAX_CSL_JSON_BYTES: Final[int] = 128 * 1024
MAX_CSL_JSON_DOC_BYTES: Final[int] = 1_048_576
MAX_CSL_ITEMS_PER_DOC: Final[int] = 256
MAX_CSL_JSON_DEPTH: Final[int] = 16
MAX_CSL_JSON_NODES: Final[int] = 4_096

_MAX_RAW_INSTR_LEN: Final[int] = MAX_CSL_JSON_BYTES + 4096
_FORBIDDEN_KEYS: Final[frozenset[str]] = frozenset({"__proto__", "constructor", "prototype"})
_CSL_MARKER_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:CSL_CITATION|MENDELEY_CITATION|MENDELEY)\b",
    re.IGNORECASE,
)
# Possessive token scanner prevents catastrophic backtracking on hostile payloads.
_JSON_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r'"(?:[^"\\]++|\\.)*+"|[{\[\]},:]|[^"\s{\[\]},:]++|"'
)
_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[a-z0-9]+")


def is_csl_json_instruction(instr: str) -> bool:
    """True when ``instr`` looks like a Zotero or Mendeley CSL-JSON Word field instruction."""
    if not instr or "{" not in instr or len(instr) > _MAX_RAW_INSTR_LEN:
        return False
    return _CSL_MARKER_RE.search(instr) is not None


class CslInstructionCollector:
    """Bounded per-document collector for raw CSL-JSON field instructions during ``read_docx()``."""

    def __init__(self) -> None:
        self._instructions: list[str] = []
        self._bytes_seen: int = 0

    def collect(self, instr: str) -> None:
        if not is_csl_json_instruction(instr):
            return
        raw_bytes = len(instr.encode("utf-8"))
        if (
            raw_bytes > _MAX_RAW_INSTR_LEN
            or self._bytes_seen + raw_bytes > MAX_CSL_JSON_DOC_BYTES * 2
        ):
            return
        self._bytes_seen += raw_bytes
        self._instructions.append(instr)

    def extract_cards(self) -> tuple[SourceCard, ...]:
        return extract_csl_json_cards(self._instructions) if self._instructions else ()


def _reject_json_constant(_value: str) -> NoReturn:
    raise ValueError("non-finite JSON constant")


def _safe_object_pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    return {k: v for k, v in pairs if k not in _FORBIDDEN_KEYS and not k.startswith("__")}


def _extract_bounded_json_object(instr: str) -> tuple[str, int] | None:
    marker = _CSL_MARKER_RE.search(instr)
    if marker is None:
        return None
    start = instr.find("{", marker.end())
    if start < 0:
        return None
    window = instr[start : start + MAX_CSL_JSON_BYTES]
    stack: list[str] = []
    nodes = 0
    end_pos = -1
    for match in _JSON_TOKEN_RE.finditer(window):
        tok = match.group(0)
        if tok == '"':
            return None
        if tok in ("{", "["):
            if len(stack) >= MAX_CSL_JSON_DEPTH:
                return None
            stack.append("}" if tok == "{" else "]")
            nodes += 1
        elif tok in ("}", "]"):
            if not stack or stack.pop() != tok:
                return None
            if not stack:
                end_pos = match.end()
                break
        elif tok not in (",", ":"):
            nodes += 1
        if nodes > MAX_CSL_JSON_NODES:
            return None
    if stack or end_pos <= 0:
        return None
    json_text = window[:end_pos]
    byte_len = len(json_text.encode("utf-8"))
    return (json_text, byte_len) if byte_len <= MAX_CSL_JSON_BYTES else None


def _safe_decode_csl_object(json_text: str) -> dict[str, Any] | None:
    try:
        decoded = json.loads(
            json_text,
            object_pairs_hook=_safe_object_pairs_hook,
            parse_constant=_reject_json_constant,
        )
    except (ValueError, RecursionError, TypeError):
        return None
    return decoded if isinstance(decoded, dict) else None


def _merge_published_date(
    base: PartialDate | None, extra: PartialDate | None
) -> PartialDate | None:
    if base is None:
        return extra
    if (
        extra is not None
        and base.year is not None
        and base.year == extra.year
        and base.month is None
        and extra.month is not None
    ):
        return replace(base, month=extra.month, day=extra.day)
    return base


def _is_misparsed_journal_in_publisher(base: SourceCard, extra: SourceCard) -> bool:
    if normalize_source_type(base.source_type) != SourceType.BOOK:
        return False
    if normalize_source_type(extra.source_type) != SourceType.JOURNAL_ARTICLE:
        return False
    if base.container_title.strip() or not extra.container_title.strip() or extra.publisher.strip():
        return False
    pub_folded = " ".join(_WORD_RE.findall(fold_sort_text(base.publisher)))
    cont_folded = " ".join(_WORD_RE.findall(fold_sort_text(extra.container_title)))
    return bool(pub_folded and cont_folded and pub_folded.startswith(cont_folded))


def _can_upgrade_source_type(
    base: SourceCard, extra: SourceCard, *, allow_type_upgrade: bool
) -> bool:
    base_type = normalize_source_type(base.source_type)
    if normalize_source_type(extra.source_type) == SourceType.OTHER:
        return False
    if base_type == SourceType.OTHER:
        return True
    if not allow_type_upgrade:
        return False
    if _is_misparsed_journal_in_publisher(base, extra):
        return True
    return base_type == SourceType.BOOK and not any(
        (
            base.publisher.strip(),
            base.publisher_place.strip(),
            base.edition.strip(),
            base.isbn.strip(),
        )
    )


def _merge_non_destructive(
    base: SourceCard, extra: SourceCard, *, allow_type_upgrade: bool = False
) -> SourceCard:
    updates: dict[str, Any] = {}
    prov: dict[str, FieldProvenance | str] = dict(base.field_provenance)
    if _can_upgrade_source_type(base, extra, allow_type_upgrade=allow_type_upgrade):
        updates["source_type"] = normalize_source_type(extra.source_type)
        prov.setdefault("source_type", FieldProvenance.PARSED_REFERENCE)
        if allow_type_upgrade and _is_misparsed_journal_in_publisher(base, extra):
            updates["publisher"] = ""
    for attr in ("authors", "editors", "translators"):
        if not getattr(base, attr) and getattr(extra, attr):
            updates[attr] = getattr(extra, attr)
            prov.setdefault(attr, FieldProvenance.PARSED_REFERENCE)
    merged_pub = _merge_published_date(base.published_date, extra.published_date)
    if merged_pub != base.published_date:
        updates["published_date"] = merged_pub
        prov.setdefault("published_date", FieldProvenance.PARSED_REFERENCE)
    if base.accessed_date is None and extra.accessed_date is not None:
        updates["accessed_date"] = extra.accessed_date
        prov.setdefault("accessed_date", FieldProvenance.PARSED_REFERENCE)
    for attr in ENRICH_STR_FIELDS:
        if not getattr(base, attr).strip() and getattr(extra, attr).strip():
            updates[attr] = getattr(extra, attr)
            prov.setdefault(attr, FieldProvenance.PARSED_REFERENCE)
    if not updates:
        return base
    updates["field_provenance"] = prov
    return replace(base, **updates)


def _word_tokens(text: str) -> set[str]:
    return set(_WORD_RE.findall(fold_sort_text(text)))


def _lead_creator_keys(card: SourceCard) -> tuple[str, ...]:
    creators = card.authors if card.authors else card.editors
    if not creators:
        return ()
    lead = creators[0]
    raw_cands = (
        (lead.literal, lead.family, lead.organisation_abbreviation or "")
        if lead.is_organisation
        else (f"{lead.non_dropping_particle} {lead.family}".strip(), lead.family, lead.literal)
    )
    keys: list[str] = []
    for cand in raw_cands:
        folded = " ".join(_WORD_RE.findall(fold_sort_text(cand)))
        if folded and folded not in keys:
            keys.append(folded)
    return tuple(keys)


def _dedupe_key(card: SourceCard) -> tuple[str, ...]:
    if card.doi:
        return ("doi", card.doi)
    lead_keys = _lead_creator_keys(card)
    year = (
        str(card.published_date.year)
        if (card.published_date is not None and card.published_date.year is not None)
        else ""
    )
    title_key = " ".join(_WORD_RE.findall(fold_sort_text(card.title)))
    return ("ayt", lead_keys[0] if lead_keys else "", year, title_key)


def _coerce_item_fail_closed(item: object, *, fallback_id: str) -> SourceCard | None:
    item_data = item.get("itemData") if isinstance(item, Mapping) else None
    if not isinstance(item_data, Mapping):
        return None
    try:
        return csl_item_data_to_card(item_data, fallback_id=fallback_id)
    except ValueError:
        return None


def extract_csl_json_cards(instructions: Sequence[str]) -> tuple[SourceCard, ...]:
    """Parse untrusted Zotero/Mendeley ``ADDIN CSL_CITATION`` field instructions into ``SourceCard``s."""
    cards: list[SourceCard] = []
    index_by_key: dict[tuple[str, ...], int] = {}
    doc_bytes = 0
    for instr in instructions:
        if len(cards) >= MAX_CSL_ITEMS_PER_DOC:
            break
        if not isinstance(instr, str) or not is_csl_json_instruction(instr):
            continue
        bounded = _extract_bounded_json_object(instr)
        if bounded is None:
            continue
        json_text, byte_len = bounded
        if doc_bytes + byte_len > MAX_CSL_JSON_DOC_BYTES:
            break
        doc_bytes += byte_len
        decoded = _safe_decode_csl_object(json_text)
        citation_items = decoded.get("citationItems") if decoded is not None else None
        if not isinstance(citation_items, list):
            continue
        for item in citation_items:
            if len(cards) >= MAX_CSL_ITEMS_PER_DOC:
                break
            card = _coerce_item_fail_closed(item, fallback_id=f"CSL{len(cards) + 1}")
            if card is None:
                continue
            key = _dedupe_key(card)
            existing_idx = index_by_key.get(key)
            if existing_idx is not None:
                cards[existing_idx] = _merge_non_destructive(cards[existing_idx], card)
            else:
                index_by_key[key] = len(cards)
                cards.append(card)
    return tuple(cards)


def _titles_strongly_match(title_a: str, title_b: str) -> bool:
    words_a = _word_tokens(title_a)
    words_b = _word_tokens(title_b)
    if not words_a or not words_b:
        return False
    if len(words_a) == 1 or len(words_b) == 1:
        return words_a == words_b
    inter = len(words_a & words_b)
    if inter == 0:
        return False
    cov_a = inter / len(words_a)
    cov_b = inter / len(words_b)
    return min(cov_a, cov_b) >= 0.7 or (
        inter >= 2 and max(cov_a, cov_b) >= 0.85 and min(cov_a, cov_b) >= 0.5
    )


def _years_match(card_a: SourceCard, card_b: SourceCard) -> bool:
    yr_a = card_a.published_date.year if card_a.published_date is not None else None
    yr_b = card_b.published_date.year if card_b.published_date is not None else None
    if yr_a is not None and yr_b is not None:
        return yr_a == yr_b
    if yr_a is None and yr_b is None:
        st_a = card_a.published_date.status if card_a.published_date is not None else ""
        st_b = card_b.published_date.status if card_b.published_date is not None else ""
        return bool(st_a and st_a == st_b)
    return False


def _csl_card_matches(parsed: SourceCard, embedded: SourceCard) -> bool:
    parsed_doi = clean_csl_doi(parsed.doi) if parsed.doi.strip() else ""
    embedded_doi = clean_csl_doi(embedded.doi) if embedded.doi.strip() else ""
    if parsed_doi and embedded_doi:
        return parsed_doi == embedded_doi
    parsed_creators = _lead_creator_keys(parsed)
    embedded_creators = _lead_creator_keys(embedded)
    if bool(parsed_creators) != bool(embedded_creators):
        return False
    if parsed_creators and not (set(parsed_creators) & set(embedded_creators)):
        return False
    if not _years_match(parsed, embedded):
        return False
    parsed_title = f"{parsed.title} {parsed.subtitle}".strip()
    embedded_title = f"{embedded.title} {embedded.subtitle}".strip()
    if not parsed_creators:
        norm_p = fold_sort_text(parsed_title).strip()
        norm_e = fold_sort_text(embedded_title).strip()
        return bool(norm_p and norm_p == norm_e)
    return _titles_strongly_match(parsed_title, embedded_title)


def enrich_card_from_csl_json(card: SourceCard, embedded_cards: Sequence[SourceCard]) -> SourceCard:
    """Fill missing fields on ``card`` from a strictly matching embedded CSL-JSON ``SourceCard``."""
    if not embedded_cards:
        return card
    matches = [emb for emb in embedded_cards if _csl_card_matches(card, emb)]
    if len(matches) != 1:
        return card
    return _merge_non_destructive(card, matches[0], allow_type_upgrade=True)


def _csl_card_year_norm(card: SourceCard) -> str:
    if card.published_date is None:
        return ""
    if card.published_date.year is not None:
        return str(card.published_date.year)
    return {"no_date": "nd", "in_press": "inpress"}.get(card.published_date.status, "")


def _extract_canonical_doi_tokens(text: str) -> set[str]:
    dois: set[str] = set()
    for raw_tok in text.split():
        cleaned = raw_tok.strip(".,;<>()[]\"'")
        if not cleaned:
            continue
        if doi := clean_csl_doi(cleaned):
            dois.add(doi)
    return dois


def _unparsed_ref_matches_card(
    ref_dois: set[str], ref_folded: str, ref_words: set[str], card: SourceCard
) -> bool:
    if card.doi and card.doi in ref_dois:
        return True
    if not card.title.strip() or card.published_date is None or card.published_date.year is None:
        return False
    creators = _lead_creator_keys(card)
    if not creators or str(card.published_date.year) not in ref_words:
        return False
    if not any((k in ref_words if " " not in k else k in ref_folded) for k in creators):
        return False
    title_words = _word_tokens(card.title)
    return len(title_words) >= 2 and len(title_words & ref_words) / len(title_words) >= 0.8


def resolve_unparsed_reference_from_csl_json(
    ref_text: str, embedded_cards: Sequence[SourceCard], *, source_id: str
) -> tuple[SourceCard, str] | None:
    """Resolve an unparsed reference paragraph from a uniquely matching embedded CSL-JSON card."""
    if not ref_text.strip() or not embedded_cards:
        return None
    ref_dois = _extract_canonical_doi_tokens(ref_text)
    ref_folded = " ".join(_WORD_RE.findall(fold_sort_text(ref_text)))
    ref_words = set(ref_folded.split())
    matches = [
        emb
        for emb in embedded_cards
        if _unparsed_ref_matches_card(ref_dois, ref_folded, ref_words, emb)
    ]
    if len(matches) != 1:
        return None
    resolved = replace(matches[0], source_id=source_id)
    return (resolved, _csl_card_year_norm(resolved))
