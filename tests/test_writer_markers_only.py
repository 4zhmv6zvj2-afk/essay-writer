"""Live writing path: source markers only, named-id saved sources, sources.json, no model reference lines.

Every test that uses a brief runs on both repository briefs (okavango-brief-v1
and synth-mark-brief-v1) using files already in the repository or produced by
the tool from those briefs. No API keys are used and no student name is stored.
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import time
from pathlib import Path

import pytest
from helpers import recorded_marker_draft

from essay_writer import __version__
from essay_writer.citations import writer_markers
from essay_writer.citations.writer_markers import check_writer_pack, check_writer_text
from essay_writer.research.min_sources import saved_research_works
from essay_writer.research.saved_sources import all_gathered, receive_sources, saved_source_id
from essay_writer.server import INSTRUCTIONS, seat_reading
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import stage_settings
from essay_writer.stages.stage_notes import note_look
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import load_pointer
from essay_writer.tools import DOORS
from essay_writer.word.essay_draft import ship_4b
from essay_writer.word.revise import essay_revise
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word
from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.state import load_state, save_state

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
RUNS = FIXTURES / "runs"
CASES = FIXTURES / "citation-cases"
BRIEFS = ("okavango-brief-v1", "synth-mark-brief-v1")
_BRIEF_STRINGS = ("Okavango", "Aral", "Colorado", "PHIL5001HK", "SYN6004AA")
_KEYS = (
    "CONSENSUS_API_KEY",
    "OPENALEX_API_KEY",
    "XAI_API_KEY",
    "ESSAY_WRITER_UNPAYWALL_EMAIL",
)


def _load_tool(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


citation_report = _load_tool("citation_report")
record_run = _load_tool("record_run")


def _module(brief: str) -> str:
    root = RUNS / brief / "Essay-writer"
    names = sorted(
        path.name for path in root.iterdir() if path.is_dir() and (path / "brief.md").is_file()
    )
    assert len(names) == 1
    return names[0]


def _recorded_list_path(brief: str) -> Path:
    return RUNS / brief / "Essay-writer" / _module(brief) / "versions" / "1" / "citation-list.json"


def _recorded_entries(brief: str) -> list[dict]:
    data = json.loads(_recorded_list_path(brief).read_text(encoding="utf-8"))
    return [dict(item) for item in data["entries"]]


def _recorded_sources_input(seq: str, entries: list[dict]) -> list[dict]:
    gathered = [item for item in all_gathered(seq) if isinstance(item, dict)]
    if gathered:
        return gathered
    return [
        {
            "id": entry.get("source_id") or "",
            "locator": entry.get("locator") or "",
            "author": entry.get("author") or "",
            "year": entry.get("year") or "",
            "title": entry.get("title") or "",
            "doi": entry.get("doi") or "",
        }
        for entry in entries
    ]


def _pdf(pages: list[str]) -> bytes:
    objects: dict[int, bytes] = {}
    kids: list[str] = []
    next_id = 3
    for text in pages:
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode()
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


def _mount_run(workspace: Path, brief: str, *, with_sources_json: bool = True) -> str:
    source = RUNS / brief
    for name in ("Essay-writer", "uploads"):
        folder = source / name
        if folder.is_dir():
            shutil.copytree(folder, workspace / name, dirs_exist_ok=True)
    seq = f"{_module(brief)}-1"
    old_file = work_dir(seq) / "citation-list.json"
    if with_sources_json and old_file.is_file():
        old_file.rename(work_dir(seq) / "sources.json")
    return seq


def _ensure_notes_and_stage5_ready(workspace: Path, brief: str, seq: str) -> list[dict]:
    """Ensure saved sources have their notes on disk and the pointer sits at stage 5."""
    entries = _recorded_entries(brief)
    notes: dict[str, str] = {}
    for entry in entries:
        note_rel = str(entry.get("note") or "").strip()
        if not note_rel:
            continue
        note_path = workspace / note_rel
        if not note_path.is_file():
            note_path.parent.mkdir(parents=True, exist_ok=True)
            title = str(entry.get("title") or entry.get("source_id") or "Source")
            note_path.write_text(f"# {title}\n\nFit. Evidence on {title}.\n", encoding="utf-8")
        notes[str(entry.get("source_id") or "")] = note_rel
    sources = _recorded_sources_input(seq, entries)
    receive_sources(seq, sources, notes)
    pointer = load_pointer(seq)
    pointer["current"] = "5"
    pointer["saved"] = ["1", "2", "3", "annotated-bibliography", "critical-review"]
    pointer["waiting_stage"] = None
    pointer["waiting_digest"] = None
    pointer["closed"] = False
    pointer_path = work_dir(seq) / "tracking" / "stage.json"
    pointer_path.parent.mkdir(parents=True, exist_ok=True)
    pointer_path.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")
    return entries


def _recorded_draft_body_and_refs(brief: str) -> tuple[str, list[str]]:
    path = RUNS / brief / "Essay-writer" / _module(brief) / "versions" / "1" / "tracking" / "5.md"
    raw = path.read_text(encoding="utf-8")
    look = raw.split("## Final look\n\n", 1)[1]
    if "\nReferences\n" in look:
        body, ref_block = look.split("\nReferences\n", 1)
        refs = [line.strip() for line in ref_block.splitlines() if line.strip()]
    else:
        body, refs = look, []
    return body.strip(), refs


def _recorded_author_year_prose(brief: str) -> str:
    """Real recorded author-year prose from this brief's recording."""
    if brief == "synth-mark-brief-v1":
        body, _refs = _recorded_draft_body_and_refs(brief)
        return body
    state_path = RUNS / brief / "Essay-writer" / _module(brief) / "versions" / "1" / "state.json"
    approved = json.loads(state_path.read_text(encoding="utf-8"))["approved_look"]
    return approved.split("\nReferences\n", 1)[0].strip()


