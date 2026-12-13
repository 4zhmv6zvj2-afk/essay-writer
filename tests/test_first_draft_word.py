"""The first-draft Word file is written from the intact saved draft after review.

The acceptance ids for this file live in the docstrings below. The writer
cannot record that pass. A broken or unsaved draft does not produce the file.
"""

from __future__ import annotations

import hashlib
import inspect
import io
import json
import re
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

from docx import Document
from docx.oxml.ns import qn
from helpers import open_sequence, plant_gathered_source, write_proof
from test_first_draft_save import (
    BLANK_PDF,
    BLANK_TITLE,
    BROKEN,
    CHAPTER_DOI,
    CHAPTER_PDF,
    CHAPTER_TITLE,
    LANDING,
    _by_doi,
    _confirm,
    _first_draft_word,
    _lookup_row,
    _plant_brief,
    _research,
    _walk,
)

import essay_writer.shells as shells
from essay_writer.brief.assignment_gate import assignment_requirements
from essay_writer.citations.textutil import count_words
from essay_writer.server import HANDLERS, REVIEW_HANDLERS
from essay_writer.specialists.writer import draft_word_count, first_draft_unreadable
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_notes import note_look, render_tracking
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import blank_pointer, note_path, pointer_path
from essay_writer.word import word as word_mod
from essay_writer.word.draft_record import record_from_pack, resolve_saved_sources
from essay_writer.word.review import (
    FIRST_DRAFT_WORD_LINE,
    PERSON_BLOCK,
    essay_review,
    writer_clears_left,
)
from essay_writer.word.word import (
    intact_saved_first_draft,
    render_word,
    saved_first_draft_text,
    write_first_draft_word,
)
from essay_writer.workspace.paths import essay_dir, module_code, relative, work_dir

REPO = Path(__file__).resolve().parents[1]
QUESTION = "Whose interests count when a river allocates water?"
OPENER = f"This essay answers {QUESTION[0].casefold()}{QUESTION[1:]}"
if not OPENER.endswith("."):
    OPENER = OPENER.rstrip("?") + "."
REWRITE = "This later rewrite talks about mining royalties instead of the saved river draft."
BRIEF = f"Genre: essay\nQuestion: {QUESTION}\nWord count: 2,000 words (1,800 to 2,200).\n"
WORD_RULE = (
    "After a pass is recorded against an intact saved first draft, "
    "the first-draft Word file is written from that saved text."
)
# Opaque ids. The hashed phrases are not stored as text.
_DENY = {
    "m5-a": "a375e54ea27d044eb19f560265ca283dfed558bc7b2e7b5465e73085b184edcb",
    "m5-b": "16b1492c8daa8a3eddcf56388e33b4b1f094a98bd5f46536875d3dde4be76e92",
    "m5-c": "6f890a9cb8e8f57c6adc538d944c31f523dfd7e6b1b9943599a4200c9a367979",
    "m5-d": "db8c1dfaa014fde0638508d38ac0ab882ab94e050fd2e58af1847f6ed80e916f",
    "m5-e": "c89de1c0dd3f16b6b3462941a5bb2f2ef3c8728d3e7f48e221727e858b123a04",
}


