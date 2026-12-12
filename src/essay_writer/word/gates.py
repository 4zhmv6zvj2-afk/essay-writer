"""Mechanical gates 1–11 and the unquoted-exact plagiarism blocker.

These checks are code. They are not a review, and they do not record independent review.
The writer seat does not pass itself.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import essay_writer.brief.brief_checks as brief_checks
from essay_writer.brief.cover_spec import blocked_identity_keys
from essay_writer.citations.not_in_sources import read_gathered_text
from essay_writer.citations.textutil import decode_stored_text, sentences
from essay_writer.research.min_sources import gate_block
from essay_writer.stages.stage_llm import brief_genre
from essay_writer.student_voice import prose_for_surface, say
from essay_writer.word.docx_primitives import HASH_HEADING
from essay_writer.word.draft_record import (
    _WORD,
    check_record_citations,
    read_markers,
    record_from_pack,
    render_marker_text,
    resolve_saved_sources,
)
from essay_writer.word.rewrite_baseline import (
    band_edges,
    rewrite_vs_opened_word,
    stricter_invented_max,
)
from essay_writer.workspace.known_paths import research_file
from essay_writer.workspace.paths import (
    BRIEF_NAMES,
    essay_dir,
    locator_target,
    module_code,
    sequence_write_error,
    target_error,
)


def _gate(number: int, name: str, passed: bool, reason: str) -> dict[str, Any]:
    return {"gate": number, "name": name, "passed": passed, "reason": reason}


def _brief_path(module: str) -> Path | None:
    folder = essay_dir(module)
    for name in ("brief.md", "brief.txt", "brief.docx"):
        path = folder / name
        if path.is_file() and path.stat().st_size > 0:
            return path
    return None


def _genre(pack: dict[str, Any]) -> str | None:
    raw = pack.get("genre")
    if isinstance(raw, str) and raw.strip().casefold() in {"essay", "report"}:
        return raw.strip().casefold()
    assessment = pack.get("assessment")
    if isinstance(assessment, str):
        folded = assessment.casefold()
        if "report" in folded:
            return "report"
        if "essay" in folded:
            return "essay"
    return None


def _section_body_text(section: dict[str, Any]) -> str:
    body = section.get("body")
    body_text = body.strip() if isinstance(body, str) and body.strip() else ""
    paragraphs = section.get("paragraphs")
    para_text = (
        "\n\n".join(item.strip() for item in paragraphs if isinstance(item, str) and item.strip())
        if isinstance(paragraphs, list)
        else ""
    )
    if body_text and para_text:
        return f"{body_text}\n\n{para_text}"
    return body_text or para_text


def _sections_text(pack: dict[str, Any]) -> str:
    sections = pack.get("sections")
    if not isinstance(sections, list):
        return ""
    parts: list[str] = []
    for section in sections:
        if isinstance(section, dict):
            body = _section_body_text(section)
            if body:
                parts.append(body)
    return "\n\n".join(parts)


def _read_utf8(path: Path, blocked: list[str], unreadable: list[str]) -> str | None:
    """Read one gathered text file. A non-UTF-8 file is named and not replaced.

    UTF-8 and UTF-16 with a byte-order mark are accepted. Other encodings are
    refused so a copied sentence cannot hide behind replacement characters.
    A file that cannot be opened is named separately. That is not an encoding miss.
    """
    try:
        raw = path.read_bytes()
    except OSError:
        unreadable.append(path.name)
        return None
    try:
        return decode_stored_text(raw)
    except UnicodeDecodeError:
        blocked.append(path.name)
        return None


def _gathered_scan(
    essay_id: str, pack: dict[str, Any] | None
) -> tuple[list[str], list[str], list[str]]:
    """Gathered text, names that are not UTF-8, and names that could not be opened.

    Unreadable names are not scanned. Replacement characters would let a copied
    sentence through the plagiarism check.
    """
    texts: list[str] = []
    blocked: list[str] = []
    unreadable: list[str] = []
    module = module_code(essay_id)
    brief = _brief_path(module)
    if (
        brief is not None
        and brief.suffix.lower() in {".md", ".txt"}
        and research_file(essay_id, str(brief)) is not None
    ):
        brief_text = _read_utf8(brief, blocked, unreadable)
        if brief_text is not None:
            texts.append(brief_text)
    if not isinstance(pack, dict):
        return texts, blocked, unreadable
    for source in pack.get("sources") or []:
        if not isinstance(source, dict):
            continue
        locator = source.get("locator")
        if not isinstance(locator, str):
            continue
        try:
            _kind, path = locator_target(essay_id, locator)
        except ValueError:
            continue
        if path is None or not path.is_file():
            continue
        if research_file(essay_id, str(path)) is None:
            continue
        suffix = path.suffix.lower()
        if suffix in {".md", ".txt", ".csv", ".html", ".htm"}:
            source_text = _read_utf8(path, blocked, unreadable)
            if source_text is not None:
                texts.append(source_text)
        elif suffix in {".docx", ".pdf"}:
            try:
                texts.append(read_gathered_text(path, essay_id))
            except (OSError, ValueError):
                continue
    return texts, blocked, unreadable


def _gathered_texts(essay_id: str, pack: dict[str, Any] | None) -> list[str]:
    texts, _blocked, _unreadable = _gathered_scan(essay_id, pack)
    return texts


def _quote_spans(body: str) -> list[tuple[int, int]]:
    return [
        (match.start(1), match.end(1))
        for match in re.finditer(r"[\"“](.+?)[\"”]", body, flags=re.DOTALL)
    ]


def _inside_quote(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    return any(left <= start and end <= right for left, right in spans)


def _wrapped_in_quotes(body: str, start: int, end: int) -> bool:
    if start < 1 or end >= len(body):
        return False
    return body[start - 1] in '"“' and body[end] in '"”'


_DOTTED_PAIR = (
    (re.compile(r"(?i)\be\.\s+g\."), "e.g."),
    (re.compile(r"(?i)\bi\.\s+e\."), "i.e."),
)
_FRAGMENT_SENTENCE = re.compile(r"(?i)^(?:[a-z]\.|e\.g\.|i\.e\.|etc\.|et\s+al\.|cf\.|vs\.)$")


def _rejoin_dotted(text: str) -> str:
    """Put a split e.g. or i.e. back together before sentences are taken.

    An opened file can store each letter on its own line. ``e.`` then ``g.``
    is the abbreviation, not two sentences.
    """
    for pattern, replacement in _DOTTED_PAIR:
        text = pattern.sub(replacement, text)
    return text


def _fragment_sentence(sentence: str) -> bool:
    """True for a lone letter or a dotted abbreviation standing as its own sentence."""
    text = sentence.strip()
    if _FRAGMENT_SENTENCE.fullmatch(text):
        return True
    letters = re.sub(r"[^A-Za-z]", "", text)
    return len(letters) <= 1


def _short_mid_token(body: str, start: int, end: int) -> bool:
    """True when a very short match sits inside a larger token such as e.g."""
    if end - start > 4:
        return False
    if start > 0 and (body[start - 1].isalnum() or body[start - 1] == "."):
        return True
    return end < len(body) and body[end].isalnum()


def unquoted_exact(body: str, gathered: list[str]) -> list[str]:
    """Sentences copied from a gathered file and not quoted, short ones included.

    A sentence that is also copied again outside quotation marks still counts.
    A sentence that is itself the quotation, even when it contains a quote,
    does not. The old eight-word floor silently hid short copied lines; the
    shared splitter keeps them and this gate sees what the checks see.
    A lone fragment such as g., including g. taken from e.g., is not a sentence.
    """
    spans = _quote_spans(body)
    hits: list[str] = []
    seen: set[str] = set()
    for text in gathered:
        for sentence in sentences(_rejoin_dotted(text)):
            if sentence in seen or _fragment_sentence(sentence):
                continue
            cursor = 0
            while True:
                at = body.find(sentence, cursor)
                if at < 0:
                    break
                end = at + len(sentence)
                if (
                    not _inside_quote(spans, at, end)
                    and not _wrapped_in_quotes(body, at, end)
                    and not _short_mid_token(body, at, end)
                ):
                    seen.add(sentence)
                    hits.append(sentence)
                    break
                cursor = at + 1
    return hits


def _band_edges(rules: dict[str, Any]) -> tuple[int | None, int | None]:
    return band_edges(rules)


def _plagiarism_verdict(
    blocked: list[str], unreadable: list[str], matches: list[str]
) -> dict[str, Any]:
    """Report a copied sentence, or a gathered file that could not be scanned."""
    if blocked or unreadable:
        reason_parts: list[str] = []
        if blocked:
            reason_parts.append(
                "A gathered file is not valid UTF-8 and was not scanned: "
                + ", ".join(blocked)
                + ". Re-save it as UTF-8 and run this check again."
            )
        if unreadable:
            reason_parts.append(
                "A gathered file could not be read: "
                + ", ".join(unreadable)
                + ". Allow file access and run this check again."
            )
        reason = " ".join(reason_parts)
        if matches:
            reason += " A gathered sentence appears in the body without quotation marks."
        plagiarism_code = "gathered-encoding" if blocked else "gathered-unreadable"
        plagiarism_passed = False
    elif matches:
        reason = "A gathered sentence appears in the body without quotation marks."
        plagiarism_code = "unquoted-exact"
        plagiarism_passed = False
    else:
        reason = "No unquoted exact sentence from a gathered file."
        plagiarism_code = "unquoted-exact"
        plagiarism_passed = True
    return {
        "code": plagiarism_code,
        "passed": plagiarism_passed,
        "matches": matches,
        "reason": reason,
    }


@dataclass(frozen=True)
class _GateContext:
    essay_id: str
    module: str
    pack_sent: bool
    pack_data: dict[str, Any]
    body: str | None
    text: str
    brief: Path | None


@dataclass(frozen=True)
class _CitationContext:
    rules: dict[str, Any]
    low: int | None
    high: int | None
    exclude_cites: bool
    saved_sources: list[dict[str, Any]]
    cite_check: dict[str, Any]


@dataclass(frozen=True)
class _WordBandResult:
    gate: dict[str, Any]
    section_rows: list[dict[str, Any]]
    clashes: list[str]
    simulation: dict[str, Any]
    safe_default: Any
    extra_blockers: list[dict[str, str]]


def _build_gate_context(
    essay_id: str, pack: dict[str, Any] | None, body: str | None
) -> _GateContext:
    module = module_code(essay_id) if isinstance(essay_id, str) else ""
    pack_sent = isinstance(pack, dict)
    pack_data = cast(dict[str, Any], pack) if pack_sent else {}
    text = body if isinstance(body, str) and body.strip() else _sections_text(pack_data)
    brief = _brief_path(module) if module else None
    return _GateContext(
        essay_id=essay_id,
        module=module,
        pack_sent=pack_sent,
        pack_data=pack_data,
        body=body,
        text=text,
        brief=brief,
    )


def _gate_brief(ctx: _GateContext) -> dict[str, Any]:
    return _gate(
        1,
        "brief",
        ctx.brief is not None,
        "A non-empty brief is on the module." if ctx.brief else "The module has no brief file.",
    )


def _gate_module(ctx: _GateContext) -> dict[str, Any]:
    pack_module = ""
    if isinstance(ctx.pack_data.get("essay_id"), str) and ctx.pack_data["essay_id"].strip():
        pack_module = module_code(ctx.pack_data["essay_id"])
    if not ctx.pack_sent:
        module_ok = False
        module_reason = "The draft is missing."
    elif not pack_module:
        module_ok = False
        module_reason = "The draft essay_id is missing."
    elif bool(ctx.module) and pack_module == ctx.module:
        module_ok = True
        module_reason = "The draft module matches this sequence."
    else:
        module_ok = False
        module_reason = "The draft module does not match this sequence."
    return _gate(2, "module", module_ok, module_reason)


def _gate_question(ctx: _GateContext) -> dict[str, Any]:
    title = ctx.pack_data.get("title")
    question_ok = (ctx.brief is not None) or (isinstance(title, str) and bool(title.strip()))
    return _gate(
        3,
        "question",
        question_ok,
        "A brief or a draft title names the question."
        if question_ok
        else "Name the question in the brief or the draft title.",
    )


def _gate_genre(ctx: _GateContext) -> dict[str, Any]:
    genre = _genre(ctx.pack_data)
    if genre is None and ctx.module:
        genre = brief_genre(ctx.essay_id)
    if ctx.module == "MOD1004AA":
        genre_ok = genre == "report"
        genre_reason = (
            "MOD1004AA is a report." if genre_ok else "MOD1004AA must be a report, not an essay."
        )
    else:
        genre_ok = genre in {"essay", "report", "diary"}
        if genre == "diary":
            genre_reason = "Genre is a reflective diary."
        elif genre_ok:
            genre_reason = "Genre is essay or report."
        else:
            genre_reason = "Name the genre as essay or report. The brief decides."
    return _gate(4, "genre", genre_ok, genre_reason)


def _gate_gathered_sources(ctx: _GateContext) -> dict[str, Any]:
    sources = [item for item in (ctx.pack_data.get("sources") or []) if isinstance(item, dict)]
    located = 0
    for source in sources:
        locator = source.get("locator")
        if not isinstance(locator, str):
            continue
        try:
            _kind, path = locator_target(ctx.essay_id, locator)
        except ValueError:
            continue
        if (
            path is not None
            and path.is_file()
            and research_file(ctx.essay_id, str(path)) is not None
        ):
            located += 1
    gathered_ok = located >= 1 and located == len(sources) and len(sources) >= 1
    gathered_reason = (
        "Every source locator is a file on this module."
        if gathered_ok
        else "Each source needs a locator that is a real file on this module."
    )
    waiting = gate_block(ctx.essay_id)
    if waiting:
        gathered_ok = False
        gathered_reason = waiting
    return _gate(5, "gathered-sources", gathered_ok, gathered_reason)


def _gate_body(ctx: _GateContext) -> dict[str, Any]:
    body_ok = len(ctx.text.split()) >= 1
    return _gate(6, "body", body_ok, "The body has words." if body_ok else "The body is empty.")


def _build_citation_context(ctx: _GateContext) -> _CitationContext:
    raw_pack_rules = ctx.pack_data.get("word_rules")
    pack_rules: dict[str, Any] = raw_pack_rules if isinstance(raw_pack_rules, dict) else {}
    rules = brief_checks.word_rules_for(ctx.essay_id, ctx.pack_data) if ctx.module else pack_rules
    low, high = _band_edges(rules) if isinstance(rules, dict) and rules else (None, None)
    exclude_cites = bool(rules.get("exclude_in_text_citations"))
    record = record_from_pack(ctx.pack_data if ctx.pack_sent else None, ctx.body)
    from essay_writer.research.saved_sources import list_written

    written = bool(ctx.essay_id) and list_written(ctx.essay_id)
    saved_sources = resolve_saved_sources(
        ctx.essay_id,
        None
        if written
        else (
            ctx.pack_data.get("sources") if ctx.pack_sent and "sources" in ctx.pack_data else None
        ),
    )
    cite_check = check_record_citations(
        record,
        saved_sources,
        essay_id=ctx.essay_id,
        exclude_citations=exclude_cites,
    )
    return _CitationContext(
        rules=rules,
        low=low,
        high=high,
        exclude_cites=exclude_cites,
        saved_sources=saved_sources,
        cite_check=cite_check,
    )


def _gate_citations(
    ctx: _GateContext, cite_ctx: _CitationContext
) -> tuple[dict[str, Any], list[str], list[str]]:
    cite_check = cite_ctx.cite_check
    parked = brief_checks.decorative_citations(ctx.text)
    questionable: list[str] = []
    cite_ok = cite_check["ok"] and not parked
    if not cite_check["ok"]:
        cite_reason = " ".join(cite_check["refusals"])
    elif parked:
        cite_reason = (
            "A citation is parked on a general sentence. "
            "Tie it to a specific result from a gathered source, or remove it. " + parked[0]
        )
    elif cite_check["has_markers"]:
        cite_reason = "Source markers match saved sources."
    else:
        cite_reason = "No source markers in the body."
    cite_gate = _gate(7, "citations", cite_ok, cite_reason)
    cite_gate["questionable"] = questionable
    return cite_gate, parked, questionable


def _draft_sections_for_word_check(
    ctx: _GateContext, cite_ctx: _CitationContext
) -> list[dict[str, str]]:
    draft_sections: list[dict[str, str]] = []
    for section in ctx.pack_data.get("sections") or []:
        if not isinstance(section, dict):
            continue
        section_body = _section_body_text(section)
        rendered = (
            render_marker_text(section_body, cite_ctx.saved_sources)
            if not cite_ctx.exclude_cites and "@S" in section_body
            else section_body
        )
        draft_sections.append({"heading": str(section.get("heading") or ""), "body": rendered})
    return draft_sections


_BULLET_LINE = re.compile(r"^[ \t]*[-*•][ \t]+(\S.*)$")
_RULE_ONLY = re.compile(r"^[-*•\s]+$")


def bullet_item_text(text: str) -> str | None:
    """Return stripped bullet text for a `- `, `* `, or `• ` paragraph, or None for ordinary prose."""
    match = _BULLET_LINE.match(text)
    if match is None:
        return None
    item = match.group(1)
    if _RULE_ONLY.fullmatch(item):
        return None
    return item


def _clean_source_text(value: object) -> str:
    return (
        str(value).strip() if isinstance(value, (int, str)) and not isinstance(value, bool) else ""
    )


def _prepare_count_sources(
    sources: Sequence[Mapping[str, Any]],
    sections: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[str]]:
    prepared: list[dict[str, Any]] = []
    by_lookup: dict[str, dict[str, Any]] = {}
    dups: set[str] = set()
    canons: set[str] = set()
    for src in sources:
        if not isinstance(src, Mapping):
            raise ValueError("Each source must be an object.")
        row = dict(src)
        short_id = _clean_source_text(row.get("short_id"))
        canon = (
            _clean_source_text(row.get("source_id"))
            or _clean_source_text(row.get("id"))
            or short_id
        )
        if canon:
            if canon in canons:
                raise ValueError(f"{canon}: two sources share one source id.")
            canons.add(canon)
            row["source_id"] = canon
        prepared.append(row)
        key = short_id or canon
        if key in by_lookup:
            dups.add(key)
        elif key:
            by_lookup[key] = row
    cited: list[str] = []
    seen: set[str] = set()
    chunks: list[str] = []
    for sec in sections:
        head = str(sec.get("heading") or "")
        if head.strip():
            chunks.append(head)
        chunks.extend(p for p in (sec.get("paragraphs") or ()) if isinstance(p, str))
    for text in chunks:
        spans, broken = read_markers(text)
        if broken:
            raise ValueError(f"Unreadable citation marker: {broken[0]}")
        for span in spans:
            for item in span.items:
                if item.source_id in dups:
                    raise ValueError(f"{item.source_id}: duplicate source id.")
                matched = by_lookup.get(item.source_id)
                if matched is None:
                    raise ValueError(f"{item.source_id}: that source is not on the list.")
                canon = _clean_source_text(matched.get("source_id"))
                if not canon:
                    raise ValueError(f"{item.source_id}: missing source id.")
                if canon not in seen:
                    seen.add(canon)
                    cited.append(canon)
    return prepared, by_lookup, cited


_SpanRenderer = Callable[[Any, Mapping[str, Any], Sequence[Mapping[str, Any]], Sequence[str]], str]


def _source_cite_name(source: Mapping[str, Any]) -> str:
    """Short author/organisation label for word counting without invoking the Word renderer."""
    raw_authors = source.get("authors")
    names: list[str] = []
    if isinstance(raw_authors, Sequence) and not isinstance(raw_authors, (str, bytes)):
        for entry in raw_authors:
            if isinstance(entry, Mapping):
                org = _clean_source_text(entry.get("organisation"))
                fam = _clean_source_text(entry.get("family"))
                if org:
                    names.append(org)
                elif fam:
                    names.append(fam)
            elif isinstance(entry, str) and entry.strip():
                names.append(entry.strip().split(",", 1)[0].strip())
    if names:
        if len(names) >= 4:
            return f"{names[0]} et al."
        if len(names) == 1:
            return names[0]
        if len(names) == 2:
            return f"{names[0]} and {names[1]}"
        return ", ".join(names[:-1]) + f" and {names[-1]}"
    if source.get("organisation") is True:
        org_author = _clean_source_text(source.get("author"))
        if org_author:
            return org_author
    from essay_writer.research.sources import short_form

    short = short_form(source)
    if short:
        inner = short[1:-1].strip() if short.startswith("(") and short.endswith(")") else short
        if ", " in inner:
            return inner.rsplit(", ", 1)[0].strip()
        return inner
    author = _clean_source_text(source.get("author"))
    if author:
        return author.split(",", 1)[0].strip() or author
    return _clean_source_text(source.get("title"))


def _fallback_span_text(
    span: Any,
    by_lookup: Mapping[str, Any],
    _prepared: Sequence[Mapping[str, Any]],
    _cited_ids: Sequence[str],
) -> str:
    """Approximate rendered in-text citation text when no explicit renderer callback is supplied."""
    pieces: list[str] = []
    for item in span.items:
        source = by_lookup[item.source_id]
        stored = _clean_source_text(source.get("in_text"))
        page_bit = ""
        if item.page:
            label = "pp." if re.search(r"[-–—]", item.page) else "p."
            page_bit = f", {label} {item.page}"
        if stored:
            inner = (
                stored[1:-1].strip() if stored.startswith("(") and stored.endswith(")") else stored
            )
            if span.form == "narrative" and ", " in inner:
                author_part, year_part = inner.rsplit(", ", 1)
                pieces.append(f"{author_part} ({year_part}{page_bit})")
            else:
                pieces.append(f"{inner}{page_bit}")
            continue
        name = _source_cite_name(source) or item.source_id
        year = _clean_source_text(source.get("year")) or "no date"
        if span.form == "narrative":
            pieces.append(f"{name} ({year}{page_bit})")
        else:
            pieces.append(f"{name}, {year}{page_bit}")
    if span.form == "narrative" and len(pieces) == 1:
        return pieces[0]
    return "(" + "; ".join(pieces) + ")"


def count_rendered_sections(
    sections: Sequence[Mapping[str, Any]],
    by_lookup: Mapping[str, Any],
    prepared: Sequence[Mapping[str, Any]],
    cited_ids: Sequence[str],
    *,
    exclude_citations: bool,
    span_renderer: _SpanRenderer | None = None,
) -> int:
    """Count words in rendered Word body paragraphs (matching render_word and Stage 9)."""
    renderer = span_renderer or _fallback_span_text
    counted = 0
    for sec in sections:
        for ptext in sec.get("paragraphs") or ():
            if not isinstance(ptext, str) or not ptext.strip():
                continue
            cleaned_para = prose_for_surface(ptext, "word")
            if not cleaned_para.strip():
                continue
            if HASH_HEADING.match(cleaned_para.strip()):
                continue
            bullet = bullet_item_text(cleaned_para)
            body_text = bullet if bullet is not None else cleaned_para
            spans, _ = read_markers(body_text)
            rendered = body_text
            for span in reversed(spans):
                rep = " " if exclude_citations else renderer(span, by_lookup, prepared, cited_ids)
                rendered = rendered[: span.start] + rep + rendered[span.end :]
            counted += len(_WORD.findall(rendered))
    return counted


def count_rendered_body_words(
    draft: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]],
    *,
    exclude_citations: bool = False,
    span_renderer: _SpanRenderer | None = None,
) -> int:
    """Count rendered body words for a marker draft record and source list."""
    raw_sections = draft.get("sections")
    if not isinstance(raw_sections, Sequence) or isinstance(raw_sections, (str, bytes)):
        raise ValueError("The draft record is not readable.")
    sections: list[dict[str, Any]] = []
    for sec in raw_sections:
        if not isinstance(sec, Mapping) or not isinstance(sec.get("heading"), str):
            raise ValueError("The draft record is not readable.")
        paras = sec.get("paragraphs")
        if (
            not isinstance(paras, Sequence)
            or isinstance(paras, (str, bytes))
            or any(not isinstance(p, str) for p in paras)
        ):
            raise ValueError("The draft record is not readable.")
        sections.append({"heading": sec["heading"], "paragraphs": list(paras)})
    prepared, by_lookup, cited_ids = _prepare_count_sources(sources, sections)
    return count_rendered_sections(
        sections,
        by_lookup,
        prepared,
        cited_ids,
        exclude_citations=exclude_citations,
        span_renderer=span_renderer,
    )


def _rendered_word_count(
    ctx: _GateContext,
    cite_ctx: _CitationContext,
    *,
    span_renderer: _SpanRenderer | None = None,
) -> int:
    """Count words using the same rendered-body definition as render_word and Stage 9."""
    record = record_from_pack(ctx.pack_data if ctx.pack_sent else None, ctx.body)
    try:
        return count_rendered_body_words(
            record,
            cite_ctx.saved_sources,
            exclude_citations=cite_ctx.exclude_cites,
            span_renderer=span_renderer,
        )
    except ValueError:
        return int(cite_ctx.cite_check["word_count"])


def _gate_word_band(
    ctx: _GateContext,
    cite_ctx: _CitationContext,
    *,
    span_renderer: _SpanRenderer | None = None,
) -> _WordBandResult:
    count = _rendered_word_count(ctx, cite_ctx, span_renderer=span_renderer)
    low, high = cite_ctx.low, cite_ctx.high
    if (
        ctx.pack_data.get("word_count_acknowledged") is True
        and low is not None
        and high is not None
    ):
        band_ok, band_reason = True, "A person acknowledged the word count."
    elif low is None or high is None:
        band_ok, band_reason = True, "No word band is set on this draft."
    else:
        band_ok = low <= count <= high
        span = f"{low}–{high}"
        band_reason = (
            f"The body is inside the word band ({span})."
            if band_ok
            else f"The body is outside the word band ({count} counted, {span})."
        )

    section_rows: list[dict[str, Any]] = []
    clashes: list[str] = []
    simulation: dict[str, Any] = {"noticed": False}
    safe_default = None
    extra_blockers: list[dict[str, str]] = []
    draft_sections = _draft_sections_for_word_check(ctx, cite_ctx)
    if ctx.pack_sent:
        checked = brief_checks.before_word(
            ctx.essay_id,
            draft_sections,
            acknowledged_sections=ctx.pack_data.get("section_words_acknowledged") is True,
            acknowledged_contradiction=ctx.pack_data.get("contradiction_acknowledged") is True,
            acknowledged_simulation=ctx.pack_data.get("simulation_acknowledged") is True,
            exclude_citations=cite_ctx.exclude_cites,
            gathered=_gathered_texts(ctx.essay_id, ctx.pack_data),
        )
        section_rows = checked["section_budgets"]
        clashes = checked["brief_contradictions"]
        simulation = checked["simulation_events"]
        safe_default = checked["safe_default"]
        extra_blockers = list(checked["blockers"])
        budget_block = [item for item in checked["blockers"] if item["code"] == "section-budget"]
        if budget_block:
            band_ok = False
            band_reason = budget_block[0]["reason"]
    else:
        budget_block = []

    if not band_ok and high is not None and count > high and not budget_block:
        if stricter_invented_max(ctx.essay_id, cite_ctx.rules, high=high) is not None:
            decision = rewrite_vs_opened_word(
                ctx.essay_id,
                ctx.text,
                cite_ctx.rules,
                sections=draft_sections,
                high=high,
                counter="words",
                exclude_citations=cite_ctx.exclude_cites,
            )
            if decision["waive_word"] and not decision["document_still_fails"]:
                band_ok = True
                band_reason = decision["reason"]
            elif decision["waive_word"] and decision["document_still_fails"]:
                band_ok = False
                band_reason = decision["document_reason"]

    return _WordBandResult(
        gate=_gate(8, "word-band", band_ok, band_reason),
        section_rows=section_rows,
        clashes=clashes,
        simulation=simulation,
        safe_default=safe_default,
        extra_blockers=extra_blockers,
    )


def _gate_references(cite_check: dict[str, Any]) -> dict[str, Any]:
    if cite_check["has_markers"]:
        marker_errors = [
            issue
            for issue in cite_check["issues"]
            if issue["kind"] in {"broken", "unknown-source", "duplicate-source", "retracted"}
        ]
        if marker_errors:
            refs_ok = False
            refs_reason = marker_errors[0]["reason"]
        elif cite_check["below_minimum"]:
            refs_ok = False
            refs_reason = (
                f"Too few distinct sources cited ({len(cite_check['distinct_ids'])} cited; "
                f"minimum is {cite_check['minimum']})."
            )
        else:
            refs_ok = bool(cite_check["has_valid_cited_authors"])
            refs_reason = (
                "Cited sources have an author and a year."
                if refs_ok
                else "A cited source is missing an author or a year."
            )
    elif cite_check["below_minimum"]:
        refs_ok = False
        refs_reason = (
            f"Too few distinct sources cited (0 cited; minimum is {cite_check['minimum']})."
        )
    else:
        refs_ok, refs_reason = (
            True,
            "No in-text citations, so the reference list is not required yet.",
        )
    return _gate(9, "references", refs_ok, refs_reason)


def _gate_identity(ctx: _GateContext) -> dict[str, Any]:
    identity_blocked = bool(blocked_identity_keys(ctx.essay_id, ctx.pack_data))
    return _gate(
        10,
        "identity",
        not identity_blocked,
        "No student identity." if not identity_blocked else "Remove the student identity.",
    )


def evaluate_gates(
    essay_id: str,
    pack: dict[str, Any] | None = None,
    body: str | None = None,
    *,
    span_renderer: _SpanRenderer | None = None,
) -> dict[str, Any]:
    ctx = _build_gate_context(essay_id, pack, body)
    gates: list[dict[str, Any]] = [
        _gate_brief(ctx),
        _gate_module(ctx),
        _gate_question(ctx),
        _gate_genre(ctx),
        _gate_gathered_sources(ctx),
        _gate_body(ctx),
    ]
    cite_ctx = _build_citation_context(ctx)
    cite_gate, parked, questionable = _gate_citations(ctx, cite_ctx)
    gates.append(cite_gate)
    word_band = _gate_word_band(ctx, cite_ctx, span_renderer=span_renderer)
    gates.append(word_band.gate)
    gates.append(_gate_references(cite_ctx.cite_check))
    gates.append(_gate_identity(ctx))

    gathered, blocked, unreadable = _gathered_scan(ctx.essay_id, ctx.pack_data)
    matches = unquoted_exact(ctx.text, gathered)
    plagiarism = _plagiarism_verdict(blocked, unreadable, matches)
    passed = (
        all(item["passed"] for item in gates)
        and plagiarism["passed"]
        and not word_band.extra_blockers
    )
    return {
        "ok": passed,
        "passed": passed,
        "gates": gates,
        "plagiarism": plagiarism,
        "invent_forbid": True,
        "decorative": parked,
        "section_budgets": word_band.section_rows,
        "brief_contradictions": word_band.clashes,
        "safe_default": word_band.safe_default,
        "simulation_events": word_band.simulation,
        "before_word": word_band.extra_blockers,
        "questionable_citations": questionable,
    }


_QUOTED_TEXT = re.compile(r'"[^"]*"|“[^”]*”')
_PACK_JARGON = re.compile(r"\b(packs?)\b", re.IGNORECASE)


def _replace_pack_word(match: re.Match[str]) -> str:
    word = match.group(1)
    base = "drafts" if word.casefold().endswith("s") else "draft"
    return base.capitalize() if word[:1].isupper() else base


def _sanitize_gate_reason(reason: str) -> str:
    pieces: list[str] = []
    last = 0
    for match in _QUOTED_TEXT.finditer(reason):
        pieces.append(_PACK_JARGON.sub(_replace_pack_word, reason[last : match.start()]))
        pieces.append(match.group(0))
        last = match.end()
    pieces.append(_PACK_JARGON.sub(_replace_pack_word, reason[last:]))
    return say("".join(pieces))


def failed_gate_summaries(gate_report: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Return sanitized summaries for every mechanical gate whose passed flag is False."""
    if not isinstance(gate_report, Mapping):
        return []
    gates = gate_report.get("gates")
    if not isinstance(gates, list):
        return []
    summaries: list[dict[str, Any]] = []
    for item in gates:
        if not isinstance(item, Mapping) or item.get("passed") is not False:
            continue
        raw_number = item.get("gate") if "gate" in item else item.get("number")
        if isinstance(raw_number, int) and not isinstance(raw_number, bool):
            number = raw_number
        elif isinstance(raw_number, str) and raw_number.strip().isdigit():
            number = int(raw_number.strip())
        else:
            continue
        name = str(item.get("name") or "").strip()
        raw_reason = str(item.get("reason") or "")
        summaries.append(
            {
                "number": number,
                "name": name,
                "reason": _sanitize_gate_reason(raw_reason),
            }
        )
    return summaries


def essay_gates(
    essay_id: str, pack: dict[str, Any] | None = None, body: str | None = None
) -> dict[str, Any]:
    """Read-only mechanical gates. This is not the reviewer seat."""
    if not isinstance(essay_id, str):
        return {
            "ok": False,
            "refused": "essay-id",
            "reason": "Name the sequence.",
            "wrote": False,
            "stored": False,
        }
    error = target_error(essay_id)
    if error:
        write_error = sequence_write_error(essay_id)
        return {
            "ok": False,
            "refused": "essay-id",
            "reason": write_error or error,
            "wrote": False,
            "stored": False,
        }
    if essay_id in BRIEF_NAMES:
        return {
            "ok": False,
            "refused": "essay-id",
            "reason": "Name the module.",
            "wrote": False,
            "stored": False,
        }
    report = evaluate_gates(essay_id, pack, body)
    report["essay_id"] = essay_id
    report["read_only"] = True
    report["wrote"] = False
    report["stored"] = False
    report["seat"] = "mechanical"
    return report