def _marker_draft_from_recorded(brief: str) -> str:
    """Recorded stage 5 draft in marker form, with a date in brackets."""
    entries = _recorded_entries(brief)
    if brief == "okavango-brief-v1":
        text, _refs = _recorded_draft_body_and_refs(brief)
    else:
        record = recorded_marker_draft(brief)
        sections = list(record["sections"])  # type: ignore[arg-type]
        paragraphs: list[str] = []
        for section in sections:
            if section["heading"]:
                paragraphs.append(f"## {section['heading']}")
            paragraphs.extend(section["paragraphs"])
        text = "\n\n".join(paragraphs)
    # Exercise all defined marker forms plus a normal bracketed date.
    first_id = entries[0]["short_id"]
    second_id = entries[1]["short_id"]
    text = (
        f"{text}\n\n"
        f"@{first_id} provides evidence for this point, supported by [ @{first_id}; @{second_id} ] ".replace(
            "[ @", "[@"
        ).replace(" ]", "]")
        + f"and [@{first_id}, p. 2], while the historical record (1922) gives context."
    )
    return text


def _place_name_case(brief: str) -> tuple[str, str]:
    raw = (CASES / brief / "place-name-change.txt").read_text(encoding="utf-8")
    values = dict(line.split(": ", 1) for line in raw.splitlines() if ": " in line)
    return values["name"], values["new"]


def _base_pack(seq: str, brief: str, body: str) -> dict:
    entries = _recorded_entries(brief)
    state = load_state(seq)
    research = state.get("research") or {}
    confirmed = (research.get("full") or research.get("summary") or {}).get("sources") or []
    if not confirmed:
        # Ensure confirmed research exists in state using the recorded brief's own upload.
        uploads = sorted((work_dir(seq).parents[3] / "uploads" / _module(brief)).glob("*.md"))
        assert uploads
        locator = f"uploads/{_module(brief)}/{uploads[0].name}"
        text = uploads[0].read_text(encoding="utf-8").strip()
        quote = next(line.strip() for line in text.splitlines() if len(line.strip()) > 20)
        from essay_writer.workspace.fingerprint import file_sha256

        confirmed = [
            {
                "id": entries[0]["source_id"],
                "origin": "upload",
                "locator": locator,
                "sha256": file_sha256(uploads[0]),
                "author": entries[0]["author"] or "Author",
                "year": entries[0]["year"] or "2020",
                "title": entries[0]["title"],
                "quote": quote,
            }
        ]
        state["research"] = {"summary": {"sources": confirmed, "digest": "d1"}, "full": None}
        save_state(seq, state)
    return {
        "essay_id": seq,
        "title": "Recorded brief draft",
        "assessment": "Individual essay",
        "referencing": "harvard",
        "conclusion": "open",
        "sections": [
            {
                "heading": "Discussion",
                "body": f"Format: essay.\nQuestion: {brief}\n\n{body}",
            }
        ],
        "sources": [
            {
                "id": confirmed[0]["id"],
                "origin": confirmed[0].get("origin", "upload"),
                "locator": confirmed[0]["locator"],
                "author": confirmed[0].get("author") or "Author",
                "year": confirmed[0].get("year") or "2020",
                "title": confirmed[0].get("title") or entries[0]["title"],
                "quote": confirmed[0].get("quote") or "",
            }
        ],
    }


