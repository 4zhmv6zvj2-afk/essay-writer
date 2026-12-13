"""Module sequence end-to-end. Stage 10 Word cover and References on a report sequence.

AC1: report Word cover carries module or sequence id, assignment title, and counted words
when the brief stayed silent on the title page.
AC2: References list is non-empty when the body cites gathered sources, including after
a body-only pack recovery from the sequence Word file.
AC3: the shared stage 10 path calls write_docx, word_manifest, and cover_lines
for this sequence.
"""

from pathlib import Path

from docx import Document
from helpers import (
    ESSAY,
    card_digest_for,
    mac_handoff_sequence_dir,
    open_sequence,
    pack,
    plant_review_word_hash,
    report_sections,
    write_upload,
)

from essay_writer.research.research import essay_research_summary
from essay_writer.stages.late_chain import write_stage10
from essay_writer.word.validate import essay_pack_validate, inspect_pack
from essay_writer.word.word import cover_lines, write_docx
from essay_writer.workspace.paths import essay_dir, work_dir

MODULE = ESSAY
TOPIC = "How should the firm manage corridor risk?"
ASSIGNMENT = "Individual supply chain report"
BAND = "High Distinction"
REPORT_BRIEF = (
    "Genre: report\n"
    f"Question: How should the firm manage corridor risk?\n"
    f"Assignment title: {ASSIGNMENT}\n"
)
SCHEME = "High Distinction (80-100): the question is answered with evidence.\n"


def _brief() -> None:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(REPORT_BRIEF, encoding="utf-8")
    (folder / "mark-scheme.md").write_text(SCHEME, encoding="utf-8")


def _paragraphs(path: Path) -> list[str]:
    return [
        paragraph.text.strip()
        for paragraph in Document(str(path)).paragraphs
        if paragraph.text.strip()
    ]


def _cover(path: Path) -> list[str]:
    document = Document(str(path))
    lines: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        if paragraph.style is not None and paragraph.style.name.startswith("Heading"):
            break
        lines.append(text)
    return lines


def _references_body(path: Path) -> list[str]:
    texts = _paragraphs(path)
    if "References" not in texts:
        return []
    index = texts.index("References")
    return texts[index + 1 :]


def _report_pack(seq: str) -> dict:
    cite_hasan = "[@S1]"
    cite_imma = "[@S2]"
    body = pack(seq)
    body["assessment"] = ASSIGNMENT
    body["sections"] = report_sections(
        f"{BAND}. Corridor risk is material {cite_hasan}.",
        f"One named chain is in scope {cite_imma}.",
        f"Evidence supports the finding {cite_hasan}.",
        f"The conclusion follows the sources {cite_imma}.",
    )
    body["sources"] = [
        {
            "id": "src-hasan",
            "short_id": "S1",
            "origin": "upload",
            "locator": f"uploads/{MODULE}/hasan.md",
            "author": "Hasan and Sarker",
            "year": "2023",
            "title": "Corridor risk is material for the chain",
            "quote": "Corridor risk is material for the chain.",
        },
        {
            "id": "src-imma",
            "short_id": "S2",
            "origin": "upload",
            "locator": f"uploads/{MODULE}/immadisetty.md",
            "author": "Immadisetty",
            "year": "2022",
            "title": "One named chain is in scope for the report",
            "quote": "One named chain is in scope for the report.",
        },
    ]
    return body


def _confirm_research(seq: str, body: dict) -> None:
    sources = body["sources"]
    draft = essay_research_summary(seq, TOPIC, "preview", sources)
    assert draft["ok"] is True, draft
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        sources,
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )


