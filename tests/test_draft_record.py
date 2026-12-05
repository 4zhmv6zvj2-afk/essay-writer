"""An unused draft record and a converter for an old author-year draft.

The live essay path does not read the record. A citation maps only when one
saved short form matches and the citation renderer prints that same text.
"""

from __future__ import annotations

import importlib.util
import json
import re
from collections import Counter
from pathlib import Path

from test_recorded_citation_cases import (
    _changed_paragraph,
    _first_family,
    _note,
    _same_year_sources,
)

from essay_writer.draft_record import draft_refusals, read_markers
from essay_writer.harvard import in_text
from essay_writer.textutil import cite_sightings

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "tests" / "fixtures" / "runs"
BROKEN = ROOT / "tests" / "fixtures" / "first-draft-broken-v1.md"
BRIEFS = ("okavango-brief-v1", "synth-mark-brief-v1")
_SPEC = importlib.util.spec_from_file_location(
    "convert_old_draft", ROOT / "tools" / "convert_old_draft.py"
)
convert_old_draft = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(convert_old_draft)


def _entries(brief: str) -> list[dict]:
    path = next((RUNS / brief).rglob("sequences/1/citation-list.json"))
    data = json.loads(path.read_text(encoding="utf-8"))
    return [dict(entry) for entry in data["entries"]]


def _look(brief: str) -> str:
    path = next((RUNS / brief).rglob("sequences/1/tracking/5.md"))
    return convert_old_draft.draft_body(path.read_text(encoding="utf-8"))


def _blocks(text: str) -> list[str]:
    return [block.strip() for block in re.split(r"\n\s*\n", text.strip()) if block.strip()]


def _join(draft: dict) -> str:
    parts: list[str] = []
    for section in draft["sections"]:
        if section["heading"]:
            parts.append(section["heading"])
        parts.extend(section["paragraphs"])
    return "\n\n".join(parts)


def _normalize(text: str) -> str:
    return "\n\n".join(_blocks(text))


def _pages(brief: str, short_id: str) -> tuple[str, ...]:
    entry = next(item for item in _entries(brief) if item.get("short_id") == short_id)
    name = Path(str(entry["locator"])).name
    sidecar = next((RUNS / brief / "papers").glob(name + ".json"))
    data = json.loads(sidecar.read_text(encoding="utf-8"))
    return tuple(str(page) for page in data["printed_pages"])


def _empty_pages() -> tuple[str, tuple[str, ...]]:
    for brief in BRIEFS:
        for entry in _entries(brief):
            pages = _pages(brief, str(entry["short_id"]))
            if not pages:
                return str(entry["short_id"]), pages
    raise AssertionError("no opened file with an empty printed-page list")


def _cited_ids(sources: list[dict]) -> list[str]:
    return [
        item["source_id"]
        for item in sources
        if isinstance(item.get("source_id"), str) and item["source_id"].strip()
    ]


def _by_short(sources: list[dict]) -> dict[str, dict]:
    return {
        item["short_id"]: item
        for item in sources
        if isinstance(item.get("short_id"), str) and item["short_id"]
    }


def _render_span(span, sources: list[dict]) -> str:
    found = _by_short(sources)
    markers = [
        {"source_id": found[item.source_id]["source_id"], "form": span.form, "page": item.page}
        for item in span.items
    ]
    return in_text(markers, sources, _cited_ids(sources))


def _restore(text: str, sources: list[dict]) -> str:
    spans, broken = read_markers(text)
    assert broken == []
    out = text
    for span in reversed(spans):
        out = out[: span.start] + _render_span(span, sources) + out[span.end :]
    return out


def _restored_draft(draft: dict, sources: list[dict]) -> str:
    parts: list[str] = []
    for section in draft["sections"]:
        heading = section["heading"]
        if heading:
            parts.append(_restore(heading, sources))
        parts.extend(_restore(paragraph, sources) for paragraph in section["paragraphs"])
    return "\n\n".join(parts)