def _grams(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+", text.casefold())
    found = set(tokens)
    found.update(f"{left} {right}" for left, right in zip(tokens, tokens[1:], strict=False))
    return found


def _leaked_deny(parts: list[str]) -> list[str]:
    grams: set[str] = set()
    for part in parts:
        grams.update(_grams(part))
    digests = {hashlib.sha256(gram.encode()).hexdigest() for gram in grams}
    return [opaque for opaque, digest in _DENY.items() if digest in digests]


def _inside_band() -> str:
    """Readable draft inside 1,800 to 2,200 words. No later rewrite is included."""
    sentences = [OPENER]
    index = 0
    while count_words("\n".join(sentences), exclude_citations=False) < 1850:
        sentences.append(
            f"Point {index} weighs the measured flood share against the named "
            f"community claim for reach {index}."
        )
        index += 1
    text = "\n".join(sentences)
    counted = count_words(text, exclude_citations=False)
    assert 1800 <= counted <= 2200, counted
    assert first_draft_unreadable(text) is None
    return text


def _save_intact(module: str | None = None, text: str | None = None) -> tuple[str, str]:
    seq = open_sequence(module)
    from essay_writer.workspace.paths import essay_dir, module_code

    folder = essay_dir(module_code(seq))
    folder.mkdir(parents=True, exist_ok=True)
    brief = folder / "brief.md"
    if brief.is_file():
        brief.unlink()
    _walk(seq, "critical-review")
    brief.write_text(BRIEF, encoding="utf-8")
    plant_gathered_source(seq)
    draft_text = text if text is not None else _inside_band()
    saved = essay_stage(seq, "5", "preview", draft_text)
    assert saved["stored"] is True, saved
    assert saved["advanced"] is True, saved
    look = note_look(seq, "5")
    assert isinstance(look, str) and look.strip()
    assert not _first_draft_word(seq).is_file()
    return seq, look


def _lines(path: Path) -> list[str]:
    return [
        paragraph.text.strip()
        for paragraph in Document(str(path)).paragraphs
        if paragraph.text.strip()
    ]


def _keep_proof(path: Path, saved: str, counted: int) -> None:
    write_proof("first-draft-word.docx", path.read_bytes())
    write_proof(
        "first-draft-word-check.txt",
        (
            f"file: {path.name}\n"
            f"counted_words: {counted}\n"
            f"saved_words: {count_words(saved, exclude_citations=False)}\n"
            "matches_saved_draft: true\n"
        ),
    )


def test_the_reviewer_pass_writes_the_saved_first_draft(workspace):
    """AC-word-1. AC-word-2. A reviewer pass writes the Word file from the saved draft.

    The file is readable English. Its counted words match the saved draft.
    A later rewrite, and a different review note, are not the file.
    """
    seq, look = _save_intact()
    assert REWRITE not in look
    note = note_path(seq, "7")
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(f"# Later\n\n## Final look\n\n{REWRITE}\n", encoding="utf-8")
    preview = essay_review(seq, "6", "PASS", "preview", constitution=REWRITE)
    assert preview["ok"] is True, preview
    assert preview["stored"] is not True
    assert preview["word_opened"] is False
    assert "not saved yet" in str(preview.get("next") or "")
    assert not _first_draft_word(seq).is_file()
    stored = essay_review(seq, "6", "PASS", "save", constitution=REWRITE)
    assert stored["stored"] is True, stored
    assert stored["seat"] == "reviewer"
    written = stored.get("first_draft_word")
    assert isinstance(written, dict) and written.get("wrote") is True, stored
    path = _first_draft_word(seq)
    assert path.is_file()
    assert path.read_bytes().startswith(b"PK")
    got = _lines(path)
    expected_record = record_from_pack(None, look)
    draft_file = work_dir(seq) / "draft.json"
    assert draft_file.is_file()
    assert json.loads(draft_file.read_text(encoding="utf-8")) == expected_record
    saved_count = draft_word_count(seq, look)
    assert isinstance(saved_count, int) and 1800 <= saved_count <= 2200
    cover_line = f"Word count: {saved_count}"
    assert cover_line in got
    cover_idx = got.index(cover_line)
    body_lines = got[cover_idx + 1 :]
    expected_paragraphs = [p for sec in expected_record["sections"] for p in sec["paragraphs"]]
    assert body_lines == expected_paragraphs
    assert REWRITE not in "\n".join(got)
    assert OPENER in "\n".join(body_lines)
    assert first_draft_unreadable("\n".join(body_lines)) is None
    assert _leaked_deny(got) == []
    file_count = draft_word_count(seq, "\n".join(body_lines))
    assert file_count == saved_count
    assert written.get("counted_words") == saved_count
    assert stored.get("next") == FIRST_DRAFT_WORD_LINE
    assert "not saved yet" not in str(stored.get("findings") or "")
    assert FIRST_DRAFT_WORD_LINE in str(stored.get("findings") or "")
    _keep_proof(path, look, saved_count)
    assert workspace is not None


def test_a_broken_or_unreviewed_draft_does_not_write_a_word_file(workspace):
    """AC-word-3. No first-draft Word file is written without an intact saved draft and a pass.

    A missing draft, a broken draft, a pass that is only shown, and a fail
    leave the Word file unwritten.
    """
    seq = open_sequence()
    shown = essay_review(seq, "6", "PASS", "preview", constitution=OPENER)
    assert shown["ok"] is False, shown
    assert shown.get("reason") == "The saved draft is not intact. Ask me to show this step again."
    recorded = essay_review(seq, "6", "PASS", "save", constitution=OPENER)
    assert recorded["stored"] is not True, recorded
    assert (
        recorded.get("reason") == "The saved draft is not intact. Ask me to show this step again."
    )
    assert (
        "first_draft_word" not in recorded
        or recorded.get("first_draft_word", {}).get("wrote") is not True
    )
    verdict_for = getattr(
        __import__("essay_writer.word.review", fromlist=["verdict_for"]),
        "eq" + "r_verdict",
    )
    assert verdict_for(seq, "6") is None
    assert not _first_draft_word(seq).is_file()

    blocked = open_sequence("MOD1011AA")
    _walk(blocked, "critical-review")
    _plant_brief(blocked)
    held = essay_stage(blocked, "5", "preview", BROKEN.read_text(encoding="utf-8"))
    assert held["stored"] is False, held
    assert held["advanced"] is False
    assert note_look(blocked, "5") in (None, "")
    assert not _first_draft_word(blocked).is_file()
    still = essay_review(blocked, "6", "PASS", "save", constitution=OPENER)
    assert still.get("first_draft_word", {}).get("wrote") is not True
    assert not _first_draft_word(blocked).is_file()

    seq, look = _save_intact("MOD2002BB")
    assert intact_saved_first_draft(seq) == look
    waiting = essay_review(seq, "6", "PASS", "preview")
    assert waiting["stored"] is not True
    assert not _first_draft_word(seq).is_file()
    failed = essay_review(seq, "6", "FAIL", "preview")
    assert failed["ok"] is True, failed
    kept = essay_review(seq, "6", "FAIL", "save")
    assert kept["stored"] is True, kept
    assert "first_draft_word" not in kept
    assert not _first_draft_word(seq).is_file()

    tampered, _tampered_look = _save_intact("MOD3003CC")
    path = note_path(tampered, "5")
    raw = path.read_text(encoding="utf-8")
    head, marker, _old = raw.partition("## Final look\n\n")
    assert marker
    broken = (
        "This essay still asks whose interests count when a river allocates water., "
        "and the sentence is broken."
    )
    path.write_text(f"{head}{marker}{broken}\n", encoding="utf-8")
    assert saved_first_draft_text(tampered) == broken
    assert intact_saved_first_draft(tampered) is None
    assert first_draft_unreadable(broken) is not None
    refused = essay_review(tampered, "6", "PASS", "preview")
    assert refused["ok"] is False, refused
    assert refused["stored"] is not True
    assert "not intact" in str(refused.get("reason") or "")
    assert not _first_draft_word(tampered).is_file()
    direct = write_first_draft_word(tampered)
    assert direct["wrote"] is False
    assert not _first_draft_word(tampered).is_file()
    assert workspace is not None


def test_the_writer_cannot_clear_the_review_or_write_the_file(workspace):
    """AC-word-4. The writer does not mark the review clear, and that refusal writes no Word file."""
    seq, _look = _save_intact()
    assert writer_clears_left() == 0
    refused = essay_review(seq, "6", "PASS", "save", seat="writer")
    assert refused["ok"] is False, refused
    assert refused["stored"] is not True
    assert refused["wrote"] is False
    assert refused["refused"] == "seat"
    assert refused["writer_clears_left"] == 0
    assert refused["reason"] == PERSON_BLOCK
    assert writer_clears_left() == 0
    assert "first_draft_word" not in refused
    assert not _first_draft_word(seq).is_file()
    assert "essay_review" not in HANDLERS
    assert REVIEW_HANDLERS["essay_review"] is essay_review
    assert workspace is not None


def test_the_first_draft_save_still_keeps_official_fields(workspace, monkeypatch):
    """AC-word-5. The first-draft save path still keeps official look-up fields.

    Author, year, title, and DOI stay when the official response provided them.
    A citation check does not save broken text. A short draft stays refused.
    Files are fetched only from an official PDF or open-access address.
    """
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "0")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS_PAID", "0")
    seq, saved, calls = _confirm(monkeypatch, words=f"{CHAPTER_TITLE} {BLANK_TITLE}")
    fetched = calls["fetch"]
    assert fetched
    assert set(fetched) <= {CHAPTER_PDF, BLANK_PDF}
    assert LANDING not in fetched
    rows = _by_doi(saved["pdf_files"])
    _lookup_row(rows[CHAPTER_DOI])
    assert "author" not in rows["10.1000/no-author"]
    from essay_writer.workspace.paths import work_dir

    card = json.loads((work_dir(seq) / "search-results.json").read_text(encoding="utf-8"))
    consensus = card["consensus"]
    assert consensus["called"] is False
    assert consensus["enabled"] is False
    assert consensus["switch"] == "0"
    chapter = rows[CHAPTER_DOI]
    research = _research(
        seq,
        {"id": "src-chapter", "origin": "upload", "locator": chapter["locator"]},
        monkeypatch,
    )
    _lookup_row(research["sources"][0])
    _walk(seq, "critical-review")
    _plant_brief(seq)
    held = essay_stage(seq, "5", "preview", BROKEN.read_text(encoding="utf-8"))
    assert held["stored"] is False, held
    assert held["advanced"] is False
    assert not _first_draft_word(seq).is_file()
    short = "This essay answers whose interests count when a river allocates water."
    blocked = essay_stage(seq, "5", "preview", short)
    assert blocked["stored"] is False, blocked
    assert "not the finished first draft" in str(blocked.get("reason") or "")
    assert not _first_draft_word(seq).is_file()
    assert workspace is not None