def test_report_stage10_cover_has_house_fields(workspace, monkeypatch, tmp_path):
    """AC1. Silent title-page brief still prints id, assignment title, and counted words."""
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    write_upload(
        workspace,
        MODULE,
        "hasan.md",
        (
            "Hasan and Sarker (2023) How should the firm manage corridor risk? "
            "Corridor risk is material for the chain.\n"
        ),
    )
    write_upload(
        workspace,
        MODULE,
        "immadisetty.md",
        (
            "Immadisetty (2022) How should the firm manage corridor risk? "
            "One named chain is in scope for the report.\n"
        ),
    )
    parent = open_sequence(MODULE)
    from essay_writer.workspace.projects import essay_sequence_new

    draft = essay_sequence_new(MODULE, "preview", parent=parent)
    assert draft["ok"] is True, draft
    seq = essay_sequence_new(
        MODULE, "save", parent=parent, previewFingerprint=draft["previewFingerprint"]
    )["version_id"]
    assert seq.endswith("-2")

    body = _report_pack(seq)
    _confirm_research(seq, body)
    draft_validate = essay_pack_validate(seq, body, "preview")
    assert draft_validate["ok"] is True, draft_validate
    confirmed = essay_pack_validate(seq, body, "save")
    assert confirmed["ok"] is True, confirmed

    report = inspect_pack(seq, body)
    cover = cover_lines(seq, body, report)
    assert seq in cover
    assert ASSIGNMENT in cover
    assert any(line.startswith("Word count:") for line in cover)

    stage_path = work_dir(seq) / "output" / f"{seq}.docx"
    write_docx(seq, body, report, stage_path)
    plant_review_word_hash(seq, stage_path)
    from essay_writer.workspace.state import load_state, save_state

    state = load_state(seq)
    state.pop("saved_pack", None)
    save_state(seq, state)

    final = write_stage10(seq)
    assert final.get("refused") != "title-page", final
    assert final["sequence_written"] is True, final
    assert final["copied"] is True, final

    for path in (stage_path, mac_handoff_sequence_dir(documents, seq) / f"{MODULE}-final.docx"):
        lines = _cover(path)
        assert seq in lines
        assert ASSIGNMENT in lines
        assert any(item.startswith("Word count:") for item in lines)


def test_stage10_references_follow_gathered_cites(workspace, monkeypatch, tmp_path):
    """AC2. Harvard entries print when the pack body was recovered without sources."""
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    write_upload(
        workspace,
        MODULE,
        "hasan.md",
        (
            "Hasan and Sarker (2023) How should the firm manage corridor risk? "
            "Corridor risk is material for the chain.\n"
        ),
    )
    write_upload(
        workspace,
        MODULE,
        "immadisetty.md",
        (
            "Immadisetty (2022) How should the firm manage corridor risk? "
            "One named chain is in scope for the report.\n"
        ),
    )
    seq = open_sequence(MODULE)
    body = _report_pack(seq)
    _confirm_research(seq, body)
    draft_validate = essay_pack_validate(seq, body, "preview")
    assert draft_validate["ok"] is True, draft_validate
    essay_pack_validate(seq, body, "save")

    report = inspect_pack(seq, body)
    stage_path = work_dir(seq) / "output" / f"{seq}.docx"
    write_docx(seq, body, report, stage_path)
    plant_review_word_hash(seq, stage_path)

    from essay_writer.workspace.state import load_state, save_state

    state = load_state(seq)
    state["saved_pack"] = {
        "essay_id": seq,
        "title": "Draft",
        "referencing": "harvard",
        "conclusion": "noted",
        "sections": body["sections"],
    }
    save_state(seq, state)

    final = write_stage10(seq)
    assert final["ok"] is True, final
    refs = _references_body(stage_path)
    joined = "\n".join(refs)
    assert "Hasan" in joined
    assert "Immadisetty" in joined
    assert refs, refs


