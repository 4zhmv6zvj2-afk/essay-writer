"""Marker draft record validation and refusal checks.

The live essay path reads source markers with a fixed grammar. Unknown ids,
broken markers, and unprinted pages are refused by section and paragraph.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from helpers import open_sequence, plant_gathered_source, write_upload

from essay_writer.citations import writer_markers
from essay_writer.word import draft_record, gates, validate
from essay_writer.word.draft_record import draft_refusals

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "tests" / "fixtures" / "runs"
BRIEFS = ("okavango-brief-v1", "synth-mark-brief-v1")


def _entries(brief: str) -> list[dict]:
    path = next((RUNS / brief).rglob("versions/1/citation-list.json"))
    data = json.loads(path.read_text(encoding="utf-8"))
    return [dict(entry) for entry in data["entries"]]


def _look(brief: str) -> str:
    path = next((RUNS / brief).rglob("versions/1/tracking/5.md"))
    text = path.read_text(encoding="utf-8")
    for heading in ("## Final look\n\n", "## Working look\n\n"):
        if heading in text:
            return text.rsplit(heading, 1)[1].strip()
    return text.strip()


def _blocks(text: str) -> list[str]:
    return [block.strip() for block in re.split(r"\n\s*\n", text.strip()) if block.strip()]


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


def _record(heading: str, paragraph: str) -> dict:
    return {"title": "", "sections": [{"heading": heading, "paragraphs": [paragraph]}]}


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
    pattern = re.compile(r"essay_writer\.word\.draft_record")
    hits = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if path.name != "draft_record.py" and pattern.search(path.read_text(encoding="utf-8"))
    }
    assert hits == {"word/gates.py", "specialists/writer.py", "word/validate.py", "word/word.py"}
    harvard_files = sorted((root / "citations" / "harvard").glob("*.py"))
    assert harvard_files
    for path in harvard_files:
        assert "draft_record" not in path.read_text(encoding="utf-8"), path


def test_m03_m06_m19_m24_body_paragraphs_and_headings_stay_aligned(workspace) -> None:
    write_upload(workspace)
    seq = open_sequence()
    plant_gathered_source(seq)

    mixed_pack = {
        "title": "Test Title",
        "sections": [
            {
                "heading": "Introduction [@S1] Smith (2020)",
                "body": "Body text [@S1].",
                "paragraphs": ["Paragraph text [@S2]."],
            }
        ],
        "sources": [
            {
                "id": "S1",
                "short_id": "S1",
                "locator": "uploads/MOD1004AA/paper.md",
                "author": "Smith, J.",
                "year": "2020",
                "title": "Chokepoints and crude",
                "quote": "The Strait handles a large share of flows.",
            }
        ],
    }

    report = validate.inspect_pack(seq, mixed_pack)
    assert report["passed"] is False
    assert any(
        "must not supply both body and paragraphs" in b["reason"] for b in report["blockers"]
    )

    rec = draft_record.record_from_pack(mixed_pack)
    assert rec["sections"][0]["paragraphs"] == ["Body text [@S1]."]

    combined = gates._section_body_text(mixed_pack["sections"][0])
    assert "Body text [@S1]." in combined
    assert "Paragraph text [@S2]." in combined

    heading_issue = writer_markers.check_writer_pack(
        {
            "title": "T",
            "sections": [{"heading": "Intro (Jones, 2021)", "paragraphs": ["Claim [@S1]."]}],
        },
        sources=mixed_pack["sources"],
        require_known_ids=True,
    )
    assert heading_issue is not None

    para_issue = writer_markers.check_writer_pack(
        {
            "title": "T",
            "sections": [{"heading": "Intro", "paragraphs": ["Claim [@S99]."]}],
        },
        sources=mixed_pack["sources"],
        require_known_ids=True,
    )
    assert para_issue is not None


def test_m05_draft_record_scans_heading_markers() -> None:
    sources = [{"short_id": "S1", "author": "Smith, J.", "year": "2020", "title": "Paper"}]
    rec = {
        "title": "Title",
        "sections": [{"heading": "Overview [@S99]", "paragraphs": ["Body paragraph."]}],
    }
    refusals = draft_record.draft_refusals(rec, sources)
    assert any("Overview [@S99]" in r for r in refusals)

    checked = draft_record.check_record_citations(rec, sources)
    assert checked["ok"] is False
    assert any("heading" in issue["reason"].casefold() for issue in checked["issues"])
