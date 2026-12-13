"""Record-based citation marker checks on Gate 7, Gate 9, validate.py, and first draft."""

from __future__ import annotations

import copy
import json
import shutil
import tomllib
from pathlib import Path

from helpers import TOPIC, card_digest_for, open_sequence, recorded_marker_draft, write_upload

import essay_writer
from essay_writer.brief.assignment_gate import assignment_requirements
from essay_writer.citations.citation_limits import apply_body_cites
from essay_writer.citations.cite_open import page_printed_for_id
from essay_writer.citations.not_in_sources import file_sha256
from essay_writer.model_contract import StripReport
from essay_writer.research.research import essay_research_summary
from essay_writer.specialists.writer import finish_first_draft
from essay_writer.word.draft_record import (
    check_record_citations,
    prepare_draft,
    record_from_pack,
)
from essay_writer.word.gates import evaluate_gates
from essay_writer.word.validate import essay_pack_validate, inspect_pack
from essay_writer.workspace.paths import essay_dir, work_dir
from essay_writer.workspace.state import load_state, save_state

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "tests" / "fixtures" / "runs"
BRIEFS = ("okavango-brief-v1", "synth-mark-brief-v1")


def _escape_pdf(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf(pages: list[str]) -> bytes:
    objects: dict[int, bytes] = {}
    kids: list[str] = []
    next_id = 3
    for text in pages:
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        stream = f"BT /F1 12 Tf 72 720 Td ({_escape_pdf(text)}) Tj ET".encode()
        objects[content_id] = (
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
        objects[page_id] = f"<< /Type /Page /Parent 2 0 R /Contents {content_id} 0 R >>".encode()
        kids.append(f"{page_id} 0 R")
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>".encode()
    chunks = [b"%PDF-1.4\n"]
    for number in sorted(objects):
        chunks.append(f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n")
    chunks.append(b"%%EOF\n")
    return b"".join(chunks)


def _gate_map(report: dict) -> dict[str, dict]:
    return {item["name"]: item for item in report["gates"]}


def _entries_for(brief: str) -> list[dict]:
    path = next((RUNS / brief).rglob("versions/1/citation-list.json"))
    return [dict(entry) for entry in json.loads(path.read_text(encoding="utf-8"))["entries"]]


def _opened_pages_for(brief: str, entries: list[dict]) -> dict[str, tuple[str, ...]]:
    pages: dict[str, tuple[str, ...]] = {}
    for entry in entries:
        short_id = str(entry.get("short_id") or "").strip()
        locator = str(entry.get("locator") or "").strip()
        if not short_id or not locator.endswith(".pdf"):
            continue
        sidecar = next((RUNS / brief / "papers").glob(Path(locator).name + ".json"), None)
        if sidecar is None:
            continue
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        pages[short_id] = tuple(str(p) for p in (data.get("printed_pages") or ()))
    return pages


def _converted_step1(brief: str) -> tuple[dict, list[dict]]:
    entries = _entries_for(brief)
    record = copy.deepcopy(recorded_marker_draft(brief))
    record["title"] = f"Converted {brief}"
    return record, entries


def _mount_synth(workspace: Path) -> tuple[str, dict, list[dict]]:
    brief = "synth-mark-brief-v1"
    module = "SYN6004AA"
    eid = f"{module}-1"
    src_root = RUNS / brief
    for folder in ("Essay-writer", "uploads"):
        shutil.copytree(src_root / folder, workspace / folder, dirs_exist_ok=True)
    record, entries = _converted_step1(brief)
    seq_dir = work_dir(eid)
    (seq_dir / "sources.json").write_text(
        json.dumps({"written": True, "entries": entries}, indent=2),
        encoding="utf-8",
    )
    opened = _opened_pages_for(brief, entries)
    research_sources = []
    for entry in entries:
        loc = str(entry.get("locator") or "")
        short_id = str(entry.get("short_id") or "")
        if loc.endswith(".pdf"):
            pdf_path = workspace / loc
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            header = (
                f"{entry.get('author', '')} ({entry.get('year', '')}) "
                f"{entry.get('title', '')}. {entry.get('doi', '')} {entry.get('url', '')}"
            ).strip()
            pdf_pages = list(opened.get(short_id) or ())
            if pdf_pages:
                pdf_pages[0] = f"{header}\n{pdf_pages[0]}"
            else:
                pdf_pages = [header or "Blank text"]
            pdf_path.write_bytes(_pdf(pdf_pages))
            sha = file_sha256(pdf_path)
        else:
            sha = ""
        item = dict(entry)
        item["id"] = entry["source_id"]
        item["origin"] = "upload"
        if sha:
            item["sha256"] = sha
        research_sources.append(item)
    state = load_state(eid)
    state["research"] = {
        "summary": {"digest": "sum-1", "sources": research_sources},
        "full": None,
    }
    save_state(eid, state)
    return eid, record, research_sources


def _make_marker_pack(record: dict, essay_id: str, sources: list[dict]) -> dict:
    return {
        "essay_id": essay_id,
        "title": record.get("title") or "Marker draft",
        "referencing": "harvard",
        "assessment": "Individual report",
        "genre": "report",
        "conclusion": "open",
        "sections": [
            {"heading": sec["heading"] or "Overview", "paragraphs": list(sec["paragraphs"])}
            for sec in record["sections"]
            if sec["paragraphs"]
        ],
        "sources": copy.deepcopy(sources),
    }


def _find_paragraph_with_marker(record: dict, short_id: str) -> tuple[str, int, str]:
    needle = f"@{short_id}"
    for sec in record["sections"]:
        for idx, para in enumerate(sec["paragraphs"], start=1):
            if needle in para:
                return sec["heading"], idx, para
    raise AssertionError(f"Marker {needle} not found")


def _extract_snippet(paragraph: str) -> str:
    return " ".join(paragraph.split()[:5])


def _setup_pack_seq(
    workspace: Path,
    *,
    sources_spec: list[dict],
    brief_text: str | None = None,
    dig_gather: dict | None = None,
) -> tuple[str, list[dict]]:
    if brief_text is not None:
        bf = essay_dir("MOD1004AA") / "brief.md"
        bf.parent.mkdir(parents=True, exist_ok=True)
        bf.write_text(brief_text, encoding="utf-8")
    seq = open_sequence()
    summary_sources = []
    for spec in sources_spec:
        loc_name = Path(spec["locator"]).name
        if spec.get("pdf_pages") is not None:
            p = workspace / spec["locator"]
            p.parent.mkdir(parents=True, exist_ok=True)
            pages = list(spec["pdf_pages"])
            quote = spec.get("quote") or "The Strait handles a large share of flows."
            header = f"{spec['author']} ({spec['year']}) {spec['title']}.\n{quote}"
            if pages:
                pages[0] = f"{header}\n{pages[0]}"
            else:
                pages = [header]
            p.write_bytes(_pdf(pages))
        else:
            body_text = spec.get(
                "file_text",
                f"{spec['author']} ({spec['year']}) {spec['title']}.\n"
                f"{spec.get('quote', 'The Strait handles a large share of flows.')}\n",
            )
            write_upload(workspace, name=loc_name, text=body_text)
        summary_sources.append(
            {
                k: v
                for k, v in spec.items()
                if k not in {"pdf_pages", "file_text", "short_id", "field_sources", "pages"}
            }
        )
    draft_res = essay_research_summary(seq, TOPIC, "preview", summary_sources)
    assert draft_res.get("ok") is True, draft_res
    confirm_res = essay_research_summary(
        seq,
        TOPIC,
        "save",
        summary_sources,
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert confirm_res.get("stored") is True, confirm_res
    entries = []
    for spec in sources_spec:
        entry = {
            "source_id": spec["id"],
            "short_id": spec["short_id"],
            "locator": spec["locator"],
            "author": spec["author"],
            "year": spec["year"],
            "title": spec["title"],
            "in_text": f"({spec['author'].split(',')[0]}, {spec['year']})",
            "reference": f"{spec['author']} ({spec['year']}) '{spec['title']}'.",
        }
        if "pages" in spec:
            entry["pages"] = spec["pages"]
        if "field_sources" in spec:
            entry["field_sources"] = spec["field_sources"]
        entries.append(entry)
    (work_dir(seq) / "sources.json").write_text(
        json.dumps({"written": True, "entries": entries}, indent=2),
        encoding="utf-8",
    )
    if dig_gather is not None:
        (work_dir(seq) / "search-results.json").write_text(
            json.dumps({"gather": dig_gather}, indent=2),
            encoding="utf-8",
        )
    from essay_writer.word.draft_record import resolve_saved_sources

    state = load_state(seq)
    research_srcs = (state.get("research") or {}).get("summary", {}).get("sources") or []
    return seq, resolve_saved_sources(seq, research_srcs)


def test_converted_step1_records_pass_marker_checks(workspace: Path) -> None:
    for brief in BRIEFS:
        record, entries = _converted_step1(brief)
        opened = _opened_pages_for(brief, entries)
        ev = prepare_draft(record, sources=entries).evaluate(
            opened_pages=opened, check_floor=False, check_cap=False
        )
        assert ev.refusals == (), brief
        check = check_record_citations(record, entries, opened_pages=opened)
        assert check["ok"] is True, (brief, check)

    eid, record, research_sources = _mount_synth(workspace)
    pack = _make_marker_pack(record, eid, research_sources)

    # Unexhausted 4,000-word brief floor is 32; 4 cited distinct sources fails source-floor.
    unexhausted = evaluate_gates(eid, pack)
    u_gates = _gate_map(unexhausted)
    assert u_gates["citations"]["passed"] is False
    assert "32" in u_gates["citations"]["reason"]
    assert u_gates["references"]["passed"] is False
    u_val = inspect_pack(eid, pack)
    assert any(b["code"] == "source-floor" for b in u_val["blockers"])

    # Exhausted gather matches the converted sources, so Gates 7, 9, and validate.py pass.
    dig_path = work_dir(eid) / "search-results.json"
    dig_data = json.loads(dig_path.read_text(encoding="utf-8"))
    dig_data["gather"] = {"exhausted": True, "count": 7}
    dig_path.write_text(json.dumps(dig_data, indent=2), encoding="utf-8")

    gates = _gate_map(evaluate_gates(eid, pack))
    assert gates["citations"]["passed"] is True, gates["citations"]
    assert gates["references"]["passed"] is True, gates["references"]
    report = inspect_pack(eid, pack)
    cite_blockers = [
        b
        for b in report["blockers"]
        if b["code"] in {"not-in-sources", "source-marker", "citation-cap", "source-floor"}
    ]
    assert cite_blockers == [], cite_blockers


def test_repository_marker_records_pass(workspace: Path) -> None:
    # Check any draft record JSON files already present in the repository.
    for path in sorted(ROOT.rglob("*.json")):
        if ".venv" in path.parts or ".git" in path.parts:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if (
            isinstance(data, dict)
            and isinstance(data.get("title"), str)
            and isinstance(data.get("sections"), list)
            and all(
                isinstance(s, dict) and isinstance(s.get("paragraphs"), list)
                for s in data["sections"]
            )
        ):
            assert check_record_citations(data, [])["ok"] is True, path

    seq, research_srcs = _setup_pack_seq(
        workspace,
        sources_spec=[
            {
                "id": "src-1",
                "short_id": "S1",
                "origin": "upload",
                "locator": "uploads/MOD1004AA/smith.pdf",
                "author": "Smith, J.",
                "year": "2020",
                "title": "Chokepoints",
                "quote": "Flows depend on a narrow strait.",
                "pdf_pages": ["1", "2", "3"],
            },
            {
                "id": "src-2",
                "short_id": "S2",
                "origin": "upload",
                "locator": "uploads/MOD1004AA/jones.pdf",
                "author": "Jones, A.",
                "year": "2021",
                "title": "Corridors",
                "quote": "Routing adjustments reduce bottlenecks.",
                "pdf_pages": ["10", "11", "12"],
            },
        ],
    )
    pack = {
        "essay_id": seq,
        "title": "Marker check",
        "referencing": "harvard",
        "assessment": "Individual report",
        "conclusion": "open",
        "sections": [
            {
                "heading": "Introduction",
                "paragraphs": ["@S1 establish that flows depend on a narrow strait."],
            },
            {
                "heading": "Supply chain context",
                "paragraphs": ["Bottlenecks shape corridor decisions [@S1, p. 2]."],
            },
            {
                "heading": "Analysis and findings",
                "paragraphs": ["Routing shifts across both ports [@S1; @S2, pp. 10-12]."],
            },
            {
                "heading": "Conclusion",
                "paragraphs": ["Both studies remain bounded by their data [@S2, p. 11]."],
            },
        ],
        "sources": research_srcs,
    }
    gates = _gate_map(evaluate_gates(seq, pack))
    assert gates["citations"]["passed"] is True, gates["citations"]
    assert gates["references"]["passed"] is True, gates["references"]
    report = inspect_pack(seq, pack)
    assert report["passed"] is True, report["blockers"]


def test_single_change_copies_fail_and_name_exact_paragraph(workspace: Path) -> None:
    eid, record, research_sources = _mount_synth(workspace)
    dig_path = work_dir(eid) / "search-results.json"
    dig_data = json.loads(dig_path.read_text(encoding="utf-8"))
    dig_data["gather"] = {"exhausted": True, "count": 7}
    dig_path.write_text(json.dumps(dig_data, indent=2), encoding="utf-8")

    # Case A: Copy with saved source S1 removed -> fails Gate 7, Gate 9, and validate.py naming paragraph.
    heading, para_no, para_text = _find_paragraph_with_marker(record, "S1")
    snippet = _extract_snippet(para_text)
    remaining_entries = [e for e in _entries_for("synth-mark-brief-v1") if e["short_id"] != "S1"]
    (work_dir(eid) / "sources.json").write_text(
        json.dumps({"written": True, "entries": remaining_entries}, indent=2),
        encoding="utf-8",
    )
    pack_removed = _make_marker_pack(
        record,
        eid,
        [s for s in research_sources if s.get("short_id") != "S1"],
    )
    removed_gates = _gate_map(evaluate_gates(eid, pack_removed))
    assert removed_gates["citations"]["passed"] is False
    assert heading in removed_gates["citations"]["reason"]
    assert f"paragraph {para_no}" in removed_gates["citations"]["reason"]
    assert snippet in removed_gates["citations"]["reason"]
    assert "@S1" in removed_gates["citations"]["reason"]
    assert removed_gates["references"]["passed"] is False
    removed_val = inspect_pack(eid, pack_removed)
    assert any(
        b["code"] == "not-in-sources" and snippet in b["reason"] and "@S1" in b["reason"]
        for b in removed_val["blockers"]
    ), removed_val["blockers"]

    # Case B: Restore S1, change one recorded S1 citation to printed p. 23 (passes), then unprinted p. 999 (fails).
    (work_dir(eid) / "sources.json").write_text(
        json.dumps({"written": True, "entries": _entries_for("synth-mark-brief-v1")}, indent=2),
        encoding="utf-8",
    )
    valid_page_record = copy.deepcopy(record)
    target_heading, target_para_no, target_para = _find_paragraph_with_marker(
        valid_page_record, "S1"
    )
    for sec in valid_page_record["sections"]:
        if sec["heading"] == target_heading and "S1" in sec["paragraphs"][target_para_no - 1]:
            old = sec["paragraphs"][target_para_no - 1]
            sec["paragraphs"][target_para_no - 1] = old.replace("[@S1]", "[@S1, p. 23]", 1).replace(
                "@S1", "[@S1, p. 23]", 1
            )
            break
    p_snippet = _extract_snippet(target_para)
    pack_p23 = _make_marker_pack(valid_page_record, eid, research_sources)
    assert _gate_map(evaluate_gates(eid, pack_p23))["citations"]["passed"] is True
    assert not any(b["code"] == "not-in-sources" for b in inspect_pack(eid, pack_p23)["blockers"])

    bad_page_record = copy.deepcopy(valid_page_record)
    for sec in bad_page_record["sections"]:
        if sec["heading"] == target_heading:
            sec["paragraphs"][target_para_no - 1] = sec["paragraphs"][target_para_no - 1].replace(
                "[@S1, p. 23]", "[@S1, p. 999]", 1
            )
            break
    pack_p999 = _make_marker_pack(bad_page_record, eid, research_sources)
    bad_gates = _gate_map(evaluate_gates(eid, pack_p999))
    assert bad_gates["citations"]["passed"] is False
    assert target_heading in bad_gates["citations"]["reason"]
    assert f"paragraph {target_para_no}" in bad_gates["citations"]["reason"]
    assert p_snippet in bad_gates["citations"]["reason"]
    assert "[@S1, p. 999]" in bad_gates["citations"]["reason"]
    assert "not printed in the opened file" in bad_gates["citations"]["reason"]
    bad_val = inspect_pack(eid, pack_p999)
    assert any(
        b["code"] == "not-in-sources"
        and p_snippet in b["reason"]
        and "[@S1, p. 999]" in b["reason"]
        and "not printed in the opened file" in b["reason"]
        for b in bad_val["blockers"]
    ), bad_val["blockers"]


def test_same_author_pdfs_look_up_pages_strictly_by_id(workspace: Path) -> None:
    seq, research_srcs = _setup_pack_seq(
        workspace,
        sources_spec=[
            {
                "id": "src-smith-early",
                "short_id": "S1",
                "origin": "upload",
                "locator": "uploads/MOD1004AA/smith-a.pdf",
                "author": "Smith, J.",
                "year": "2020",
                "title": "First corridor",
                "quote": "Port congestion rose sharply.",
                "pdf_pages": ["1", "2", "3", "4", "5"],
            },
            {
                "id": "src-smith-late",
                "short_id": "S2",
                "origin": "upload",
                "locator": "uploads/MOD1004AA/smith-b.pdf",
                "author": "Smith, J.",
                "year": "2021",
                "title": "Second corridor",
                "quote": "Diversion stabilized volume.",
                "pdf_pages": ["10", "11", "12", "13", "14", "15"],
            },
        ],
    )
    assert page_printed_for_id("S1", "12", research_srcs, seq) is False
    assert page_printed_for_id("S2", "12", research_srcs, seq) is True

    pack = {
        "essay_id": seq,
        "title": "Same author id lookup",
        "referencing": "harvard",
        "assessment": "Individual report",
        "conclusion": "open",
        "sections": [
            {"heading": "Introduction", "paragraphs": ["Port congestion rose [@S1, p. 12]."]},
            {"heading": "Supply chain context", "paragraphs": ["Routing shifted [@S2, p. 12]."]},
            {"heading": "Analysis and findings", "paragraphs": ["Volume stabilized [@S2]."]},
            {"heading": "Conclusion", "paragraphs": ["Findings remain bounded."]},
        ],
        "sources": research_srcs,
    }
    gates = _gate_map(evaluate_gates(seq, pack))
    assert gates["citations"]["passed"] is False
    assert "Port congestion rose [@S1, p. 12]" in gates["citations"]["reason"]
    assert "[@S2, p. 12]" not in gates["citations"]["reason"]


def test_page_ranges_abstracts_blank_pages_and_lookup_pages(workspace: Path) -> None:
    seq, _srcs = _setup_pack_seq(
        workspace,
        sources_spec=[
            {
                "id": "src-pdf",
                "short_id": "S1",
                "origin": "upload",
                "locator": "uploads/MOD1004AA/range.pdf",
                "author": "Smith, J.",
                "year": "2020",
                "title": "Corridor pages",
                "quote": "Narrow straits shape flows.",
                "pdf_pages": ["2", "3", "4"],
            },
            {
                "id": "src-abs",
                "short_id": "S2",
                "origin": "upload",
                "locator": "uploads/MOD1004AA/abs.md",
                "author": "Jones, A.",
                "year": "2021",
                "title": "Abstract source",
                "quote": "Chokepoints slow traffic.",
            },
            {
                "id": "src-lookup",
                "short_id": "S3",
                "origin": "upload",
                "locator": "uploads/MOD1004AA/no-folios.pdf",
                "author": "Lee, R.",
                "year": "2022",
                "title": "Unnumbered PDF",
                "quote": "Delays compound downstream.",
                "pdf_pages": ["This page prints no page number lines"],
                "pages": "30-35",
                "field_sources": {"pages": "lookup"},
            },
        ],
    )
    entries = json.loads((work_dir(seq) / "sources.json").read_text(encoding="utf-8"))["entries"]
    assert page_printed_for_id("S1", "2-4", entries, seq) is True
    assert page_printed_for_id("S1", "2-6", entries, seq) is False
    assert page_printed_for_id("S2", "2", entries, seq) is False
    assert page_printed_for_id("S3", "32", entries, seq) is True
    assert page_printed_for_id("S3", "40", entries, seq) is False

    # When page 3 is blank/unprinted, pp. 2-4 is refused while p. 2 passes.
    (workspace / "uploads" / "MOD1004AA" / "range.pdf").write_bytes(
        _pdf(["Smith, J. (2020) Corridor pages.\nNarrow straits shape flows.\n2", "   ", "4"])
    )
    assert page_printed_for_id("S1", "2-4", entries, seq) is False
    assert page_printed_for_id("S1", "2", entries, seq) is True


def test_unknown_duplicate_and_broken_markers_refused() -> None:
    sources = [
        {"short_id": "S1", "author": "Smith, J.", "year": "2020"},
        {"short_id": "S1", "author": "Jones, A.", "year": "2021"},
        {"short_id": "S2", "author": "Brown, C.", "year": "2022"},
    ]
    rec_dup = {"title": "T", "sections": [{"heading": "Intro", "paragraphs": ["Claim [@S1]."]}]}
    dup = check_record_citations(rec_dup, sources, check_floor=False, check_cap=False)
    assert dup["ok"] is False
    assert any(i["kind"] == "duplicate-source" and "[@S1]" in i["reason"] for i in dup["issues"])

    rec_unk = {"title": "T", "sections": [{"heading": "Intro", "paragraphs": ["Claim [@S9]."]}]}
    unk = check_record_citations(rec_unk, sources, check_floor=False, check_cap=False)
    assert unk["ok"] is False
    assert any(i["kind"] == "unknown-source" and "[@S9]" in i["reason"] for i in unk["issues"])

    for broken in ("[@S2", "@S2a", "[see @S2]", "[@S2, chap. 1]", "[@S2;]"):
        rec_broken = {
            "title": "T",
            "sections": [{"heading": "Intro", "paragraphs": [f"A {broken} B"]}],
        }
        res = check_record_citations(rec_broken, sources, check_floor=False, check_cap=False)
        assert res["ok"] is False
        assert any(i["kind"] == "broken" and broken in i["reason"] for i in res["issues"])


def test_source_floor_and_citation_cap_rules(workspace: Path) -> None:
    specs = [
        {
            "id": f"src-{i}",
            "short_id": f"S{i}",
            "origin": "upload",
            "locator": f"uploads/MOD1004AA/src-{i}.md",
            "author": f"Author{i}, A.",
            "year": str(2015 + i),
            "title": f"Paper {i}",
            "quote": "Chokepoint delays persist across winter sailings.",
        }
        for i in range(1, 7)
    ]
    seq, research_srcs = _setup_pack_seq(
        workspace,
        sources_spec=specs,
        brief_text="Write 1,000 words.\nUse at least 4 sources.\n",
    )

    # Below stated floor (1 distinct source cited vs floor 4): repeating @S1 stays 1 distinct source.
    filler = " ".join(["corridor traffic slows"] * 60)
    below_pack = {
        "essay_id": seq,
        "title": "Floor and cap",
        "referencing": "harvard",
        "assessment": "Individual report",
        "conclusion": "open",
        "sections": [
            {"heading": "Introduction", "paragraphs": [f"{filler} [@S1]."]},
            {"heading": "Supply chain context", "paragraphs": ["Context continues [@S1]."]},
            {"heading": "Analysis and findings", "paragraphs": ["Analysis stays concise [@S1]."]},
            {"heading": "Conclusion", "paragraphs": ["Findings remain tentative [@S1]."]},
        ],
        "sources": research_srcs,
    }
    below_gates = _gate_map(evaluate_gates(seq, below_pack))
    assert below_gates["citations"]["passed"] is False
    assert below_gates["references"]["passed"] is False
    assert "1 cited; minimum is 4" in below_gates["references"]["reason"]

    # Meets stated floor (4 distinct sources) and stated floor raises cap to 4.
    four_pack = copy.deepcopy(below_pack)
    four_pack["sections"][1]["paragraphs"] = ["Context analysis adds empirical evidence [@S2]."]
    four_pack["sections"][2]["paragraphs"] = ["Operating margins fell across ports [@S3]."]
    four_pack["sections"][3]["paragraphs"] = ["Seasonal routing shifts stay bounded [@S4]."]
    four_gates = _gate_map(evaluate_gates(seq, four_pack))
    assert four_gates["citations"]["passed"] is True, four_gates["citations"]
    assert four_gates["references"]["passed"] is True, four_gates["references"]

    # Over cap (5 distinct sources > cap 4): refused with EVERY citing paragraph named, text untouched!
    over_pack = copy.deepcopy(four_pack)
    over_pack["sections"][2]["paragraphs"].append("Secondary comparison cites [@S5].")
    over_gates = _gate_map(evaluate_gates(seq, over_pack))
    assert over_gates["citations"]["passed"] is False
    reason = over_gates["citations"]["reason"]
    for heading in ("Introduction", "Supply chain context", "Analysis and findings", "Conclusion"):
        assert heading in reason
    assert "paragraph 2" in reason

    over_draft = "\n\n".join(
        [
            f"# {sec['heading']}\n\n" + "\n\n".join(sec["paragraphs"])
            for sec in over_pack["sections"]
        ]
    )
    first_draft = finish_first_draft(seq, over_draft)
    assert first_draft["ready"] is False
    assert first_draft["text"] == over_draft
    assert first_draft["block"]["refused"] == "citation-cap"
    assert "Supply chain context" in first_draft["block"]["reason"]


def test_exact_word_band_follows_requirements_record_and_stop_editing(workspace: Path) -> None:
    src_spec = [
        {
            "id": "src-1",
            "short_id": "S1",
            "origin": "upload",
            "locator": "uploads/MOD1004AA/smith.md",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints",
            "quote": "The Strait handles flows.",
        }
    ]
    # Case 1: Brief says in-text citations do NOT count -> markers add 0 words, while historical (1922) counts!
    seq_exc, srcs_exc = _setup_pack_seq(
        workspace,
        sources_spec=src_spec,
        brief_text="Write 20 words.\nIn-text citations do not count.\n",
        dig_gather={"exhausted": True, "count": 1},
    )
    req_exc = assignment_requirements(seq_exc)
    assert req_exc["exclude_in_text_citations"] is True
    eighteen = (
        "one two three four five six seven eight nine (1922) eleven twelve "
        "thirteen fourteen fifteen sixteen seventeen eighteen"
    )
    # eighteen has 18 words; adding "nineteen twenty" makes exact 20 words!
    exact_20 = f"{eighteen} nineteen [@S1] twenty."
    pack_exc = {
        "essay_id": seq_exc,
        "title": "Excluded cites",
        "referencing": "harvard",
        "assessment": "Individual essay",
        "conclusion": "open",
        "sections": [
            {"heading": "Introduction", "paragraphs": [exact_20]},
        ],
        "sources": srcs_exc,
    }
    g_exc = _gate_map(evaluate_gates(seq_exc, pack_exc))
    assert g_exc["word-band"]["passed"] is True, g_exc["word-band"]
    v_exc = inspect_pack(seq_exc, pack_exc)
    assert v_exc["word_count"]["counted"] == 20
    assert v_exc["word_count"]["inside"] is True

    # Case 2: Brief says in-text citations count -> [@S1] = (Smith, 2020) = 2 words, [@S1, p. 12] = 4 words!
    brief_path = essay_dir("MOD1004AA") / "brief.md"
    brief_path.write_text("Write 20 words.\nIn-text citations count.\n", encoding="utf-8")
    req_inc = assignment_requirements(seq_exc)
    assert req_inc["exclude_in_text_citations"] is False
    # 16 prose words + [@S1, p. 12] ("Smith, 2020, p. 12" -> 4 words) = 20 exact words.
    # Plant a PDF printing page 12 so [@S1, p. 12] passes gate 7.
    (workspace / "uploads" / "MOD1004AA" / "smith.pdf").write_bytes(_pdf(["12"]))
    srcs_pdf = [
        dict(srcs_exc[0], locator="uploads/MOD1004AA/smith.pdf", short_id="S1"),
    ]
    entries = json.loads((work_dir(seq_exc) / "sources.json").read_text(encoding="utf-8"))[
        "entries"
    ]
    entries[0]["locator"] = "uploads/MOD1004AA/smith.pdf"
    (work_dir(seq_exc) / "sources.json").write_text(
        json.dumps({"written": True, "entries": entries}, indent=2),
        encoding="utf-8",
    )
    state = load_state(seq_exc)
    state["research"]["summary"]["sources"][0]["locator"] = "uploads/MOD1004AA/smith.pdf"
    save_state(seq_exc, state)

    sixteen = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen"
    body_inc_20 = f"{sixteen} [@S1, p. 12]."
    rec_inc = record_from_pack(
        {"title": "T", "sections": [{"heading": "Intro", "paragraphs": [body_inc_20]}]}
    )
    assert prepare_draft(rec_inc, sources=entries, exclude_citations=False).word_count == 20
    assert prepare_draft(rec_inc, sources=entries, exclude_citations=True).word_count == 16

    pack_inc = {
        "essay_id": seq_exc,
        "title": "Included cites",
        "referencing": "harvard",
        "assessment": "Individual essay",
        "conclusion": "open",
        "sections": [{"heading": "Introduction", "paragraphs": [body_inc_20]}],
        "sources": srcs_pdf,
    }
    g_inc = _gate_map(evaluate_gates(seq_exc, pack_inc))
    assert g_inc["word-band"]["passed"] is True, g_inc["word-band"]

    # finish_first_draft and apply_body_cites never edit draft text.
    sample = "Trade shifted after (Smith, 2020) and nobody changed (Nobody, 1999)."
    assert apply_body_cites(seq_exc, "5", sample)["text"] == sample
    assert finish_first_draft(seq_exc, sample)["text"] == sample
    wrapped = StripReport(sample, (), False)
    assert finish_first_draft(seq_exc, wrapped)["text"] == sample


def test_version_unchanged_from_base() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == essay_writer.__version__


def test_word_band_follows_requirements_record_across_all_gates(workspace: Path) -> None:
    """Gate 8, pack validation, document_word_band, and first-draft checks follow requirements."""
    from essay_writer.brief.brief_checks import word_rules_for
    from essay_writer.specialists.writer import (
        document_word_band,
        draft_word_count,
        first_draft_below_minimum,
    )

    src_spec = [
        {
            "id": "src-1",
            "short_id": "S1",
            "origin": "upload",
            "locator": "uploads/MOD1004AA/smith.pdf",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints",
            "quote": "The Strait handles flows.",
            "pdf_pages": ["12"],
        }
    ]
    seq, research_srcs = _setup_pack_seq(
        workspace,
        sources_spec=src_spec,
        brief_text="Write 20 words.\nIn-text citations do not count.\n",
        dig_gather={"exhausted": True, "count": 1},
    )
    scheme_path = essay_dir("MOD1004AA") / "mark-scheme.md"
    brief_path = essay_dir("MOD1004AA") / "brief.md"

    def _pack(body_text: str, word_rules: dict | None = None) -> dict:
        pack = {
            "essay_id": seq,
            "title": "Requirements rule check",
            "referencing": "harvard",
            "assessment": "Individual report",
            "conclusion": "open",
            "sections": [{"heading": "Introduction", "paragraphs": [body_text]}],
            "sources": research_srcs,
        }
        if word_rules is not None:
            pack["word_rules"] = word_rules
        return pack

    sixteen = (
        "one two three four five six seven eight nine ten eleven twelve "
        "thirteen fourteen fifteen sixteen"
    )
    twenty_with_date = (
        "one two three four five six seven eight nine (1922) eleven twelve "
        "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty"
    )
    body_16_plus_cite = f"{sixteen} [@S1, p. 12]."
    body_20_plus_cite = f"{twenty_with_date} [@S1, p. 12]."

    # Case A: Scheme states citations count (no word band); brief has band 18-22 + do not count.
    scheme_path.write_text("In-text citations count.\n", encoding="utf-8")
    assert assignment_requirements(seq)["exclude_in_text_citations"] is False
    assert document_word_band(seq)["exclude_in_text_citations"] is False
    assert word_rules_for(seq, {})["exclude_in_text_citations"] is False

    # 16 prose + [@S1, p. 12] ("Smith, 2020, p. 12" = 4 words) = 20 words -> inside 18-22.
    assert draft_word_count(seq, body_16_plus_cite) == 20
    assert first_draft_below_minimum(seq, body_16_plus_cite) is None
    assert _gate_map(evaluate_gates(seq, _pack(body_16_plus_cite)))["word-band"]["passed"] is True
    val_a_ok = inspect_pack(seq, _pack(body_16_plus_cite))
    assert val_a_ok["word_count"]["counted"] == 20
    assert val_a_ok["word_count"]["inside"] is True

    # 20 prose + [@S1, p. 12] = 24 words -> outside 18-22.
    assert draft_word_count(seq, body_20_plus_cite) == 24
    g_a_over = _gate_map(evaluate_gates(seq, _pack(body_20_plus_cite)))["word-band"]
    assert g_a_over["passed"] is False
    assert "24 counted, 18–22" in g_a_over["reason"]
    val_a_over = inspect_pack(seq, _pack(body_20_plus_cite))
    assert val_a_over["word_count"]["counted"] == 24
    assert val_a_over["word_count"]["inside"] is False

    # Pack word_rules with min/max only (no explicit exclude_in_text_citations) still follows scheme.
    g_pack_no_flag = _gate_map(
        evaluate_gates(seq, _pack(body_20_plus_cite, {"min": 18, "max": 22}))
    )["word-band"]
    assert g_pack_no_flag["passed"] is False
    assert "24 counted, 18–22" in g_pack_no_flag["reason"]

    # Case B: Scheme states citations do NOT count (no band); brief states band 18-22 + count.
    brief_path.write_text("Write 20 words.\nIn-text citations count.\n", encoding="utf-8")
    scheme_path.write_text("In-text citations do not count.\n", encoding="utf-8")
    assert assignment_requirements(seq)["exclude_in_text_citations"] is True
    assert document_word_band(seq)["exclude_in_text_citations"] is True
    assert word_rules_for(seq, {})["exclude_in_text_citations"] is True

    assert draft_word_count(seq, body_20_plus_cite) == 20
    assert _gate_map(evaluate_gates(seq, _pack(body_20_plus_cite)))["word-band"]["passed"] is True
    val_b_ok = inspect_pack(seq, _pack(body_20_plus_cite))
    assert val_b_ok["word_count"]["counted"] == 20
    assert val_b_ok["word_count"]["inside"] is True

    assert draft_word_count(seq, body_16_plus_cite) == 16
    below_b = first_draft_below_minimum(seq, body_16_plus_cite)
    assert below_b is not None and below_b["counted"] == 16
    g_b_short = _gate_map(evaluate_gates(seq, _pack(body_16_plus_cite)))["word-band"]
    assert g_b_short["passed"] is False
    assert "16 counted, 18–22" in g_b_short["reason"]
    val_b_short = inspect_pack(seq, _pack(body_16_plus_cite))
    assert val_b_short["word_count"]["counted"] == 16
    assert val_b_short["word_count"]["inside"] is False

    # Case C: Scheme states word band ONLY; brief states different band + exclude rule.
    scheme_path.write_text("Word count: 20 words.\n", encoding="utf-8")
    brief_path.write_text(
        "Word count: 50 words.\nIn-text citations do not count.\n", encoding="utf-8"
    )
    assert assignment_requirements(seq)["exclude_in_text_citations"] is True
    band_c = document_word_band(seq)
    assert (band_c["min"], band_c["max"]) == (18, 22)
    assert band_c["exclude_in_text_citations"] is True
    assert _gate_map(evaluate_gates(seq, _pack(body_20_plus_cite)))["word-band"]["passed"] is True
    val_c = inspect_pack(seq, _pack(body_20_plus_cite))
    assert (val_c["word_count"]["low"], val_c["word_count"]["high"]) == (18, 22)
    assert val_c["word_count"]["counted"] == 20
    assert val_c["word_count"]["inside"] is True

    # Case D: Inline Mark scheme block inside brief.md overrides brief body citation rule.
    scheme_path.unlink()
    brief_path.write_text(
        "Write 20 words.\nIn-text citations do not count.\n"
        "Topic: Maritime chokepoints and port bottlenecks across winter corridors.\n\n"
        "## Mark scheme\n"
        "70-100: First. In-text citations count.\n",
        encoding="utf-8",
    )
    assert assignment_requirements(seq)["exclude_in_text_citations"] is False
    assert document_word_band(seq)["exclude_in_text_citations"] is False
    assert word_rules_for(seq, {})["exclude_in_text_citations"] is False
    assert draft_word_count(seq, body_16_plus_cite) == 20
    assert _gate_map(evaluate_gates(seq, _pack(body_16_plus_cite)))["word-band"]["passed"] is True
    assert _gate_map(evaluate_gates(seq, _pack(body_20_plus_cite)))["word-band"]["passed"] is False
    val_d = inspect_pack(seq, _pack(body_20_plus_cite))
    assert val_d["word_count"]["counted"] == 24
    assert val_d["word_count"]["inside"] is False


def test_first_draft_word_count_is_exact_for_markers_without_editing(workspace: Path) -> None:
    """First-draft word counts render source markers accurately without mutating prose."""
    from essay_writer.specialists.writer import (
        draft_word_count,
        first_draft_below_minimum,
    )
    from essay_writer.stages.stage_state import _pointer_path, blank_pointer, note_path
    from essay_writer.word.word import write_first_draft_word

    seq, _srcs = _setup_pack_seq(
        workspace,
        sources_spec=[
            {
                "id": "src-1",
                "short_id": "S1",
                "origin": "upload",
                "locator": "uploads/MOD1004AA/smith.pdf",
                "author": "Smith, J.",
                "year": "2020",
                "title": "Chokepoints",
                "quote": "The Strait handles flows.",
                "pdf_pages": ["12"],
            },
            {
                "id": "src-2",
                "short_id": "S2",
                "origin": "upload",
                "locator": "uploads/MOD1004AA/alden.md",
                "author": "Alden, A. and Marlow, B.",
                "year": "2012",
                "title": "Corridors",
                "quote": "Corridors adapt slowly.",
            },
        ],
        brief_text="Write 20 words.\nIn-text citations count.\n",
        dig_gather={"exhausted": True, "count": 2},
    )
    entries_path = work_dir(seq) / "sources.json"
    entries_data = json.loads(entries_path.read_text(encoding="utf-8"))
    entries_data["entries"][1]["in_text"] = "(Alden and Marlow, 2012)"
    entries_path.write_text(json.dumps(entries_data, indent=2), encoding="utf-8")

    thirteen = "one two three four five six seven eight nine ten eleven twelve thirteen"
    fourteen = f"{thirteen} fourteen"
    twelve = "one two three four five six seven eight nine ten eleven twelve"

    # 14 prose + [@S1, p. 12] ("Smith, 2020, p. 12" = 4 words) -> 18 exact words (raw is 17).
    bracket_draft = f"{fourteen} [@S1, p. 12]."
    assert draft_word_count(seq, bracket_draft) == 18
    assert first_draft_below_minimum(seq, bracket_draft) is None
    finished_bracket = finish_first_draft(seq, bracket_draft)
    assert finished_bracket["ready"] is True
    assert finished_bracket["text"] == bracket_draft

    # Narrative multi-author @S2 ("Alden and Marlow (2012)" = 4 words) + 14 prose -> 18 exact words.
    narrative_draft = f"@S2 show {thirteen}."
    assert draft_word_count(seq, narrative_draft) == 18
    assert first_draft_below_minimum(seq, narrative_draft) is None
    finished_narrative = finish_first_draft(seq, narrative_draft)
    assert finished_narrative["ready"] is True
    assert finished_narrative["text"] == narrative_draft

    # Multi-source bracket [@S1; @S2] ("Smith, 2020; Alden and Marlow, 2012" = 6 words) + 12 -> 18.
    multi_draft = f"{twelve} [@S1; @S2]."
    assert draft_word_count(seq, multi_draft) == 18
    assert first_draft_below_minimum(seq, multi_draft) is None

    # Markdown headings are excluded like record_from_pack / Gate 8.
    headed_draft = f"# Introduction\n\n{fourteen} [@S1, p. 12]."
    assert draft_word_count(seq, headed_draft) == 18

    # When citations do not count: markers count 0, while ordinary (1922) stays counted.
    brief_path = essay_dir("MOD1004AA") / "brief.md"
    brief_path.write_text("Write 20 words.\nIn-text citations do not count.\n", encoding="utf-8")
    seventeen = f"{fourteen} fifteen sixteen seventeen"
    short_exc = f"{seventeen} [@S1, p. 12]."
    assert draft_word_count(seq, short_exc) == 17
    below_exc = first_draft_below_minimum(seq, short_exc)
    assert below_exc is not None and below_exc["counted"] == 17
    finished_short = finish_first_draft(seq, short_exc)
    assert finished_short["ready"] is False
    assert finished_short["text"] == short_exc

    eighteen_with_date = f"{fourteen} (1922) sixteen seventeen eighteen [@S1]."
    assert draft_word_count(seq, eighteen_with_date) == 18
    assert first_draft_below_minimum(seq, eighteen_with_date) is None

    # No word band: write_first_draft_word still computes exact marker word count without editing text.
    brief_path.unlink()
    note = note_path(seq, "5")
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(
        f"# Stage 5\nStatus: final\n\n## Final look\n\n{bracket_draft}\n", encoding="utf-8"
    )
    pointer = blank_pointer()
    pointer["saved"] = ["5"]
    _pointer_path(seq).write_text(json.dumps(pointer), encoding="utf-8")
    written = write_first_draft_word(seq)
    assert written["wrote"] is True, written
    assert written["counted_words"] == 18


def test_leftover_helpers_and_duplicate_citation_patterns_removed() -> None:
    from essay_writer.brief import assignment_gate
    from essay_writer.citations import citation_limits, textutil
    from essay_writer.research import papers_to_download
    from essay_writer.word import draft_record, gates, word

    for name in ("_CITATIONS_COUNT", "_CITATIONS_EXCLUDE", "_exclude_citations_from_text"):
        assert not hasattr(assignment_gate, name), name
    for name in ("_attach", "_shared_short_form", "_plan", "_SENTENCE", "fit_essay_cites"):
        assert not hasattr(papers_to_download, name), name
    for name in ("_subject_hole", "_PREP_BEFORE_NAME", "strip_withheld", "strip_token"):
        assert not hasattr(citation_limits, name), name
    assert not hasattr(textutil, "brief_file_word_rules")
    for name in (
        "_prepared_short_pool",
        "draft_refusals",
        "read_markers",
        "render_marker_text",
        "count_record_words",
    ):
        assert not hasattr(draft_record, name), name
    for name in (
        "_SpanRenderer",
        "_fallback_span_text",
        "_source_cite_name",
        "_prepare_count_sources",
        "count_rendered_sections",
        "count_rendered_body_words",
    ):
        assert not hasattr(gates, name), name
    for name in ("_prepare_render_sources", "_span_in_text", "_sync_rendered_word_count"):
        assert not hasattr(word, name), name


def test_pack_word_rules_follow_requirements_record_and_fallback_when_silent(
    workspace: Path,
) -> None:
    """Word-band gate and pack validation follow the record even when pack word_rules disagree."""
    src_spec = [
        {
            "id": "src-1",
            "short_id": "S1",
            "origin": "upload",
            "locator": "uploads/MOD1004AA/smith.pdf",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints",
            "quote": "The Strait handles flows.",
            "pdf_pages": ["12"],
        }
    ]
    seq, research_srcs = _setup_pack_seq(
        workspace,
        sources_spec=src_spec,
        brief_text="Write 20 words.\nIn-text citations do not count.\n",
        dig_gather={"exhausted": True, "count": 1},
    )
    brief_path = essay_dir("MOD1004AA") / "brief.md"

    def _pack(body_text: str, word_rules: dict | None = None) -> dict:
        pack = {
            "essay_id": seq,
            "title": "Pack rule precedence",
            "referencing": "harvard",
            "assessment": "Individual report",
            "conclusion": "open",
            "sections": [{"heading": "Introduction", "paragraphs": [body_text]}],
            "sources": research_srcs,
        }
        if word_rules is not None:
            pack["word_rules"] = word_rules
        return pack

    sixteen = (
        "one two three four five six seven eight nine ten eleven twelve "
        "thirteen fourteen fifteen sixteen"
    )
    twenty_with_date = (
        "one two three four five six seven eight nine (1922) eleven twelve "
        "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty"
    )
    ten = "one two three four five six seven eight nine ten"
    body_16_plus_cite = f"{sixteen} [@S1, p. 12]."
    body_20_plus_cite = f"{twenty_with_date} [@S1, p. 12]."
    ten_plus_cite = f"{ten} [@S1]."

    # Case 1: Brief states 20-word band (18-22) and citations do NOT count; pack disagrees on both.
    req1 = assignment_requirements(seq)
    assert req1["exclude_in_text_citations"] is True
    assert req1["word_band"]["min"] == 18
    assert req1["word_band"]["max"] == 22
    assert req1["word_band"]["exclude_in_text_citations"] is True

    pack_1_pass = _pack(
        body_20_plus_cite,
        {"min": 10, "max": 10, "exclude_in_text_citations": False},
    )
    g1_pass = _gate_map(evaluate_gates(seq, pack_1_pass))["word-band"]
    assert g1_pass["passed"] is True, g1_pass
    assert "18–22" in g1_pass["reason"]
    v1_pass = inspect_pack(seq, pack_1_pass)
    assert v1_pass["word_count"]["counted"] == 20
    assert (v1_pass["word_count"]["low"], v1_pass["word_count"]["high"]) == (18, 22)
    assert v1_pass["word_count"]["inside"] is True

    pack_1_fail = _pack(
        body_16_plus_cite,
        {"min": 10, "max": 100, "exclude_in_text_citations": False},
    )
    g1_fail = _gate_map(evaluate_gates(seq, pack_1_fail))["word-band"]
    assert g1_fail["passed"] is False
    assert "16 counted, 18–22" in g1_fail["reason"]
    v1_fail = inspect_pack(seq, pack_1_fail)
    assert v1_fail["word_count"]["counted"] == 16
    assert (v1_fail["word_count"]["low"], v1_fail["word_count"]["high"]) == (18, 22)
    assert v1_fail["word_count"]["inside"] is False

    # Case 2: Brief states 20-word band (18-22) and citations count; pack disagrees on both.
    brief_path.write_text("Write 20 words.\nIn-text citations count.\n", encoding="utf-8")
    req2 = assignment_requirements(seq)
    assert req2["exclude_in_text_citations"] is False
    assert req2["word_band"]["min"] == 18
    assert req2["word_band"]["max"] == 22
    assert req2["word_band"]["exclude_in_text_citations"] is False

    pack_2_pass = _pack(
        body_16_plus_cite,
        {"min": 10, "max": 10, "exclude_in_text_citations": True},
    )
    g2_pass = _gate_map(evaluate_gates(seq, pack_2_pass))["word-band"]
    assert g2_pass["passed"] is True, g2_pass
    assert "18–22" in g2_pass["reason"]
    v2_pass = inspect_pack(seq, pack_2_pass)
    assert v2_pass["word_count"]["counted"] == 20
    assert (v2_pass["word_count"]["low"], v2_pass["word_count"]["high"]) == (18, 22)
    assert v2_pass["word_count"]["inside"] is True

    pack_2_fail = _pack(
        body_20_plus_cite,
        {"min": 10, "max": 100, "exclude_in_text_citations": True},
    )
    g2_fail = _gate_map(evaluate_gates(seq, pack_2_fail))["word-band"]
    assert g2_fail["passed"] is False
    assert "24 counted, 18–22" in g2_fail["reason"]
    v2_fail = inspect_pack(seq, pack_2_fail)
    assert v2_fail["word_count"]["counted"] == 24
    assert (v2_fail["word_count"]["low"], v2_fail["word_count"]["high"]) == (18, 22)
    assert v2_fail["word_count"]["inside"] is False

    # Case 3: Document states citation rule only (no band); pack supplies min/max + disagreeing flag.
    brief_path.write_text("In-text citations do not count.\n", encoding="utf-8")
    req3 = assignment_requirements(seq)
    assert req3["word_band"] == {}
    assert req3["exclude_in_text_citations"] is True

    pack_3 = _pack(
        ten_plus_cite,
        {"min": 10, "max": 10, "exclude_in_text_citations": False},
    )
    g3 = _gate_map(evaluate_gates(seq, pack_3))["word-band"]
    assert g3["passed"] is True, g3
    assert "10–10" in g3["reason"]
    v3 = inspect_pack(seq, pack_3)
    assert v3["word_count"]["counted"] == 10
    assert (v3["word_count"]["low"], v3["word_count"]["high"]) == (10, 10)
    assert v3["word_count"]["inside"] is True

    # Case 4: Documents and record state no band and no citation rule -> pack rules apply.
    brief_path.write_text("Topic: Maritime chokepoints.\n", encoding="utf-8")
    for silent_step in ("silent-brief", "no-documents"):
        if silent_step == "no-documents":
            brief_path.unlink()
        req4 = assignment_requirements(seq)
        assert req4["word_band"] == {}
        assert req4["exclude_in_text_citations"] is None

        pack_4_exc = _pack(
            ten_plus_cite,
            {"min": 10, "max": 10, "exclude_in_text_citations": True},
        )
        g4_exc = _gate_map(evaluate_gates(seq, pack_4_exc))["word-band"]
        assert g4_exc["passed"] is True, (silent_step, g4_exc)
        assert "10–10" in g4_exc["reason"]
        v4_exc = inspect_pack(seq, pack_4_exc)
        assert v4_exc["word_count"]["counted"] == 10
        assert (v4_exc["word_count"]["low"], v4_exc["word_count"]["high"]) == (10, 10)
        assert v4_exc["word_count"]["inside"] is True

        pack_4_inc = _pack(
            ten_plus_cite,
            {"min": 10, "max": 10, "exclude_in_text_citations": False},
        )
        g4_inc = _gate_map(evaluate_gates(seq, pack_4_inc))["word-band"]
        assert g4_inc["passed"] is False, (silent_step, g4_inc)
        assert "12 counted, 10–10" in g4_inc["reason"]
        v4_inc = inspect_pack(seq, pack_4_inc)
        assert v4_inc["word_count"]["counted"] == 12
        assert (v4_inc["word_count"]["low"], v4_inc["word_count"]["high"]) == (10, 10)
        assert v4_inc["word_count"]["inside"] is False


def test_scheme_with_both_band_and_citation_rule_overrides_brief_and_pack(
    workspace: Path,
) -> None:
    """Scheme stating both a band and a citation rule overrides brief and pack across all doors."""
    from essay_writer.brief.brief_checks import word_rules_for
    from essay_writer.specialists.writer import (
        document_word_band,
        draft_word_count,
        first_draft_below_minimum,
    )

    src_spec = [
        {
            "id": "src-1",
            "short_id": "S1",
            "origin": "upload",
            "locator": "uploads/MOD1004AA/smith.pdf",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints",
            "quote": "The Strait handles flows.",
            "pdf_pages": ["12"],
        }
    ]
    seq, research_srcs = _setup_pack_seq(
        workspace,
        sources_spec=src_spec,
        brief_text="Write 50 words.\nIn-text citations do not count.\n",
        dig_gather={"exhausted": True, "count": 1},
    )
    brief_path = essay_dir("MOD1004AA") / "brief.md"
    scheme_path = essay_dir("MOD1004AA") / "mark-scheme.md"

    def _pack(body_text: str, word_rules: dict) -> dict:
        return {
            "essay_id": seq,
            "title": "Scheme both rules",
            "referencing": "harvard",
            "assessment": "Individual report",
            "conclusion": "open",
            "word_rules": word_rules,
            "sections": [{"heading": "Introduction", "paragraphs": [body_text]}],
            "sources": research_srcs,
        }

    sixteen = (
        "one two three four five six seven eight nine ten eleven twelve "
        "thirteen fourteen fifteen sixteen"
    )
    twenty_with_date = (
        "one two three four five six seven eight nine (1922) eleven twelve "
        "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty"
    )
    body_16_plus_cite = f"{sixteen} [@S1, p. 12]."
    body_20_plus_cite = f"{twenty_with_date} [@S1, p. 12]."

    # Subcase A: Separate mark-scheme.md states 20 words + citations count;
    # brief states 50 words + citations do not count; pack disagrees on both.
    scheme_path.write_text("Word count: 20 words.\nIn-text citations count.\n", encoding="utf-8")
    disagree_a = {"min": 45, "max": 55, "exclude_in_text_citations": True}

    req_a = assignment_requirements(seq)
    assert req_a["exclude_in_text_citations"] is False
    assert req_a["word_band"]["min"] == 18
    assert req_a["word_band"]["max"] == 22
    assert req_a["word_band"]["exclude_in_text_citations"] is False
    assert document_word_band(seq) == req_a["word_band"]
    assert word_rules_for(seq, {"word_rules": disagree_a}) == req_a["word_band"]

    assert draft_word_count(seq, body_16_plus_cite) == 20
    assert first_draft_below_minimum(seq, body_16_plus_cite) is None
    fin_a_ok = finish_first_draft(seq, body_16_plus_cite)
    assert fin_a_ok["ready"] is True
    assert fin_a_ok["text"] == body_16_plus_cite

    g_a_ok = _gate_map(evaluate_gates(seq, _pack(body_16_plus_cite, disagree_a)))["word-band"]
    assert g_a_ok["passed"] is True, g_a_ok
    assert "18–22" in g_a_ok["reason"]
    v_a_ok = inspect_pack(seq, _pack(body_16_plus_cite, disagree_a))
    assert v_a_ok["word_count"]["counted"] == 20
    assert (v_a_ok["word_count"]["low"], v_a_ok["word_count"]["high"]) == (18, 22)
    assert v_a_ok["word_count"]["inside"] is True

    assert draft_word_count(seq, body_20_plus_cite) == 24
    g_a_over = _gate_map(evaluate_gates(seq, _pack(body_20_plus_cite, disagree_a)))["word-band"]
    assert g_a_over["passed"] is False
    assert "24 counted, 18–22" in g_a_over["reason"]
    v_a_over = inspect_pack(seq, _pack(body_20_plus_cite, disagree_a))
    assert v_a_over["word_count"]["counted"] == 24
    assert (v_a_over["word_count"]["low"], v_a_over["word_count"]["high"]) == (18, 22)
    assert v_a_over["word_count"]["inside"] is False

    # Subcase B: Reverse — mark-scheme.md states 20 words + citations do NOT count;
    # brief states 50 words + citations count; pack disagrees on both.
    brief_path.write_text("Write 50 words.\nIn-text citations count.\n", encoding="utf-8")
    scheme_path.write_text(
        "Word count: 20 words.\nIn-text citations do not count.\n", encoding="utf-8"
    )
    disagree_b = {"min": 45, "max": 55, "exclude_in_text_citations": False}

    req_b = assignment_requirements(seq)
    assert req_b["exclude_in_text_citations"] is True
    assert req_b["word_band"]["min"] == 18
    assert req_b["word_band"]["max"] == 22
    assert req_b["word_band"]["exclude_in_text_citations"] is True
    assert document_word_band(seq) == req_b["word_band"]
    assert word_rules_for(seq, {"word_rules": disagree_b}) == req_b["word_band"]

    assert draft_word_count(seq, body_20_plus_cite) == 20
    assert first_draft_below_minimum(seq, body_20_plus_cite) is None
    fin_b_ok = finish_first_draft(seq, body_20_plus_cite)
    assert fin_b_ok["ready"] is True
    assert fin_b_ok["text"] == body_20_plus_cite

    g_b_ok = _gate_map(evaluate_gates(seq, _pack(body_20_plus_cite, disagree_b)))["word-band"]
    assert g_b_ok["passed"] is True, g_b_ok
    assert "18–22" in g_b_ok["reason"]
    v_b_ok = inspect_pack(seq, _pack(body_20_plus_cite, disagree_b))
    assert v_b_ok["word_count"]["counted"] == 20
    assert (v_b_ok["word_count"]["low"], v_b_ok["word_count"]["high"]) == (18, 22)
    assert v_b_ok["word_count"]["inside"] is True

    below_b = first_draft_below_minimum(seq, body_16_plus_cite)
    assert below_b is not None and below_b["counted"] == 16
    fin_b_short = finish_first_draft(seq, body_16_plus_cite)
    assert fin_b_short["ready"] is False
    assert fin_b_short["text"] == body_16_plus_cite

    g_b_short = _gate_map(evaluate_gates(seq, _pack(body_16_plus_cite, disagree_b)))["word-band"]
    assert g_b_short["passed"] is False
    assert "16 counted, 18–22" in g_b_short["reason"]
    v_b_short = inspect_pack(seq, _pack(body_16_plus_cite, disagree_b))
    assert v_b_short["word_count"]["counted"] == 16
    assert (v_b_short["word_count"]["low"], v_b_short["word_count"]["high"]) == (18, 22)
    assert v_b_short["word_count"]["inside"] is False

    # Subcase C: Inline Mark scheme block inside brief.md stating 20 words + citations count,
    # conflicting with brief body's 50 words + citations do not count, plus disagreeing pack.
    scheme_path.unlink()
    brief_path.write_text(
        "Write 50 words.\nIn-text citations do not count.\n"
        "Topic: Maritime chokepoints and port bottlenecks across winter corridors.\n\n"
        "## Mark scheme\n"
        "Word count: 20 words.\n"
        "In-text citations count.\n"
        "Criteria reward clear synthesis, evidence, and balanced reasoning across the submission.\n"
        "70-100: First.\n",
        encoding="utf-8",
    )
    req_c = assignment_requirements(seq)
    assert req_c["exclude_in_text_citations"] is False
    assert req_c["word_band"]["min"] == 18
    assert req_c["word_band"]["max"] == 22
    assert req_c["word_band"]["exclude_in_text_citations"] is False

    assert draft_word_count(seq, body_16_plus_cite) == 20
    fin_c_ok = finish_first_draft(seq, body_16_plus_cite)
    assert fin_c_ok["ready"] is True
    assert fin_c_ok["text"] == body_16_plus_cite

    g_c_ok = _gate_map(evaluate_gates(seq, _pack(body_16_plus_cite, disagree_a)))["word-band"]
    assert g_c_ok["passed"] is True, g_c_ok
    v_c_ok = inspect_pack(seq, _pack(body_16_plus_cite, disagree_a))
    assert v_c_ok["word_count"]["counted"] == 20
    assert (v_c_ok["word_count"]["low"], v_c_ok["word_count"]["high"]) == (18, 22)
    assert v_c_ok["word_count"]["inside"] is True

    g_c_over = _gate_map(evaluate_gates(seq, _pack(body_20_plus_cite, disagree_a)))["word-band"]
    assert g_c_over["passed"] is False
    assert "24 counted, 18–22" in g_c_over["reason"]
    v_c_over = inspect_pack(seq, _pack(body_20_plus_cite, disagree_a))
    assert v_c_over["word_count"]["counted"] == 24
    assert (v_c_over["word_count"]["low"], v_c_over["word_count"]["high"]) == (18, 22)
    assert v_c_over["word_count"]["inside"] is False


def test_document_band_with_silent_citation_flag_and_pack_rules(workspace: Path) -> None:
    """When documents state a band without a citation-count flag, document band stays and only boolean pack flag applies."""
    from essay_writer.brief.brief_checks import word_rules_for
    from essay_writer.specialists.writer import (
        document_word_band,
        draft_word_count,
        first_draft_below_minimum,
    )

    src_spec = [
        {
            "id": "src-1",
            "short_id": "S1",
            "origin": "upload",
            "locator": "uploads/MOD1004AA/smith.pdf",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints",
            "quote": "The Strait handles flows.",
            "pdf_pages": ["12"],
        }
    ]
    seq, research_srcs = _setup_pack_seq(
        workspace,
        sources_spec=src_spec,
        brief_text="Write 20 words.\n",
        dig_gather={"exhausted": True, "count": 1},
    )

    def _pack(body_text: str, word_rules: dict | None = None) -> dict:
        pack = {
            "essay_id": seq,
            "title": "Silent citation flag",
            "referencing": "harvard",
            "assessment": "Individual report",
            "conclusion": "open",
            "sections": [{"heading": "Introduction", "paragraphs": [body_text]}],
            "sources": research_srcs,
        }
        if word_rules is not None:
            pack["word_rules"] = word_rules
        return pack

    sixteen = (
        "one two three four five six seven eight nine ten eleven twelve "
        "thirteen fourteen fifteen sixteen"
    )
    twenty_with_date = (
        "one two three four five six seven eight nine (1922) eleven twelve "
        "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty"
    )
    body_16_plus_cite = f"{sixteen} [@S1, p. 12]."
    body_20_plus_cite = f"{twenty_with_date} [@S1, p. 12]."

    req = assignment_requirements(seq)
    assert req["exclude_in_text_citations"] is None
    assert req["word_band"]["min"] == 18
    assert req["word_band"]["max"] == 22
    assert "exclude_in_text_citations" not in req["word_band"]
    assert document_word_band(seq) == req["word_band"]

    # First-draft count defaults to including citations when no flag is stated.
    assert draft_word_count(seq, body_16_plus_cite) == 20
    assert first_draft_below_minimum(seq, body_16_plus_cite) is None

    # Pack sets exclude=True and disagrees on min/max: document band 18-22 stays, pack True applies.
    pack_exc_rules = {"min": 10, "max": 10, "exclude_in_text_citations": True}
    assert word_rules_for(seq, {"word_rules": pack_exc_rules})["exclude_in_text_citations"] is True
    g_exc_pass = _gate_map(evaluate_gates(seq, _pack(body_20_plus_cite, pack_exc_rules)))[
        "word-band"
    ]
    assert g_exc_pass["passed"] is True, g_exc_pass
    assert "18–22" in g_exc_pass["reason"]
    v_exc_pass = inspect_pack(seq, _pack(body_20_plus_cite, pack_exc_rules))
    assert v_exc_pass["word_count"]["counted"] == 20
    assert (v_exc_pass["word_count"]["low"], v_exc_pass["word_count"]["high"]) == (18, 22)
    assert v_exc_pass["word_count"]["inside"] is True
    ev_exc_pass = essay_pack_validate(seq, _pack(body_20_plus_cite, pack_exc_rules), "preview")
    assert ev_exc_pass["word_count"]["counted"] == 20
    assert ev_exc_pass["word_count"]["inside"] is True

    g_exc_fail = _gate_map(evaluate_gates(seq, _pack(body_16_plus_cite, pack_exc_rules)))[
        "word-band"
    ]
    assert g_exc_fail["passed"] is False
    assert "16 counted, 18–22" in g_exc_fail["reason"]
    v_exc_fail = inspect_pack(seq, _pack(body_16_plus_cite, pack_exc_rules))
    assert v_exc_fail["word_count"]["counted"] == 16
    assert (v_exc_fail["word_count"]["low"], v_exc_fail["word_count"]["high"]) == (18, 22)
    assert v_exc_fail["word_count"]["inside"] is False

    # Pack sets exclude=False and disagrees on min/max: document band 18-22 stays, pack False applies.
    pack_inc_rules = {"min": 10, "max": 10, "exclude_in_text_citations": False}
    assert word_rules_for(seq, {"word_rules": pack_inc_rules})["exclude_in_text_citations"] is False
    g_inc_pass = _gate_map(evaluate_gates(seq, _pack(body_16_plus_cite, pack_inc_rules)))[
        "word-band"
    ]
    assert g_inc_pass["passed"] is True, g_inc_pass
    assert "18–22" in g_inc_pass["reason"]
    v_inc_pass = inspect_pack(seq, _pack(body_16_plus_cite, pack_inc_rules))
    assert v_inc_pass["word_count"]["counted"] == 20
    assert (v_inc_pass["word_count"]["low"], v_inc_pass["word_count"]["high"]) == (18, 22)
    assert v_inc_pass["word_count"]["inside"] is True

    g_inc_fail = _gate_map(evaluate_gates(seq, _pack(body_20_plus_cite, pack_inc_rules)))[
        "word-band"
    ]
    assert g_inc_fail["passed"] is False
    assert "24 counted, 18–22" in g_inc_fail["reason"]
    v_inc_fail = inspect_pack(seq, _pack(body_20_plus_cite, pack_inc_rules))
    assert v_inc_fail["word_count"]["counted"] == 24
    assert (v_inc_fail["word_count"]["low"], v_inc_fail["word_count"]["high"]) == (18, 22)
    assert v_inc_fail["word_count"]["inside"] is False

    # Pack omits flag OR sends non-bool ("false"): neither applies; document band stays and citations count.
    for silent_rules in (
        {"min": 10, "max": 10},
        {"min": 10, "max": 10, "exclude_in_text_citations": "false"},
    ):
        resolved = word_rules_for(seq, {"word_rules": silent_rules})
        assert not resolved.get("exclude_in_text_citations"), (silent_rules, resolved)
        g_def_pass = _gate_map(evaluate_gates(seq, _pack(body_16_plus_cite, silent_rules)))[
            "word-band"
        ]
        assert g_def_pass["passed"] is True, (silent_rules, g_def_pass)
        assert "18–22" in g_def_pass["reason"]
        v_def_pass = inspect_pack(seq, _pack(body_16_plus_cite, silent_rules))
        assert v_def_pass["word_count"]["counted"] == 20, silent_rules
        assert (v_def_pass["word_count"]["low"], v_def_pass["word_count"]["high"]) == (18, 22)
        assert v_def_pass["word_count"]["inside"] is True

        g_def_fail = _gate_map(evaluate_gates(seq, _pack(body_20_plus_cite, silent_rules)))[
            "word-band"
        ]
        assert g_def_fail["passed"] is False, (silent_rules, g_def_fail)
        assert "24 counted, 18–22" in g_def_fail["reason"]
        v_def_fail = inspect_pack(seq, _pack(body_20_plus_cite, silent_rules))
        assert v_def_fail["word_count"]["counted"] == 24, silent_rules
        assert v_def_fail["word_count"]["inside"] is False


def test_pack_validate_refuses_ungathered_hard_author_year_without_citation_list(
    workspace: Path,
) -> None:
    """Prose author-year text is ignored without a citation list, while ungathered markers still refuse."""
    write_upload(workspace)
    seq = open_sequence()
    src = {
        "id": "src-1",
        "short_id": "S1",
        "origin": "upload",
        "locator": "uploads/MOD1004AA/smith.md",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Chokepoints and crude",
        "quote": "The Strait handles a large share of flows.",
    }
    draft_res = essay_research_summary(seq, TOPIC, "preview", [src])
    assert draft_res.get("ok") is True, draft_res
    confirm_res = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [src],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert confirm_res.get("stored") is True, confirm_res

    def _pack(body_text: str) -> dict:
        return {
            "essay_id": seq,
            "title": "Chokepoints",
            "referencing": "harvard",
            "assessment": "Individual report",
            "conclusion": "open",
            "sections": [{"heading": "Introduction", "paragraphs": [body_text]}],
            "sources": [src],
        }

    # Prose author-year spans are not treated as citations by inspect_pack or essay_pack_validate.
    for body_text in (
        "The Strait handles a large share of flows (Patel, 2019).",
        "Patel et al. (2019) report steady flows through the strait.",
        "Dr Patel (2019) describes steady flows through the strait.",
    ):
        inspected = inspect_pack(seq, _pack(body_text))
        assert inspected["passed"] is True, (body_text, inspected)
        assert not [b for b in inspected["blockers"] if b["code"] == "not-in-sources"]

        validated = essay_pack_validate(seq, _pack(body_text), "preview")
        assert validated["ok"] is True, (body_text, validated)
        assert validated["passed"] is True, (body_text, validated)

    # An ungathered marker is still refused, and a gathered marker passes without unused-source.
    bad_marker = inspect_pack(seq, _pack("The Strait handles a large share of flows [@S99]."))
    assert bad_marker["passed"] is False, bad_marker
    assert any(b["code"] == "not-in-sources" for b in bad_marker["blockers"])
    bad_validated = essay_pack_validate(
        seq, _pack("The Strait handles a large share of flows [@S99]."), "preview"
    )
    assert bad_validated["ok"] is False
    assert bad_validated["refused"] == "not-in-sources"

    mixed_marker = (
        "The Strait handles a large share of flows [@S1]. Patel (2019) notes one corridor."
    )
    inspected_mixed = inspect_pack(seq, _pack(mixed_marker))
    assert inspected_mixed["passed"] is True, inspected_mixed
    assert not any(n["code"] == "unused-source" for n in inspected_mixed["notes"]), inspected_mixed[
        "notes"
    ]
    refused_mixed = essay_pack_validate(seq, _pack(mixed_marker), "preview")
    assert refused_mixed["ok"] is False, refused_mixed
    assert refused_mixed["refused"] == "author-year"

    clean_marker = "The Strait handles a large share of flows [@S1]."
    validated_ok = essay_pack_validate(seq, _pack(clean_marker), "preview")
    assert validated_ok["ok"] is True, validated_ok
    assert validated_ok["passed"] is True, validated_ok