def _report_sequence_before_stage10(workspace, monkeypatch, tmp_path) -> str:
    """Same report sequence as the stage 10 cover test, stopped before stage 10."""
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    write_upload(
        workspace,
        MODULE,
        "hasan.md",
        (
            "Hasan and Sarker (2023) How should the firm manage corridor risk? "
            "Corridor risk is material for the chain.\n"
        ),
    )
    write_upload(
        workspace,
        MODULE,
        "immadisetty.md",
        (
            "Immadisetty (2022) How should the firm manage corridor risk? "
            "One named chain is in scope for the report.\n"
        ),
    )
    parent = open_sequence(MODULE)
    from essay_writer.workspace.projects import essay_sequence_new

    draft = essay_sequence_new(MODULE, "preview", parent=parent)
    assert draft["ok"] is True, draft
    seq = essay_sequence_new(
        MODULE, "save", parent=parent, previewFingerprint=draft["previewFingerprint"]
    )["version_id"]
    assert seq.endswith("-2")

    body = _report_pack(seq)
    _confirm_research(seq, body)
    draft_validate = essay_pack_validate(seq, body, "preview")
    assert draft_validate["ok"] is True, draft_validate
    confirmed = essay_pack_validate(seq, body, "save")
    assert confirmed["ok"] is True, confirmed

    report = inspect_pack(seq, body)
    cover = cover_lines(seq, body, report)
    assert seq in cover
    assert ASSIGNMENT in cover
    assert any(line.startswith("Word count:") for line in cover)

    stage_path = work_dir(seq) / "output" / f"{seq}.docx"
    write_docx(seq, body, report, stage_path)
    plant_review_word_hash(seq, stage_path)
    from essay_writer.workspace.state import load_state, save_state

    state = load_state(seq)
    state.pop("saved_pack", None)
    save_state(seq, state)
    return seq


def test_ac3_build_covered_on_shared_stage10_path(workspace, monkeypatch, tmp_path):
    """AC3. write_docx and cover_lines build the sequence file; stage 10 runs word_manifest and copies."""
    import sys

    import essay_writer.word.word as word_module
    from essay_writer.stages import late_chain

    real_write_docx = word_module.write_docx
    real_word_manifest = word_module.word_manifest
    real_cover_lines = word_module.cover_lines
    real_copy = late_chain.copy_final_word
    seen_write_docx: list[str] = []
    seen_word_manifest: list[str] = []
    seen_cover_lines: list[str] = []
    seen_copy: list[str] = []

    def write_docx_spy(essay_id, *args, **kwargs):
        seen_write_docx.append(str(essay_id))
        return real_write_docx(essay_id, *args, **kwargs)

    def word_manifest_spy(essay_id, *args, **kwargs):
        seen_word_manifest.append(str(essay_id))
        return real_word_manifest(essay_id, *args, **kwargs)

    def cover_lines_spy(essay_id, *args, **kwargs):
        seen_cover_lines.append(str(essay_id))
        return real_cover_lines(essay_id, *args, **kwargs)

    def copy_spy(essay_id, source, **kwargs):
        seen_copy.append(str(essay_id))
        return real_copy(essay_id, source, **kwargs)

    this_mod = sys.modules[__name__]
    monkeypatch.setattr(this_mod, "write_docx", write_docx_spy)
    monkeypatch.setattr(this_mod, "cover_lines", cover_lines_spy)
    monkeypatch.setattr("essay_writer.word.word.write_docx", write_docx_spy)
    monkeypatch.setattr("essay_writer.word.word.cover_lines", cover_lines_spy)
    seq = _report_sequence_before_stage10(workspace, monkeypatch, tmp_path)
    assert seq in seen_write_docx
    assert seq in seen_cover_lines

    seen_write_docx.clear()
    monkeypatch.setattr("essay_writer.word.word.word_manifest", word_manifest_spy)
    monkeypatch.setattr(late_chain, "copy_final_word", copy_spy)
    stage_path = work_dir(seq) / "output" / f"{seq}.docx"
    before = stage_path.read_bytes()

    final = write_stage10(seq)
    assert final.get("refused") != "title-page", final
    assert final["sequence_written"] is True, final
    assert final["copied"] is True, final
    assert seen_write_docx == []
    assert seq in seen_word_manifest, seen_word_manifest
    assert seq in seen_copy, seen_copy
    assert stage_path.read_bytes() == before
