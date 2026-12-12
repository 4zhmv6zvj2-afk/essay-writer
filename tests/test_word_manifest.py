"""Shared Word door for stages 6, 7, 9, and 10.

AC1: Stage 6 render_word uses word_manifest, the same cover and references
entry Stage 10 uses.
AC2: Stage 7 and Stage 9 Word writes call that same entry. They do not keep
a second pack builder.
AC3: A body-only pack still prints the house cover (sequence id, brief Title,
counted words) and the Reference List when cites exist.
"""

from pathlib import Path

from docx import Document
from helpers import (
    ESSAY,
    card_digest_for,
    marker_pack,
    open_sequence,
    pack,
    plant_reviewed_word,
    report_sections,
    write_upload,
)
from helpers import (
    TOPIC as CORRIDOR_TOPIC,
)

from essay_writer.research.research import essay_research_summary
from essay_writer.stages.late_chain import write_stage10
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word, word_manifest
from essay_writer.workspace.paths import essay_dir, work_dir
from essay_writer.workspace.state import load_state

MODULE = ESSAY
TOPIC = "How should the firm manage corridor risk?"
BRIEF_TITLE = "How can a mid-size retailer manage supply risk?"
REPORT_BRIEF = f"Genre: report\nQuestion: {TOPIC}\nTitle: {BRIEF_TITLE}\n"
SCHEME = "High Distinction (80-100): the question is answered with evidence.\n"


def _brief() -> None:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(REPORT_BRIEF, encoding="utf-8")
    (folder / "mark-scheme.md").write_text(SCHEME, encoding="utf-8")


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
    texts = [
        paragraph.text.strip()
        for paragraph in Document(str(path)).paragraphs
        if paragraph.text.strip()
    ]
    if "References" not in texts:
        return []
    return texts[texts.index("References") + 1 :]


def _report_pack(seq: str) -> dict:
    cite_hasan = "[@S1]"
    cite_imma = "[@S2]"
    body = pack(seq)
    body["assessment"] = "Individual supply chain report"
    body["sections"] = report_sections(
        f"High Distinction. This report asks how the firm should manage corridor risk {cite_hasan}.",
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


def _spy(monkeypatch):
    seen: list[str] = []
    real = word_manifest

    def spy(essay_id, pack, **kwargs):
        seen.append(str(essay_id))
        return real(essay_id, pack, **kwargs)

    monkeypatch.setattr("essay_writer.word.word.word_manifest", spy)
    return seen


def test_stage6_render_word_uses_shared_cover_refs_door(workspace, monkeypatch):
    """AC1. Stage 6 render_word and Stage 10 call the same word_manifest door."""
    seen = _spy(monkeypatch)
    seq = open_sequence(MODULE)
    body = pack(seq)
    preview = essay_pack_render_word(seq, body, "preview", stage="6")
    assert seen == [seq]
    prepared, report = word_manifest(seq, body)
    assert preview["cover"] == report["cover"]
    assert preview["references"] == report["references"]
    assert prepared["essay_id"] == seq


def test_stage7_and_stage9_use_the_same_door(workspace, monkeypatch):
    """AC2. Stage 7 uses word_manifest, and stage 9 preview is refused."""
    seen = _spy(monkeypatch)
    seq = open_sequence(MODULE)
    body = pack(seq)
    from essay_writer.stages.stage7 import load_stage7, save_stage7

    stage7 = load_stage7(seq)
    stage7["edited"] = True
    save_stage7(seq, stage7)
    preview7 = essay_pack_render_word(seq, body, "preview", stage="7")
    preview9 = essay_pack_render_word(seq, body, "preview", stage="9")
    assert seen == [seq, seq]
    _, report = word_manifest(seq, body)
    assert preview7["cover"] == report["cover"]
    assert preview7["references"] == report["references"]
    assert preview9["ok"] is False
    assert preview9["refused"] == "stage"
    assert preview9["wrote"] is False


def test_omitted_stage_is_refused_and_writes_nothing(workspace):
    """Omitting stage returns the stage refusal, writes no Word file, and stores no pack."""
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: report\nQuestion: {CORRIDOR_TOPIC}\n",
        encoding="utf-8",
    )
    write_upload(workspace, MODULE)
    seq = open_sequence(MODULE)
    body = marker_pack(MODULE)
    assert essay_research_summary(seq, CORRIDOR_TOPIC, "preview", body["sources"])["ok"] is True
    assert (
        essay_research_summary(
            seq,
            CORRIDOR_TOPIC,
            "save",
            body["sources"],
            previewFingerprint=card_digest_for(seq, "essay_research_summary"),
        )["stored"]
        is True
    )
    assert essay_pack_validate(seq, body, "preview")["passed"] is True
    assert essay_pack_validate(seq, body, "save")["recorded_pass"] is True

    target = work_dir(seq) / "output" / f"{seq}.docx"
    assert not target.exists()
    assert load_state(seq).get("saved_pack") is None

    refused9_preview = essay_pack_render_word(seq, body, "preview", stage="9")
    preview = essay_pack_render_word(seq, body, "preview")
    assert preview["ok"] is False
    assert preview["refused"] == "stage"
    assert preview["wrote"] is False
    assert preview["stored"] is False
    assert preview["reason"] == refused9_preview["reason"]
    assert preview["next"] == refused9_preview["next"]

    saved = essay_pack_render_word(seq, body, "save")
    assert saved["ok"] is False
    assert saved["refused"] == "stage"
    assert saved["wrote"] is False
    assert saved["stored"] is False
    assert not target.exists()
    assert load_state(seq).get("saved_pack") is None

    refused9_save = essay_pack_render_word(seq, body, "save", stage="9")
    assert refused9_save["ok"] is False
    assert refused9_save["refused"] == "stage"
    assert refused9_save["wrote"] is False

    preview6 = essay_pack_render_word(seq, body, "preview", stage="6")
    assert preview6["wrote"] is False
    blocked6 = essay_pack_render_word(seq, body, "save", stage="6")
    assert blocked6["ok"] is False
    assert blocked6["refused"] == "eqr"
    assert blocked6["wrote"] is False
    assert not target.exists()
    assert load_state(seq).get("saved_pack") is None


