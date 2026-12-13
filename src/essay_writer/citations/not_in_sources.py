"""not in the sources. A bibliographic claim may appear only when the gathered
text of this essay contains it. Sample reference-list lines are not sources.
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from essay_writer.brief.programme import PAID_RESOLVERS
from essay_writer.citations.cite_open import (
    author_kept,
    lookup_page_covers,
    open_for_citation,
    page_span_printed,
    page_value_kind,
    pdf_from_source,
    printed_pages_for,
    quote_refusal,
    read_gathered_text,
)
from essay_writer.citations.textutil import fold_name, span_in_gathered_text
from essay_writer.research.resolvers import RESOLVER_FILLABLE
from essay_writer.research.sources import (
    ABSTRACT_KEPT,
    BIBLIO_FIELDS,
    FILE,
    FILE_BIBLIO_FIELDS,
    LOOKUP,
    LOOKUP_KEPT,
    canonical_doi,
    is_organisation_name,
    split_natural_person,
    structured_authors,
)
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.paths import locator_target, work_dir
from essay_writer.workspace.state import load_state, research_index

CLAIM_FIELDS = BIBLIO_FIELDS + ("quote",)


def _as_text(value: object) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _paid(raw: dict[str, Any]) -> str | None:
    for key in ("resolver", "via", "provider", "api", "database"):
        text = _as_text(raw.get(key))
        if not text:
            continue
        lowered = text.casefold()
        for name in PAID_RESOLVERS:
            if name in lowered:
                return name
    return None


_LOOKUP_KEPT = LOOKUP_KEPT
_ABSTRACT_KEPT = ABSTRACT_KEPT
_LOOKUP_AUTOFILL = frozenset({"container", "volume", "issue", "pages"})


_BV_SUFFIX = re.compile(r"\b(?:b\.\s*v\.?|bv\.?)(?![a-z0-9])")


def _norm_personal_piece(value: str) -> str:
    return (
        unicodedata.normalize("NFC", fold_name(value))
        .strip()
        .rstrip(".")
        .strip()
        .casefold()
        .replace("i\u0307", "i")
    )


def _norm_bv_text(value: str) -> str:
    collapsed = (
        re.sub(r"\s+", " ", unicodedata.normalize("NFC", fold_name(value))).strip().casefold()
    )
    return _BV_SUFFIX.sub("bv", collapsed)


def _doi_in_gathered_text(raw_doi: str, folded: str, no_space_folded: str) -> bool:
    canon = canonical_doi(raw_doi)
    if not canon:
        return raw_doi.casefold() in folded
    if canon in folded:
        return True
    compact = re.sub(r"\s+", "", canon)
    return bool(compact) and compact in no_space_folded


def _fold_for_author_match(text: str) -> str:
    collapsed = re.sub(r"\s+", " ", text)
    return (
        unicodedata.normalize("NFC", fold_name(collapsed))
        .replace("\u2011", "-")
        .replace("\u0130", "I")
        .replace("i\u0307", "i")
    )


def _surname_pattern(surname: str, *, require_cap: bool) -> str:
    if not require_cap:
        return rf"(?i:{re.escape(surname)})"
    parts = surname.split()
    if not parts:
        return rf"(?i:{re.escape(surname)})"
    last = parts[-1]
    last_pat = f"{re.escape(last[0].upper())}(?i:{re.escape(last[1:])})"
    if len(parts) == 1:
        return last_pat
    prefix = " ".join(parts[:-1])
    return rf"(?i:{re.escape(prefix)}\s+){last_pat}"


def _given_sequence_pattern(tokens: list[str], *, inverted: bool) -> str:
    pieces: list[str] = []
    last_idx = len(tokens) - 1
    for idx, tok in enumerate(tokens):
        is_last = idx == last_idx
        if len(tok) == 1:
            upper = re.escape(tok.upper())
            if is_last and inverted:
                pieces.append(rf"{upper}(?:\.|[^\W\d_]*)")
            else:
                pieces.append(rf"(?:{upper}\.[\s\-]*|{upper}[^\W\d_]*[\s\-]+)")
        else:
            escaped = re.escape(tok)
            if is_last and inverted:
                pieces.append(rf"(?i:{escaped})")
            else:
                pieces.append(rf"(?i:{escaped})[\s\-]+")
    return "".join(pieces)


def _person_in_gathered_text(given: list[str], surname: str, collapsed_text: str) -> bool:
    if not given or not surname:
        return False
    initials_only = all(len(tok) == 1 for tok in given)
    surname_pat = _surname_pattern(surname, require_cap=initials_only)
    given_first = _given_sequence_pattern(given, inverted=False)
    middle = r"(?:(?!(?i:and)\b)[^\W\d_]+\.?[\s\-]+){0,1}" if len(given) == 1 else ""
    natural_pat = rf"(?<![^\W\d_]){given_first}{middle}{surname_pat}(?![^\W\d_])"
    if re.search(natural_pat, collapsed_text) is not None:
        return True
    given_inv = _given_sequence_pattern(given, inverted=True)
    inverted_pat = rf"(?<![^\W\d_]){surname_pat},\s*{given_inv}(?![^\W\d_])"
    return re.search(inverted_pat, collapsed_text) is not None


def _multi_author_in_gathered_text(claimed: str, collapsed_text: str) -> bool:
    people = _parse_personal_authors(claimed)
    if not people:
        return False
    return all(
        _person_in_gathered_text(given, surname, collapsed_text) for given, surname in people
    )


def _tokenize_given(given: str) -> list[str]:
    cleaned = _norm_personal_piece(given)
    if not cleaned:
        return []
    tokens: list[str] = []
    for raw_part in re.split(r"[\s.\-]+", cleaned):
        part = raw_part.strip(",;:")
        if not part:
            continue
        if not any(ch.isalpha() for ch in part):
            return []
        tokens.append(part)
    return tokens


def _personal_pair(family_raw: str, given_raw: str) -> tuple[list[str], str] | None:
    if is_organisation_name(f"{family_raw}, {given_raw}") or is_organisation_name(family_raw):
        return None
    surname = _norm_personal_piece(family_raw)
    given = _tokenize_given(given_raw)
    if not surname or not given or not any(ch.isalpha() for ch in surname):
        return None
    return given, surname


def _parse_personal_authors(raw: str) -> list[tuple[list[str], str]] | None:
    text = raw.strip()
    if not text:
        return None
    if ";" in text:
        normalized = "; ".join(
            re.sub(r"^(?:and|&)\s+", "", part.strip(), flags=re.IGNORECASE)
            for part in text.split(";")
            if part.strip()
        )
    else:
        normalized = text
    parsed = structured_authors(normalized)
    if not parsed or any(item.get("et_al") is True for item in parsed):
        return None
    people: list[tuple[list[str], str]] = []
    for item in parsed:
        if item.get("organisation"):
            return None
        family = item.get("family")
        given = item.get("given")
        if not isinstance(family, str) or not isinstance(given, str):
            return None
        if len(parsed) == 1 and ";" not in normalized:
            left_nat = split_natural_person(family)
            right_nat = split_natural_person(given)
            if left_nat is not None and right_nat is not None:
                for nat_family, nat_given in (left_nat, right_nat):
                    person = _personal_pair(nat_family, nat_given)
                    if person is None:
                        return None
                    people.append(person)
                continue
        person = _personal_pair(family, given)
        if person is None:
            return None
        people.append(person)
    return people or None


def _given_token_compatible(left: str, right: str) -> bool:
    if left == right:
        return True
    if len(left) == 1 and right.startswith(left):
        return True
    return len(right) == 1 and left.startswith(right)


def _reconcilable_personal_author(claimed: str, remembered: str) -> bool:
    """True when claimed and remembered name the same personal authors in order
    with exact (case-insensitive, accent-aware) surnames and compatible
    given-name/initial abbreviations or expansions."""
    left = _parse_personal_authors(claimed)
    right = _parse_personal_authors(remembered)
    if left is None or right is None or len(left) != len(right):
        return False
    for (left_given, left_surname), (right_given, right_surname) in zip(left, right, strict=True):
        if left_surname != right_surname:
            return False
        short, long = (
            (left_given, right_given)
            if len(left_given) <= len(right_given)
            else (right_given, left_given)
        )
        if not short:
            return False
        if not all(_given_token_compatible(a, b) for a, b in zip(short, long, strict=False)):
            return False
    return True


def _doi_lookup_author(essay_id: str, raw_doi: str | None, folded_text: str) -> str | None:
    """Stored lookup author for a canonical DOI that is verified in the gathered text."""
    target = canonical_doi(raw_doi)
    if not essay_id or not target:
        return None
    if target not in folded_text and re.sub(r"\s+", "", target) not in re.sub(
        r"\s+", "", folded_text
    ):
        return None
    path = work_dir(essay_id) / "search-results.json"
    if path.is_file():
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            stored = None
        if isinstance(stored, dict):
            for key in ("pdf_files", "abstract_files"):
                rows = stored.get(key)
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    if canonical_doi(row.get("doi")) != target:
                        continue
                    author = _as_text(row.get("author"))
                    if author:
                        return author
    allowed, _digests = research_index(load_state(essay_id))
    for prior in allowed.values():
        if not isinstance(prior, dict):
            continue
        if canonical_doi(prior.get("doi")) != target:
            continue
        provenance = prior.get("field_sources")
        if isinstance(provenance, dict) and provenance.get("author") == LOOKUP:
            author = _as_text(prior.get("author"))
            if author:
                return author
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
    for field in _LOOKUP_KEPT:
        if provenance.get(field) != LOOKUP:
            continue
        value = prior.get(field)
        if isinstance(value, str) and value.strip():
            kept[field] = value.strip()
    return kept


def gather_source(
    essay_id: str, raw: object, index: int
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    label = f"sources[{index}]"
    if not isinstance(raw, dict):
        return None, [
            {
                "code": "not-in-sources",
                "reason": "Part of the gathered source was not sent in a form I can read.",
            }
        ]
    origin = raw.get("origin")
    if origin in {"sample", "samples", "reference-list"}:
        return None, [
            {
                "code": "not-in-sources",
                "reason": f"{label} uses a sample reference list. Those lines were not gathered.",
            }
        ]
    from essay_writer.research.sources import is_retracted_source

    if is_retracted_source(raw):
        return None, [
            {
                "code": "retracted-source",
                "reason": (
                    f"{label} has been retracted and cannot be used in this essay. "
                    "Remove it from the sources and draft."
                ),
            }
        ]
    paid = _paid(raw)
    if paid:
        return None, [
            {
                "code": "not-in-sources",
                "reason": f"{label} names the paid resolver {paid}. This tool uses free reading of gathered files only.",
            }
        ]
    locator = raw.get("locator")
    if not isinstance(locator, str) or not locator.strip():
        claimed = [field for field in CLAIM_FIELDS if _as_text(raw.get(field))]
        if claimed:
            return None, [
                {
                    "code": "not-in-sources",
                    "reason": (
                        f"{label} has {', '.join(claimed)} but no gathered locator. "
                        "Do not invent authors, titles, years, quotations, pages, or DOIs."
                    ),
                }
            ]
        return None, [{"code": "not-in-sources", "reason": f"{label} has no gathered locator"}]
    try:
        kind, path = locator_target(essay_id, locator)
    except ValueError as exc:
        reason = str(exc)
        if reason == "cross-essay":
            return None, [
                {
                    "code": "cross-essay",
                    "reason": f"{label} points at a different essay id. Briefs and uploads do not cross.",
                }
            ]
        if reason == "sample-reference":
            return None, [
                {
                    "code": "not-in-sources",
                    "reason": f"{label} points at the samples study. A reference-list line there is not a gathered source.",
                }
            ]
        return None, [{"code": "not-in-sources", "reason": f"{label}: {reason}"}]
    if origin not in {"upload", "brief", "kb1"}:
        return None, [
            {
                "code": "not-in-sources",
                "reason": f"{label} origin must be upload, brief, or kb1.",
            }
        ]
    if origin == "kb1" and kind not in {"kb1", "kb1-file"}:
        return None, [
            {"code": "not-in-sources", "reason": f"{label} origin kb1 does not match the locator"}
        ]
    if origin == "upload" and kind != "upload":
        return None, [
            {
                "code": "not-in-sources",
                "reason": f"{label} origin upload does not match the locator",
            }
        ]
    if origin == "brief" and kind != "brief":
        return None, [
            {"code": "not-in-sources", "reason": f"{label} origin brief does not match the locator"}
        ]

    if kind == "kb1-file":
        if path is None:
            raise RuntimeError(f"{label} has a kb1-file locator with no path")
        if not path.is_file():
            return None, [
                {
                    "code": "not-in-sources",
                    "reason": f"{label} KB1 note is not a file on disk: {locator}",
                }
            ]
        try:
            text = read_gathered_text(path, essay_id)
            sha = file_sha256(path)
        except ValueError as exc:
            return None, [{"code": "not-in-sources", "reason": f"{label}: {exc}"}]
    elif kind == "kb1":
        return None, [
            {
                "code": "not-in-sources",
                "reason": (
                    f"{label} is a KB1 note without a file. "
                    "An excerpt is not a gathered source. Leave it out rather than inventing it."
                ),
            }
        ]
    else:
        if path is None:
            raise RuntimeError(f"{label} has a {kind} locator with no path")
        if not path.is_file():
            return None, [
                {
                    "code": "not-in-sources",
                    "reason": f"{label} locator is not a file on disk: {locator}",
                }
            ]
        try:
            text = read_gathered_text(path, essay_id)
            sha = file_sha256(path)
        except ValueError as exc:
            return None, [{"code": "not-in-sources", "reason": f"{label}: {exc}"}]

    opened = open_for_citation(path, essay_id) if path.suffix.lower() == ".pdf" else None
    if opened is not None:
        text = opened.text
    issues: list[dict[str, str]] = []
    kept: dict[str, Any] = {
        "id": _as_text(raw.get("id")) or "",
        "origin": origin,
        "locator": locator.strip().replace("\\", "/"),
        "gathered": True,
        "sha256": sha,
    }
    locator_key = locator.strip().replace("\\", "/")
    raw_short_id = _as_text(raw.get("short_id"))
    written_list = False
    canon_entry: dict[str, Any] | None = None
    conflicting_id_owner = False
    if essay_id:
        from essay_writer.research.saved_sources import list_written, raw_saved_entries

        written_list = list_written(essay_id)
        if written_list:
            folded_loc = locator_key.casefold()
            for entry in raw_saved_entries(essay_id):
                if not isinstance(entry, dict):
                    continue
                ent_loc = str(entry.get("locator") or "").strip().replace("\\", "/")
                if ent_loc.casefold() == folded_loc and canon_entry is None:
                    canon_entry = entry
                raw_id = kept["id"]
                ent_id = str(entry.get("source_id") or entry.get("id") or "").strip()
                if raw_id and ent_id == raw_id and ent_loc and ent_loc.casefold() != folded_loc:
                    conflicting_id_owner = True
    if written_list:
        canon_short = _as_text(canon_entry.get("short_id")) if canon_entry is not None else None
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
    folded = unicodedata.normalize("NFC", text).casefold()
    no_space_folded = re.sub(r"\s+", "", folded)
    bv_folded = _norm_bv_text(text)
    collapsed_author_text = _fold_for_author_match(text)
    field_sources: dict[str, str] = {}
    from essay_writer.research.saved_sources import abstract_lookup_fields, same_lookup_value

    abstract_kept = abstract_lookup_fields(essay_id, locator_key)
    remembered_lookup = lookup_kept(essay_id, locator)
    raw_doi = _as_text(raw.get("doi"))
    remembered_doi = remembered_lookup.get("doi") or abstract_kept.get("doi")
    doi_conflict = bool(
        raw_doi and remembered_doi and canonical_doi(raw_doi) != canonical_doi(remembered_doi)
    )
    doi_author = (
        None
        if ("author" in remembered_lookup or "author" in abstract_kept or doi_conflict)
        else _doi_lookup_author(essay_id, raw_doi, folded)
    )
    for field in BIBLIO_FIELDS:
        text_value = _as_text(raw.get(field))
        if field in remembered_lookup:
            remembered = remembered_lookup[field]
        elif field in abstract_kept:
            remembered = abstract_kept[field]
        else:
            remembered = None
        if field in _ABSTRACT_KEPT and remembered:
            # A matching look-up author, year, title, or DOI stays, including on a
            # kept PDF. A different claimed value refuses the source.
            if text_value is None or same_lookup_value(field, text_value, remembered):
                kept[field] = remembered
                field_sources[field] = LOOKUP
                continue
            if (
                field == "author"
                and not doi_conflict
                and _reconcilable_personal_author(text_value, remembered)
            ):
                kept[field] = remembered
                field_sources[field] = LOOKUP
                continue
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": (
                        f"{label} {field} {text_value!r} does not match "
                        f"the looked-up value {remembered!r}."
                    ),
                }
            )
            continue
        if text_value is None:
            if field in _LOOKUP_AUTOFILL and remembered:
                if field == "pages" and page_value_kind(remembered) == "article":
                    kept["article_number"] = remembered
                    field_sources["article_number"] = LOOKUP
                else:
                    kept[field] = remembered
                    field_sources[field] = LOOKUP
            continue
        if field == "author" and doi_author:
            if same_lookup_value("author", text_value, doi_author) or _reconcilable_personal_author(
                text_value, doi_author
            ):
                kept["author"] = doi_author
                field_sources["author"] = LOOKUP
                continue
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": (
                        f"{label} author {text_value!r} does not match "
                        f"the looked-up value {doi_author!r}."
                    ),
                }
            )
            continue
        if field == "author" and opened is not None:
            corrected = author_kept(text_value, opened)
            if corrected:
                kept["author"] = corrected
                field_sources[field] = FILE
                continue
        if field == "pages":
            kind = page_value_kind(text_value)
            from_lookup = bool(remembered and same_lookup_value("pages", text_value, remembered))
            if kind == "article" and from_lookup and remembered:
                kept["article_number"] = remembered
                field_sources["article_number"] = LOOKUP
                continue
            if opened is not None:
                printed = page_span_printed(text_value, opened.printed_pages)
                if kind in {"range", "page"} and (from_lookup or printed):
                    # A matching look-up keeps its page, including a lone
                    # page. A page the file does not print and no look-up
                    # marks stays blank rather than being kept on a guess.
                    kept["pages"] = remembered if from_lookup and remembered else text_value
                    field_sources[field] = LOOKUP if from_lookup else FILE
                    continue
                if printed:
                    kept["pages"] = text_value
                    field_sources[field] = FILE
                continue
        if remembered and same_lookup_value(field, text_value, remembered):
            kept[field] = remembered
            field_sources[field] = LOOKUP
            continue
        if field == "title":
            normalized_title = re.sub(r"\s+", " ", text_value).strip()
            if not span_in_gathered_text(normalized_title, text, casefold=True):
                issues.append(
                    {
                        "code": "not-in-sources",
                        "reason": (
                            f"{label} {field} {text_value!r} is not in the gathered text. "
                            "Leave it out rather than inventing it."
                        ),
                    }
                )
                continue
            kept[field] = normalized_title
            field_sources[field] = FILE
            continue
        if field in {"container", "publisher"}:
            normalized_val = re.sub(r"\s+", " ", text_value).strip()
            matched_field = span_in_gathered_text(normalized_val, text, casefold=True)
            if not matched_field and field == "publisher":
                bv_val = _norm_bv_text(normalized_val)
                matched_field = bool(bv_val) and bv_val in bv_folded
            if not matched_field:
                issues.append(
                    {
                        "code": "not-in-sources",
                        "reason": (
                            f"{label} {field} {text_value!r} is not in the gathered text. "
                            "Leave it out rather than inventing it."
                        ),
                    }
                )
                continue
            kept[field] = normalized_val
            if field in FILE_BIBLIO_FIELDS or field in RESOLVER_FILLABLE:
                field_sources[field] = FILE
            continue
        if field == "doi":
            if not _doi_in_gathered_text(text_value, folded, no_space_folded):
                issues.append(
                    {
                        "code": "not-in-sources",
                        "reason": (
                            f"{label} {field} {text_value!r} is not in the gathered text. "
                            "Leave it out rather than inventing it."
                        ),
                    }
                )
                continue
            kept[field] = text_value
            if field in FILE_BIBLIO_FIELDS or field in RESOLVER_FILLABLE:
                field_sources[field] = FILE
            continue
        if field == "author":
            normalized_author = re.sub(r"\s+", " ", text_value).strip()
            if not span_in_gathered_text(
                normalized_author, text, casefold=True
            ) and not _multi_author_in_gathered_text(normalized_author, collapsed_author_text):
                issues.append(
                    {
                        "code": "not-in-sources",
                        "reason": (
                            f"{label} {field} {text_value!r} is not in the gathered text. "
                            "Leave it out rather than inventing it."
                        ),
                    }
                )
                continue
            kept[field] = normalized_author
            field_sources[field] = FILE
            continue
        if text_value.casefold() not in folded:
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": (
                        f"{label} {field} {text_value!r} is not in the gathered text. "
                        "Leave it out rather than inventing it."
                    ),
                }
            )
            continue
        kept[field] = text_value
        if field in FILE_BIBLIO_FIELDS or field in RESOLVER_FILLABLE:
            field_sources[field] = FILE
    if opened is not None and opened.article_number:
        claimed_article = _as_text(raw.get("article_number"))
        if claimed_article is None or claimed_article == opened.article_number:
            kept["article_number"] = opened.article_number
        elif claimed_article.casefold() not in folded:
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": (
                        f"{label} article number {claimed_article!r} is not in the gathered text. "
                        "Leave it out rather than inventing it."
                    ),
                }
            )
    quote = _as_text(raw.get("quote"))
    if quote is not None:
        missing = quote_refusal(not span_in_gathered_text(quote, text), opened)
        if missing:
            issues.append({"code": "not-in-sources", "reason": f"{label} {missing}"})
        else:
            kept["quote"] = quote
    if field_sources:
        kept["field_sources"] = field_sources
    if issues:
        return None, issues
    from essay_writer.research.saved_sources import saved_source_id
    from essay_writer.research.sources import mint_source_id

    saved = saved_source_id(essay_id, kept["locator"])
    if saved:
        if kept["id"] and kept["id"] != saved and conflicting_id_owner:
            return None, [
                {
                    "code": "not-in-sources",
                    "reason": f"{label} id {kept['id']!r} belongs to another saved source.",
                }
            ]
        kept["id"] = saved
    else:
        if conflicting_id_owner:
            return None, [
                {
                    "code": "not-in-sources",
                    "reason": f"{label} id {kept['id']!r} belongs to another saved source.",
                }
            ]
        if essay_id and kept["id"]:
            research_state = load_state(essay_id).get("research") or {}
            folded_loc = kept["locator"].casefold()
            for depth in ("summary", "full"):
                depth_rec = research_state.get(depth)
                if not isinstance(depth_rec, dict):
                    continue
                for rrow in depth_rec.get("sources") or ():
                    if not isinstance(rrow, dict):
                        continue
                    rloc = _as_text(rrow.get("locator")) or ""
                    if (
                        _as_text(rrow.get("id")) == kept["id"]
                        and rloc
                        and rloc.replace("\\", "/").casefold() != folded_loc
                    ):
                        return None, [
                            {
                                "code": "not-in-sources",
                                "reason": f"{label} id {kept['id']!r} belongs to another gathered source.",
                            }
                        ]
        kept["id"] = mint_source_id(kept) or ("loc:" + kept["locator"].casefold())
    return kept, []


def gather_sources(
    essay_id: str, sources: object
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    if sources is None:
        return [], []
    if not isinstance(sources, list):
        return [], [{"code": "not-in-sources", "reason": "sources must be a list"}]
    kept: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, raw in enumerate(sources):
        source, source_issues = gather_source(essay_id, raw, index)
        issues.extend(source_issues)
        if source is None:
            continue
        supplied = _as_text(raw.get("id")) if isinstance(raw, dict) else ""
        if source["id"] in seen:
            # The same work assigned the same id. It is not stored twice.
            # A caller that sent one id for two records is still refused.
            if not supplied:
                continue
            issues.append(
                {"code": "not-in-sources", "reason": f"duplicate source id {source['id']}"}
            )
            continue
        seen.add(source["id"])
        kept.append(source)
    return kept, issues


def _ungathered_reason(source: dict[str, Any], essay_id: str | None = None) -> str | None:
    """Why this source cannot support a claim. None when the file was gathered."""
    origin = source.get("origin")
    if origin in {"sample", "samples", "reference-list"}:
        return "uses a sample reference list. Those lines were not gathered."
    paid = _paid(source)
    if paid:
        return f"names the paid resolver {paid}."
    locator = source.get("locator")
    if not isinstance(locator, str) or not locator.strip():
        return "has no gathered locator."
    parts = locator.strip().replace("\\", "/").split("/")
    if len(parts) < 2 or not parts[1]:
        return "has no gathered locator."
    essay = essay_id.strip() if isinstance(essay_id, str) and essay_id.strip() else parts[1]
    try:
        kind, path = locator_target(essay, locator)
    except ValueError as exc:
        return str(exc)
    if origin not in {"upload", "brief", "kb1"}:
        return "origin must be upload, brief, or kb1."
    if origin == "upload" and kind != "upload":
        return "origin upload does not match the locator."
    if origin == "brief" and kind != "brief":
        return "origin brief does not match the locator."
    if origin == "kb1" and kind not in {"kb1", "kb1-file"}:
        return "origin kb1 does not match the locator."
    if kind == "kb1" or path is None or not path.is_file():
        if origin == "kb1" or kind == "kb1-file":
            return "KB1 note is not a file on disk."
        return "locator is not a file on disk."
    return None


def check_claims(
    sources: list[dict[str, Any]],
    claims: object,
    texts: dict[str, str],
    essay_id: str | None = None,
) -> list[dict[str, str]]:
    if claims is None:
        return []
    if not isinstance(claims, list):
        return [{"code": "not-in-sources", "reason": "claims must be a list"}]
    by_id = {source["id"]: source for source in sources}
    issues: list[dict[str, str]] = []
    for index, claim in enumerate(claims):
        label = f"claims[{index}]"
        if not isinstance(claim, dict):
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": "Part of the gathered source was not sent in a form I can read.",
                }
            )
            continue
        source = by_id.get(claim.get("source_id"))
        if source is None:
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": f"{label} cites a source that was not gathered.",
                }
            )
            continue
        refused = _ungathered_reason(source, essay_id)
        if refused:
            code = "cross-essay" if refused == "cross-essay" else "not-in-sources"
            issues.append({"code": code, "reason": f"{label} {refused}"})
            continue
        text = texts.get(source["locator"], "")
        path = pdf_from_source(source, essay_id or None)
        opened = open_for_citation(path, essay_id or None) if path is not None else None
        quote = claim.get("quote")
        if opened is not None:
            quote_missing = not isinstance(quote, str) or not span_in_gathered_text(
                quote, opened.text
            )
        else:
            quote_missing = not isinstance(quote, str) or not span_in_gathered_text(quote, text)
        missing = quote_refusal(quote_missing, opened)
        if missing:
            issues.append({"code": "not-in-sources", "reason": f"{label} {missing}"})
        page = claim.get("page")
        if page is not None:
            page_text = str(page).strip()
            printed = printed_pages_for(source, essay_id or None)
            if printed is not None:
                allowed = bool(page_text) and (
                    page_span_printed(page_text, printed)
                    or (not printed and lookup_page_covers(source, page_text))
                )
            else:
                allowed = bool(page_text) and page_text.casefold() in text.casefold()
            if not allowed:
                reason = (
                    f"{label} page is not printed in the opened file. Omit the page."
                    if printed is not None
                    else f"{label} page is not in the gathered text. Omit the page."
                )
                issues.append({"code": "not-in-sources", "reason": reason})
    return issues


def load_text_for(source: dict[str, Any]) -> str:
    module = source["locator"].split("/")[1]
    _kind, path = locator_target(module, source["locator"])
    if path is None:
        return str(source.get("excerpt") or "")
    return read_gathered_text(path, module)
