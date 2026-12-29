"""SourceCard-to-Lean wire record encoder for UNSW Australian Harvard."""

from __future__ import annotations

from typing import Any, Final

from camp_cite.casing import to_sentence_case
from camp_cite.coerce import (
    normalize_container_title,
    normalize_source_type,
    strip_control_and_bidi,
)
from camp_cite.model import CheckIssue, FieldProvenance, SourceCard, SourceType
from camp_cite.pages import clean_issue_value, page_value_kind
from camp_cite.styles._field_common import ARTICLE_PREFIX_RE, VOLUME_PREFIX_RE
from camp_cite.styles._style_common import combined_title, container_provenance, title_provenance
from camp_cite.styles.apa7._author_text import clean_str
from camp_cite.styles.harvard_au._lean_fields import (
    encode_harvard_au_contributor,
    encode_harvard_au_date_status,
    encode_harvard_au_page_string,
    encode_harvard_au_partial_date,
    is_bce_date,
    normalize_harvard_au_doi_for_lean,
    normalize_harvard_au_url_for_lean,
)
from camp_cite.styles.harvard_au._lean_sections import resolve_harvard_au_section
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text, sanitize_clean_text
from camp_cite.styles.harvard_ctr._lean_title import tokenize_title_for_lean

__all__ = ["encode_harvard_au_record_for_lean"]

_VERBATIM_TITLE_SECTIONS: Final[frozenset[str]] = frozenset(
    {
        "unsw_social_media",
        "unsw_film",
        "unsw_tv_program",
        "unsw_tv_episode",
        "unsw_online_video",
        "unsw_podcast",
        "unsw_ai_tool",
        "apa_software",
        "apa_mobile_app",
        "aglc_case",
        "aglc_legislation",
    }
)
_SENTENCE_CONTAINER_SECTIONS: Final[frozenset[str]] = frozenset(
    {"unsw_book_chapter", "unsw_tv_episode"}
)
_LEAD_PUNCT: Final[frozenset[str]] = frozenset({"(", "["})
_TRAIL_PUNCT: Final[frozenset[str]] = frozenset({":", ",", ";", ".", "?", "!", ")", "]"})


def _format_container_for_lean(card: SourceCard, section: str) -> tuple[str, bool]:
    raw = normalize_container_title(clean_field_text(strip_control_and_bidi(card.container_title)))
    if not raw:
        return "", False
    prov = container_provenance(card)
    if _is_parsed_ref(prov):
        return raw, True
    if section in _SENTENCE_CONTAINER_SECTIONS:
        return to_sentence_case(raw, provenance=prov, capitalize_after_colon=False), True
    return raw, False


def _is_parsed_ref(prov: FieldProvenance | str | None) -> bool:
    if prov == FieldProvenance.PARSED_REFERENCE:
        return True
    return isinstance(prov, str) and prov.strip().casefold() == "parsed_reference"


def _tokenize_verbatim(text: str) -> list[dict[str, str]]:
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
            tokens.append({"kind": "plainWord", "text": core})
        for ch in reversed(trail):
            tokens.append({"kind": "punct", "text": ch})
    return tokens


def _build_title_tokens(
    card: SourceCard, section: str, *, preserve_case: bool
) -> list[dict[str, str]]:
    if section in {"unsw_social_media", "aglc_case", "aglc_legislation"}:
        return _tokenize_verbatim(sanitize_clean_text(card.title).strip())
    full_title = combined_title(card, clean_fn=clean_str)
    if not full_title:
        return []
    if preserve_case:
        return _tokenize_verbatim(full_title)
    return tokenize_title_for_lean(full_title, "", card.title_casing, preserve_legal_casing=False)


def _build_descriptors(card: SourceCard) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in (*card.descriptors, card.medium):
        cleaned = clean_field_text(raw).strip("[]").strip()
        if cleaned and cleaned.casefold() not in seen:
            seen.add(cleaned.casefold())
            out.append(cleaned)
    return out


