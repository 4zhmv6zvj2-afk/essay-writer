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
from pathlib import Path

import pytest

from essay_writer import __version__
from essay_writer.build_office import stage_launch
from essay_writer.citation_list import all_gathered, receive_sources
from essay_writer.cursor_office import cursor_stage_launch
from essay_writer.doors import DOORS
from essay_writer.originals import essay_originals
from essay_writer.paths import work_dir
from essay_writer.research_packs import ship_4b
from essay_writer.revise import essay_revise
from essay_writer.seats import seat_reading
from essay_writer.server import INSTRUCTIONS
from essay_writer.source_floor import saved_research_works
from essay_writer.source_ids import saved_source_id
from essay_writer.stage_llm import stage_settings
from essay_writer.stage_note import _note_look
from essay_writer.stage_run import essay_stage
from essay_writer.stage_state import load_pointer
from essay_writer.state import load_state, save_state
from essay_writer.validate import essay_pack_validate
from essay_writer.word import essay_pack_render_word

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
convert_old_draft = _load_tool("convert_old_draft")
record_run = _load_tool("record_run")


def _module(brief: str) -> str:
    root = RUNS / brief / "Essay-writer"
    names = sorted(
        path.name for path in root.iterdir() if path.is_dir() and (path / "brief.md").is_file()
    )
    assert len(names) == 1
    return names[0]


def _recorded_list_path(brief: str) -> Path:
    return RUNS / brief / "Essay-writer" / _module(brief) / "sequences" / "1" / "citation-list.json"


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
    pointer["saved"] = ["1", "2", "3", "4a", "4b"]
    pointer["waiting_stage"] = None
    pointer["waiting_digest"] = None
    pointer["closed"] = False
    pointer_path = work_dir(seq) / "tracking" / "stage.json"
    pointer_path.parent.mkdir(parents=True, exist_ok=True)
    pointer_path.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")
    return entries


def _recorded_draft_body_and_refs(brief: str) -> tuple[str, list[str]]:
    path = RUNS / brief / "Essay-writer" / _module(brief) / "sequences" / "1" / "tracking" / "5.md"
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
    state_path = RUNS / brief / "Essay-writer" / _module(brief) / "sequences" / "1" / "state.json"
    approved = json.loads(state_path.read_text(encoding="utf-8"))["approved_look"]
    return approved.split("\nReferences\n", 1)[0].strip()