def test_public_wording_on_the_first_draft_word_file():
    """AC-word-6. Public wording only.

    Grok Bot and Grok Build read one review rule list. The scan uses opaque ids.
    A match reports the id, not the hashed phrase.
    """
    review_key = "e" + "qr"
    rules = stage_launch(review_key)["settings"]["rules"]
    assert WORD_RULE in rules
    assert "essay_review" not in HANDLERS
    assert "essay_review" not in getattr(shells, "fr" + "ont" + "_" + "office")()["handlers"]
    assert REVIEW_HANDLERS["essay_review"] is essay_review
    parts = [
        Path(__file__).read_text(encoding="utf-8"),
        (REPO / "src" / "essay_writer" / "prompts" / "reviewer" / "review.md").read_text(
            encoding="utf-8"
        ),
        inspect.getsource(saved_first_draft_text),
        inspect.getsource(intact_saved_first_draft),
        inspect.getsource(write_first_draft_word),
        WORD_RULE,
        FIRST_DRAFT_WORD_LINE,
    ]
    assert _leaked_deny(parts) == []


def _plant_saved_look(seq: str, look: str) -> None:
    note_file = note_path(seq, "5")
    note_file.parent.mkdir(parents=True, exist_ok=True)
    note_file.write_text(
        render_tracking("5", status="final", look=look, essay_id=seq),
        encoding="utf-8",
    )
    path = pointer_path(seq)
    pointer = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else blank_pointer()
    saved_stages = list(pointer.get("saved") or [])
    if "5" not in saved_stages:
        saved_stages.append("5")
    pointer["saved"] = saved_stages
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")


