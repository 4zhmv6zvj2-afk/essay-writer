"""Pure search-card markdown formatting, slot compaction, summary, and floor-card assembly."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from essay_writer.domain.source_relevance import RelevanceContext
from essay_writer.research.download_state import BUCKET_LABELS
from essay_writer.research.min_sources import question_lines
from essay_writer.research.search_helpers import compact_slot_hit
from essay_writer.research.search_state import (
    is_retracted_in_index,
    retracted_dois_in_search_card,
    retracted_titles_in_search_card,
)
from essay_writer.research.sources import canonical_doi, is_retracted_source
from essay_writer.student_voice import say
from essay_writer.workspace.confirm import SAVE
from essay_writer.workspace.roll_forward import omit_keepers_from_card

FloorGatherer = Callable[
    [str, str, Any, int | None, int | None, RelevanceContext | None],
    tuple[list[str], list[dict[str, Any]], dict[str, Any], dict[str, Any]],
]
_FLOOR_GATHERER: FloorGatherer | None = None


def register_floor_gatherer(gatherer: FloorGatherer) -> None:
    """Install the runtime paging gatherer used by ``build_floor_card``."""
    global _FLOOR_GATHERER
    _FLOOR_GATHERER = gatherer


def http_url(value: object) -> str | None:
    if isinstance(value, str) and (text := value.strip()).startswith(("https://", "http://")):
        return text
    return None


def _append_unique_urls(target: list[str], values: object) -> None:
    if not isinstance(values, list):
        return
    for entry in values:
        cleaned = http_url(entry)
        if cleaned and cleaned not in target:
            target.append(cleaned)


def same_question(left: str, right: str) -> bool:
    return " ".join(left.split()).casefold() == " ".join(right.split()).casefold()


def slot_hits(block: dict[str, Any]) -> list[dict[str, Any]]:
    hits = block.get("hits")
    return [hit for hit in hits if isinstance(hit, dict)] if isinstance(hits, list) else []


def refused_lines(name: str, body: dict[str, Any]) -> list[str]:
    """One line when the service refused the call. Empty on a real miss."""
    refused = body.get("refused")
    if not isinstance(refused, dict):
        return []
    status, raw_detail = refused.get("status"), refused.get("detail")
    detail = (
        raw_detail.strip()
        if isinstance(raw_detail, str) and raw_detail.strip()
        else "no reason given"
    )
    code = f"HTTP {status}: " if isinstance(status, int) and status else ""
    return [f"- {name} refused the look-up. {code}{detail[:200]}"]


def hit_lines(hits: list[dict[str, Any]]) -> list[str]:
    return [
        f"- {hit['title']}{' (' + str(hit['year']) + ')' if hit.get('year') else ''}."
        f"{' https://doi.org/' + d if (d := canonical_doi(hit.get('doi'))) else ''}"
        f"{' [RETRACTED — excluded; do not cite]' if is_retracted_source(hit) else ''}"
        for hit in hits
    ]


def download_name(item: dict[str, Any]) -> str:
    return next(
        (
            v.strip()
            for k in ("doi", "title", "url")
            if isinstance((v := item.get(k)), str) and v.strip()
        ),
        "Untitled download",
    )


def download_lines(card: dict[str, Any]) -> list[str]:
    report = card.get("downloads")
    if not isinstance(report, dict):
        return []
    papers, failures = report.get("papers") or [], report.get("failures") or []
    if not papers and not failures and not report.get("stopped"):
        return []
    lines = ["", "## Downloads"]
    lines.extend(
        [f"- {download_name(item)}: saved PDF." for item in papers] or ["- No PDF was saved."]
    )
    lines.extend(
        f"- {download_name(item)}: {BUCKET_LABELS.get(str(item.get('bucket')), 'Not saved')}. Not a paper."
        for item in failures
    )
    if report.get("stopped"):
        lines.append("- The download path has stopped. Missing files are on the download list.")
    return lines


def _unpaywall_lines(rows: list[Any]) -> list[str]:
    if not rows:
        return ["- Skipped. An email is optional, and none is stored."]
    lines: list[str] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        doi = str(item.get("doi") or "")
        if item.get("skipped") == "no-email":
            lines.append(f"- {doi}: skipped, no email.")
        elif item.get("refused"):
            ref = item["refused"]
            detail = (
                str(ref.get("detail") or "no reason given")[:200]
                if isinstance(ref, dict)
                else "no reason given"
            )
            lines.append(f"- {doi}: the look-up was refused. {detail}")
        elif item.get("oa_url"):
            lines.append(f"- {doi}: {item['oa_url']}")
        else:
            lines.append(f"- {doi}: no open copy returned.")
    return lines


def _gather_note(card: dict[str, Any]) -> str:
    gather = card.get("gather")
    gn = gather.get("note") if isinstance(gather, dict) else None
    return gn.strip() if isinstance(gn, str) and gn.strip() else ""


def card_markdown(query: str, essay_id: str, card: dict[str, Any]) -> str:
    oa = card["openalex"] if isinstance(card.get("openalex"), dict) else {}
    cs = card["consensus"] if isinstance(card.get("consensus"), dict) else {}
    remind = cs["remind"] if isinstance(cs.get("remind"), str) else ""
    up = card["unpaywall"] if isinstance(card.get("unpaywall"), list) else []
    lines = [
        "# Dig card",
        "",
        f"Sequence: {essay_id}",
        f"Query: {query}",
        "",
        remind,
        "",
        "## OpenAlex",
        *refused_lines("OpenAlex", oa),
        *(hit_lines(slot_hits(oa)) or ["- No OpenAlex hits. None were invented."]),
        "",
        "## Consensus",
        f"Tier: {cs.get('tier') or 'unspecified'}"
        if cs.get("called")
        else "Consensus was not called.",
        *refused_lines("Consensus", cs),
        *(hit_lines(slot_hits(cs)) or ["- No Consensus hits. None were invented."]),
        "",
        "## Unpaywall",
        *_unpaywall_lines(up),
        *download_lines(card),
    ]
    questions = card.get("questions")
    if isinstance(questions, list) and questions:
        lines.extend(
            ["", "## Questions", *(question_lines(questions) or ["- No question was stored."])]
        )
    if gn := _gather_note(card):
        lines.extend(["", gn])
    lines.extend(["", "invent-forbid: a line appears only when that look-up returned it.", ""])
    return "\n".join(lines)


def compact_slot_unpaywall(row: dict[str, Any]) -> dict[str, Any]:
    """Minimal per-question Unpaywall pointer; full rows live on card['unpaywall']."""
    return {
        k: v
        for k in ("doi", "skipped", "refused")
        if (v := row.get(k)) and (k != "doi" or (isinstance(v, str) and v.strip()))
    }


def _compact_provider_block(
    raw: object, extra_fields: tuple[str, ...], *, include_tier: bool = False
) -> dict[str, Any]:
    src: dict[str, Any] = raw if isinstance(raw, dict) else {}
    block: dict[str, Any] = {"called": bool(src.get("called"))}
    if include_tier:
        block["tier"] = src.get("tier")
    block["hits"] = [compact_slot_hit(hit) for hit in slot_hits(src)]
    block.update({field: src[field] for field in extra_fields if field in src})
    return block


def compact_question_slot(slot: dict[str, Any]) -> dict[str, Any]:
    """Strip duplicated hit/Unpaywall payloads from one per-question slot."""
    compact: dict[str, Any] = {
        "question": slot["question"],
        "role": slot["role"],
        "openalex": _compact_provider_block(
            slot.get("openalex"), ("skipped", "refused", "miss", "page_stop", "next_cursor")
        ),
        "consensus": _compact_provider_block(
            slot.get("consensus"),
            ("skipped", "refused", "miss", "pagination", "next_page"),
            include_tier=True,
        ),
        "unpaywall": [
            compact_slot_unpaywall(r) for r in (slot.get("unpaywall") or []) if isinstance(r, dict)
        ],
        "crossref": slot["crossref"],
        "gaps": list(slot.get("gaps") or []),
    }
    if "unpaywall_skipped" in slot:
        compact["unpaywall_skipped"] = slot["unpaywall_skipped"]
    return compact


def hit_without_abstract(hit: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in hit.items() if key != "abstract"}


def save_reply_card(card: dict[str, Any]) -> dict[str, Any]:
    """Compact card view for save replies without repeating top-level payloads or saved abstracts."""
    skip = {"downloads", "abstract_files", "pdf_files"}
    compact = {key: value for key, value in card.items() if key not in skip}
    for bucket in ("openalex", "consensus"):
        block = compact.get(bucket)
        if isinstance(block, dict) and isinstance(block.get("hits"), list):
            compact[bucket] = {
                **block,
                "hits": [
                    hit_without_abstract(h) if isinstance(h, dict) else h for h in block["hits"]
                ],
            }
    return compact


def dig_reply(essay_id: str, query: str, step: str, card: dict[str, Any]) -> dict[str, Any]:
    cs = card["consensus"]
    body: dict[str, Any] = {
        "ok": True,
        "essay_id": essay_id,
        "query": query,
        "step": step,
        "wrote": False,
        "stored": False,
        "card": save_reply_card(card) if step == SAVE else card,
        "consensus": {k: cs[k] for k in ("switch", "enabled", "key_present", "tier", "remind")},
        "invent_forbid": True,
    }
    notes = [
        say(line.removeprefix("- "))
        for name, entry in (("OpenAlex", card["openalex"]), ("Consensus", cs))
        for line in refused_lines(name, entry)
    ]
    if notes:
        body["lookup_note"] = " ".join(notes)
    if gn := _gather_note(card):
        body["gather_note"] = say(gn)
    if isinstance((df := card.get("decision_fallback")), Mapping):
        body["decision_fallback"] = dict(df)
    return body


def card_hits_for_summary(card: dict[str, Any]) -> list[dict[str, Any]]:
    ret_dois = retracted_dois_in_search_card(card)
    ret_titles = retracted_titles_in_search_card(card)
    unpaywall_oa: dict[str, str] = {}
    unpaywall_mirrors: dict[str, list[str]] = {}
    for item in card.get("unpaywall") or []:
        if not isinstance(item, dict) or is_retracted_in_index(item, ret_dois, ret_titles):
            continue
        if not (doi_key := canonical_doi(item.get("doi"))):
            continue
        oa_url = http_url(item.get("oa_url"))
        if oa_url and doi_key not in unpaywall_oa:
            unpaywall_oa[doi_key] = oa_url
        bucket_mirrors = unpaywall_mirrors.setdefault(doi_key, [])
        _append_unique_urls(bucket_mirrors, item.get("oa_urls"))
        _append_unique_urls(bucket_mirrors, [oa_url])

    hits: list[dict[str, Any]] = []
    for bucket in ("openalex", "consensus"):
        block = card.get(bucket)
        raw_hits = block.get("hits") if isinstance(block, dict) else None
        if not isinstance(raw_hits, list):
            continue
        for hit in raw_hits:
            if not isinstance(hit, dict) or is_retracted_in_index(hit, ret_dois, ret_titles):
                continue
            doi_key = canonical_doi(hit.get("doi"))
            needs_oa = (
                bool(doi_key)
                and doi_key in unpaywall_oa
                and not http_url(hit.get("pdf_url"))
                and not http_url(hit.get("oa_url"))
            )
            extra = unpaywall_mirrors.get(doi_key) if doi_key else None
            if not needs_oa and not extra:
                hits.append(hit)
                continue
            copied = dict(hit)
            if needs_oa:
                copied["oa_url"] = unpaywall_oa[doi_key]
            merged: list[str] = []
            for seq in (
                [copied.get("pdf_url"), copied.get("oa_url")],
                copied.get("oa_urls"),
                extra,
            ):
                _append_unique_urls(merged, seq)
            if merged:
                copied["oa_urls"] = merged[:8]
            hits.append(copied)
    return hits


def _aggregate_floor_slots(
    slots: list[dict[str, Any]], status: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    oa_slots = [slot["openalex"] for slot in slots]
    cs_slots = [slot["consensus"] for slot in slots]
    oa_called = any(oa.get("called") for oa in oa_slots)
    oa_refused = next((oa["refused"] for oa in oa_slots if oa.get("refused")), None)
    skipped = next((oa["skipped"] for oa in oa_slots if oa.get("skipped")), None)
    page_stop = next(
        (s for oa in oa_slots if isinstance((s := oa.get("page_stop")), str) and s.strip()), None
    )
    cs_called = any(cs.get("called") for cs in cs_slots)
    cs_refused = next((cs["refused"] for cs in cs_slots if cs.get("refused")), None)
    tier = next((cs["tier"] for cs in reversed(cs_slots) if cs.get("tier")), None)
    remind = next((cs["remind"] for cs in reversed(cs_slots) if cs.get("remind")), status["remind"])
    pagination = next(
        (p for cs in reversed(cs_slots) if isinstance((p := cs.get("pagination")), str)), None
    )
    oa_body: dict[str, Any] = {
        "called": oa_called,
        "hits": [h for oa in oa_slots for h in slot_hits(oa)],
        **({"page_stop": page_stop} if page_stop else {}),
        **({"refused": oa_refused, "miss": "openalex"} if oa_refused else {}),
        **({"skipped": skipped} if skipped and not oa_called else {}),
    }
    cs_body: dict[str, Any] = {
        "called": cs_called,
        "tier": tier,
        "hits": [h for cs in cs_slots for h in slot_hits(cs)],
        "switch": status["switch"],
        "enabled": status["enabled"],
        "key_present": status["key_present"],
        "remind": remind,
        **({"refused": cs_refused, "miss": "consensus"} if cs_refused else {}),
        **({"pagination": pagination} if pagination else {}),
    }
    unpaywall = [r for slot in slots for r in (slot.get("unpaywall") or []) if isinstance(r, dict)]
    return oa_body, cs_body, unpaywall


def build_floor_card(
    question: str,
    essay_id: str,
    reply: Any = None,
    *,
    target_words: int | None = None,
    gather_floor: int | None = None,
    relevance_context: RelevanceContext | None = None,
) -> dict[str, Any]:
    """Search each stored question, then further pages until the floor is met."""
    if _FLOOR_GATHERER is None:
        raise RuntimeError(
            "Floor card gatherer is not configured; import essay_writer.research.search."
        )
    searches, slots, status, gather = _FLOOR_GATHERER(
        question, essay_id, reply, target_words, gather_floor, relevance_context
    )
    oa_body, cs_body, unpaywall = _aggregate_floor_slots(slots, status)
    return omit_keepers_from_card(
        essay_id,
        {
            "essay_id": essay_id,
            "query": question,
            "question": question,
            "searches": searches,
            "questions": [compact_question_slot(slot) for slot in slots],
            "gather": gather,
            "openalex": oa_body,
            "consensus": cs_body,
            "unpaywall": unpaywall,
            "invent_forbid": True,
        },
    )