def _marker_draft_from_recorded(brief: str) -> str:
    """Recorded stage 5 draft converted to source markers only, with a date in brackets."""
    entries = _recorded_entries(brief)
    body, _refs = _recorded_draft_body_and_refs(brief)
    record, _listed = convert_old_draft.convert_text(body, entries)
    paragraphs: list[str] = []
    for section in record["sections"]:
        if section["heading"]:
            paragraphs.append(f"## {section['heading']}")
        paragraphs.extend(section["paragraphs"])
    text = "\n\n".join(paragraphs)
    # Replace any remaining citations that convert_old_draft listed rather than guessed
    # using their real short ids from the recorded sources.json.
    for old_form, marker_form in (
        ("(Dmitry Ivanov, 2020)", "[@S6]"),
        ("Ivanov (2020)", "@S6"),
        ("(Ruiz-Benítez and López, 2026)", "[@S7]"),
        ("Ruiz-Benítez and López (2026)", "@S7"),
        ("(Karcıoğlu and Öztürk, 2022)", "[@S5]"),
        ("Karcıoğlu and Öztürk (2022)", "@S5"),
    ):
        text = text.replace(old_form, marker_form)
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
        from essay_writer.canon import file_sha256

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

    from essay_writer.citation_list import writer_sources_lines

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
    cursor = cursor_stage_launch("5", essay_id=seq)
    assert build.get("saved_sources") == lines
    assert cursor.get("saved_sources") == lines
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

    saved = essay_stage(seq, "5", "draft", marker_draft)
    assert saved.get("ok") is True, saved
    assert saved.get("stored") is True, saved
    assert saved.get("saved_sources")

    stored_look = _note_look(seq, "5") or ""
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
    assert "misses\tbracket\t-\t(1922)" in report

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
    checked = essay_pack_validate(seq, pack, "draft")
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
    refused_stage5 = essay_stage(seq, "5", "draft", author_year_prose)
    assert refused_stage5.get("ok") is False, refused_stage5
    assert refused_stage5.get("stored") is False
    assert refused_stage5.get("saved_sources")

    # Partial use: marker draft with one typed author-year citation must still fail.
    marker_draft = _marker_draft_from_recorded(brief)
    mixed = marker_draft + "\n\nA further point rests on (Mosepele, Moyle and Merron, 2009, p. 12)."
    refused_mixed = essay_stage(seq, "5", "draft", mixed)
    assert refused_mixed.get("ok") is False, refused_mixed
    assert refused_mixed.get("stored") is False

    # Narrative author-year must fail too.
    narrative = marker_draft + "\n\nMosepele, Moyle and Merron (2009) state this claim."
    refused_narr = essay_stage(seq, "5", "draft", narrative)
    assert refused_narr.get("ok") is False, refused_narr

    # Unknown short id and broken marker must fail.
    unknown = marker_draft + "\n\nThis claim cites [@S999]."
    refused_unknown = essay_stage(seq, "5", "draft", unknown)
    assert refused_unknown.get("ok") is False, refused_unknown

    broken = marker_draft + "\n\nThis claim cites [@S1, p. 1-2]."
    refused_broken = essay_stage(seq, "5", "draft", broken)
    assert refused_broken.get("ok") is False, refused_broken

    # Pack validate and pack render_word refuse author-year text in section bodies.
    pack = _base_pack(
        seq,
        brief,
        "Flows declined sharply (Mosepele, Moyle and Merron, 2009, p. 12).",
    )
    bad_val = essay_pack_validate(seq, pack, "draft")
    assert bad_val.get("ok") is False, bad_val
    bad_word = essay_pack_render_word(seq, pack, "draft")
    assert bad_word.get("ok") is False, bad_word

    # Revise refuses author-year text in a proposed pack.
    bad_rev = essay_revise(seq, "Keep the argument.", "draft", pack=pack)
    assert bad_rev.get("ok") is False, bad_rev

    # Stages 7 (edited) and 8 refuse author-year text as well.
    pointer = load_pointer(seq)
    pointer["current"] = "8"
    pointer["saved"] = ["1", "2", "3", "4a", "4b", "5", "6", "7"]
    pointer_path = work_dir(seq) / "tracking" / "stage.json"
    pointer_path.parent.mkdir(parents=True, exist_ok=True)
    pointer_path.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")
    bad_stage8 = essay_stage(seq, "8", "draft", mixed)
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
    refused_block = essay_stage(seq, "5", "draft", with_refs_block)
    assert refused_block.get("ok") is False, refused_block
    assert refused_block.get("stored") is False

    with_ref_line = f"{marker_draft}\n\n{sample_ref}\n"
    refused_line = essay_stage(seq, "5", "draft", with_ref_line)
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
        val = essay_pack_validate(seq, mutated, "draft")
        assert val.get("ok") is False, val
        word = essay_pack_render_word(seq, mutated, "draft")
        assert word.get("ok") is False, word
        rev = essay_revise(seq, "Tighten the paragraph.", "draft", pack=mutated)
        assert rev.get("ok") is False, rev

    # Revise also refuses a reference line inside message.
    rev_msg = essay_revise(seq, f"References\n{sample_ref}", "draft")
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
    saved = essay_stage(seq, "5", "draft", dated)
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
        "essay.stage",
        "essay.pack.validate",
        "essay.pack.render_word",
        "essay.revise",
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