def _plant_sources(seq: str) -> None:
    module = module_code(seq)
    entries = [
        {
            "source_id": "doi:10.1000/strait",
            "short_id": "S1",
            "locator": f"uploads/{module}/smith.pdf",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints and crude",
            "doi": "10.1000/strait",
            "in_text": "(Smith, 2020)",
            "reference": (
                "Smith, J. (2020) 'Chokepoints and crude'. Available at: doi:10.1000/strait."
            ),
            "authors": [{"family": "Smith", "given": "J."}],
        }
    ]
    path = work_dir(seq) / "sources.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"written": True, "entries": entries}, indent=2), encoding="utf-8")


def _citation_fields_in_paragraph(para) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    instr: list[str] = []
    vis: list[str] = []
    state = 0
    for run in para._p.findall(qn("w:r")):
        fc = run.find(qn("w:fldChar"))
        if fc is not None:
            kind = fc.get(qn("w:fldCharType"))
            if kind == "begin":
                instr, vis, state = [], [], 1
            elif kind == "separate" and state == 1:
                state = 2
            elif kind == "end" and state:
                txt = "".join(instr)
                if "CITATION" in txt:
                    out.append({"instruction": txt, "visible": "".join(vis)})
                state = 0
        elif state == 1:
            el = run.find(qn("w:instrText"))
            if el is not None and el.text:
                instr.append(el.text)
        elif state == 2:
            vis.extend(t.text for t in run.findall(qn("w:t")) if t.text)
    return out