@pytest.mark.parametrize("brief", BRIEFS)
def test_saved_source_file_is_sources_json_keeping_every_field(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, brief: str
) -> None:
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)
    seq = _mount_run(workspace, brief, with_sources_json=False)
    old_path = work_dir(seq) / "citation-list.json"
    committed = _recorded_list_path(brief).read_text(encoding="utf-8")
    committed_data = json.loads(committed)
    old_path.unlink()

    sources = _recorded_sources_input(seq, committed_data["entries"])
    notes = {
        str(entry["source_id"]): str(entry.get("note") or "") for entry in committed_data["entries"]
    }
    receive_sources(seq, sources, notes)

    new_path = work_dir(seq) / "sources.json"
    assert new_path.is_file()
    assert not old_path.is_file()
    saved = json.loads(new_path.read_text(encoding="utf-8"))
    assert saved["written"] is True
    assert saved["short_ids_issued"] == committed_data["short_ids_issued"]
    assert len(saved["entries"]) == len(committed_data["entries"])
    for expected, actual in zip(committed_data["entries"], saved["entries"], strict=True):
        assert set(actual.keys()) >= set(expected.keys())
        for key in ("source_id", "short_id", "locator", "title", "doi", "authors"):
            assert actual[key] == expected[key]
    first_locator = saved["entries"][0]["locator"]
    assert saved_source_id(seq, first_locator) == saved["entries"][0]["source_id"]
    assert saved_research_works(seq) is True


@pytest.mark.parametrize("brief", BRIEFS)
def test_writer_sees_saved_sources_in_named_id_form(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, brief: str
) -> None:
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)
    seq = _mount_run(workspace, brief)
    entries = _ensure_notes_and_stage5_ready(workspace, brief, seq)
    # Plant one real opened PDF for entry 0 using printed pages from that brief's sidecar.
    first_locator = str(entries[0]["locator"])
    sidecar_path = RUNS / brief / "papers" / (Path(first_locator).name + ".json")
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    printed = sidecar["printed_pages"][:2] or ["12"]
    pdf_path = workspace / first_locator
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(_pdf([f"{entries[0]['title']}\n{page}\n" for page in printed]))

    from essay_writer.research.saved_sources import writer_sources_lines

    lines = writer_sources_lines(seq)
    assert len(lines) == len(entries)
    for entry, line in zip(entries, lines, strict=True):
        parts = line.split(" · ")
        assert len(parts) == 5, line
        assert parts[0] == entry["short_id"]
        assert parts[1]
        assert re.fullmatch(r"(?:\d+ authors?|1 organisation)", parts[2]), parts[2]
        assert parts[3]
        assert parts[4]
    # Entry 0 has real printed pages from the opened PDF.
    first_pages_part = lines[0].split(" · ")[4]
    assert printed[0] in first_pages_part
    assert "no printed pages" not in first_pages_part
    # Entry 1 has no PDF on disk so printed pages stay truthful (never invented).
    assert lines[1].split(" · ")[4] == "no printed pages"

    if brief == "synth-mark-brief-v1":
        # S2 has 3 authors and a real Fit line in its recorded review markdown.
        s2_parts = lines[1].split(" · ")
        assert s2_parts[0] == "S2"
        assert s2_parts[1] == "Siems, Seuring and Schilling (2022)"
        assert s2_parts[2] == "3 authors"
        assert "Drivers section" in s2_parts[3]
    else:
        # okavango-brief-v1 entries have no stored authors; never invent one.
        s1_parts = lines[0].split(" · ")
        assert s1_parts[0] == "S1"
        assert s1_parts[2] == "0 authors"

    # Check every live delivery surface returns these exact lines.
    originals = essay_originals(seq, action="list")
    assert originals.get("saved_sources") == lines

    build = stage_launch("5", essay_id=seq)
    assert build.get("saved_sources") == lines
    assert lines[0] in " ".join(build["command"])

    delivered = ship_4b(seq, _recorded_sources_input(seq, entries), None)
    assert delivered["citation_list"].get("writer_sources") == lines


