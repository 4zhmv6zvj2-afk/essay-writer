"""SourceCard-to-Lean wire record encoder for APA 7th Edition."""

from __future__ import annotations

import re
from typing import Any, Final

from camp_cite.coerce import (
    normalize_container_title,
    normalize_source_type,
    strip_control_and_bidi,
)
from camp_cite.model import CheckIssue, FieldProvenance, SourceCard, SourceType
from camp_cite.pages import clean_issue_value, page_value_kind
from camp_cite.styles._field_common import (
    ARTICLE_PREFIX_RE,
    ONGOING_YEAR_RANGE_RE,
    VOLUME_PREFIX_RE,
)
from camp_cite.styles._style_common import combined_title, container_provenance, title_provenance
from camp_cite.styles.apa7._author_text import clean_str
from camp_cite.styles.apa7._lean_fields import (
    encode_apa_contributor,
    encode_apa_date_status,
    encode_apa_page_string,
    encode_apa_partial_date,
    is_bce_date,
    normalize_apa_doi_for_lean,
    normalize_apa_url_for_lean,
)
from camp_cite.styles.apa7._lean_sections import resolve_apa_section
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text, sanitize_clean_text
from camp_cite.styles.harvard_ctr._lean_title import tokenize_title_for_lean

__all__ = ["encode_apa_record_for_lean"]

_VERBATIM_TITLE_SECTIONS: Final[frozenset[str]] = frozenset(
    {"10.10_software", "10.10_app", "10.10_ai_tool", "10.15", "11.4", "11.5", "11.6", "11.7"}
)
_APA_LEGAL_ROUTING_GENRES: Final[dict[str, frozenset[str]]] = {
    "11.6": frozenset(
        {
            "constitution",
            "federal constitution",
            "state constitution",
            "constitutional provision",
            "us constitution",
        }
    ),
    "11.7": frozenset(
        {
            "regulation",
            "administrative regulation",
            "federal regulation",
            "state regulation",
            "statutory regulation",
            "executive order",
            "federal register",
            "cfr",
            "code of federal regulations",
        }
    ),
    "11.8": frozenset(
        {
            "bill",
            "unenacted bill",
            "legislative bill",
            "congressional bill",
            "resolution",
            "congressional resolution",
            "hearing",
            "congressional hearing",
            "legislative hearing",
            "senate hearing",
            "house hearing",
            "committee hearing",
            "legislative history",
            "legislative material",
        }
    ),
}
_SUPPL_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^suppl(?:ement)?\.?\s*+", re.IGNORECASE)
_LEAD_PUNCT: Final[frozenset[str]] = frozenset({"(", "["})
_TRAIL_PUNCT: Final[frozenset[str]] = frozenset({":", ",", ";", ".", "?", "!", ")", "]"})


def _is_parsed_ref(prov: FieldProvenance | str | None) -> bool:
    if prov == FieldProvenance.PARSED_REFERENCE:
        return True
    return isinstance(prov, str) and prov.strip().casefold() == "parsed_reference"


def _tokenize_verbatim_title(text: str, *, protect_caps: bool = False) -> list[dict[str, str]]:
    tokens: list[dict[str, str]] = []
    for raw_word in clean_field_text(text).split():
        lead: list[str] = []
        trail: list[str] = []
        core = raw_word
        while core and core[0] in _LEAD_PUNCT:
            lead.append(core[0])
            core = core[1:]
        while core and core[-1] in _TRAIL_PUNCT:
            trail.append(core[-1])
            core = core[:-1]
        for ch in lead:
            tokens.append({"kind": "punct", "text": ch})
        if core:
            kind = (
                "properNoun" if (protect_caps and any(ch.isupper() for ch in core)) else "plainWord"
            )
            tokens.append({"kind": kind, "text": core})
        for ch in reversed(trail):
            tokens.append({"kind": "punct", "text": ch})
    return tokens


def _build_title_tokens(
    card: SourceCard, section: str, *, preserve_case: bool
) -> list[dict[str, str]]:
    if section == "10.15":
        raw_post = sanitize_clean_text(clean_str(card.title)).strip()
        return _tokenize_verbatim_title(raw_post)
    if section in {"11.4", "11.5", "11.6", "11.7"}:
        return _tokenize_verbatim_title(clean_str(card.title))
    full_title = combined_title(card, clean_fn=clean_str)
    if not full_title:
        return []
    if preserve_case:
        return _tokenize_verbatim_title(full_title)
    return tokenize_title_for_lean(full_title, "", card.title_casing, preserve_legal_casing=False)


def _encode_collection_title(card: SourceCard) -> str:
    col_title = clean_field_text(card.collection_title)
    col_num = clean_field_text(str(card.extra.get("collection_number", "") or ""))
    if not col_title:
        return col_num
    if not col_num or col_num.casefold() in col_title.casefold():
        return col_title
    return f"{col_title} {col_num}"


