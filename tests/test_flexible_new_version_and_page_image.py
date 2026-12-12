"""Tests for flexible starting steps on essay_version_new and PDF page_image on essay_files."""

from __future__ import annotations

import asyncio
import json
import struct
from pathlib import Path

from docx import Document
from helpers import add_citation_field, open_sequence, write_upload

from essay_writer.citations.harvard import format_reference
from essay_writer.install.antigravity_plugin import render_plugin_rules
from essay_writer.research.saved_sources import receive_sources
from essay_writer.server import build_server
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import load_pointer
from essay_writer.stages.writing_basics import STAGE_ORDER
from essay_writer.word.review import essay_record_fingerprint, essay_review, submit_pass_unlocked
from essay_writer.workspace.files import MAX_PAGE_IMAGE_SIDE, essay_originals
from essay_writer.workspace.paths import essay_dir, relative, sequence_dir, uploads_dir, work_dir
from essay_writer.workspace.projects import essay_sequence_new, save_sequence_state, sequence_id
from essay_writer.workspace.state import load_state, save_state


def _assemble_pdf(objects: dict[int, bytes], *, root_id: int = 1) -> bytes:
    max_id = max(objects)
    out = bytearray(b"%PDF-1.6\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for obj_id in range(1, max_id + 1):
        offsets[obj_id] = len(out)
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(objects[obj_id])
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {max_id + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max_id + 1):
        out.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {max_id + 1} /Root {root_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _multi_page_pdf(pages: list[list[str]], *, media_box: str = "0 0 300 200") -> bytes:
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    }
    page_ids: list[int] = []
    next_id = 4
    for page_lines in pages:
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        ops = ["BT", "/F1 12 Tf", "36 160 Td"]
        for idx, line in enumerate(page_lines):
            if idx > 0:
                ops.append("0 -18 Td")
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"({escaped}) Tj")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1")
        objects[content_id] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [{media_box}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode("ascii")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    return _assemble_pdf(objects)


def _write_docx(path: Path, paragraphs: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    doc.save(str(path))


def _plant_parent_through_stage(
    module: str,
    number: int,
    *,
    last_saved_stage: str,
    with_word: bool = True,
    with_draft: bool = True,
    with_stage7: bool = True,
    embed_seq_id_in_word: bool = False,
) -> str:
    seq = sequence_id(module, number)
    folder = sequence_dir(module, number)
    last_idx = STAGE_ORDER.index(last_saved_stage)
    saved = list(STAGE_ORDER[: last_idx + 1])
    next_current = STAGE_ORDER[last_idx + 1] if last_idx + 1 < len(STAGE_ORDER) else STAGE_ORDER[-1]
    save_sequence_state(
        module,
        number,
        {
            "essay_id": seq,
            "sequence": number,
            "sequence_id": seq,
            "research": {
                "summary": {"topic": "port corridors", "sources": []},
                "full": {"topic": "port corridors", "sources": []},
            },
            "validations": {"digest-parent": {"ok": True}},
            "word": {"wrote": with_word},
            "revisions": [],
            "shelf": {},
        },
    )
    tracking = folder / "tracking"
    tracking.mkdir(parents=True, exist_ok=True)
    files_map: dict[str, str] = {}
    for stage in saved:
        note = tracking / f"{stage}.md"
        note.write_text(f"# Stage {stage}\n\nNote for {seq}.\n", encoding="utf-8")
        files_map[stage] = f"Essay-writer/{module}/versions/{number}/tracking/{stage}.md"
    (tracking / "stage.json").write_text(
        json.dumps(
            {
                "current": next_current,
                "saved": saved,
                "files": files_map,
                "closed": last_saved_stage == "10",
                "revision": 5,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    if with_draft:
        (folder / "draft.json").write_text(
            json.dumps({"essay_id": seq, "title": "Port analysis", "sections": []}, indent=2)
            + "\n",
            encoding="utf-8",
        )
    if with_stage7:
        (tracking / "stage7.json").write_text(
            json.dumps({"edited": True, "questions": ["Clarify scope?"]}, indent=2) + "\n",
            encoding="utf-8",
        )
    if with_word:
        lines = [
            "Port Corridors Analysis",
            "Word count: 40",
            "Ports constrain regional freight flows across terminals [@S1].",
        ]
        if embed_seq_id_in_word:
            lines.append(f"Working reference: {seq}")
        _write_docx(folder / "output" / f"{seq}.docx", lines)
    return seq


def _plant_stage9_pass(
    workspace: Path, module: str, seq: str, *, embed_seq_id: bool = False
) -> str:
    question = "How do coastal ports manage congestion?"
    constitution = f"This is a report. {question}"
    brief_dir = essay_dir(module)
    brief_dir.mkdir(parents=True, exist_ok=True)
    (brief_dir / "brief.md").write_text(
        f"Genre: report\nQuestion: {question}\n",
        encoding="utf-8",
    )
    write_upload(
        workspace,
        module,
        "smith.md",
        "Smith, A.\n2020\nCoastal port congestion\nJournal of Ports\n12\n2\n10-20\n10.1000/ports.1\n"
        "Coastal ports manage congestion through berth scheduling.\n",
    )
    src = {
        "id": "src-1",
        "origin": "upload",
        "locator": f"uploads/{module}/smith.md",
        "author": "Smith, A.",
        "year": "2020",
        "title": "Coastal port congestion",
        "container": "Journal of Ports",
        "volume": "12",
        "issue": "2",
        "pages": "10-20",
        "doi": "10.1000/ports.1",
    }
    folder = work_dir(seq)
    note_dir = folder / "output" / "reviews"
    note_dir.mkdir(parents=True, exist_ok=True)
    note_path = note_dir / "src-1.md"
    note_path.write_text("Critical note.\n", encoding="utf-8")
    state = load_state(seq)
    state["research"] = {"summary": {"sources": [src]}, "full": {"sources": [src]}}
    save_state(seq, state)
    presented = receive_sources(seq, [src], {"src-1": relative(note_path)})
    entry = presented["entries"][0]
    (folder / "draft.json").write_text(
        json.dumps(
            {
                "essay_id": seq,
                "title": "Coastal Port Congestion",
                "sections": [
                    {
                        "heading": "Body",
                        "paragraphs": [
                            "Coastal ports manage congestion by coordinating berth slots [@S1]."
                        ],
                    }
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    doc = Document()
    para = doc.add_paragraph(constitution + " ")
    add_citation_field(para, ' CITATION "src-1" ', "(Smith, 2020)")
    para.add_run(" ")
    if embed_seq_id:
        doc.add_paragraph(f"Sequence tag: {seq}")
    doc.add_heading("References", level=1)
    ref_p = doc.add_paragraph()
    for chunk, is_italic in format_reference(entry).runs:
        run = ref_p.add_run(chunk)
        run.italic = bool(is_italic)
    out_docx = folder / "output" / f"{seq}.docx"
    out_docx.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_docx))

    preview = essay_review(seq, "9", "PASS", "preview", constitution=constitution)
    assert preview["ok"] is True, preview
    saved = essay_review(seq, "9", "PASS", "save", constitution=constitution)
    assert saved["ok"] is True, saved
    assert submit_pass_unlocked(seq)["unlocked"] is True
    return seq


def test_version_new_preview_reports_recommended_and_available_start_stages(workspace):
    module = "FLX1001AA"
    # Fresh module with no parent -> only stage 1 available; later start_stage refused.
    fresh_preview = essay_sequence_new(module, "preview")
    assert fresh_preview["ok"] is True
    assert fresh_preview["recommended_start_stage"] == "1"
    assert fresh_preview["available_start_stages"] == ["1"]
    assert fresh_preview["start_stage"] == "1"
    assert isinstance(fresh_preview["previewFingerprint"], str)

    refused_fresh = essay_sequence_new(module, "preview", start_stage="2")
    assert refused_fresh["ok"] is False
    assert refused_fresh["refused"] == "version"
    assert "Step 1" in refused_fresh["reason"]

    # Parent with no saved stages -> recommends "1".
    seq1 = open_sequence(module)
    empty_parent_preview = essay_sequence_new(module, "preview", parent=seq1)
    assert empty_parent_preview["ok"] is True
    assert empty_parent_preview["recommended_start_stage"] == "1"
    assert empty_parent_preview["available_start_stages"] == ["1"]

    # Parent completed through stage 8 with Word file -> recommends "9" and lists 1..9.
    module2 = "FLX1002AA"
    parent8 = _plant_parent_through_stage(module2, 1, last_saved_stage="8")
    preview8 = essay_sequence_new(module2, "preview", parent=parent8)
    assert preview8["ok"] is True, preview8
    assert preview8["recommended_start_stage"] == "9"
    assert preview8["available_start_stages"] == list(STAGE_ORDER[: STAGE_ORDER.index("10")])
    assert "10" not in preview8["available_start_stages"]
    assert isinstance(preview8["start_stage_summary"], str)
    assert "Step 1" in preview8["start_stage_summary"]
    assert "recommended" in preview8["start_stage_summary"].casefold()
    choices = [item["choice"] for item in preview8["start_stage_options"]]
    assert choices == ["start_from_step_1", "start_from_recommended", "pick_another_step"]

    # Parent with a replaced paper on roll-forward -> recommends critical-review.
    roll_path = work_dir(parent8) / "roll-forward.json"
    roll_path.write_text(
        json.dumps(
            {
                "essay_id": parent8,
                "papers": [{"id": "10.1000/rep", "doi": "10.1000/rep", "choice": "replace"}],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    preview_rep = essay_sequence_new(module2, "preview", parent=parent8)
    assert preview_rep["ok"] is True
    assert preview_rep["recommended_start_stage"] == "critical-review"

    # Parent with a dropped paper (remaining keeper already has critical note) -> recommends "5".
    reviews_dir = work_dir(parent8) / "output" / "reviews"
    reviews_dir.mkdir(parents=True, exist_ok=True)
    (reviews_dir / "kept.md").write_text("Critical note\n\n10.1000/kept-paper\n", encoding="utf-8")
    roll_path.write_text(
        json.dumps(
            {
                "essay_id": parent8,
                "papers": [
                    {"id": "10.1000/kept-paper", "doi": "10.1000/kept-paper", "choice": "keep"},
                    {"id": "10.1000/drop-paper", "doi": "10.1000/drop-paper", "choice": "drop"},
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    preview_drop = essay_sequence_new(module2, "preview", parent=parent8)
    assert preview_drop["ok"] is True
    assert preview_drop["recommended_start_stage"] == "5"


def test_version_new_save_default_and_later_start_stage_carry_forward(workspace):
    module = "FLX2001AA"
    parent = _plant_parent_through_stage(module, 1, last_saved_stage="8")
    # Plant a stage 10 old final to ensure it is always parked under reference/.
    _write_docx(
        sequence_dir(module, 1) / "output" / f"{module}-10" / f"{module}-final.docx",
        ["Old final content"],
    )

    # 1. Default save (start_stage=None) preserves stage 1 behavior.
    p1 = essay_sequence_new(module, "preview", parent=parent)
    assert p1["ok"] is True
    s1 = essay_sequence_new(
        module, "save", parent=parent, previewFingerprint=p1["previewFingerprint"]
    )
    assert s1["ok"] is True, s1
    child1 = s1["version_id"]
    ptr1 = load_pointer(child1)
    assert ptr1["current"] == "1"
    assert ptr1["saved"] == []
    assert ptr1["files"] == {}
    assert not (work_dir(child1) / "draft.json").exists()
    assert not (work_dir(child1) / "tracking" / "stage7.json").exists()

    # 2. Save with valid later start_stage="7" carries forward 1..6 cleanly.
    p7 = essay_sequence_new(module, "preview", parent=parent, start_stage="7")
    assert p7["ok"] is True, p7
    assert p7["start_stage"] == "7"
    s7 = essay_sequence_new(
        module,
        "save",
        parent=parent,
        start_stage="7",
        previewFingerprint=p7["previewFingerprint"],
    )
    assert s7["ok"] is True, s7
    child7 = s7["version_id"]
    assert s7["start_stage"] == "7"
    assert s7["current"] == "7"
    assert s7["carried_stages"] == [
        "1",
        "2",
        "3",
        "annotated-bibliography",
        "critical-review",
        "5",
        "6",
    ]
    ptr7 = load_pointer(child7)
    assert ptr7["current"] == "7"
    assert ptr7["saved"] == s7["carried_stages"]
    assert ptr7["closed"] is False
    # Earlier notes carried and rewritten to child7; stage 7 & 8 notes dropped.
    assert child7 in (work_dir(child7) / "tracking" / "1.md").read_text(encoding="utf-8")
    assert not (work_dir(child7) / "tracking" / "7.md").exists()
    assert not (work_dir(child7) / "tracking" / "8.md").exists()
    # draft.json kept for stage 7; stage7.json dropped; old final parked under reference/.
    assert (work_dir(child7) / "draft.json").is_file()
    assert not (work_dir(child7) / "tracking" / "stage7.json").exists()
    assert (work_dir(child7) / "reference" / f"{module}-final.docx").is_file()
    # Child state keeps validations for stage 7, never invents stage 9 review.
    state7 = json.loads((work_dir(child7) / "state.json").read_text(encoding="utf-8"))
    assert state7["validations"] == {"digest-parent": {"ok": True}}
    assert "9" not in (state7.get("eqr") or {})

    # Earlier stage 1 is already saved on child7; stage 7 is open.
    blocked1 = essay_stage(child7, "1", "preview", "Re-analyse.")
    assert blocked1["ok"] is False
    assert "already saved" in blocked1["reason"].casefold()

    # Alias "4b" normalizes cleanly to "critical-review".
    p4b = essay_sequence_new(module, "preview", parent=parent, start_stage="4b")
    assert p4b["ok"] is True, p4b
    assert p4b["start_stage"] == "critical-review"
    s4b = essay_sequence_new(
        module,
        "save",
        parent=parent,
        start_stage="4b",
        previewFingerprint=p4b["previewFingerprint"],
    )
    assert s4b["ok"] is True, s4b
    child4b = s4b["version_id"]
    ptr4b = load_pointer(child4b)
    assert ptr4b["current"] == "critical-review"
    assert ptr4b["saved"] == ["1", "2", "3", "annotated-bibliography"]
    assert not (work_dir(child4b) / "draft.json").exists()


def test_version_new_start_stage_10_respects_stage9_review_and_record_gates(workspace):
    module = "FLX3001AA"
    parent = _plant_parent_through_stage(module, 1, last_saved_stage="9")
    _plant_stage9_pass(workspace, module, parent, embed_seq_id=False)

    # Preview sees stage 9 unlocked -> offers "10" and recommends "10".
    preview10 = essay_sequence_new(module, "preview", parent=parent, start_stage="10")
    assert preview10["ok"] is True, preview10
    assert "10" in preview10["available_start_stages"]
    assert preview10["recommended_start_stage"] == "10"

    saved10 = essay_sequence_new(
        module,
        "save",
        parent=parent,
        start_stage="10",
        previewFingerprint=preview10["previewFingerprint"],
    )
    assert saved10["ok"] is True, saved10
    child10 = saved10["version_id"]
    ptr10 = load_pointer(child10)
    assert ptr10["current"] == "10"
    assert ptr10["saved"] == list(STAGE_ORDER[:-1])
    assert submit_pass_unlocked(child10)["unlocked"] is True

    # Editing child's sources.json after clone immediately locks Stage 10 again.
    sources_path = work_dir(child10) / "sources.json"
    sources_data = json.loads(sources_path.read_text(encoding="utf-8"))
    sources_data["entries"][0]["title"] = "Altered title"
    sources_path.write_text(json.dumps(sources_data, indent=2) + "\n", encoding="utf-8")
    assert essay_record_fingerprint(work_dir(child10)) != ""
    assert submit_pass_unlocked(child10)["unlocked"] is False

    # Mutating parent's draft.json invalidates parent's Stage 9 review -> stage 10 refused.
    parent_draft = work_dir(parent) / "draft.json"
    parent_draft.write_text(
        json.dumps({"essay_id": parent, "title": "Edited after review", "sections": []}) + "\n",
        encoding="utf-8",
    )
    preview_after_edit = essay_sequence_new(module, "preview", parent=parent)
    assert preview_after_edit["ok"] is True
    assert "10" not in preview_after_edit["available_start_stages"]
    assert preview_after_edit["recommended_start_stage"] == "9"

    refused10 = essay_sequence_new(module, "preview", parent=parent, start_stage="10")
    assert refused10["ok"] is False
    assert refused10["refused"] == "version"
    assert "independent review" in refused10["reason"].casefold()

    # If the parent Word file embeds parent's sequence id so cloning alters the docx bytes,
    # start_stage="10" must refuse instead of silently weakening Stage 9.
    module_embed = "FLX3002AA"
    parent_embed = _plant_parent_through_stage(
        module_embed, 1, last_saved_stage="9", embed_seq_id_in_word=True
    )
    _plant_stage9_pass(workspace, module_embed, parent_embed, embed_seq_id=True)
    p_embed = essay_sequence_new(module_embed, "preview", parent=parent_embed, start_stage="10")
    assert p_embed["ok"] is True, p_embed
    s_embed = essay_sequence_new(
        module_embed,
        "save",
        parent=parent_embed,
        start_stage="10",
        previewFingerprint=p_embed["previewFingerprint"],
    )
    assert s_embed["ok"] is False
    assert s_embed["refused"] == "version"
    assert s_embed["wrote"] is False
    assert not sequence_dir(module_embed, 2).exists()


def test_version_new_refuses_invalid_unavailable_and_fingerprint_mismatch(workspace):
    module = "FLX4001AA"
    parent = _plant_parent_through_stage(module, 1, last_saved_stage="8")

    for bad_stage in ("99", "not-a-stage", "", "   "):
        res = essay_sequence_new(module, "preview", parent=parent, start_stage=bad_stage)
        assert res["ok"] is False
        assert res["refused"] == "version"

    # Parent only completed through stage 2 -> stage 7 unavailable.
    module_early = "FLX4002AA"
    early_parent = _plant_parent_through_stage(
        module_early, 1, last_saved_stage="2", with_word=False, with_draft=False, with_stage7=False
    )
    unavail = essay_sequence_new(module_early, "preview", parent=early_parent, start_stage="7")
    assert unavail["ok"] is False
    assert unavail["refused"] == "version"
    assert unavail["available_start_stages"] == ["1", "2", "3"]
    assert unavail["recommended_start_stage"] == "3"

    # Preview for stage 1 cannot silently save at stage 7 (with or without previewFingerprint).
    p1 = essay_sequence_new(module, "preview", parent=parent, start_stage="1")
    assert p1["ok"] is True
    mismatch_no_fp = essay_sequence_new(module, "save", parent=parent, start_stage="7")
    assert mismatch_no_fp["ok"] is False
    assert mismatch_no_fp["refused"] == "preview"
    assert not sequence_dir(module, 2).exists()

    mismatch_wrong_fp = essay_sequence_new(
        module,
        "save",
        parent=parent,
        start_stage="7",
        previewFingerprint=p1["previewFingerprint"],
    )
    assert mismatch_wrong_fp["ok"] is False
    assert mismatch_wrong_fp["refused"] == "preview"
    assert not sequence_dir(module, 2).exists()

    # Even after previewing stage 7, passing stage 1's previewFingerprint is refused.
    p7 = essay_sequence_new(module, "preview", parent=parent, start_stage="7")
    assert p7["ok"] is True
    assert p7["previewFingerprint"] != p1["previewFingerprint"]
    cross_fp = essay_sequence_new(
        module,
        "save",
        parent=parent,
        start_stage="7",
        previewFingerprint=p1["previewFingerprint"],
    )
    assert cross_fp["ok"] is False
    assert cross_fp["refused"] == "preview"
    assert not sequence_dir(module, 2).exists()


def test_essay_files_page_image_renders_valid_png_caches_and_stays_outside_uploads(
    workspace, monkeypatch
):
    module = "IMG1001AA"
    seq = open_sequence(module)
    upload_folder = uploads_dir(seq)
    upload_folder.mkdir(parents=True, exist_ok=True)
    pdf_path = upload_folder / "charts.pdf"
    pdf_path.write_bytes(
        _multi_page_pdf(
            [
                ["Page 1: Introduction"],
                ["Page 2: Figure 1 Throughput Chart"],
                ["Page 3: Conclusion"],
            ]
        )
    )
    locator = f"uploads/{module}/charts.pdf"

    first = essay_originals(seq, action="page_image", locator=locator, page=2)
    assert first["ok"] is True, first
    assert first["essay_id"] == seq
    assert first["locator"] == locator
    assert first["page"] == 2
    assert first["page_count"] == 3
    assert first["dpi"] == 150
    assert isinstance(first["width"], int) and first["width"] > 0
    assert isinstance(first["height"], int) and first["height"] > 0
    assert first["cached"] is False
    assert first["image_path"] == f"Essay-writer/{module}/versions/1/page-images/charts-p2.png"
    assert not str(first["image_path"]).startswith("/")

    # Must NEVER write inside uploads/.
    assert sorted(p.name for p in upload_folder.iterdir()) == ["charts.pdf"]

    png_file = work_dir(seq) / "page-images" / "charts-p2.png"
    assert png_file.is_file()
    raw_png = png_file.read_bytes()
    assert raw_png[:8] == b"\x89PNG\r\n\x1a\n"
    assert raw_png[12:16] == b"IHDR"
    ihdr_w, ihdr_h = struct.unpack(">II", raw_png[16:24])
    assert (ihdr_w, ihdr_h) == (first["width"], first["height"])

    # Second identical call reuses cached PNG without reopening PDF.
    import pypdfium2 as pdfium

    def _forbid_open(*_args, **_kwargs):
        raise AssertionError("cached page image must not re-open the PDF")

    monkeypatch.setattr(pdfium, "PdfDocument", _forbid_open)
    second = essay_originals(seq, action="page_image", locator=locator, page=2)
    assert second["ok"] is True, second
    assert second["cached"] is True
    assert second["image_path"] == first["image_path"]
    assert (second["width"], second["height"]) == (first["width"], first["height"])
    monkeypatch.undo()

    # Higher DPI re-renders with larger dimensions.
    hi_dpi = essay_originals(seq, action="page_image", locator=locator, page=2, dpi=240)
    assert hi_dpi["ok"] is True, hi_dpi
    assert hi_dpi["dpi"] == 240
    assert hi_dpi["cached"] is False
    assert hi_dpi["width"] > first["width"]
    assert hi_dpi["height"] > first["height"]

    # Updating the PDF invalidates the cache.
    pdf_path.write_bytes(
        _multi_page_pdf(
            [
                ["Updated Page 1"],
                ["Updated Page 2"],
            ]
        )
    )
    refreshed = essay_originals(seq, action="page_image", locator=locator, page=2, dpi=240)
    assert refreshed["ok"] is True, refreshed
    assert refreshed["cached"] is False
    assert refreshed["page_count"] == 2

    # Oversized MediaBox is safely bounded against memory bombs.
    huge_pdf = upload_folder / "huge.pdf"
    huge_pdf.write_bytes(_multi_page_pdf([["Huge page"]], media_box="0 0 12000 12000"))
    bounded = essay_originals(
        seq, action="page_image", locator=f"uploads/{module}/huge.pdf", page=1, dpi=300
    )
    assert bounded["ok"] is True, bounded
    assert bounded["width"] <= MAX_PAGE_IMAGE_SIDE
    assert bounded["height"] <= MAX_PAGE_IMAGE_SIDE


def test_essay_files_page_image_refuses_bad_page_dpi_type_missing_and_traversal(
    workspace, tmp_path
):
    module = "IMG2001AA"
    other = "IMG2002AA"
    seq = open_sequence(module)
    open_sequence(other)

    upload_folder = uploads_dir(seq)
    upload_folder.mkdir(parents=True, exist_ok=True)
    pdf_path = upload_folder / "paper.pdf"
    pdf_path.write_bytes(_multi_page_pdf([["One"], ["Two"], ["Three"]]))
    write_upload(workspace, module, "notes.md", "Not a PDF.\n")

    other_folder = uploads_dir(other)
    other_folder.mkdir(parents=True, exist_ok=True)
    (other_folder / "secret.pdf").write_bytes(_multi_page_pdf([["Other essay"]]))

    outside_pdf = tmp_path / "outside.pdf"
    outside_pdf.write_bytes(_multi_page_pdf([["Outside workspace"]]))
    symlink_pdf = upload_folder / "linked.pdf"
    symlink_pdf.symlink_to(outside_pdf)

    locator = f"uploads/{module}/paper.pdf"

    # Out-of-range pages mention page count.
    for bad_page in (0, -1, 4):
        res = essay_originals(seq, action="page_image", locator=locator, page=bad_page)
        assert res["ok"] is False, (bad_page, res)
        assert res["refused"] == "files"
        assert res["page_count"] == 3
        assert "3 pages" in str(res["reason"])

    # Missing or non-integer page refused.
    for bad_page_type in (None, True, "2"):
        res = essay_originals(
            seq,
            action="page_image",
            locator=locator,
            page=bad_page_type,  # type: ignore[arg-type]
        )
        assert res["ok"] is False

    # Out-of-range or invalid DPI refused.
    for bad_dpi in (71, 301, 0, True):
        res = essay_originals(
            seq,
            action="page_image",
            locator=locator,
            page=1,
            dpi=bad_dpi,  # type: ignore[arg-type]
        )
        assert res["ok"] is False
        assert res["refused"] == "files"

    # Non-PDF file refused.
    non_pdf = essay_originals(
        seq, action="page_image", locator=f"uploads/{module}/notes.md", page=1
    )
    assert non_pdf["ok"] is False
    assert non_pdf["refused"] == "files"
    assert "pdf" in str(non_pdf["reason"]).casefold()

    # Missing file refused.
    missing = essay_originals(
        seq, action="page_image", locator=f"uploads/{module}/missing.pdf", page=1
    )
    assert missing["ok"] is False
    assert missing["refused"] == "files"

    # Path traversal, absolute path, cross-essay, and symlink all refused.
    for bad_loc in (
        "",
        None,
        f"../{other}/secret.pdf",
        f"uploads/{module}/../../uploads/{other}/secret.pdf",
        f"uploads/{other}/secret.pdf",
        str(pdf_path),
        str(outside_pdf),
        "/etc/passwd",
        f"uploads/{module}/linked.pdf",
    ):
        res = essay_originals(
            seq,
            action="page_image",
            locator=bad_loc,
            page=1,  # type: ignore[arg-type]
        )
        assert res["ok"] is False, (bad_loc, res)


def test_mcp_schema_and_antigravity_skill_updates(workspace):
    server = build_server()

    async def _list():
        return await server.list_tools()

    tools = {tool.name: tool for tool in asyncio.run(_list())}
    # MCP tool count stays unchanged at 25.
    assert len(tools) == 25

    ver_props = tools["essay_version_new"].input_schema.get("properties") or {}
    assert {"module", "step", "parent", "start_stage", "previewFingerprint"} <= set(ver_props)

    files_props = tools["essay_files"].input_schema.get("properties") or {}
    assert {"essay_id", "action", "name", "kind", "locator", "page", "dpi"} <= set(files_props)

    # End-to-end MCP tool call for page_image and flexible version_new.
    module = "MCP1001AA"
    parent = _plant_parent_through_stage(module, 1, last_saved_stage="8")
    folder = uploads_dir(parent)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "fig.pdf").write_bytes(_multi_page_pdf([["Chart page 1"], ["Chart page 2"]]))

    async def _call(name: str, args: dict[str, object]) -> dict[str, object]:
        result = await server.call_tool(name, args)
        for block in getattr(result, "content", ()):
            text = getattr(block, "text", None)
            if isinstance(text, str):
                return json.loads(text)
        raise AssertionError(f"no text block from {name}")

    page_res = asyncio.run(
        _call(
            "essay_files",
            {
                "essay_id": parent,
                "action": "page_image",
                "locator": f"uploads/{module}/fig.pdf",
                "page": 2,
                "dpi": 150,
            },
        )
    )
    assert page_res["ok"] is True, page_res
    assert page_res["page"] == 2
    assert page_res["page_count"] == 2
    assert str(page_res["image_path"]).endswith("page-images/fig-p2.png")

    ver_preview = asyncio.run(
        _call(
            "essay_version_new",
            {"module": module, "step": "preview", "parent": parent, "start_stage": "9"},
        )
    )
    assert ver_preview["ok"] is True, ver_preview
    assert ver_preview["recommended_start_stage"] == "9"
    assert "9" in ver_preview["available_start_stages"]

    ver_save = asyncio.run(
        _call(
            "essay_version_new",
            {
                "module": module,
                "step": "save",
                "parent": parent,
                "start_stage": "9",
                "previewFingerprint": ver_preview["previewFingerprint"],
            },
        )
    )
    assert ver_save["ok"] is True, ver_save
    assert ver_save["current"] == "9"
    assert load_pointer(str(ver_save["version_id"]))["current"] == "9"

    # Antigravity skill rules cover all four new instructions without forbidden wording.
    rules = render_plugin_rules()
    lowered = rules.casefold()
    assert "pack" not in lowered
    assert "extracted_text" in rules
    assert "page_image" in rules
    assert "eyeballing" in lowered
    assert "locked claim excerpts" in lowered
    assert "recommended_start_stage" in rules
    assert "available_start_stages" in rules
    assert "step 1" in lowered