@pytest.mark.parametrize("brief", BRIEFS)
def test_live_writing_doors_accept_marker_only_draft_and_keep_dates(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, brief: str
) -> None:
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)
    seq = _mount_run(workspace, brief)
    entries = _ensure_notes_and_stage5_ready(workspace, brief, seq)
    marker_draft = _marker_draft_from_recorded(brief)

    saved = essay_stage(seq, "5", "preview", marker_draft)
    assert saved.get("ok") is True, saved
    assert saved.get("stored") is True, saved
    assert saved.get("saved_sources")

    stored_look = note_look(seq, "5") or ""
    assert (
        f"[@{entries[0]['short_id']}]" in stored_look or f"@{entries[0]['short_id']}" in stored_look
    )
    assert f"[@{entries[0]['short_id']}, p. 2]" in stored_look
    assert f"[@{entries[0]['short_id']}; @{entries[1]['short_id']}]" in stored_look
    assert "(1922)" in stored_look
    # Tool must not inject author-year citations into a marker-only draft.
    assert "(Saeed and Kersten, 2019)" not in stored_look

    # Run the existing citation report on the saved stage 5 file.
    note_path = work_dir(seq) / "tracking" / "5.md"
    report = citation_report.render(note_path)
    assert "opened\tyes" in report
    assert "sighting\t(1922)" in report
    assert "sightings\tnone" not in report

    # Every marker in the saved look resolves to sources.json.
    known_ids = {entry["short_id"] for entry in entries}
    found_ids = set(re.findall(r"@(S\d+)\b", stored_look))
    assert found_ids
    assert found_ids <= known_ids

    # Pack validate accepts a marker-only pack with no reference lines.
    pack = _base_pack(
        seq,
        brief,
        f"@{entries[0]['short_id']} supports this point [@{entries[0]['short_id']}, p. 2] "
        f"alongside [@{entries[0]['short_id']}; @{entries[1]['short_id']}] since (1922).",
    )
    checked = essay_pack_validate(seq, pack, "preview")
    assert checked.get("refused") not in {"author-year", "references-from-model", "source-marker"}
    assert checked.get("saved_sources")


@pytest.mark.parametrize("brief", BRIEFS)
def test_live_writing_doors_refuse_author_year_text_and_bad_markers(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, brief: str
) -> None:
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)
    seq = _mount_run(workspace, brief)
    entries = _ensure_notes_and_stage5_ready(workspace, brief, seq)
    author_year_prose = _recorded_author_year_prose(brief)

    # Full author-year prose from the real recording must fail stage 5 and not fall back.
    refused_stage5 = essay_stage(seq, "5", "preview", author_year_prose)
    assert refused_stage5.get("ok") is False, refused_stage5
    assert refused_stage5.get("stored") is False
    assert refused_stage5.get("saved_sources")

    # Partial use: marker draft with one typed author-year citation must still fail.
    marker_draft = _marker_draft_from_recorded(brief)
    mixed = marker_draft + "\n\nA further point rests on (Mosepele, Moyle and Merron, 2009, p. 12)."
    refused_mixed = essay_stage(seq, "5", "preview", mixed)
    assert refused_mixed.get("ok") is False, refused_mixed
    assert refused_mixed.get("stored") is False

    # Narrative author-year must fail too.
    narrative = marker_draft + "\n\nMosepele, Moyle and Merron (2009) state this claim."
    refused_narr = essay_stage(seq, "5", "preview", narrative)
    assert refused_narr.get("ok") is False, refused_narr

    # Unknown short id and broken marker must fail.
    unknown = marker_draft + "\n\nThis claim cites [@S999]."
    refused_unknown = essay_stage(seq, "5", "preview", unknown)
    assert refused_unknown.get("ok") is False, refused_unknown

    broken = marker_draft + "\n\nThis claim cites [@S1, p. 1-2]."
    refused_broken = essay_stage(seq, "5", "preview", broken)
    assert refused_broken.get("ok") is False, refused_broken

    # Pack validate and pack render_word refuse author-year text in section bodies.
    pack = _base_pack(
        seq,
        brief,
        "Flows declined sharply (Mosepele, Moyle and Merron, 2009, p. 12).",
    )
    bad_val = essay_pack_validate(seq, pack, "preview")
    assert bad_val.get("ok") is False, bad_val
    bad_word = essay_pack_render_word(seq, pack, "preview")
    assert bad_word.get("ok") is False, bad_word

    # Revise refuses author-year text in a proposed pack.
    bad_rev = essay_revise(seq, "Keep the argument.", "preview", pack=pack)
    assert bad_rev.get("ok") is False, bad_rev

    # Stages 7 (edited) and 8 refuse author-year text as well.
    pointer = load_pointer(seq)
    pointer["current"] = "8"
    pointer["saved"] = ["1", "2", "3", "annotated-bibliography", "critical-review", "5", "6", "7"]
    pointer_path = work_dir(seq) / "tracking" / "stage.json"
    pointer_path.parent.mkdir(parents=True, exist_ok=True)
    pointer_path.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")
    bad_stage8 = essay_stage(seq, "8", "preview", mixed)
    assert bad_stage8.get("ok") is False, bad_stage8
    assert entries