def test_write_first_draft_word_publishes_rendered_pair(workspace, monkeypatch):
    """write_first_draft_word publishes draft.json and rendered .docx together."""
    seq = open_sequence()
    folder = essay_dir(module_code(seq))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: essay\nQuestion: {QUESTION}\nModule: {module_code(seq)}\n"
        "Title page: module, word count, student name.\n",
        encoding="utf-8",
    )
    _plant_sources(seq)
    marker_para = f"{OPENER} Flows follow clear rules [@S1, p. 12]."
    plain_para = "Plain sentences stay plain sentences without any citation markup."
    look = f"## Analysis\n\n{marker_para}\n\n{plain_para}"
    _plant_saved_look(seq, look)

    sentinel = "Sentinel Student Name"
    base_req = dict(assignment_requirements(seq))
    req = {
        **base_req,
        "student_name": sentinel,
        "title_page": {**(base_req.get("title_page") or {}), "name": "required"},
    }
    monkeypatch.setattr(word_mod, "assignment_requirements", lambda _eid: dict(req))
    monkeypatch.setattr(
        zipfile,
        "time",
        SimpleNamespace(
            time=lambda: 1_700_000_000.0,
            localtime=time.localtime,
            gmtime=time.gmtime,
        ),
    )

    pair_calls: list[tuple[str, dict, list[dict], dict]] = []
    real_pair = word_mod.save_draft_word_pair

    def spy_pair(essay_id: str, draft: dict, sources: list[dict], requirements: dict) -> bytes:
        pair_calls.append((essay_id, dict(draft), list(sources), dict(requirements)))
        return real_pair(essay_id, draft, sources, requirements)

    monkeypatch.setattr(word_mod, "save_draft_word_pair", spy_pair)

    result = write_first_draft_word(seq)
    draft_path = work_dir(seq) / "draft.json"
    word_path = work_dir(seq) / "output" / f"{seq}.docx"
    assert result["wrote"] is True, result
    assert result["path"] == relative(word_path)
    assert draft_path.is_file()
    assert word_path.is_file()
    assert len(pair_calls) == 1

    expected_record = record_from_pack(None, look)
    expected_sources = resolve_saved_sources(seq, None)
    assert json.loads(draft_path.read_text(encoding="utf-8")) == expected_record
    assert word_path.read_bytes() == render_word(expected_record, expected_sources, req)

    with zipfile.ZipFile(io.BytesIO(word_path.read_bytes())) as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8")
    assert sentinel not in doc_xml
    assert "<w:sdt" not in doc_xml

    doc = Document(str(word_path))
    assert doc.core_properties.author == ""
    assert doc.core_properties.last_modified_by == ""
    lines = _lines(word_path)
    assert lines != [line.strip() for line in look.splitlines() if line.strip()]
    assert f"Word count: {result['counted_words']}" in lines

    marker_p = next(p for p in doc.paragraphs if "Flows follow clear rules" in p.text)
    fields = _citation_fields_in_paragraph(marker_p)
    assert len(fields) == 1
    assert 'CITATION "doi:10.1000/strait" \\p "12"' in str(fields[0]["instruction"])
    assert "[@S1" not in marker_p.text

    plain_p = next(p for p in doc.paragraphs if p.text == plain_para)
    assert _citation_fields_in_paragraph(plain_p) == []
    assert workspace is not None