def _marker_items(draft: dict) -> int:
    count = 0
    for section in draft["sections"]:
        texts = [section["heading"], *section["paragraphs"]]
        for text in texts:
            if not text:
                continue
            spans, broken = read_markers(text)
            assert broken == []
            count += sum(len(span.items) for span in spans)
    return count


def _placed(body: str, needle: str) -> tuple[str, str]:
    heading = ""
    for block in _blocks(body):
        if needle in block:
            return heading, block
        if (
            "\n" not in block
            and len(block) <= 120
            and block[-1:] not in ".?!"
            and not re.search(r"\d{4}", block)
        ):
            heading = block
    raise AssertionError(needle)


def _record(heading: str, paragraph: str) -> dict:
    return {"title": "", "sections": [{"heading": heading, "paragraphs": [paragraph]}]}


def test_recorded_drafts_map_or_list_and_render_back() -> None:
    for brief in BRIEFS:
        sources = _entries(brief)
        body = _normalize(_look(brief))
        draft, listed = convert_old_draft.convert_text(body, sources)
        joined = _join(draft)
        sightings = cite_sightings(body)
        assert len(listed) + _marker_items(draft) == len(sightings)
        assert _restored_draft(draft, sources) == body
        assert "Rules for stage 5" not in joined
        assert Counter(listed) == Counter(row.surface for row in sightings if row.surface in joined)


def test_a_matching_short_form_becomes_a_marker_and_a_different_one_stays() -> None:
    sources = _entries("synth-mark-brief-v1")
    body = _normalize(_look("synth-mark-brief-v1"))
    draft, listed = convert_old_draft.convert_text(body, sources)
    joined = _join(draft)
    assert "[@S1]" in joined
    assert "@S1" in joined
    assert "(Saeed and Kersten, 2019)" not in joined
    assert "Saeed and Kersten (2019)" not in joined
    assert "(Saeed and Kersten, 2019)" not in listed
    kept = [row.surface for row in cite_sightings(body) if "Ivanov" in row.surface]
    assert kept
    for surface in kept:
        assert surface in listed
        assert surface in joined
    changed = [
        row.surface
        for row in cite_sightings(body)
        if "Ruiz" in row.surface or "ztürk" in row.surface or "ZTÜRK" in row.surface
    ]
    assert changed
    for surface in changed:
        assert surface in listed
        assert surface in joined


def test_okavango_short_forms_are_empty_so_nothing_is_mapped() -> None:
    sources = _entries("okavango-brief-v1")
    assert all(not str(entry.get("in_text") or "").strip() for entry in sources)
    body = _normalize(_look("okavango-brief-v1"))
    draft, listed = convert_old_draft.convert_text(body, sources)
    assert _marker_items(draft) == 0
    assert len(listed) == len(cite_sightings(body))
    assert "@S" not in _join(draft)


def test_a_draft_with_no_saved_sources_lists_every_citation() -> None:
    body = _normalize(BROKEN.read_text(encoding="utf-8"))
    sightings = cite_sightings(body)
    assert len(sightings) == 11
    draft, listed = convert_old_draft.convert_text(body, [])
    assert listed == [row.surface for row in sightings]
    assert _marker_items(draft) == 0
    assert _join(draft) == body


def test_the_same_author_pair_is_listed_and_left_unchanged() -> None:
    for brief in BRIEFS:
        _before, sources, body = _same_year_sources(brief)
        note = _note(brief, "same-year-change.txt")
        families = {_first_family(note["old"]), _first_family(note["new"])}
        prepared = _normalize(convert_old_draft.draft_body(body))
        draft, listed = convert_old_draft.convert_text(prepared, sources)
        joined = _join(draft)
        pair = [
            row.surface
            for row in cite_sightings(prepared)
            if any(family in row.surface.casefold() for family in families)
        ]
        assert len(pair) >= 2
        for surface in pair:
            assert surface in listed
            assert surface in joined
        assert _restored_draft(draft, sources) == prepared