@pytest.mark.parametrize("brief", BRIEFS)
def test_live_writing_doors_never_accept_a_reference_line_from_the_model(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, brief: str
) -> None:
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)
    seq = _mount_run(workspace, brief)
    entries = _ensure_notes_and_stage5_ready(workspace, brief, seq)
    marker_draft = _marker_draft_from_recorded(brief)
    _body, recorded_refs = _recorded_draft_body_and_refs(brief)
    assert recorded_refs
    sample_ref = recorded_refs[0]

    # Stage 5 refuses a References block or a standalone Harvard reference line.
    with_refs_block = f"{marker_draft}\n\nReferences\n\n{sample_ref}\n"
    refused_block = essay_stage(seq, "5", "preview", with_refs_block)
    assert refused_block.get("ok") is False, refused_block
    assert refused_block.get("stored") is False

    with_ref_line = f"{marker_draft}\n\n{sample_ref}\n"
    refused_line = essay_stage(seq, "5", "preview", with_ref_line)
    assert refused_line.get("ok") is False, refused_line
    assert refused_line.get("stored") is False

    # Pack validate refuses references_markdown, references field, or a References section.
    clean_body = f"@{entries[0]['short_id']} supports this point [@{entries[0]['short_id']}]."
    for mutated in (
        {**_base_pack(seq, brief, clean_body), "references_markdown": sample_ref},
        {**_base_pack(seq, brief, clean_body), "references": [sample_ref]},
        {
            **_base_pack(seq, brief, clean_body),
            "sections": [
                {"heading": "Discussion", "body": clean_body},
                {"heading": "References", "body": sample_ref},
            ],
        },
    ):
        val = essay_pack_validate(seq, mutated, "preview")
        assert val.get("ok") is False, val
        word = essay_pack_render_word(seq, mutated, "preview")
        assert word.get("ok") is False, word
        rev = essay_revise(seq, "Tighten the paragraph.", "preview", pack=mutated)
        assert rev.get("ok") is False, rev

    # Revise also refuses a reference line inside message.
    rev_msg = essay_revise(seq, f"References\n{sample_ref}", "preview")
    assert rev_msg.get("ok") is False, rev_msg


@pytest.mark.parametrize("brief", BRIEFS)
def test_unusual_valid_dates_and_place_names_never_block(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, brief: str
) -> None:
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)
    seq = _mount_run(workspace, brief)
    _ensure_notes_and_stage5_ready(workspace, brief, seq)
    marker_draft = _marker_draft_from_recorded(brief)
    _name, place_sentence = _place_name_case(brief)
    dated = (
        f"{marker_draft}\n\n"
        f"{place_sentence} The agreement (1922) and later review (April 2023) "
        "covered the period (2000-2020) and measures (in 1922)."
    )
    saved = essay_stage(seq, "5", "preview", dated)
    assert saved.get("ok") is True, saved
    assert saved.get("stored") is True, saved


def test_writer_instructions_and_tool_descriptions_ask_for_markers_only() -> None:
    stage5_rules = stage_settings("5")["rules"]
    assert "[@S3]" in stage5_rules
    assert "[@S3, p. 12]" in stage5_rules
    assert "[@S3; @S7]" in stage5_rules
    assert "@S3" in stage5_rules
    assert "sources.json" in stage5_rules
    assert "do not type author-year" in stage5_rules.casefold()
    assert "reference list" in stage5_rules.casefold()
    assert "Use the short citation and the full reference line" not in stage5_rules

    write_seat = seat_reading("write")
    assert "[@S3]" in write_seat
    assert "(Khan, 2021)" not in write_seat
    assert "(Li, 2019, p. 32)" not in write_seat

    doors_by_name = {door["tool"]: door["description"] for door in DOORS}
    for tool_name in (
        "essay_stage",
        "essay_draft_validate",
        "essay_draft_render_word",
        "essay_revise",
    ):
        desc = doors_by_name[tool_name].casefold()
        assert "marker" in desc, tool_name
        assert "reference" in desc, tool_name

    assert "[@S3]" in INSTRUCTIONS
    assert f'version = "{__version__}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")

    # Scan src/ for any strings from either repository brief.
    src_root = ROOT / "src" / "essay_writer"
    for path in sorted(src_root.rglob("*.py")):
        content = path.read_text(encoding="utf-8")
        for forbidden in _BRIEF_STRINGS:
            assert forbidden not in content, f"{forbidden} found in {path}"


@pytest.mark.parametrize("brief", BRIEFS)
def test_record_run_stage5_command_carries_marker_instructions(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, brief: str
) -> None:
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)
    seq = _mount_run(workspace, brief)
    _ensure_notes_and_stage5_ready(workspace, brief, seq)
    argv = record_run.recorded_stage_argv(
        "5",
        ["--no-memory"],
        version_line="grok 2.0.9 (test) [unified]",
    )
    joined = " ".join(argv)
    assert "[@S3]" in joined
    assert "sources.json" in joined