def _build_review_descriptor(card: SourceCard) -> str:
    rev_title = clean_field_text(str(card.extra.get("reviewed_title", "") or ""))
    if not rev_title:
        return ""
    rev_genre = clean_field_text(str(card.extra.get("reviewed_genre", "") or "")) or "work"
    rev_author = clean_field_text(str(card.extra.get("reviewed_author", "") or ""))
    body = f"Review of the {rev_genre} {rev_title}"
    return f"{body}, by {rev_author}" if rev_author else body


def _build_descriptors(card: SourceCard, section: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        cleaned = clean_field_text(raw).strip("[]").strip()
        if cleaned and cleaned.casefold() not in seen:
            seen.add(cleaned.casefold())
            out.append(cleaned)

    for desc in card.descriptors:
        _add(desc)
    if section == "10.7":
        _add(_build_review_descriptor(card))
    _add(card.medium)
    return out


def _append_non_wire_diagnostics(card: SourceCard, diagnostics: list[CheckIssue]) -> None:
    label = clean_field_text(card.source_id)
    if card.retracted:
        retraction_doi = clean_field_text(card.retraction_doi or "")
        notice = f" (notice DOI: {retraction_doi})" if retraction_doi else ""
        diagnostics.append(
            CheckIssue(
                code="RETRACTED_WORK",
                severity="warning",
                message=f"Source '{label}' is flagged as retracted{notice}.",
                source_id=label,
            )
        )
    if card.reprint_note.strip():
        diagnostics.append(
            CheckIssue(
                code="UNSUPPORTED_REPRINT_NOTE",
                severity="info",
                message=(
                    f"Source '{label}' includes reprint_note "
                    f"('{clean_field_text(card.reprint_note)}'), which APA 7th wire format cannot encode separately."
                ),
                source_id=label,
            )
        )
    orig_pub = clean_field_text(str(card.extra.get("original_publisher", "") or ""))
    if orig_pub:
        diagnostics.append(
            CheckIssue(
                code="UNSUPPORTED_ORIGINAL_PUBLISHER",
                severity="info",
                message=(
                    f"Source '{label}' includes original_publisher "
                    f"('{orig_pub}'), which APA 7th wire format cannot encode separately."
                ),
                source_id=label,
            )
        )
    if card.recipient.strip() and not card.in_text_only:
        diagnostics.append(
            CheckIssue(
                code="UNSUPPORTED_RECIPIENT",
                severity="info",
                message=(
                    f"Source '{label}' includes recipient "
                    f"('{clean_field_text(card.recipient)}'), which APA 7th wire format omits."
                ),
                source_id=label,
            )
        )


def _populate_optional_fields(record: dict[str, Any], card: SourceCard, section: str) -> None:
    vol = clean_field_text(VOLUME_PREFIX_RE.sub("", card.volume.strip()))
    suppl = clean_field_text(card.supplement)
    if suppl and not suppl.isdigit() and not _SUPPL_PREFIX_RE.match(suppl):
        suppl = f"Suppl. {suppl}"
    art_num = clean_field_text(ARTICLE_PREFIX_RE.sub("", card.article_number.strip()))
    pages = clean_field_text(card.pages)
    if not art_num and pages and page_value_kind(pages) == "article":
        art_num = clean_field_text(ARTICLE_PREFIX_RE.sub("", pages))
        pages = ""

    genre = clean_field_text(card.genre)
    routing_genres = _APA_LEGAL_ROUTING_GENRES.get(section)
    if routing_genres is not None and genre.strip("()[]").strip().casefold() in routing_genres:
        genre = ""
    raw_low = card.raw_source_type.strip().casefold()
    if not genre and not card.descriptors:
        if section == "10.14_video" and raw_low == "webinar":
            genre = "Webinar"
        elif section == "10.5_presentation" and raw_low == "poster":
            genre = "Poster presentation"
    str_fields = (
        ("translatedTitle", clean_field_text(card.translated_title)),
        (
            "containerTitle",
            normalize_container_title(
                clean_field_text(strip_control_and_bidi(card.container_title))
            ),
        ),
        ("volumeTitle", clean_field_text(card.volume_title)),
        ("collectionTitle", _encode_collection_title(card)),
        ("edition", clean_field_text(card.edition)),
        ("volume", vol),
        ("issue", clean_field_text(clean_issue_value(card.issue))),
        ("supplement", suppl),
        ("articleNumber", art_num),
        ("publisher", clean_field_text(card.publisher)),
        ("publisherPlace", clean_field_text(card.publisher_place)),
        ("institution", clean_field_text(card.institution)),
        ("archive", clean_field_text(card.archive)),
        ("archiveId", clean_field_text(card.archive_id)),
        ("reportNumber", clean_field_text(card.report_number)),
        ("version", clean_field_text(card.version)),
        ("genre", genre),
        ("handle", clean_field_text(card.handle)),
        ("partLabel", clean_field_text(card.part_label)),
        ("conferenceName", clean_field_text(card.conference_name)),
        ("conferenceLocation", clean_field_text(card.conference_location)),
        ("jurisdiction", clean_field_text(card.jurisdiction)),
        ("legalCitation", clean_field_text(card.legal_citation)),
        ("court", clean_field_text(card.court)),
        ("arxivId", clean_field_text(card.arxiv_id)),
    )
    for key, val in str_fields:
        if val:
            record[key] = val
    if pages and (loc := encode_apa_page_string(pages)) is not None:
        record["locator"] = loc
    if descriptors := _build_descriptors(card, section):
        record["descriptors"] = descriptors


def _populate_urls_and_dates(
    record: dict[str, Any],
    card: SourceCard,
    diagnostics: list[CheckIssue],
) -> None:
    label = clean_field_text(card.source_id)
    if card.doi.strip():
        norm_doi = normalize_apa_doi_for_lean(card.doi)
        if norm_doi is not None:
            record["doi"] = norm_doi
        else:
            diagnostics.append(
                CheckIssue(
                    code="INVALID_DOI",
                    severity="warning",
                    message=f"Source '{label}' has an invalid DOI omitted from the wire payload.",
                    source_id=label,
                )
            )
    if card.url.strip():
        norm_url = normalize_apa_url_for_lean(card.url)
        if norm_url is not None:
            record["url"] = norm_url
        else:
            diagnostics.append(
                CheckIssue(
                    code="INVALID_URL",
                    severity="warning",
                    message=f"Source '{label}' has an invalid URL omitted from the wire payload.",
                    source_id=label,
                )
            )
    if card.is_dynamic_web:
        record["isDynamicWeb"] = True
        if (acc := encode_apa_partial_date(card.accessed_date)) is not None:
            record["accessedDate"] = acc
    if (orig_date := encode_apa_partial_date(card.original_date)) is not None:
        record["originalDate"] = orig_date
    if card.original_title.strip():
        record["originalTitle"] = _tokenize_verbatim_title(card.original_title, protect_caps=True)
    if card.short_title.strip():
        record["shortTitle"] = tokenize_title_for_lean(card.short_title, "", card.title_casing)


def _append_bce_warning(
    card: SourceCard, encoded_date: dict[str, Any], diagnostics: list[CheckIssue]
) -> None:
    if encoded_date.get("status") != "no_date" or not is_bce_date(card.published_date):
        return
    raw_desc = (
        clean_field_text(card.published_date.raw)
        if (card.published_date is not None and card.published_date.raw.strip())
        else str(card.published_date.year if card.published_date is not None else "")
    )
    label = clean_field_text(card.source_id)
    diagnostics.append(
        CheckIssue(
            code="UNSUPPORTED_BCE_DATE",
            severity="warning",
            message=(
                f"Source '{label}' publication date '{raw_desc}' "
                "uses a BCE/BC era date that camp-cite-cli represents as 'no date'."
            ),
            source_id=label,
        )
    )


def _validate_apa_legal_record_fields(card: SourceCard, stype: SourceType) -> None:
    if (
        stype == SourceType.LEGISLATION
        and not card.title.strip()
        and not card.legal_citation.strip()
    ):
        raise ValueError("Legislation requires a title or legal citation.")
    if stype == SourceType.CASE_LAW and not card.title.strip() and not card.legal_citation.strip():
        raise ValueError("Case law requires a case name or legal citation.")


def encode_apa_record_for_lean(
    card: SourceCard,
    diagnostics: list[CheckIssue],
) -> dict[str, Any]:
    """Encode one Core ``SourceCard`` into an APA 7th Lean wire ``APARecord`` dict."""
    _validate_apa_legal_record_fields(card, normalize_source_type(card.source_type))
    section = resolve_apa_section(card)
    title_prov = title_provenance(card)
    title_preserve = _is_parsed_ref(title_prov) or section in _VERBATIM_TITLE_SECTIONS
    encoded_date = encode_apa_date_status(card)
    _append_bce_warning(card, encoded_date, diagnostics)
    _append_non_wire_diagnostics(card, diagnostics)

    record: dict[str, Any] = {
        "id": clean_field_text(card.source_id),
        "section": section,
        "date": encoded_date,
        "title": _build_title_tokens(card, section, preserve_case=title_preserve),
    }
    if title_preserve:
        record["titlePreserveCase"] = True
    if _is_parsed_ref(container_provenance(card)):
        record["containerPreserveCase"] = True
    if _is_parsed_ref(card.field_provenance.get("volume_title")):
        record["volumeTitlePreserveCase"] = True
    if card.has_et_al:
        record["hasEtAl"] = True
    if card.in_text_only:
        record["inTextOnly"] = True
    if (
        encoded_date.get("status") in {"published", "advance_online"}
        and card.published_date is not None
        and card.published_date.end_year is None
        and card.published_date.raw
        and ONGOING_YEAR_RANGE_RE.match(card.published_date.raw.strip())
    ):
        record["isOngoing"] = True

    for field_name, items, role_override in (
        ("creators", card.authors, None),
        ("editors", card.editors, "editor"),
        ("translators", card.translators, "translator"),
        ("otherContributors", card.other_contributors, None),
    ):
        encoded_items = [
            enc
            for item in items
            if (enc := encode_apa_contributor(item, role_override=role_override)) is not None
        ]
        if encoded_items:
            record[field_name] = encoded_items

    _populate_optional_fields(record, card, section)
    _populate_urls_and_dates(record, card, diagnostics)
    return record
