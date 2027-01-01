"""Per-field bibliographic verification, lookup reconciliation, and ID conflict checks."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from essay_writer.brief.programme import PAID_RESOLVERS
from essay_writer.citations.camp_cite_adapter import page_value_kind
from essay_writer.citations.citation_grounding import (
    author_kept,
    page_span_printed,
    quote_refusal,
)
from essay_writer.citations.source_author_match import (
    doi_in_gathered_text,
    fold_for_author_match,
    multi_author_in_gathered_text,
    norm_bv_text,
    reconcilable_personal_author,
)
from essay_writer.citations.textutil import span_in_gathered_text
from essay_writer.research.resolvers import RESOLVER_FILLABLE
from essay_writer.research.saved_sources import (
    abstract_lookup_fields,
    list_written,
    raw_saved_entries,
    same_lookup_value,
    saved_source_id,
)
from essay_writer.research.search_state import verified_doi_lookup_field
from essay_writer.research.sources import (
    ABSTRACT_KEPT,
    BIBLIO_FIELDS,
    FILE,
    FILE_BIBLIO_FIELDS,
    LOOKUP,
    LOOKUP_KEPT,
    canonical_doi,
    mint_source_id,
)
from essay_writer.workspace.state import load_state, research_index

_LOOKUP_AUTOFILL = frozenset({"container", "volume", "issue", "pages"})


@dataclass(frozen=True)
class GatherTextContext:
    text: str
    folded: str
    no_space_folded: str
    bv_folded: str
    collapsed_author_text: str
    opened: Any
    remembered_lookup: dict[str, str]
    abstract_kept: dict[str, str]
    doi_conflict: bool
    doi_author: str | None


def as_text(value: object) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def paid_resolver(raw: dict[str, Any]) -> str | None:
    for key in ("resolver", "via", "provider", "api", "database"):
        text = as_text(raw.get(key))
        if not text:
            continue
        lowered = text.casefold()
        for name in PAID_RESOLVERS:
            if name in lowered:
                return name
    return None


def lookup_kept(essay_id: str, locator: str) -> dict[str, str]:
    """Fields already marked lookup on the stored source.

    The stored research record is the provenance. A pack that repeats those
    values is not the writer typing them. A different value still has to be
    in the gathered file.
    """
    allowed, _digests = research_index(load_state(essay_id))
    prior = allowed.get(locator.strip().replace("\\", "/"))
    if not isinstance(prior, dict):
        return {}
    provenance = prior.get("field_sources")
    if not isinstance(provenance, dict):
        return {}
    kept: dict[str, str] = {}
    for field in LOOKUP_KEPT:
        if provenance.get(field) != LOOKUP:
            continue
        value = prior.get(field)
        if isinstance(value, str) and value.strip():
            kept[field] = value.strip()
    return kept


def build_gather_text_context(
    essay_id: str,
    locator: str,
    locator_key: str,
    raw: dict[str, Any],
    text: str,
    opened: Any,
) -> GatherTextContext:
    folded = unicodedata.normalize("NFC", text).casefold()
    no_space_folded = re.sub(r"\s+", "", folded)
    abstract_kept = abstract_lookup_fields(essay_id, locator_key)
    remembered_lookup = lookup_kept(essay_id, locator)
    raw_doi = as_text(raw.get("doi"))
    remembered_doi = remembered_lookup.get("doi") or abstract_kept.get("doi")
    doi_conflict = bool(
        raw_doi and remembered_doi and canonical_doi(raw_doi) != canonical_doi(remembered_doi)
    )
    doi_author = (
        None
        if ("author" in remembered_lookup or "author" in abstract_kept or doi_conflict)
        else verified_doi_lookup_field(essay_id, raw_doi, folded, "author")
    )
    return GatherTextContext(
        text=text,
        folded=folded,
        no_space_folded=no_space_folded,
        bv_folded=norm_bv_text(text),
        collapsed_author_text=fold_for_author_match(text),
        opened=opened,
        remembered_lookup=remembered_lookup,
        abstract_kept=abstract_kept,
        doi_conflict=doi_conflict,
        doi_author=doi_author,
    )


def _scan_saved_entries(
    essay_id: str, locator_key: str, raw_id: str
) -> tuple[dict[str, Any] | None, bool]:
    folded_loc = locator_key.casefold()
    canon_entry: dict[str, Any] | None = None
    conflicting_id_owner = False
    for entry in raw_saved_entries(essay_id):
        raw_entry: object = entry
        if not isinstance(raw_entry, dict):
            continue
        ent_loc = str(entry.get("locator") or "").strip().replace("\\", "/")
        if ent_loc.casefold() == folded_loc and canon_entry is None:
            canon_entry = entry
        ent_id = str(entry.get("source_id") or entry.get("id") or "").strip()
        if raw_id and ent_id == raw_id and ent_loc and ent_loc.casefold() != folded_loc:
            conflicting_id_owner = True
    return canon_entry, conflicting_id_owner


def reconcile_saved_short_id(
    essay_id: str,
    locator_key: str,
    kept: dict[str, Any],
    raw: dict[str, Any],
    label: str,
) -> tuple[bool, list[dict[str, str]]]:
    issues: list[dict[str, str]] = []
    raw_short_id = as_text(raw.get("short_id"))
    written_list = bool(essay_id and list_written(essay_id))
    canon_entry, conflicting_id_owner = (
        _scan_saved_entries(essay_id, locator_key, kept["id"]) if written_list else (None, False)
    )
    if written_list:
        canon_short = as_text(canon_entry.get("short_id")) if canon_entry is not None else None
        if canon_short:
            if raw_short_id and raw_short_id != canon_short:
                issues.append(
                    {
                        "code": "not-in-sources",
                        "reason": f"{label} short_id {raw_short_id!r} does not match saved sources.json.",
                    }
                )
            kept["short_id"] = canon_short
        elif raw_short_id:
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": f"{label} short_id {raw_short_id!r} is not on saved sources.json.",
                }
            )
    elif raw_short_id:
        kept["short_id"] = raw_short_id
    return conflicting_id_owner, issues


def _not_in_text_issue(label: str, field: str, text_value: str) -> dict[str, str]:
    return {
        "code": "not-in-sources",
        "reason": (
            f"{label} {field} {text_value!r} is not in the gathered text. "
            "Leave it out rather than inventing it."
        ),
    }


def _verify_abstract_kept_field(
    label: str,
    field: str,
    text_value: str | None,
    remembered: str,
    ctx: GatherTextContext,
    kept: dict[str, Any],
    field_sources: dict[str, str],
) -> dict[str, str] | None:
    if text_value is None or same_lookup_value(field, text_value, remembered):
        kept[field] = remembered
        field_sources[field] = LOOKUP
        return None
    if (
        field == "author"
        and not ctx.doi_conflict
        and reconcilable_personal_author(text_value, remembered)
    ):
        kept[field] = remembered
        field_sources[field] = LOOKUP
        return None
    return {
        "code": "not-in-sources",
        "reason": (
            f"{label} {field} {text_value!r} does not match the looked-up value {remembered!r}."
        ),
    }


def _autofill_lookup_field(
    field: str,
    remembered: str | None,
    kept: dict[str, Any],
    field_sources: dict[str, str],
) -> None:
    if field not in _LOOKUP_AUTOFILL or not remembered:
        return
    if field == "pages" and page_value_kind(remembered) == "article":
        kept["article_number"] = remembered
        field_sources["article_number"] = LOOKUP
    else:
        kept[field] = remembered
        field_sources[field] = LOOKUP


def _verify_doi_author_field(
    label: str,
    text_value: str,
    doi_author: str,
    kept: dict[str, Any],
    field_sources: dict[str, str],
) -> dict[str, str] | None:
    if same_lookup_value("author", text_value, doi_author) or reconcilable_personal_author(
        text_value, doi_author
    ):
        kept["author"] = doi_author
        field_sources["author"] = LOOKUP
        return None
    return {
        "code": "not-in-sources",
        "reason": (
            f"{label} author {text_value!r} does not match the looked-up value {doi_author!r}."
        ),
    }


def _verify_pages_field(
    text_value: str,
    remembered: str | None,
    opened: Any,
    kept: dict[str, Any],
    field_sources: dict[str, str],
) -> bool:
    kind = page_value_kind(text_value)
    from_lookup = bool(remembered and same_lookup_value("pages", text_value, remembered))
    if kind == "article" and from_lookup and remembered:
        kept["article_number"] = remembered
        field_sources["article_number"] = LOOKUP
        return True
    if opened is None:
        return False
    printed = page_span_printed(text_value, opened.printed_pages)
    if kind in {"range", "page"} and (from_lookup or printed):
        kept["pages"] = remembered if from_lookup and remembered else text_value
        field_sources["pages"] = LOOKUP if from_lookup else FILE
        return True
    if printed:
        kept["pages"] = text_value
        field_sources["pages"] = FILE
    return True


def _record_file_source(field: str, field_sources: dict[str, str]) -> None:
    if field in FILE_BIBLIO_FIELDS or field in RESOLVER_FILLABLE:
        field_sources[field] = FILE


def _verify_file_biblio_field(
    label: str,
    field: str,
    text_value: str,
    ctx: GatherTextContext,
    kept: dict[str, Any],
    field_sources: dict[str, str],
) -> dict[str, str] | None:
    if field == "title":
        normalized_title = re.sub(r"\s+", " ", text_value).strip()
        if not span_in_gathered_text(normalized_title, ctx.text, casefold=True):
            return _not_in_text_issue(label, field, text_value)
        kept[field] = normalized_title
        field_sources[field] = FILE
        return None
    if field in {"container", "publisher"}:
        normalized_val = re.sub(r"\s+", " ", text_value).strip()
        matched = span_in_gathered_text(normalized_val, ctx.text, casefold=True)
        if not matched and field == "publisher":
            bv_val = norm_bv_text(normalized_val)
            matched = bool(bv_val) and bv_val in ctx.bv_folded
        if not matched:
            return _not_in_text_issue(label, field, text_value)
        kept[field] = normalized_val
        _record_file_source(field, field_sources)
        return None
    if field == "doi":
        if not doi_in_gathered_text(text_value, ctx.folded, ctx.no_space_folded):
            return _not_in_text_issue(label, field, text_value)
        kept[field] = text_value
        _record_file_source(field, field_sources)
        return None
    if field == "author":
        normalized_author = re.sub(r"\s+", " ", text_value).strip()
        if not span_in_gathered_text(
            normalized_author, ctx.text, casefold=True
        ) and not multi_author_in_gathered_text(normalized_author, ctx.collapsed_author_text):
            return _not_in_text_issue(label, field, text_value)
        kept[field] = normalized_author
        field_sources[field] = FILE
        return None
    if text_value.casefold() not in ctx.folded:
        return _not_in_text_issue(label, field, text_value)
    kept[field] = text_value
    _record_file_source(field, field_sources)
    return None


def _verify_single_biblio_field(
    raw: dict[str, Any],
    field: str,
    label: str,
    ctx: GatherTextContext,
    kept: dict[str, Any],
    field_sources: dict[str, str],
) -> dict[str, str] | None:
    text_value = as_text(raw.get(field))
    if field in ctx.remembered_lookup:
        remembered: str | None = ctx.remembered_lookup[field]
    elif field in ctx.abstract_kept:
        remembered = ctx.abstract_kept[field]
    else:
        remembered = None
    if field in ABSTRACT_KEPT and remembered:
        return _verify_abstract_kept_field(
            label, field, text_value, remembered, ctx, kept, field_sources
        )
    if text_value is None:
        _autofill_lookup_field(field, remembered, kept, field_sources)
        return None
    if field == "author" and ctx.doi_author:
        return _verify_doi_author_field(label, text_value, ctx.doi_author, kept, field_sources)
    if field == "author" and ctx.opened is not None:
        corrected = author_kept(text_value, ctx.opened)
        if corrected:
            kept["author"] = corrected
            field_sources[field] = FILE
            return None
    if field == "pages" and _verify_pages_field(
        text_value, remembered, ctx.opened, kept, field_sources
    ):
        return None
    if remembered and same_lookup_value(field, text_value, remembered):
        kept[field] = remembered
        field_sources[field] = LOOKUP
        return None
    return _verify_file_biblio_field(label, field, text_value, ctx, kept, field_sources)


def verify_biblio_and_quote(
    raw: dict[str, Any],
    label: str,
    ctx: GatherTextContext,
    kept: dict[str, Any],
) -> tuple[dict[str, str], list[dict[str, str]]]:
    field_sources: dict[str, str] = {}
    issues: list[dict[str, str]] = []
    for field in BIBLIO_FIELDS:
        issue = _verify_single_biblio_field(raw, field, label, ctx, kept, field_sources)
        if issue is not None:
            issues.append(issue)
    if ctx.opened is not None and ctx.opened.article_number:
        claimed_article = as_text(raw.get("article_number"))
        if claimed_article is None or claimed_article == ctx.opened.article_number:
            kept["article_number"] = ctx.opened.article_number
        elif claimed_article.casefold() not in ctx.folded:
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": (
                        f"{label} article number {claimed_article!r} is not in the gathered text. "
                        "Leave it out rather than inventing it."
                    ),
                }
            )
    quote = as_text(raw.get("quote"))
    if quote is not None:
        missing = quote_refusal(not span_in_gathered_text(quote, ctx.text), ctx.opened)
        if missing:
            issues.append({"code": "not-in-sources", "reason": f"{label} {missing}"})
        else:
            kept["quote"] = quote
    return field_sources, issues


def _has_gathered_id_conflict(essay_id: str, source_id: str, locator_key: str) -> bool:
    research_state = load_state(essay_id).get("research") or {}
    folded_loc = locator_key.casefold()
    for depth in ("summary", "full"):
        depth_rec = research_state.get(depth)
        if not isinstance(depth_rec, dict):
            continue
        for rrow in depth_rec.get("sources") or ():
            if not isinstance(rrow, dict):
                continue
            rloc = as_text(rrow.get("locator")) or ""
            if (
                as_text(rrow.get("id")) == source_id
                and rloc
                and rloc.replace("\\", "/").casefold() != folded_loc
            ):
                return True
    return False


def resolve_source_id(
    essay_id: str,
    kept: dict[str, Any],
    label: str,
    *,
    conflicting_id_owner: bool,
) -> list[dict[str, str]]:
    saved = saved_source_id(essay_id, kept["locator"])
    if saved:
        if kept["id"] and kept["id"] != saved and conflicting_id_owner:
            return [
                {
                    "code": "not-in-sources",
                    "reason": f"{label} id {kept['id']!r} belongs to another saved source.",
                }
            ]
        kept["id"] = saved
        return []
    if conflicting_id_owner:
        return [
            {
                "code": "not-in-sources",
                "reason": f"{label} id {kept['id']!r} belongs to another saved source.",
            }
        ]
    if essay_id and kept["id"] and _has_gathered_id_conflict(essay_id, kept["id"], kept["locator"]):
        return [
            {
                "code": "not-in-sources",
                "reason": f"{label} id {kept['id']!r} belongs to another gathered source.",
            }
        ]
    kept["id"] = mint_source_id(kept) or ("loc:" + kept["locator"].casefold())
    return []