@pytest.mark.parametrize("brief", BRIEFS)
def test_live_writing_doors_refuse_missed_reference_and_initialed_author_year_cases(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, brief: str
) -> None:
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)
    seq = _mount_run(workspace, brief)
    entries = _ensure_notes_and_stage5_ready(workspace, brief, seq)
    marker_draft = _marker_draft_from_recorded(brief)
    clean_body = f"@{entries[0]['short_id']} supports this point [@{entries[0]['short_id']}]."

    cases = (
        ("Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey.", "references-from-model"),
        (
            "World Health Organization (2019) Global water report. Geneva: World Health Organization.",
            "references-from-model",
        ),
        (
            "1. Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey.",
            "references-from-model",
        ),
        ("Ngugi, T. (2014) argues that the route stayed open.", "author-year"),
        ("Ngugi (2014) argues that the route stayed open.", "author-year"),
        (
            "The route stayed open (Mosepele, Moyle and Merron, 2009).",
            "author-year",
        ),
    )

    for snippet, expected_code in cases:
        stage5_reply = essay_stage(seq, "5", "preview", f"{marker_draft}\n\n{snippet}")
        assert stage5_reply.get("ok") is False, (snippet, stage5_reply)
        assert stage5_reply.get("stored") is False, (snippet, stage5_reply)
        assert stage5_reply.get("advanced") is False, (snippet, stage5_reply)
        assert stage5_reply.get("refused") == expected_code, (snippet, stage5_reply)
        assert stage5_reply.get("saved_sources"), (snippet, stage5_reply)
        assert load_pointer(seq).get("current") == "5"

        pack = _base_pack(seq, brief, f"{clean_body}\n\n{snippet}")
        val_reply = essay_pack_validate(seq, pack, "preview")
        assert val_reply.get("ok") is False, (snippet, val_reply)
        assert val_reply.get("refused") == expected_code, (snippet, val_reply)

        word_reply = essay_pack_render_word(seq, pack, "preview")
        assert word_reply.get("ok") is False, (snippet, word_reply)
        assert word_reply.get("refused") == expected_code, (snippet, word_reply)

        rev_pack = essay_revise(seq, "Keep the argument.", "preview", pack=pack)
        assert rev_pack.get("ok") is False, (snippet, rev_pack)
        assert rev_pack.get("refused") == expected_code, (snippet, rev_pack)

        rev_msg = essay_revise(seq, snippet, "preview")
        assert rev_msg.get("ok") is False, (snippet, rev_msg)
        assert rev_msg.get("refused") == expected_code, (snippet, rev_msg)

    # Stage 8 must also refuse the same snippets.
    pointer = load_pointer(seq)
    pointer["current"] = "8"
    pointer["saved"] = ["1", "2", "3", "annotated-bibliography", "critical-review", "5", "6", "7"]
    pointer_path = work_dir(seq) / "tracking" / "stage.json"
    pointer_path.parent.mkdir(parents=True, exist_ok=True)
    pointer_path.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")
    for snippet, expected_code in cases[:4]:
        stage8_reply = essay_stage(seq, "8", "preview", f"{marker_draft}\n\n{snippet}")
        assert stage8_reply.get("ok") is False, (snippet, stage8_reply)
        assert stage8_reply.get("refused") == expected_code, (snippet, stage8_reply)


@pytest.mark.parametrize("brief", BRIEFS)
def test_live_stage5_refuses_reachable_shapes_and_stores_valid_numbered_prose(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, brief: str
) -> None:
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)
    seq = _mount_run(workspace, brief)
    entries = _ensure_notes_and_stage5_ready(workspace, brief, seq)
    marker_draft = _marker_draft_from_recorded(brief)

    for snippet, expected_code in (
        (
            "2. **World Health Organization** (2019). *Global water report*. Geneva: World Health Organization.",
            "references-from-model",
        ),
        (
            "- Department for Environment, Food and Rural Affairs (2020) Water strategy. London: DEFRA.",
            "references-from-model",
        ),
        ("Ngugi, T.W. (2014, p. 12) argues that the route stayed open.", "author-year"),
        ("World Health Organization (2019) reports that access fell.", "author-year"),
    ):
        refused = essay_stage(seq, "5", "preview", f"{marker_draft}\n\n{snippet}")
        assert refused.get("ok") is False, (snippet, refused)
        assert refused.get("stored") is False, (snippet, refused)
        assert refused.get("refused") == expected_code, (snippet, refused)

    valid_prose = (
        f"{marker_draft}\n\n"
        f"1. The agreement (1922) stayed in force [@{entries[0]['short_id']}].\n"
        f"- The treaty (1922) set two aims: equity and sustainability [@{entries[1]['short_id']}].\n"
        "Since the founding of the World Health Organization (1948), cooperation expanded."
    )
    saved = essay_stage(seq, "5", "preview", valid_prose)
    assert saved.get("ok") is True, saved
    assert saved.get("stored") is True, saved