def test_ac3_body_only_pack_keeps_house_cover_and_refs(workspace, monkeypatch, tmp_path):
    """AC3. Body-only recovery still prints sequence id, Title, counted words, and refs."""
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
    full = _report_pack(seq)
    _confirm_research(seq, full)
    draft_validate = essay_pack_validate(seq, full, "preview")
    assert draft_validate["ok"] is True, draft_validate
    essay_pack_validate(seq, full, "save")

    body_only = {
        "essay_id": seq,
        "title": "Draft",
        "referencing": "harvard",
        "conclusion": "noted",
        "sections": full["sections"],
    }
    from essay_writer.workspace.state import load_state, save_state

    state = load_state(seq)
    state["saved_pack"] = body_only
    save_state(seq, state)
    plant_reviewed_word(seq, body_only)

    seen = _spy(monkeypatch)
    final = write_stage10(seq)
    assert seen == [seq]
    assert final.get("refused") != "title-page", final
    assert final["sequence_written"] is True, final

    stage_path = work_dir(seq) / "output" / f"{seq}.docx"
    lines = _cover(stage_path)
    assert seq in lines
    assert BRIEF_TITLE in lines
    assert any(item.startswith("Word count:") for item in lines)
    refs = _references_body(stage_path)
    joined = "\n".join(refs)
    assert "Hasan" in joined
    assert "Immadisetty" in joined

    prepared, report = word_manifest(seq, body_only)
    assert seq in report["cover"]
    assert BRIEF_TITLE in report["cover"]
    assert any(item.startswith("Word count:") for item in report["cover"])
    assert any("Hasan" in item for item in report["references"])
    assert prepared.get("sources")


def test_build_covered_cursor_and_grok_build_share_word_manifest():
    """Grok Bot and Grok Build mount the same Word door. Neither launch writes its own."""
    from essay_writer.server import HANDLERS
    from essay_writer.shells import front_office
    from essay_writer.stages.stage_launch import stage_launch
    from essay_writer.stages.stage_llm import stage_settings

    shared = front_office()["handlers"]
    assert shared is HANDLERS
    assert shared["essay_draft_render_word"] is essay_pack_render_word
    assert front_office()["entry"]["command"] == "essay-writer"
    assert HANDLERS["essay_draft_render_word"] is essay_pack_render_word
    assert stage_launch("10")["settings"]["rules"] == stage_settings("10")["rules"]