def test_a_page_citation_from_the_recorded_change_is_listed() -> None:
    note = _note("synth-mark-brief-v1", "page-form-change.txt")
    paragraph = _changed_paragraph("synth-mark-brief-v1", "page-form")
    assert note["page"] in _pages("synth-mark-brief-v1", "S1")
    draft, listed = convert_old_draft.convert_text(paragraph, _entries("synth-mark-brief-v1"))
    joined = _join(draft)
    assert f"p. {note['page']}" in joined
    assert "@S" not in joined
    assert any(f"p. {note['page']}" in item for item in listed)


def test_a_shared_stored_short_form_is_listed() -> None:
    sources = _entries("synth-mark-brief-v1")
    changed = [dict(entry) for entry in sources]
    changed[1]["in_text"] = changed[0]["in_text"]
    body = _normalize(_look("synth-mark-brief-v1"))
    draft, listed = convert_old_draft.convert_text(body, changed)
    assert changed[0]["in_text"] in listed
    assert changed[0]["in_text"] in _join(draft)
    assert _restored_draft(draft, changed) == body


def test_a_multi_citation_bracket_stays_when_it_does_not_map() -> None:
    _before, sources, body = _same_year_sources("okavango-brief-v1")
    bracket = next(match.group(0) for match in re.finditer(r"\([^)\n]*;[^)\n]*\)", body))
    draft, _listed = convert_old_draft.convert_text(_normalize(body), sources)
    assert bracket in _join(draft)
    assert "@S" not in _join(draft)


def test_converting_the_same_text_twice_matches() -> None:
    sources = _entries("synth-mark-brief-v1")
    body = _normalize(_look("synth-mark-brief-v1"))
    assert convert_old_draft.convert_text(body, sources) == convert_old_draft.convert_text(
        body, sources
    )


def test_the_reader_accepts_a_printed_page_and_refuses_the_other_cases() -> None:
    sources = _entries("synth-mark-brief-v1")
    body = _look("synth-mark-brief-v1")
    heading, paragraph = _placed(body, "(Saeed and Kersten, 2019)")
    pages = _pages("synth-mark-brief-v1", "S1")
    printed = next(page for page in pages if page.isdigit())
    missing = next(str(number) for number in range(1, 10000) if str(number) not in set(pages))
    run = next(
        number for number in range(1, 5000) if str(number) in pages and str(number + 1) in pages
    )
    opened = {"S1": pages}
    kept = paragraph.replace("(Saeed and Kersten, 2019)", f"[@S1, p. {printed}]", 1)
    assert draft_refusals(_record(heading, kept), sources, opened) == []
    ranged = paragraph.replace("(Saeed and Kersten, 2019)", f"[@S1, pp. {run}-{run + 1}]", 1)
    assert draft_refusals(_record(heading, ranged), sources, opened) == []
    narrative = paragraph.replace("(Saeed and Kersten, 2019)", "@S1", 1)
    assert draft_refusals(_record(heading, narrative), sources, opened) == []
    both = paragraph.replace("(Saeed and Kersten, 2019)", "[@S1; @S2]", 1)
    assert draft_refusals(_record(heading, both), sources, opened) == []

    unknown = paragraph.replace("(Saeed and Kersten, 2019)", "[@S99]", 1)
    refused = draft_refusals(_record(heading, unknown), sources, opened)
    assert refused == [f"section {heading}, paragraph 1, [@S99]: that source is not on the list."]

    broken = paragraph.replace("(Saeed and Kersten, 2019)", "[@S1, p.]", 1)
    refused = draft_refusals(_record(heading, broken), sources, opened)
    assert len(refused) == 1
    assert refused[0] == (
        f"section {heading}, paragraph 1, [@S1, p.]: that marker is not readable."
    )

    unprinted = paragraph.replace("(Saeed and Kersten, 2019)", f"[@S1, p. {missing}]", 1)
    refused = draft_refusals(_record(heading, unprinted), sources, opened)
    assert refused == [
        f"section {heading}, paragraph 1, [@S1, p. {missing}]: "
        "that page is not printed in the opened file."
    ]
    over = paragraph.replace("(Saeed and Kersten, 2019)", f"[@S1, pp. {run}-{missing}]", 1)
    refused = draft_refusals(_record(heading, over), sources, opened)
    assert "that page is not printed in the opened file." in refused[0]
    assert f"[@S1, pp. {run}-{missing}]" in refused[0]

    empty_id, empty_pages = _empty_pages()
    assert empty_pages == ()
    bare = paragraph.replace("(Saeed and Kersten, 2019)", f"[@{empty_id}, p. 1]", 1)
    empty_sources = _entries("okavango-brief-v1")
    refused = draft_refusals(_record(heading, bare), empty_sources, {empty_id: empty_pages})
    assert "that page is not printed in the opened file." in refused[0]
    assert f"[@{empty_id}, p. 1]" in refused[0]
    assert heading in refused[0]
    assert "paragraph 1" in refused[0]

    copied = [dict(entry) for entry in sources]
    copied.append(dict(copied[0]))
    clash = paragraph.replace("(Saeed and Kersten, 2019)", "[@S1]", 1)
    refused = draft_refusals(_record(heading, clash), copied, opened)
    assert refused == [
        f"section {heading}, paragraph 1, [@S1]: that source id is on more than one source."
    ]


