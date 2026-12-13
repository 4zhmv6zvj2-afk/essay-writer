"""Focused regression tests for production MCP bugs uncovered by E2E angry paths.

Each test targets one minimal repro seam with negative-context and joint-state
guards per ``CODING_STANDARDS.md``:

1. ``writing_sheet.extract_writing_sheet`` when both ``[End section guide]`` and
   ``Your draft:`` are deleted in one section (plus shading/prose negative guards).
2. ``stage_run.essay_stage`` Stage 9 save refusing while Stage 9 reviewer ``FAIL``
   stands (leaving Stage 9 unsaved so recovery can succeed after PASS).
3. ``new_version.choose_paper`` on a cloned sequence whose parent used local uploads
   (``sources.json`` without ``download-run.json``), preserving ``inherited_locks``.
4. ``stage_run.essay_stage`` Stage 7 ``"all fine"`` save succeeding when the Stage 6
   Word document already contains Harvard citations and a ``References`` section,
   while still refusing bare citations or reference lines authored in ``look`` or
   custom ``edited``.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from helpers import (
    add_citation_field,
    open_sequence,
    picked,
    plant_gathered_source,
    plant_stage6_pass_record,
    write_upload,
)

from essay_writer.citations.harvard import format_reference
from essay_writer.research.saved_sources import receive_sources
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import load_pointer
from essay_writer.stages.writing_basics import STAGE_ORDER
from essay_writer.word.review import essay_review
from essay_writer.word.writing_sheet import (
    DRAFT_LABEL,
    DRAFT_PLACEHOLDER,
    GUIDE_END_MARKER,
    GUIDE_START_MARKER,
    build_writing_sheet,
    extract_writing_sheet,
)
from essay_writer.workspace.paths import essay_dir, relative, sequence_dir, work_dir
from essay_writer.workspace.projects import essay_sequence_new
from essay_writer.workspace.state import load_state, save_state


def _remove_para(para: Any) -> None:
    parent = para._element.getparent()
    if parent is not None:
        parent.remove(para._element)


def _shade_paragraph(para: Any, fill: str) -> None:
    p_pr = para._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    p_pr.append(shd)


def test_writing_sheet_recovers_prose_when_both_guide_end_and_draft_label_deleted() -> None:
    """Deleting BOTH [End section guide] and Your draft: still extracts prose and guards negative cases."""
    raw = build_writing_sheet(
        title="Urban Heat Sheet",
        sections=[
            {
                "heading": "Canopy Cooling",
                "bullets": ["Explain tree canopy cooling."],
                "sources": ["@S1"],
            },
            {
                "heading": "Empty Section",
                "bullets": ["Discuss transit shade."],
                "sources": ["@S2"],
            },
            {
                "heading": "Highlighted Prose",
                "bullets": ["Mention funding equity."],
                "sources": ["@S3"],
            },
        ],
    )
    doc = Document(io.BytesIO(raw))
    current = ""
    for para in list(doc.paragraphs):
        style = para.style.name if para.style is not None else ""
        text = para.text.strip()
        if style == "Heading 1":
            current = text
            continue
        if current in {"Canopy Cooling", "Empty Section"} and text in {
            GUIDE_END_MARKER,
            DRAFT_LABEL,
        }:
            _remove_para(para)
            continue
        if text == DRAFT_PLACEHOLDER:
            if current == "Canopy Cooling":
                para.text = "Street tree canopy cooled afternoon walkways by two degrees [@S1]."
            elif current == "Highlighted Prose":
                para.text = (
                    'Student highlighted prose mentioning [Section guide] and "Your draft:" '
                    "inside an ordinary sentence [@S3]."
                )
                # Different non-guide fill color must NOT be treated as a guide box.
                _shade_paragraph(para, "FFF2CC")
            # Empty Section leaves DRAFT_PLACEHOLDER untouched.
    buf = io.BytesIO()
    doc.save(buf)

    extracted = extract_writing_sheet(buf.getvalue())
    by_heading = {sec["heading"]: sec["paragraphs"] for sec in extracted["sections"]}

    assert by_heading["Canopy Cooling"] == [
        "Street tree canopy cooled afternoon walkways by two degrees [@S1]."
    ]
    assert by_heading["Empty Section"] == []
    assert extracted["empty_sections"] == ["Empty Section"]
    assert by_heading["Highlighted Prose"] == [
        'Student highlighted prose mentioning [Section guide] and "Your draft:" '
        "inside an ordinary sentence [@S3]."
    ]
    assert "Explain tree canopy cooling." not in extracted["markdown"]
    assert "Discuss transit shade." not in extracted["markdown"]
    assert "Mention funding equity." not in extracted["markdown"]

    # Negative guard: plain unshaded synthetic doc still honours explicit [Section guide]..[End section guide].
    plain = Document()
    plain.add_heading("Manual Section", level=1)
    plain.add_paragraph(GUIDE_START_MARKER)
    plain.add_paragraph("- Unshaded guide line should stay stripped")
    plain.add_paragraph(GUIDE_END_MARKER)
    plain.add_paragraph("Plain manual student prose stays intact.")
    plain_buf = io.BytesIO()
    plain.save(plain_buf)
    plain_out = extract_writing_sheet(plain_buf.getvalue())
    assert plain_out["sections"][0]["paragraphs"] == ["Plain manual student prose stays intact."]


def _advance_to_stage(
    seq: str,
    stop_stage: str,
    *,
    stage1_look: str | None = None,
    stage5_look: str | None = None,
) -> None:
    for stage in STAGE_ORDER:
        if stage == stop_stage:
            return
        if stage == "1" and stage1_look is not None:
            look = stage1_look
        elif stage == "5" and stage5_look is not None:
            look = stage5_look
        else:
            look = f"Kept. Stage {stage} progress note."
        draft = essay_stage(seq, stage, "preview", look)
        assert draft["ok"] is True, (stage, draft)
        if stage == "annotated-bibliography":
            plant_gathered_source(seq)
        if stage == "5":
            continue
        if stage == "6":
            plant_stage6_pass_record(seq)
        if stage == "7":
            answered = essay_stage(
                seq,
                "7",
                "preview",
                "Kept. Stage 7 edit note.",
                answers="Add one sentence.",
                edited="Added one clear sentence on heat equity.",
                webCheck={"currency": True, "tone": True, "clarity": True},
            )
            assert answered["ok"] is True, answered
            saved7 = essay_stage(seq, "7", "save", **picked(answered))
            assert saved7["stored"] is True, saved7
            continue
        saved = essay_stage(seq, stage, "save", look, **picked(draft))
        assert saved["stored"] is True, (stage, saved)


def test_stage9_save_refuses_while_stage9_reviewer_fail_stands_and_recovers_on_pass(
    workspace: Path,
) -> None:
    """Stage 9 save refuses cleanly when Stage 9 reviewer FAIL stands and succeeds after PASS."""
    module = "MOD1011AA"
    brief_dir = essay_dir(module)
    brief_dir.mkdir(parents=True, exist_ok=True)
    (brief_dir / "brief.md").write_text(
        "Genre: essay\nQuestion: How can cities reduce heat risk?\n",
        encoding="utf-8",
    )
    seq = open_sequence(module)
    _advance_to_stage(
        seq,
        "9",
        stage1_look=(
            "Format: essay.\nQuestion: How can cities reduce heat risk?\n"
            "The essay evaluates municipal cooling strategies using Harvard references."
        ),
        stage5_look=(
            "## Introduction\n\n"
            "This essay evaluates how cities reduce heat risk when councils combine urban tree "
            "canopy with cool roofs [@S1]."
        ),
    )

    # Write a minimal valid rendered Word file with a citation field and References section.
    write_upload(
        workspace,
        module,
        "patel.md",
        "Patel, R. (2022) 'Urban cooling', Climate Journal, 1(1), pp. 1-5. doi:10.5555/c1\n"
        "Cities reduce heat risk with tree canopy.\n",
    )
    src = {
        "id": "src-patel",
        "origin": "upload",
        "locator": f"uploads/{module}/patel.md",
        "author": "Patel, R.",
        "year": "2022",
        "title": "Urban cooling",
        "container": "Climate Journal",
        "volume": "1",
        "issue": "1",
        "pages": "1-5",
        "doi": "10.5555/c1",
    }
    note_path = work_dir(seq) / "output" / "reviews" / "src-patel.md"
    note_path.parent.mkdir(parents=True, exist_ok=True)
    note_path.write_text("Critical note.\n", encoding="utf-8")
    presented = receive_sources(seq, [src], {"src-patel": relative(note_path)})
    entry = next(e for e in presented["entries"] if e["source_id"] == "src-patel")

    doc = Document()
    para = doc.add_paragraph(
        "This essay examines how cities reduce heat risk. Tree canopy lowers temperatures "
    )
    add_citation_field(para, ' CITATION "src-patel" ', "(Patel, 2022)")
    para.add_run(".")
    doc.add_heading("References", level=1)
    ref_p = doc.add_paragraph()
    for chunk, is_italic in format_reference(entry).runs:
        run = ref_p.add_run(chunk)
        run.italic = bool(is_italic)
    out_docx = work_dir(seq) / "output" / f"{seq}.docx"
    out_docx.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_docx))

    # Stage 9 reviewer records FAIL.
    fail_prev = essay_review(seq, "9", "FAIL", "preview", constitution="Needs stronger link.")
    assert fail_prev["ok"] is True, fail_prev
    fail_save = essay_review(seq, "9", "FAIL", "save", constitution="Needs stronger link.")
    assert fail_save["ok"] is True and fail_save["stored"] is True, fail_save

    # Attempting to save Stage 9 while FAIL stands must refuse and keep Stage 9 open.
    s9_prev = essay_stage(seq, "9", "preview", "Checking stage 9 note.")
    assert s9_prev["ok"] is True, s9_prev
    s9_blocked = essay_stage(seq, "9", "save", "Checking stage 9 note.", **picked(s9_prev))
    assert s9_blocked["ok"] is False, s9_blocked
    assert s9_blocked.get("refused") == "eqr", s9_blocked
    assert s9_blocked.get("eqr") == "FAIL", s9_blocked
    assert s9_blocked.get("stored") is not True, s9_blocked
    ptr = load_pointer(seq)
    assert ptr["current"] == "9", ptr
    assert "9" not in ptr["saved"], ptr

    # After Stage 9 reviewer records PASS, Stage 9 save succeeds and advances to Stage 10.
    pass_prev = essay_review(
        seq, "9", "PASS", "preview", constitution="How can cities reduce heat risk?"
    )
    assert pass_prev["ok"] is True, pass_prev
    pass_save = essay_review(
        seq, "9", "PASS", "save", constitution="How can cities reduce heat risk?"
    )
    assert pass_save["ok"] is True and pass_save["stored"] is True, pass_save

    s9_ok_prev = essay_stage(seq, "9", "preview", "Final check passed after revision.")
    assert s9_ok_prev["ok"] is True, s9_ok_prev
    s9_ok_save = essay_stage(
        seq, "9", "save", "Final check passed after revision.", **picked(s9_ok_prev)
    )
    assert s9_ok_save["ok"] is True and s9_ok_save["stored"] is True, s9_ok_save
    assert s9_ok_save["current"] == "10", s9_ok_save


def test_choose_paper_on_local_upload_clone_uses_sources_json_and_preserves_inherited_locks(
    workspace: Path,
) -> None:
    """paperChoice works on a local-upload clone without download-run.json and keeps inherited_locks."""
    module = "MOD2011AA"
    brief_dir = essay_dir(module)
    brief_dir.mkdir(parents=True, exist_ok=True)
    (brief_dir / "brief.md").write_text(
        "Genre: essay\nQuestion: How do urban wetlands reduce flood damage?\n",
        encoding="utf-8",
    )
    parent = open_sequence(module)
    for stage in ("1", "2", "3"):
        prev = essay_stage(parent, stage, "preview", f"Parent stage {stage} lock note.")
        saved = essay_stage(
            parent, stage, "save", f"Parent stage {stage} lock note.", **picked(prev)
        )
        assert saved["stored"] is True

    uploads = workspace / "uploads" / module
    uploads.mkdir(parents=True, exist_ok=True)
    keep_pdf = uploads / "keep.pdf"
    drop_pdf = uploads / "drop.pdf"
    pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    keep_pdf.write_bytes(pdf_bytes)
    drop_pdf.write_bytes(pdf_bytes)

    keep_src = {
        "id": "src-keep",
        "origin": "upload",
        "locator": f"uploads/{module}/keep.pdf",
        "author": "Alice Example",
        "year": "2022",
        "title": "Wetland flood retention",
        "doi": "10.5555/wetland-keep",
        "url": "https://example.org/wetland-keep",
    }
    drop_src = {
        "id": "src-drop",
        "origin": "upload",
        "locator": f"uploads/{module}/drop.pdf",
        "author": "Bob Example",
        "year": "2021",
        "title": "Older culvert study",
        "doi": "10.5555/wetland-drop",
        "url": "https://example.org/wetland-drop",
    }
    state = load_state(parent)
    state["research"] = {
        "summary": {"topic": "wetlands", "sources": [keep_src, drop_src]},
        "full": {"topic": "wetlands", "sources": [keep_src, drop_src]},
    }
    save_state(parent, state)
    receive_sources(parent, [keep_src, drop_src], {})
    assert not (sequence_dir(module, 1) / "download-run.json").exists()

    parent_sources_before = (work_dir(parent) / "sources.json").read_bytes()
    parent_state_before = (work_dir(parent) / "state.json").read_bytes()

    v_prev = essay_sequence_new(module, "preview", parent=parent)
    assert v_prev["ok"] is True
    v_save = essay_sequence_new(
        module, "save", parent=parent, previewFingerprint=v_prev["previewFingerprint"]
    )
    assert v_save["ok"] is True
    child = str(v_save["version_id"])

    roll_before = json.loads((work_dir(child) / "roll-forward.json").read_text(encoding="utf-8"))
    locks_before = roll_before.get("inherited_locks")
    assert isinstance(locks_before, list) and len(locks_before) == 2

    kept = essay_stage(
        child,
        "annotated-bibliography",
        paperChoice={"paper": keep_src["doi"], "choice": "keep"},
    )
    assert kept["ok"] is True and kept["choice"] == "keep", kept

    dropped = essay_stage(
        child,
        "annotated-bibliography",
        paperChoice={"paper": drop_src["doi"], "choice": "drop"},
    )
    assert dropped["ok"] is True and dropped["choice"] == "drop", dropped
    assert dropped["unlisted"] is True and dropped["file_kept"] is True

    # Unknown paper must still refuse cleanly.
    unknown = essay_stage(
        child,
        "annotated-bibliography",
        paperChoice={"paper": "10.5555/nonexistent", "choice": "drop"},
    )
    assert unknown["ok"] is False and unknown["refused"] == "papers", unknown

    # Joint-state check: inherited_locks survived in roll-forward.json.
    roll_after = json.loads((work_dir(child) / "roll-forward.json").read_text(encoding="utf-8"))
    assert roll_after.get("inherited_locks") == locks_before

    # Child sources.json pruned drop_src while keeping keep_src and monotonic short_ids_issued.
    child_sources = json.loads((work_dir(child) / "sources.json").read_text(encoding="utf-8"))
    assert [e["source_id"] for e in child_sources["entries"]] == ["src-keep"]
    assert child_sources["short_ids_issued"] == 2
    assert drop_pdf.read_bytes() == pdf_bytes

    # Parent sequence untouched.
    assert (work_dir(parent) / "sources.json").read_bytes() == parent_sources_before
    assert (work_dir(parent) / "state.json").read_bytes() == parent_state_before


def test_stage7_all_fine_save_succeeds_with_harvard_references_and_still_blocks_model_cites(
    workspace: Path,
) -> None:
    """Stage 7 'all fine' save tolerates rendered Stage 6 .docx refs while still blocking model cites."""
    module = "MOD3011AA"
    seq = open_sequence(module)
    _advance_to_stage(seq, "7")

    # Write a realistic Stage 6 .docx with rendered author-year citation and Harvard References.
    doc = Document()
    doc.add_paragraph("Equitable Municipal Heat Adaptation")
    doc.add_heading("Introduction", level=1)
    doc.add_paragraph(
        "Street tree canopy reduced peak afternoon air temperatures across dense blocks (Smith, 2020)."
    )
    doc.add_heading("References", level=1)
    doc.add_paragraph(
        "Smith, J. (2020) 'Urban tree canopy cooling', Journal of Urban Climate, 12(1), pp. 14-29. "
        "Available at: https://example.org/papers/src-1 (Accessed: 10 May 2026)."
    )
    out_docx = work_dir(seq) / "output" / f"{seq}.docx"
    out_docx.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_docx))

    ask7 = essay_stage(seq, "7", "preview", "Ready for Stage 7 review.")
    assert ask7["ok"] is True and ask7["questions"], ask7

    # Negative guard 1: bare author-year citation in look MUST still be refused.
    bad_look = essay_stage(
        seq,
        "7",
        "preview",
        "All fine per (Smith, 2020).",
        answers="all fine",
    )
    assert bad_look["ok"] is False and bad_look.get("refused") == "author-year", bad_look

    # Negative guard 2: custom model-authored edited carrying reference lines MUST still be refused.
    bad_edited = essay_stage(
        seq,
        "7",
        "preview",
        "No changes needed.",
        answers="all fine",
        edited=(
            "References\n"
            "Smith, J. (2020) 'Urban tree canopy cooling', Journal of Urban Climate, 12(1), pp. 14-29."
        ),
    )
    assert bad_edited["ok"] is False and bad_edited.get("refused") == "references-from-model", (
        bad_edited
    )

    # Genuine 'all fine' (omitting edited and webCheck) previews and saves cleanly to Stage 8.
    ok_prev = essay_stage(
        seq,
        "7",
        "preview",
        "Draft confirmed fine with no changes requested.",
        answers="all fine",
    )
    assert ok_prev["ok"] is True and ok_prev["stored"] is False, ok_prev
    ok_save = essay_stage(seq, "7", "save", **picked(ok_prev))
    assert ok_save["ok"] is True and ok_save["stored"] is True, ok_save
    assert ok_save["current"] == "8", ok_save
