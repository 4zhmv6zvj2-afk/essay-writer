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
from essay_writer.citations.harvard import HarvardCatalog
from essay_writer.word import draft_record, gates, validate
from essay_writer.word.word import render_word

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

    def _refusals(rec: object, srcs: list[dict], opened_map: dict | None = None) -> list[str]:
        ev = draft_record.prepare_draft(rec, sources=srcs).evaluate(
            opened_pages=opened_map, check_floor=False, check_cap=False
        )
        return list(ev.refusals)

    kept = paragraph.replace("(Saeed and Kersten, 2019)", f"[@S1, p. {printed}]", 1)
    assert _refusals(_record(heading, kept), sources, opened) == []
    ranged = paragraph.replace("(Saeed and Kersten, 2019)", f"[@S1, pp. {run}-{run + 1}]", 1)
    assert _refusals(_record(heading, ranged), sources, opened) == []
    narrative = paragraph.replace("(Saeed and Kersten, 2019)", "@S1", 1)
    assert _refusals(_record(heading, narrative), sources, opened) == []
    both = paragraph.replace("(Saeed and Kersten, 2019)", "[@S1; @S2]", 1)
    assert _refusals(_record(heading, both), sources, opened) == []

    unknown = paragraph.replace("(Saeed and Kersten, 2019)", "[@S99]", 1)
    refused = _refusals(_record(heading, unknown), sources, opened)
    assert len(refused) == 1
    assert heading in refused[0] and "paragraph 1" in refused[0]
    assert "[@S99]: that source is not on the list." in refused[0]

    broken = paragraph.replace("(Saeed and Kersten, 2019)", "[@S1, p.]", 1)
    refused = _refusals(_record(heading, broken), sources, opened)
    assert len(refused) == 1
    assert heading in refused[0] and "paragraph 1" in refused[0]
    assert "[@S1, p.]: that marker is not readable." in refused[0]

    unprinted = paragraph.replace("(Saeed and Kersten, 2019)", f"[@S1, p. {missing}]", 1)
    refused = _refusals(_record(heading, unprinted), sources, opened)
    assert len(refused) == 1
    assert f"[@S1, p. {missing}]: that page is not printed in the opened file." in refused[0]

    over = paragraph.replace("(Saeed and Kersten, 2019)", f"[@S1, pp. {run}-{missing}]", 1)
    refused = _refusals(_record(heading, over), sources, opened)
    assert "that page is not printed in the opened file." in refused[0]
    assert f"[@S1, pp. {run}-{missing}]" in refused[0]

    empty_id, empty_pages = _empty_pages()
    assert empty_pages == ()
    bare = paragraph.replace("(Saeed and Kersten, 2019)", f"[@{empty_id}, p. 1]", 1)
    empty_sources = _entries("okavango-brief-v1")
    refused = _refusals(_record(heading, bare), empty_sources, {empty_id: empty_pages})
    assert "that page is not printed in the opened file." in refused[0]
    assert f"[@{empty_id}, p. 1]" in refused[0]
    assert heading in refused[0]
    assert "paragraph 1" in refused[0]

    copied = [dict(entry) for entry in sources]
    copied.append(dict(copied[0]))
    clash = paragraph.replace("(Saeed and Kersten, 2019)", "[@S1]", 1)
    refused = _refusals(_record(heading, clash), copied, opened)
    assert len(refused) == 1
    assert "[@S1]: that source id is on more than one source." in refused[0]


def test_a_broken_record_is_refused() -> None:
    sources = _entries("synth-mark-brief-v1")
    for bad in (
        [],
        {"title": "", "sections": [{"heading": 1, "paragraphs": []}]},
        {"title": "", "sections": [{"heading": "Introduction", "paragraphs": [1]}]},
    ):
        ev = draft_record.prepare_draft(bad, sources=sources).evaluate(
            opened_pages={}, check_floor=False, check_cap=False
        )
        assert ev.ok is False
        assert list(ev.refusals) == ["The draft record is not readable."]


def test_other_broken_markers_including_zero_indexed_are_rejected_everywhere() -> None:
    sources = _entries("synth-mark-brief-v1")
    body = _look("synth-mark-brief-v1")
    heading, paragraph = _placed(body, "(Saeed and Kersten, 2019)")
    bad_markers = (
        "[@S1",
        "@S1a",
        "[see @S1]",
        "[@S1, chap. 1]",
        "[@S1;]",
        "@S0",
        "@S01",
        "[@S0]",
        "[@S01]",
        "[@S0, p. 1]",
        "[@S1, p. 1-2]",
        "[@S1, pp. 1]",
    )
    for marker in bad_markers:
        scan = writer_markers.parse_markers(f"Text {marker} end.")
        assert scan.spans == (), (marker, scan)
        assert any(marker in item for item in scan.broken), (marker, scan)

        issue = writer_markers.check_writer(f"Text {marker} end.", sources)
        assert issue is not None and issue.code == "source-marker", (marker, issue)

        changed = paragraph.replace("(Saeed and Kersten, 2019)", marker, 1)
        ev = draft_record.prepare_draft(_record(heading, changed), sources=sources).evaluate(
            opened_pages={}, check_floor=False, check_cap=False
        )
        assert ev.ok is False, marker
        assert len(ev.refusals) == 1
        assert heading in ev.refusals[0]
        assert "paragraph 1" in ev.refusals[0]
        assert marker in ev.refusals[0]
        assert "that marker is not readable." in ev.refusals[0]

        try:
            render_word(_record(heading, changed), sources, {"module": "SYN6004AA"})
        except ValueError:
            pass
        else:
            raise AssertionError(f"render_word accepted invalid marker {marker!r}")