def test_a_broken_record_is_refused() -> None:
    sources = _entries("synth-mark-brief-v1")
    assert draft_refusals([], sources, {}) == ["The draft record is not readable."]
    assert draft_refusals(
        {"title": "", "sections": [{"heading": 1, "paragraphs": []}]}, sources, {}
    ) == ["The draft record is not readable."]
    assert draft_refusals(
        {"title": "", "sections": [{"heading": "Introduction", "paragraphs": [1]}]},
        sources,
        {},
    ) == ["The draft record is not readable."]


def test_other_broken_markers_are_named() -> None:
    sources = _entries("synth-mark-brief-v1")
    body = _look("synth-mark-brief-v1")
    heading, paragraph = _placed(body, "(Saeed and Kersten, 2019)")
    for marker in ("[@S1", "@S1a", "[see @S1]", "[@S1, chap. 1]", "[@S1;]"):
        changed = paragraph.replace("(Saeed and Kersten, 2019)", marker, 1)
        refused = draft_refusals(_record(heading, changed), sources, {})
        assert len(refused) == 1
        assert heading in refused[0]
        assert "paragraph 1" in refused[0]
        assert marker in refused[0]
        assert "that marker is not readable." in refused[0]


def test_the_live_modules_do_not_read_the_draft_record() -> None:
    root = ROOT / "src" / "essay_writer"
    pattern = re.compile(r"essay_writer\.draft_record|convert_old_draft")
    hits = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if path.name != "draft_record.py" and pattern.search(path.read_text(encoding="utf-8"))
    }
    assert hits == {"gates.py", "specialists/writer.py", "validate.py", "word.py"}
    assert "draft_record" not in (root / "harvard.py").read_text(encoding="utf-8")


def test_the_command_writes_a_record_and_lists_the_rest(tmp_path: Path) -> None:
    draft = next((RUNS / "synth-mark-brief-v1").rglob("sequences/1/tracking/5.md"))
    sources = next((RUNS / "synth-mark-brief-v1").rglob("sequences/1/citation-list.json"))
    before = draft.read_bytes()
    output = tmp_path / "draft.json"
    code = convert_old_draft.main([str(draft), "--sources", str(sources), "--output", str(output)])
    assert code == 0
    assert draft.read_bytes() == before
    saved = json.loads(output.read_text(encoding="utf-8"))
    body = _normalize(convert_old_draft.draft_body(draft.read_text(encoding="utf-8")))
    record, listed = convert_old_draft.convert_text(body, _entries("synth-mark-brief-v1"))
    assert saved == record
    assert listed
    missing = convert_old_draft.main([str(tmp_path / "missing.md")])
    assert missing == 1