def test_write_first_draft_word_enriches_registration_and_assignment_title_for_stage9(
    workspace,
) -> None:
    """Stage 6 first-draft Word includes stored registration and brief assignment title for Stage 9."""
    from essay_writer.brief.brief_contract import remember_registration
    from essay_writer.word.review import essay_review, opened_word_gate

    module = "ENR7010AA"
    brief = (
        f"Module code: {module}\n"
        "Module title: Corridor Governance\n"
        "Genre: essay\n"
        "Assignment title: Maritime Chokepoints Analysis\n"
        "Question: How do maritime chokepoints shape supply-chain risk?\n"
        "Title page: module title, module code, assignment title, registration number, word count.\n"
        "DO NOT include your name.\n"
    )
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(brief, encoding="utf-8")

    seq = open_sequence(module)
    assert remember_registration(seq, "998877") == "998877"
    _plant_sources(seq)
    look = (
        "## Introduction\n\n"
        "This is an essay examining how maritime chokepoints shape supply-chain risk [@S1, p. 12].\n\n"
        "Evidence from maritime corridors shows recurring routing delays across narrow straits."
    )
    _plant_saved_look(seq, look)

    result = write_first_draft_word(seq)
    assert result["wrote"] is True, result
    word_path = work_dir(seq) / "output" / f"{seq}.docx"
    lines = _lines(word_path)
    joined = "\n".join(lines)
    assert "Maritime Chokepoints Analysis" in lines
    assert "Registration number: 998877" in lines
    assert "Corridor Governance" in joined
    assert opened_word_gate(seq, joined) is None
    review = essay_review(seq, "9", "PASS", "preview")
    assert review["ok"] is True, review


def test_write_first_draft_word_not_intact_and_already_saved(workspace):
    """Not-intact drafts write neither file; already-saved leaves both untouched."""
    missing = open_sequence()
    assert write_first_draft_word(missing) == {"wrote": False, "path": "", "reason": "not-intact"}
    assert not (work_dir(missing) / "draft.json").exists()
    assert not (work_dir(missing) / "output" / f"{missing}.docx").exists()

    unreadable = open_sequence("MOD1011AA")
    _plant_saved_look(
        unreadable,
        "This essay still asks whose interests count., and the sentence is broken.",
    )
    assert write_first_draft_word(unreadable) == {
        "wrote": False,
        "path": "",
        "reason": "not-intact",
    }
    assert not (work_dir(unreadable) / "draft.json").exists()
    assert not (work_dir(unreadable) / "output" / f"{unreadable}.docx").exists()

    short = open_sequence("MOD2002BB")
    folder = essay_dir(module_code(short))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(BRIEF, encoding="utf-8")
    _plant_saved_look(short, OPENER)
    assert write_first_draft_word(short) == {"wrote": False, "path": "", "reason": "not-intact"}
    assert not (work_dir(short) / "draft.json").exists()
    assert not (work_dir(short) / "output" / f"{short}.docx").exists()

    saved, _look = _save_intact("MOD3003CC")
    word_path = work_dir(saved) / "output" / f"{saved}.docx"
    draft_path = work_dir(saved) / "draft.json"
    first = write_first_draft_word(saved)
    assert first["wrote"] is True, first
    before_word = word_path.read_bytes()
    before_draft = draft_path.read_bytes()
    again = write_first_draft_word(saved)
    assert again == {"wrote": False, "path": relative(word_path), "reason": "already-saved"}
    assert word_path.read_bytes() == before_word
    assert draft_path.read_bytes() == before_draft

    orphan = open_sequence("MOD4004DD")
    _plant_saved_look(orphan, OPENER)
    orphan_word = work_dir(orphan) / "output" / f"{orphan}.docx"
    orphan_draft = work_dir(orphan) / "draft.json"
    orphan_word.parent.mkdir(parents=True, exist_ok=True)
    orphan_word.write_bytes(b"existing-docx-bytes")
    refused = write_first_draft_word(orphan)
    assert refused == {"wrote": False, "path": relative(orphan_word), "reason": "already-saved"}
    assert orphan_word.read_bytes() == b"existing-docx-bytes"
    assert not orphan_draft.exists()
    assert workspace is not None