def test_parse_markers_spans_match_harvard_catalog_and_masking() -> None:
    sources = [
        {
            "source_id": "doi:10.1000/a",
            "short_id": "S1",
            "author": "Smith, J. and Jones, A.",
            "year": "2020",
            "title": "Alpha",
        },
        {
            "source_id": "doi:10.1000/b",
            "short_id": "S2",
            "author": "Smith, J. and Jones, A.",
            "year": "2020",
            "title": "Beta",
        },
    ]
    text = "@S1 noted flows [@S1, p. 4; @S2, pp. 10-12] beside Brown (2021)."
    scan = writer_markers.parse_markers(text)
    assert scan.broken == ()
    assert scan.has_markers is True
    assert scan.ids == ("S1", "S2")
    assert len(scan.spans) == 2
    assert scan.spans[0].form == "narrative"
    assert scan.spans[0].raw == "@S1"
    assert scan.spans[1].form == "parenthetical"
    assert scan.spans[1].raw == "[@S1, p. 4; @S2, pp. 10-12]"

    catalog = HarvardCatalog.from_sources(sources, cited_ids=["doi:10.1000/a", "doi:10.1000/b"])
    assert catalog.cite(scan.spans[0]) == "Smith and Jones (2020a)"
    assert (
        catalog.cite(scan.spans[1])
        == "(Smith and Jones, 2020a, p. 4; Smith and Jones, 2020b, pp. 10-12)"
    )
    assert "@S1" not in scan.masked()
    assert "@S2" not in scan.masked()
    assert "Brown (2021)" in scan.author_year_hits(sources)