def _populate_optional_fields(record: dict[str, Any], card: SourceCard, section: str) -> None:
    vol = clean_field_text(VOLUME_PREFIX_RE.sub("", card.volume.strip()))
    art_num = clean_field_text(ARTICLE_PREFIX_RE.sub("", card.article_number.strip()))
    pages = clean_field_text(card.pages)
    if not art_num and pages and page_value_kind(pages) == "article":
        art_num = clean_field_text(ARTICLE_PREFIX_RE.sub("", pages))
        pages = ""
    container, container_preserve = _format_container_for_lean(card, section)
    str_fields = (
        ("translatedTitle", clean_field_text(card.translated_title)),
        ("containerTitle", container),
        ("edition", clean_field_text(card.edition)),
        ("volume", vol),
        ("issue", clean_field_text(clean_issue_value(card.issue))),
        ("supplement", clean_field_text(card.supplement)),
        ("articleNumber", art_num),
        ("publisher", clean_field_text(card.publisher)),
        ("publisherPlace", clean_field_text(card.publisher_place)),
        ("institution", clean_field_text(card.institution)),
        ("archive", clean_field_text(card.archive)),
        ("archiveId", clean_field_text(card.archive_id)),
        ("reportNumber", clean_field_text(card.report_number)),
        ("version", clean_field_text(card.version)),
        ("genre", clean_field_text(card.genre).strip("[]").strip()),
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
    if container_preserve:
        record["containerPreserveCase"] = True
    if pages and (loc := encode_harvard_au_page_string(pages)) is not None:
        record["locator"] = loc
    if descriptors := _build_descriptors(card):
        record["descriptors"] = descriptors


def _populate_links_and_dates(
    record: dict[str, Any],
    card: SourceCard,
    diagnostics: list[CheckIssue],
) -> None:
    label = clean_field_text(card.source_id)
    if card.doi.strip():
        norm_doi = normalize_harvard_au_doi_for_lean(card.doi)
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
        norm_url = normalize_harvard_au_url_for_lean(card.url)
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
    if (acc := encode_harvard_au_partial_date(card.accessed_date)) is not None:
        record["accessedDate"] = acc
    if (conf_date := encode_harvard_au_partial_date(card.conference_date)) is not None:
        record["conferenceDate"] = conf_date
    if card.short_title.strip():
        record["shortTitle"] = tokenize_title_for_lean(card.short_title, "", card.title_casing)


def _append_pre_wire_diagnostics(
    card: SourceCard, encoded_date: dict[str, Any], diagnostics: list[CheckIssue]
) -> None:
    label = clean_field_text(card.source_id)
    if card.retracted:
        retraction_doi = clean_field_text(card.retraction_doi or "")
        notice = f" (notice DOI: {retraction_doi})" if card.retraction_doi else ""
        diagnostics.append(
            CheckIssue(
                code="RETRACTED_WORK",
                severity="warning",
                message=f"Source '{label}' is flagged as retracted{notice}.",
                source_id=label,
            )
        )
    if encoded_date.get("status") == "no_date" and is_bce_date(card.published_date):
        raw_desc = (
            clean_field_text(card.published_date.raw)
            if (card.published_date is not None and card.published_date.raw.strip())
            else str(card.published_date.year if card.published_date is not None else "")
        )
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


def _validate_legal_fields(card: SourceCard, stype: SourceType) -> None:
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        if not card.title.strip() and not card.legal_citation.strip():
            label = "Legislation" if stype == SourceType.LEGISLATION else "Case law"
            raise ValueError(f"{label} requires a title or legal_citation.")


def encode_harvard_au_record_for_lean(
    card: SourceCard,
    diagnostics: list[CheckIssue],
) -> dict[str, Any]:
    """Encode one Core ``SourceCard`` into a ``HarvardAURecord`` wire dict."""
    _validate_legal_fields(card, normalize_source_type(card.source_type))
    section = resolve_harvard_au_section(card)
    title_preserve = _is_parsed_ref(title_provenance(card)) or section in _VERBATIM_TITLE_SECTIONS
    encoded_date = encode_harvard_au_date_status(card)
    _append_pre_wire_diagnostics(card, encoded_date, diagnostics)

    record: dict[str, Any] = {
        "id": clean_field_text(card.source_id),
        "section": section,
        "date": encoded_date,
        "title": _build_title_tokens(card, section, preserve_case=title_preserve),
    }
    if title_preserve:
        record["titlePreserveCase"] = True
    if card.has_et_al:
        record["hasEtAl"] = True
    if card.in_text_only:
        record["inTextOnly"] = True

    for field_name, items, role_override in (
        ("creators", card.authors, None),
        ("editors", card.editors, "editor"),
        ("translators", card.translators, "translator"),
        ("otherContributors", card.other_contributors, None),
    ):
        encoded_items = [
            enc
            for item in items
            if (enc := encode_harvard_au_contributor(item, role_override=role_override)) is not None
        ]
        if encoded_items:
            record[field_name] = encoded_items

    _populate_optional_fields(record, card, section)
    _populate_links_and_dates(record, card, diagnostics)
    return record