def test_writer_markers_cover_reachable_reference_and_author_year_shapes() -> None:
    sources = [{"short_id": "S1", "author": "Example, A.", "year": "2020"}]

    ref_shapes = (
        "Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey.",
        "Ngugi, T. (2014). Decolonising the mind. Oxford: James Currey.",
        "Ngugi, T. (2014), Decolonising the mind. Oxford: James Currey.",
        "Ngugi, T (2014) Decolonising the mind. Oxford: James Currey.",
        "Ngugi, T.W. (2014) Decolonising the mind. Oxford: James Currey.",
        "Ngugi, T.-W. (2014) Decolonising the mind. Oxford: James Currey.",
        "**Ngugi, T.** (2014) *Decolonising the mind*. Oxford: James Currey.",
        "Ngugi, T. (2014) Decolonising the mind: the politics of language. Oxford: James Currey.",
        "Ngugi, T. (2014) Decolonising the mind. 2nd edn. Oxford: James Currey.",
        "Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey, pp. 10-20.",
        "Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey. Available at: https://example.org",
        "Ngugi, T. and Ogot, B. (2014) African thought. Oxford: James Currey.",
        "Ngugi, T., & Ogot, B. (2014). African thought. Oxford: James Currey.",
        "Ngugi, T. (ed.) (2014) African thought. Oxford: James Currey.",
        "Ngugi, T., 2014. Decolonising the mind. Oxford: James Currey.",
        "de la Cruz, M. (2018) Water law. Madrid: Alianza.",
        "Sullivan, Charles (2009) River governance. Oxford: Oxford University Press.",
        "World Health Organization (2019) Global water report. Geneva: World Health Organization.",
        "World Health Organization (WHO) (2019) Global water report. Geneva: WHO.",
        "WHO (2019) Global water report. Geneva: World Health Organization.",
        "World Bank (2020) Water security report. Washington, DC: World Bank.",
        "Smith, J. (2018) River basins. London and New York: Routledge.",
        "Department for Environment, Food and Rural Affairs (2020) Water strategy. London: DEFRA.",
        "United Nations Environment Programme (2021) Making peace with nature. Nairobi: UNEP.",
        "World Health Organization (2019). Global water report. World Health Organization.",
        "World Health Organization (2019) 'Global water update', WHO Bulletin, 97(2), pp. 80-85.",
        "World Health Organization (2019) Global water report. Retrieved from https://example.org",
        "1. Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey.",
        "1) Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey.",
        "[1] Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey.",
        "(1) Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey.",
        "- Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey.",
        "* Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey.",
        "• Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey.",
        "2. World Health Organization (2019) Global water report. Geneva: World Health Organization.",
        "1. Mosepele, K., Moyle, P.B. and Merron, G.S. (2009) 'Fish, floods, and ecosystem engineers', BioScience, 59(1), pp. 53-64.",
        "References",
        "Works Cited",
        "- References",
        "References: Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey.",
    )
    for line in ref_shapes:
        issue = check_writer_text(line, sources)
        assert issue is not None and issue.code == "references-from-model", (line, issue)

    pack_issue = check_writer_pack(
        {"works_cited": ["Ngugi, T. (2014) Decolonising the mind. Oxford: James Currey."]},
        sources,
    )
    assert pack_issue is not None and pack_issue.code == "references-from-model"

    author_year_shapes = (
        "Ngugi, T. (2014) argues that the route stayed open.",
        "Ngugi, T.W. (2014) argues that the route stayed open.",
        "Ngugi, T. W. (2014) argues that the route stayed open.",
        "Ngugi, T.-W. (2014) argues that the route stayed open.",
        "Ngugi, T (2014) argues that the route stayed open.",
        "Ngugi, T. (2014, p. 12) argues that the route stayed open.",
        "Ngugi, T. (2014: 12) argues that the route stayed open.",
        "Ngugi, T. (2014a) argues that the route stayed open.",
        "Ngugi, T. (n.d.) argues that the route stayed open.",
        "Ngugi, T.'s (2014) account shows the route stayed open.",
        "T. Ngugi (2014) argues that the route stayed open.",
        "T. W. Ngugi (2014) argues that the route stayed open.",
        "Smith et al. (2020) argue that the route stayed open.",
        "Ngugi, T. et al. (2014) argue that the route stayed open.",
        "Smith, J. and Jones, K. (2020) argue that the route stayed open.",
        "Smith, J., & Jones, K. (2020) argue that the route stayed open.",
        "Dr. Ngugi (2014) argues that the route stayed open.",
        "Prof. J. Smith (2020) argues that the route stayed open.",
        "Earlier studies differed. Ngugi, T. (2014) argues that the route stayed open.",
        "1. Ngugi, T. (2014) argues that the route stayed open.",
        "As Ngugi, T. (2014) argues, the route stayed open.",
        "van der Berg, J. (2019) argues that water declined.",
        "World Health Organization (2019) reports that global water access remains uneven.",
        "According to the World Health Organization (2019), water access remains uneven.",
        "Department for Environment, Food and Rural Affairs (2020) notes that flows declined.",
        "World Health Organization (WHO) (2019) reports that global water access remains uneven.",
        "Ngugi (2014) argues that the route stayed open.",
        "The route stayed open (Mosepele, Moyle and Merron, 2009).",
        "The route stayed open (Ngugi, T., 2014).",
        "Access remained uneven (World Health Organization, 2019).",
        "The point is clear (Ngugi, 2014: 12).",
    )
    for text in author_year_shapes:
        issue = check_writer_text(text, sources)
        assert issue is not None and issue.code == "author-year", (text, issue)

    allowed_shapes = (
        "The agreement (1922) and later review (April 2023) covered (2000-2020) and measures (in 1922).",
        "The basin shifted (2014) [@S1].",
        "The Marshall Plan (1948) rebuilt trade [@S1].",
        "World War II (1939) reshaped trade [@S1].",
        "The Great Depression (1929) reshaped fiscal policy [@S1].",
        "Since the founding of the World Health Organization (1948), cooperation expanded [@S1].",
        "World Health Organization (WHO) (1948) was founded in Geneva [@S1].",
        "The conflict ended in Berlin. (1945) marked a shift [@S1].",
        "Policies in the U.S. (1922) shifted toward basin compacts [@S1].",
        "1. The agreement (1922) stayed in force [@S1].",
        "- The treaty (1922) set two aims: equity and sustainability [@S1].",
        "A Brief (2020) summarizes the plan [@S1].",
        "Treaty and Agreement (1922) stayed in force [@S1].",
    )
    for text in allowed_shapes:
        issue = check_writer_text(text, sources)
        assert issue is None, (text, issue)