def test_the_live_modules_do_not_read_the_draft_record() -> None:
    root = ROOT / "src" / "essay_writer"
    pattern = re.compile(r"essay_writer\.word\.draft_record")
    hits = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if path.name != "draft_record.py" and pattern.search(path.read_text(encoding="utf-8"))
    }
    assert hits == {
        "stages/late_chain.py",
        "stages/stage_run.py",
        "word/gates.py",
        "word/review.py",
        "word/saved_draft.py",
        "word/validate.py",
        "word/word.py",
        "word/word_log.py",
    }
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

    heading_issue = writer_markers.check_writer(
        {
            "title": "T",
            "sections": [{"heading": "Intro (Jones, 2021)", "paragraphs": ["Claim [@S1]."]}],
        },
        sources=mixed_pack["sources"],
        require_known_ids=True,
    )
    assert heading_issue is not None

    para_issue = writer_markers.check_writer(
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
    ev = draft_record.prepare_draft(rec, sources=sources).evaluate(
        check_floor=False, check_cap=False
    )
    assert ev.ok is False
    assert any("Overview [@S99]" in r for r in ev.refusals)
    assert any("heading" in issue.reason.casefold() for issue in ev.issues)

    checked = draft_record.check_record_citations(rec, sources)
    assert checked["ok"] is False
    assert any("heading" in issue["reason"].casefold() for issue in checked["issues"])


def test_three_way_word_count_parity_multi_author_and_disambiguated_years(
    workspace: Path,
) -> None:
    """validate.inspect_pack, gates.evaluate_gates, and render_word count identical rendered words."""
    import io

    from docx import Document
    from helpers import card_digest_for

    from essay_writer.research.research import essay_research_summary
    from essay_writer.workspace.paths import essay_dir, work_dir

    mod = "PAR7010"
    question = "Evaluate urban transit resilience in metropolitan rail corridors."
    folder = essay_dir(mod)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Module: {mod} Transport\n"
        "Genre: essay\n"
        f"Question: {question}\n"
        "Word count: 40 words (30 to 50).\n"
        "Use at least 3 sources.\n",
        encoding="utf-8",
    )
    seq = open_sequence(mod)
    q1 = "Urban transit resilience in metropolitan rail corridors improves when interchange hubs retain spare capacity."
    q2 = "Urban transit resilience in metropolitan rail corridors depends on redundant signalling across trunk lines."
    q3 = "Urban transit resilience in metropolitan rail corridors recovers faster after flood disruptions with modular buses."
    write_upload(
        workspace,
        mod,
        "a.md",
        f"Smith, J., Jones, A. and Brown, C. (2020) Alpha study on urban transit resilience.\n{q1}\n",
    )
    write_upload(
        workspace,
        mod,
        "b.md",
        f"Smith, J., Jones, A. and Brown, C. (2020) Beta study on urban transit resilience.\n{q2}\n",
    )
    write_upload(
        workspace,
        mod,
        "c.md",
        f"Adams, R., Baker, T., Clark, L. and Davis, M. (2021) Four author study on urban transit resilience.\n{q3}\n",
    )

    research_sources = [
        {
            "id": "src-a",
            "origin": "upload",
            "locator": f"uploads/{mod}/a.md",
            "author": "Smith, J., Jones, A. and Brown, C.",
            "year": "2020",
            "title": "Alpha study on urban transit resilience",
            "quote": q1,
        },
        {
            "id": "src-b",
            "origin": "upload",
            "locator": f"uploads/{mod}/b.md",
            "author": "Smith, J., Jones, A. and Brown, C.",
            "year": "2020",
            "title": "Beta study on urban transit resilience",
            "quote": q2,
        },
        {
            "id": "src-c",
            "origin": "upload",
            "locator": f"uploads/{mod}/c.md",
            "author": "Adams, R., Baker, T., Clark, L. and Davis, M.",
            "year": "2021",
            "title": "Four author study on urban transit resilience",
            "quote": q3,
        },
    ]
    preview = essay_research_summary(seq, question, "preview", research_sources)
    assert preview["ok"] is True, preview
    saved = essay_research_summary(
        seq,
        question,
        "save",
        research_sources,
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert saved["ok"] is True, saved
    saved_entries = [
        {
            "source_id": "doi:10.1000/par-a",
            "short_id": "S1",
            "locator": f"uploads/{mod}/a.md",
            "author": "Smith, J., Jones, A. and Brown, C.",
            "authors": [
                {"family": "Smith", "given": "J."},
                {"family": "Jones", "given": "A."},
                {"family": "Brown", "given": "C."},
            ],
            "year": "2020",
            "title": "Alpha study",
        },
        {
            "source_id": "doi:10.1000/par-b",
            "short_id": "S2",
            "locator": f"uploads/{mod}/b.md",
            "author": "Smith, J., Jones, A. and Brown, C.",
            "authors": [
                {"family": "Smith", "given": "J."},
                {"family": "Jones", "given": "A."},
                {"family": "Brown", "given": "C."},
            ],
            "year": "2020",
            "title": "Beta study",
        },
        {
            "source_id": "doi:10.1000/par-c",
            "short_id": "S3",
            "locator": f"uploads/{mod}/c.md",
            "author": "Adams, R., Baker, T., Clark, L. and Davis, M.",
            "authors": [
                {"family": "Adams", "given": "R."},
                {"family": "Baker", "given": "T."},
                {"family": "Clark", "given": "L."},
                {"family": "Davis", "given": "M."},
            ],
            "year": "2021",
            "title": "Four author study",
        },
    ]
    (work_dir(seq) / "sources.json").write_text(
        json.dumps({"written": True, "entries": saved_entries}, indent=2),
        encoding="utf-8",
    )

    body = (
        "@S1 found transit resilience improved across hubs [@S2], "
        "while corridor studies noted rapid recovery [@S3; @S1]."
    )
    pack = {
        "essay_id": seq,
        "title": "Urban Transit Resilience",
        "genre": "essay",
        "referencing": "harvard",
        "assessment": "Individual essay",
        "conclusion": "open",
        "sections": [{"heading": "Analysis", "paragraphs": [body]}],
        "sources": research_sources,
    }

    val_report = validate.inspect_pack(seq, pack)
    val_count = val_report["word_count"]["counted"]

    gate_report = gates.evaluate_gates(seq, pack)
    band_gate = next(g for g in gate_report["gates"] if g["name"] == "word-band")
    assert band_gate["passed"] is True, band_gate

    prepared = draft_record.prepare_draft(pack, essay_id=seq)
    assert prepared.word_count == val_count

    docx_bytes = render_word(
        prepared.to_record(),
        prepared.sources,
        {"module_code": mod, "title": "Urban Transit Resilience"},
    )
    doc = Document(io.BytesIO(docx_bytes))
    wc_line = next(p.text for p in doc.paragraphs if p.text.startswith("Word count:"))
    render_count = int(wc_line.split(":", 1)[1].strip())
    assert val_count == render_count == prepared.word_count

    # Confirm 2020a / 2020b disambiguation and et al. actually rendered in the body.
    rendered_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Smith, Jones and Brown (2020a)" in rendered_text
    assert "(Smith, Jones and Brown, 2020b)" in rendered_text
    assert "Adams et al., 2021" in rendered_text

    # Gate 8 also agrees when rendered count sits 1 word above the brief's stated band.
    (folder / "brief.md").write_text(
        f"Module: {mod} Transport\n"
        "Genre: essay\n"
        f"Question: {question}\n"
        f"Word count: {val_count - 5} words ({val_count - 10} to {val_count - 1}).\n"
        "Use at least 3 sources.\n",
        encoding="utf-8",
    )
    tight_gate = next(
        g for g in gates.evaluate_gates(seq, pack)["gates"] if g["name"] == "word-band"
    )
    assert tight_gate["passed"] is False, tight_gate
    assert f"{val_count} counted" in tight_gate["reason"], tight_gate
