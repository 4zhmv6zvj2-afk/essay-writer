"""Cohesive contributor coercion, deduplication, and serialization for Camp Cite."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, Final

from camp_cite._coerce_ctr import (
    collapse_trailing_redundant_dots,
    join_non_dropping_particle,
    parse_contributor_string,
    split_author_string_parts,
    strip_author_editor_role,
    strip_non_dropping_particle,
)
from camp_cite._coerce_provenance import is_placeholder_value, strip_placeholder_text
from camp_cite._coerce_scalars import (
    MAX_CONTRIBUTOR_COUNT,
    clean_bib_text,
    clean_scalar,
    sanitize_text_field,
)
from camp_cite.model import Contributor, SourceCard
from camp_cite.names import ET_AL_TAIL, is_organisation_name, split_given_suffix

_INITIAL_DOT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![^\s.\-])([^\W\d_])\.(?=[\s.\-]|[^\W\d_]|$)"
)
_CONJUNCTION_SPLIT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\s)\s++(?:and|&)\s++",
    re.IGNORECASE,
)


def _normalize_given_for_dedupe(given: str) -> str:
    folded = collapse_trailing_redundant_dots(given).casefold()
    return (
        " ".join(_INITIAL_DOT_RE.sub(r"\1 ", folded).split()).replace(" -", "-") if folded else ""
    )


def _append_role(out: dict[str, Any], contributor: Contributor, *, include_role: bool) -> None:
    if include_role or (contributor.role and contributor.role != "author"):
        out["role"] = contributor.role


def _org_contributor_to_dict(contributor: Contributor, *, include_role: bool) -> dict[str, Any]:
    label = contributor.literal.strip() or contributor.family.strip()
    if not label:
        return {}
    out: dict[str, Any] = {"organisation": label, "is_organisation": True}
    if contributor.family.strip():
        out["family"] = contributor.family.strip()
    if contributor.literal.strip():
        out["literal"] = contributor.literal.strip()
    if contributor.organisation_abbreviation:
        out["organisation_abbreviation"] = contributor.organisation_abbreviation
    if contributor.parent_organisation:
        out["parent_organisation"] = contributor.parent_organisation
    _append_role(out, contributor, include_role=include_role)
    return out


def _mononym_or_static_to_dict(contributor: Contributor, *, include_role: bool) -> dict[str, Any]:
    label = (
        contributor.literal.strip()
        or f"{contributor.family} {contributor.given}".strip()
        or contributor.family.strip()
    )
    if not label:
        return {}
    out: dict[str, Any] = {"family": label}
    if contributor.family.strip() and contributor.family.strip() != label:
        out["raw_family"] = contributor.family.strip()
    if contributor.given.strip():
        out["given"] = contributor.given.strip()
    if contributor.literal.strip():
        out["literal"] = contributor.literal.strip()
    if contributor.is_mononym:
        out["is_mononym"] = True
    if contributor.static_ordering:
        out["static_ordering"] = True
    if contributor.suffix.strip():
        out["suffix"] = contributor.suffix.strip()
    _append_role(out, contributor, include_role=include_role)
    return out


def _person_contributor_to_dict(contributor: Contributor, *, include_role: bool) -> dict[str, Any]:
    raw_family = contributor.family.strip()
    ndp = contributor.non_dropping_particle.strip()
    display_family = join_non_dropping_particle(ndp, raw_family) if ndp else raw_family
    raw_given = contributor.given.strip()
    dp = contributor.dropping_particle.strip()
    display_given = f"{raw_given} {dp}".strip() if (dp and raw_given) else raw_given
    if not display_family and not display_given and contributor.literal.strip():
        out: dict[str, Any] = {
            "family": contributor.literal.strip(),
            "literal": contributor.literal.strip(),
        }
        _append_role(out, contributor, include_role=include_role)
        return out

    out = {}
    if display_family:
        out["family"] = display_family
    if ndp:
        out["non_dropping_particle"] = ndp
        if raw_family != display_family:
            out["raw_family"] = raw_family
    if display_given:
        out["given"] = display_given
    if dp:
        out["dropping_particle"] = dp
        if raw_given != display_given:
            out["raw_given"] = raw_given
    if contributor.suffix.strip():
        out["suffix"] = contributor.suffix.strip()
    if contributor.literal.strip():
        out["literal"] = contributor.literal.strip()
    _append_role(out, contributor, include_role=include_role)
    return out


def contributor_to_dict(contributor: Contributor, *, include_role: bool = False) -> dict[str, Any]:
    """Serialize a ``Contributor`` into a Harvard-compatible, lossless dict."""
    if contributor.is_organisation:
        return _org_contributor_to_dict(contributor, include_role=include_role)
    if contributor.is_mononym or contributor.static_ordering:
        return _mononym_or_static_to_dict(contributor, include_role=include_role)
    return _person_contributor_to_dict(contributor, include_role=include_role)


def contributor_from_string(text: str, *, is_org: bool, role: str) -> Contributor:
    """Parse one plain-text contributor name into a ``Contributor``."""
    return parse_contributor_string(
        sanitize_text_field(text, max_len=240),
        is_org=is_org,
        role=role,
    )


def _org_contributor_from_mapping(
    item: Mapping[str, Any],
    *,
    org: object,
    literal: str,
    eff_role: str,
) -> Contributor | None:
    org_abbr = (
        clean_bib_text(clean_scalar(item.get("organisation_abbreviation")), max_len=40)
        or clean_bib_text(clean_scalar(item.get("organization_abbreviation")), max_len=40)
        or None
    )
    parent_org = (
        clean_bib_text(clean_scalar(item.get("parent_organisation")), max_len=240)
        or clean_bib_text(clean_scalar(item.get("parent_organization")), max_len=240)
        or None
    )
    if isinstance(org, str) and org.strip():
        label = clean_bib_text(org, max_len=240)
    else:
        label = literal or clean_bib_text(clean_scalar(item.get("family")), max_len=240)
    if not label:
        return None
    raw_fam = clean_bib_text(clean_scalar(item.get("family")), max_len=240)
    if "is_organisation" in item:
        fam_val, lit_val = raw_fam, literal
    else:
        fam_val, lit_val = raw_fam or label, literal or label
    return Contributor(
        family=fam_val,
        literal=lit_val,
        is_organisation=True,
        organisation_abbreviation=org_abbr,
        parent_organisation=parent_org,
        role=eff_role,
    )


def _person_contributor_from_mapping(
    item: Mapping[str, Any],
    *,
    literal: str,
    eff_role: str,
) -> Contributor | None:
    non_dropping = clean_bib_text(clean_scalar(item.get("non_dropping_particle")), max_len=40)
    dropping = clean_bib_text(clean_scalar(item.get("dropping_particle")), max_len=40)
    is_mononym = item.get("is_mononym") is True
    static_ordering = item.get("static_ordering") is True

    raw_family = clean_bib_text(clean_scalar(item.get("raw_family")), max_len=240)
    family = raw_family or clean_bib_text(clean_scalar(item.get("family")), max_len=240)
    if non_dropping and not raw_family:
        family = strip_non_dropping_particle(non_dropping, family)

    raw_given = clean_bib_text(clean_scalar(item.get("raw_given")), max_len=240)
    given = raw_given or clean_bib_text(clean_scalar(item.get("given")), max_len=240)
    if dropping and not raw_given and given.endswith(" " + dropping):
        given = given[: -(len(dropping) + 1)].strip()

    suffix = sanitize_text_field(clean_scalar(item.get("suffix")), max_len=40)
    if given and not suffix:
        given, suffix = split_given_suffix(given)
    if not family and not given and not literal:
        return None
    resolved_family = family or (literal if is_mononym else "")
    return Contributor(
        family=resolved_family,
        given=collapse_trailing_redundant_dots(given),
        non_dropping_particle=non_dropping,
        dropping_particle=dropping,
        suffix=suffix,
        literal=literal,
        is_mononym=is_mononym,
        static_ordering=static_ordering,
        role=eff_role,
    )


def contributor_from_mapping(
    item: Mapping[str, Any], *, role: str
) -> tuple[Contributor | None, bool]:
    """Coerce a contributor dict (CSL, Harvard, or ``{"name": ..., "role": ...}``) into ``Contributor``."""
    et_al = item.get("et_al") is True
    eff_role = sanitize_text_field(clean_scalar(item.get("role")), max_len=60) or role
    is_org_flag = item.get("is_organisation") is True or item.get("is_organization") is True

    if (
        "name" in item
        and not item.get("family")
        and not item.get("organisation")
        and not item.get("organization")
        and not item.get("literal")
    ):
        name_text = clean_bib_text(clean_scalar(item.get("name")), max_len=240)
        if not name_text:
            return None, et_al
        return contributor_from_string(name_text, is_org=is_org_flag, role=eff_role), et_al

    literal = clean_bib_text(clean_scalar(item.get("literal")), max_len=240)
    org = item.get("organisation") or item.get("organization")
    if (isinstance(org, str) and org.strip()) or is_org_flag:
        return (
            _org_contributor_from_mapping(item, org=org, literal=literal, eff_role=eff_role),
            et_al,
        )
    return _person_contributor_from_mapping(item, literal=literal, eff_role=eff_role), et_al


def contributors_from_sequence(
    raw_list: Sequence[Any],
    *,
    role: str,
) -> tuple[tuple[Contributor, ...], bool]:
    """Coerce a bounded sequence of ``Contributor``, mapping, or string entries."""
    contributors: list[Contributor] = []
    has_et_al = False
    for item in raw_list:
        if len(contributors) >= MAX_CONTRIBUTOR_COUNT:
            break
        if isinstance(item, Contributor):
            contributors.append(item)
        elif isinstance(item, Mapping):
            contrib, et = contributor_from_mapping(item, role=role)
            has_et_al = has_et_al or et
            if contrib is not None:
                contributors.append(contrib)
        elif isinstance(item, str) and item.strip():
            chunk = item.strip()
            if ET_AL_TAIL.search(chunk):
                has_et_al = True
                chunk = ET_AL_TAIL.sub("", chunk).strip()
            if chunk and not is_placeholder_value(chunk):
                contributors.append(contributor_from_string(chunk, is_org=False, role=role))
    return tuple(contributors), has_et_al


def contributors_from_raw(
    raw_list: object,
    raw_str: object,
    *,
    is_org: bool,
    role: str,
) -> tuple[tuple[Contributor, ...], bool]:
    """Coerce a raw list/tuple or string of contributors into ``(contributors, has_et_al)``."""
    if isinstance(seq := raw_list or raw_str, (list, tuple)) and seq:
        return contributors_from_sequence(seq, role=role)

    contributors: list[Contributor] = []
    has_et_al = False
    text = strip_placeholder_text(clean_scalar(raw_str))
    if not text:
        return (), False
    text, eff_role = strip_author_editor_role(text, role)
    if is_org or is_organisation_name(text):
        cleaned_org = clean_bib_text(text, max_len=240)
        if not cleaned_org:
            return (), False
        return (
            (
                Contributor(
                    family=cleaned_org,
                    literal=cleaned_org,
                    is_organisation=True,
                    role=eff_role,
                ),
            ),
            False,
        )
    if ET_AL_TAIL.search(text):
        has_et_al = True
        text = ET_AL_TAIL.sub("", text).strip()
    if not text or is_placeholder_value(text):
        return (), has_et_al
    parts = split_author_string_parts(text, _CONJUNCTION_SPLIT_RE)
    for part in parts[:MAX_CONTRIBUTOR_COUNT]:
        if not is_placeholder_value(part):
            contributors.append(contributor_from_string(part, is_org=False, role=eff_role))
    return tuple(contributors), has_et_al


def apply_org_abbreviation(
    authors: tuple[Contributor, ...],
    org_abbreviation: str,
) -> tuple[Contributor, ...]:
    """Attach a card-level organisation abbreviation to a sole organisation author."""
    abbr = sanitize_text_field(org_abbreviation, max_len=40)
    if not abbr or len(authors) != 1:
        return authors
    sole = authors[0]
    if not sole.is_organisation or sole.organisation_abbreviation:
        return authors
    literal_name = sole.literal.strip() or sole.family.strip()
    if not literal_name:
        return authors
    updated = replace(
        sole,
        family=literal_name,
        given="",
        literal=literal_name,
        is_organisation=True,
        organisation_abbreviation=abbr,
    )
    return (updated,)


def dedupe_contributors(contributors: tuple[Contributor, ...]) -> tuple[Contributor, ...]:
    """Deduplicate contributors across case and initial-punctuation variants, preserving order."""
    if len(contributors) <= 1:
        return contributors
    seen: set[tuple[object, ...]] = set()
    out: list[Contributor] = []
    for contrib in contributors:
        key = (
            contrib.is_organisation,
            contrib.is_mononym,
            contrib.static_ordering,
            contrib.family.strip().casefold(),
            _normalize_given_for_dedupe(contrib.given),
            contrib.non_dropping_particle.strip().casefold(),
            contrib.dropping_particle.strip().casefold(),
            contrib.suffix.strip().casefold(),
            contrib.literal.strip().casefold(),
            contrib.role.strip().casefold(),
        )
        if key not in seen:
            seen.add(key)
            out.append(contrib)
    return contributors if len(out) == len(contributors) else tuple(out)


def coerce_role_group(
    raw_list: object,
    raw_str: object,
    *,
    is_org: bool,
    role: str,
) -> tuple[tuple[Contributor, ...], bool, bool]:
    """Coerce and deduplicate one contributor role group, reporting whether deduplication occurred."""
    parsed, has_et_al = contributors_from_raw(raw_list, raw_str, is_org=is_org, role=role)
    deduped = dedupe_contributors(parsed)
    return deduped, has_et_al, len(deduped) < len(parsed)


def write_author_group(out: dict[str, Any], card: SourceCard) -> None:
    """Serialize primary authors and legacy organisation flags onto an output mapping."""
    legacy_author = card.extra.get("legacy_author")
    if legacy_author is not None:
        if legacy_author:
            out["author"] = legacy_author
    elif card.authors:
        author_dicts = [
            entry for contrib in card.authors if (entry := contributor_to_dict(contrib))
        ]
        if card.has_et_al and author_dicts:
            author_dicts[-1] = {**author_dicts[-1], "et_al": True}
        if author_dicts:
            out["authors"] = author_dicts
            if len(card.authors) == 1 and card.authors[0].is_organisation:
                out["organisation"] = True
    if card.extra.get("legacy_organisation") == "true":
        out["organisation"] = True


def write_role_group(
    out: dict[str, Any],
    card: SourceCard,
    legacy_key: str,
    single_key: str,
    plural_key: str,
    contributors: tuple[Contributor, ...],
) -> None:
    """Serialize an editor or translator role group, honoring legacy single-string preservation."""
    legacy = card.extra.get(legacy_key)
    if legacy is not None:
        if legacy:
            out[single_key] = legacy
    elif contributors and (dicts := [e for c in contributors if (e := contributor_to_dict(c))]):
        out[plural_key] = dicts