def test_writer_markers_resist_redos() -> None:
    start = time.monotonic()
    payload1 = "@S1 " + ("A, B, " * 60) + "C (2020)."
    payload2 = "@S1 " + ("AA " * 60) + "x (2020)."
    hits1 = writer_markers._author_year_hits(payload1, set())
    hits2 = writer_markers._author_year_hits(payload2, set())
    elapsed_markers = time.monotonic() - start
    assert elapsed_markers < 0.5
    assert isinstance(hits1, list) and isinstance(hits2, list)

    # Normal multi-author detection remains intact
    joint_hits = writer_markers._author_year_hits(
        "Mosepele, Moyle and Merron (2009) argue x.", set()
    )
    assert joint_hits


def test_writer_markers_has_available_ref_entry_runs_in_linear_time() -> None:
    hostile_ref = "(2020) " + ("word " * 4000) + "no_url_here"
    t1 = time.monotonic()
    assert writer_markers._has_available_ref_entry(hostile_ref) is False
    assert time.monotonic() - t1 < 0.25


def test_lone_word_event_dates_allowed_while_unmarked_citations_remain_blocked() -> None:
    sources = [{"short_id": "S1", "author": "Example, A.", "year": "2020"}]
    event_prose = (
        "Brexit (2016) reshaped UK trade policy [@S1].",
        "Chernobyl (1986) changed nuclear safety regulations [@S1].",
        "Fukushima (2011) accelerated energy transition plans [@S1].",
        "In the aftermath of Chernobyl (1986), safety rules tightened [@S1].",
    )
    for text in event_prose:
        assert check_writer_text(text, sources) is None, text

    genuine_citations = (
        "Smith (2020)",
        "John Smith (2020)",
        "Smith et al. (2020)",
        "(Smith, 2020)",
        "Smith (2020) argued that flows slowed.",
        "John Smith (2020) argued that flows slowed.",
        "Smith's (2020) framework explains the shift.",
        "Burg (2007) compares climate pressure with a local development scenario.",
    )
    for text in genuine_citations:
        issue = check_writer_text(text, sources)
        assert issue is not None and issue.code == "author-year", (text, issue)

    # Negative-context guard: if a saved source actually has surname 'Brexit', still block.
    known_sources = [*sources, {"short_id": "S2", "author": "Brexit, A.", "year": "2016"}]
    known_issue = check_writer_text("Brexit (2016) reshaped UK trade policy [@S1].", known_sources)
    assert known_issue is not None and known_issue.code == "author-year"