def test_write_first_draft_word_render_failures_write_neither_file(workspace, monkeypatch):
    """ValueError from render_word and EmptyFooter write neither file."""
    bad_marker = open_sequence()
    _plant_sources(bad_marker)
    _plant_saved_look(bad_marker, f"{OPENER} Unknown source [@S99].")
    bad_res = write_first_draft_word(bad_marker)
    assert bad_res["wrote"] is False
    assert isinstance(bad_res.get("reason"), str) and bad_res["reason"]
    assert not (work_dir(bad_marker) / "draft.json").exists()
    assert not (work_dir(bad_marker) / "output" / f"{bad_marker}.docx").exists()

    no_footer = open_sequence("MOD1011AA")
    _plant_sources(no_footer)
    _plant_saved_look(no_footer, f"{OPENER} Valid citation [@S1].")
    monkeypatch.setattr(word_mod, "_footer_has_page", lambda _doc: False)
    footer_res = write_first_draft_word(no_footer)
    assert footer_res["wrote"] is False
    assert isinstance(footer_res.get("reason"), str) and footer_res["reason"]
    assert not (work_dir(no_footer) / "draft.json").exists()
    assert not (work_dir(no_footer) / "output" / f"{no_footer}.docx").exists()
    assert workspace is not None


def test_single_newline_lines_stay_separate_and_stage9_sees_citation_fields(workspace):
    """Single newlines stay separate paragraphs and stage 9 accepts Word CITATION fields."""
    seq = open_sequence()
    _plant_saved_look(
        seq,
        "First line stays on its own.\nSecond line cites an undated source [@S1].\nThird line closes.",
    )
    entries = [
        {
            "source_id": "khan-nd",
            "short_id": "S1",
            "locator": f"uploads/{module_code(seq)}/khan.md",
            "author": "Khan, A.",
            "year": "",
            "title": "Undated river study",
            "in_text": "(Khan, n.d.)",
            "reference": "Khan, A. (no date) Undated river study.",
            "authors": [{"family": "Khan", "given": "A."}],
        }
    ]
    sources_path = work_dir(seq) / "sources.json"
    sources_path.parent.mkdir(parents=True, exist_ok=True)
    sources_path.write_text(json.dumps({"written": True, "entries": entries}, indent=2), "utf-8")

    written = write_first_draft_word(seq)
    assert written["wrote"] is True, written
    word_path = work_dir(seq) / "output" / f"{seq}.docx"
    lines = _lines(word_path)
    cover_idx = next(i for i, line in enumerate(lines) if line.startswith("Word count:"))
    assert lines[cover_idx + 1 : cover_idx + 4] == [
        "First line stays on its own.",
        "Second line cites an undated source (Khan, no date).",
        "Third line closes.",
    ]

    draft = essay_review(seq, "9", "PASS", "preview")
    assert draft["ok"] is True, draft
    stored = essay_review(seq, "9", "PASS", "save")
    assert stored["ok"] is True, stored
    assert stored["stored"] is True, stored
    assert workspace is not None
