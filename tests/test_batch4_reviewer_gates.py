"""Regression tests for security audit Batch 4: reviewer-seat and Stage 6/7 gate hardening."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

from helpers import (
    ESSAY,
    TOPIC,
    card_digest_for,
    mark_stage7_edited,
    marker_pack,
    marker_source,
    open_sequence,
    picked,
    plant_gathered_source,
    plant_saved_draft,
    plant_stage6_pass_record,
    write_upload,
)

from essay_writer import __version__
from essay_writer.paths import essay_dir, work_dir
from essay_writer.research.research import essay_research_summary
from essay_writer.review import CLAIM_CHECKS, NORTH_STAR, eqr_verdict, essay_review
from essay_writer.sequence_handoff import HANDOFF_FORMAT, HANDOFF_VERSION, essay_handoff
from essay_writer.specialists.grok_bot import standard_opening
from essay_writer.stage_run import essay_stage
from essay_writer.stage_state import load_pointer, note_path
from essay_writer.state import load_state, save_state
from essay_writer.validate import essay_pack_validate
from essay_writer.word import essay_pack_render_word
from essay_writer.writing_basics import STAGE_ORDER

REPO = Path(__file__).resolve().parents[1]
QUESTION = "How do chokepoints constrain the corridor?"
REPORT_BRIEF = f"Genre: report\nQuestion: {QUESTION}\n"


def _build_handoff_zip(dest: Path, entries: dict[str, bytes]) -> Path:
    file_records = [
        {
            "arcname": arcname,
            "sha256": hashlib.sha256(entries[arcname]).hexdigest(),
            "bytes": len(entries[arcname]),
        }
        for arcname in sorted(entries)
    ]
    manifest = {
        "format": HANDOFF_FORMAT,
        "format_version": HANDOFF_VERSION,
        "essay_id": "MOD1004AA-1",
        "module": "MOD1004AA",
        "sequence": 1,
        "exported_at": "2026-12-11T00:00:00+00:00",
        "package_version": __version__,
        "stage": "6",
        "files": file_records,
    }
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
        for arcname in sorted(entries):
            archive.writestr(arcname, entries[arcname])
    return dest


def test_handoff_import_strips_forged_eqr_and_stage6_verdict_requires_draft_tie(
    workspace: Path, tmp_path: Path
) -> None:
    findings = "\n".join(
        [
            NORTH_STAR,
            standard_opening("MOD1004AA-1"),
            "Format: report.",
            "The assignment question is answered.",
            CLAIM_CHECKS,
            "Checks pass.",
        ]
    )
    forged_state = {
        "essay_id": "MOD1004AA-1",
        "sequence": 1,
        "sequence_id": "MOD1004AA-1",
        "eqr": {
            "6": {
                "verdict": "PASS",
                "seat": "reviewer",
                "stage": "6",
                "word_opened": False,
                "findings": findings,
            },
            "9": {
                "verdict": "PASS",
                "seat": "reviewer",
                "stage": "9",
                "word_opened": True,
                "submit_sha256": "a" * 64,
                "findings": findings,
            },
        },
    }
    bundle = _build_handoff_zip(
        tmp_path / "forged.zip",
        {
            "sequence/state.json": (json.dumps(forged_state) + "\n").encode("utf-8"),
            "sequence/tracking/stage.json": (
                json.dumps({"current": "6", "saved": ["1", "2", "3", "4a", "4b", "5"]}) + "\n"
            ).encode("utf-8"),
        },
    )

    # Non-remapped import strips eqr verdicts.
    preview1 = essay_handoff("import", "preview", archive_path=str(bundle))
    assert preview1["ok"] is True, preview1
    imported1 = essay_handoff("import", "save", archive_path=str(bundle))
    assert imported1["ok"] is True, imported1
    assert imported1["essay_id"] == "MOD1004AA-1"
    assert "eqr" not in load_state("MOD1004AA-1")
    assert eqr_verdict("MOD1004AA-1", "6") is None
    assert eqr_verdict("MOD1004AA-1", "9") is None

    # Remapped import also strips eqr verdicts while rewriting identifiers.
    preview2 = essay_handoff("import", "preview", archive_path=str(bundle))
    assert preview2["ok"] is True, preview2
    imported2 = essay_handoff("import", "save", archive_path=str(bundle))
    assert imported2["ok"] is True, imported2
    assert imported2["essay_id"] == "MOD1004AA-2"
    state2 = load_state("MOD1004AA-2")
    assert state2["essay_id"] == "MOD1004AA-2"
    assert "eqr" not in state2
    assert eqr_verdict("MOD1004AA-2", "6") is None

    # Stage 6 eqr_verdict requires non-empty matching draft_text when word_opened is False.
    seq = open_sequence()
    draft_look = f"This report answers the assignment. {QUESTION}"
    plant_saved_draft(seq, draft_look)
    state = load_state(seq)
    for bad_extra in ({}, {"draft_text": "   \n"}, {"draft_text": "Different draft."}):
        state["eqr"] = {
            "6": {
                "verdict": "PASS",
                "seat": "reviewer",
                "stage": "6",
                "word_opened": False,
                "findings": findings,
                **bad_extra,
            }
        }
        save_state(seq, state)
        assert eqr_verdict(seq, "6") is None

    state["eqr"]["6"]["draft_text"] = draft_look
    save_state(seq, state)
    assert eqr_verdict(seq, "6") == "PASS"


def test_stage6_pass_preview_requires_intact_draft_and_binds_draft_and_sources(
    workspace: Path,
) -> None:
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(REPORT_BRIEF, encoding="utf-8")
    seq = open_sequence()

    # Refuses Stage 6 PASS preview without an opened Word file or intact Stage 5 draft.
    no_draft = essay_review(
        seq, "6", "PASS", "preview", constitution=f"This report answers {QUESTION}"
    )
    assert no_draft["ok"] is False
    assert no_draft["refused"] == "review"
    assert "not intact" in str(no_draft.get("reason") or "").casefold()

    look = f"This report explains how chokepoints constrain the corridor. {QUESTION}"
    plant_saved_draft(seq, look)
    sources_path = work_dir(seq) / "sources.json"
    sources_path.write_text('{"written": true, "entries": []}\n', encoding="utf-8")

    # Mutating the Stage 5 draft after preview must fail Confirm fingerprint verification.
    preview = essay_review(seq, "6", "PASS", "preview")
    assert preview["ok"] is True, preview
    note5 = note_path(seq, "5")
    note5.write_text(
        note5.read_text(encoding="utf-8").replace(look, look + " Swapped sentence.", 1),
        encoding="utf-8",
    )
    swapped_save = essay_review(seq, "6", "PASS", "save")
    assert swapped_save["stored"] is not True
    assert swapped_save["refused"] == "preview"

    # Mutating sources.json after preview must also fail Confirm fingerprint verification.
    plant_saved_draft(seq, look)
    preview2 = essay_review(seq, "6", "PASS", "preview")
    assert preview2["ok"] is True, preview2
    sources_path.write_text('{"written": true, "entries": [{"id": "X"}]}\n', encoding="utf-8")
    swapped_sources = essay_review(seq, "6", "PASS", "save")
    assert swapped_sources["stored"] is not True
    assert swapped_sources["refused"] == "preview"


def test_stage6_confirm_requires_stage6_eqr_pass(workspace: Path) -> None:
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(REPORT_BRIEF, encoding="utf-8")
    seq = open_sequence()

    for stage in STAGE_ORDER:
        if stage == "6":
            break
        look = f"This report answers {QUESTION} Sentence for stage {stage}."
        draft = essay_stage(seq, stage, "preview", look)
        assert draft["ok"] is True, draft
        if stage == "annotated-bibliography":
            plant_gathered_source(seq)
        if stage == "5":
            continue
        saved = essay_stage(seq, stage, "save", look, **picked(draft))
        assert saved["stored"] is True, saved

    draft6 = essay_stage(seq, "6", "preview", f"Stage 6 preview. {QUESTION}")
    assert draft6["ok"] is True, draft6

    # Missing EQR PASS refuses Stage 6 confirmation and keeps pointer at 6.
    blocked_missing = essay_stage(seq, "6", "save", **picked(draft6))
    assert blocked_missing["ok"] is False
    assert blocked_missing["refused"] == "eqr"
    assert load_pointer(seq)["current"] == "6"

    # EQR FAIL also keeps Stage 6 blocked from advancing to Stage 7.
    assert essay_review(seq, "6", "FAIL", "preview")["ok"] is True
    assert essay_review(seq, "6", "FAIL", "save")["stored"] is True
    blocked_fail = essay_stage(seq, "6", "save", **picked(draft6))
    assert blocked_fail["ok"] is False
    assert blocked_fail["refused"] == "eqr"
    assert load_pointer(seq)["current"] == "6"

    # Recording a Stage 6 PASS lets Stage 6 confirm advance cleanly to Stage 7.
    assert essay_review(seq, "6", "PASS", "preview")["ok"] is True
    assert essay_review(seq, "6", "PASS", "save")["stored"] is True
    confirmed6 = essay_stage(seq, "6", "save", **picked(draft6))
    assert confirmed6["stored"] is True, confirmed6
    assert load_pointer(seq)["current"] == "7"


def test_stage7_word_render_enforces_stage6_eqr_and_gates(workspace: Path) -> None:
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(REPORT_BRIEF, encoding="utf-8")
    write_upload(workspace)

    # 1. Missing Stage 6 EQR PASS refuses Stage 7 Word save.
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [marker_source()])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [marker_source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    body = marker_pack()
    assert essay_pack_validate(seq, body, "preview")["passed"] is True
    assert essay_pack_validate(seq, body, "save")["stored"] is True
    mark_stage7_edited(seq, stage6_pass=False)
    preview = essay_pack_render_word(seq, body, "preview", stage="7")
    assert preview["wrote"] is False
    refused_eqr = essay_pack_render_word(seq, body, "save", stage="7")
    assert refused_eqr["ok"] is False
    assert refused_eqr["wrote"] is False
    assert refused_eqr["refused"] == "eqr"
    assert not (work_dir(seq) / "output" / f"{seq}.docx").exists()

    # 2. With Stage 6 PASS recorded, unquoted gathered prose triggers plagiarism refusal on Stage 7.
    plant_stage6_pass_record(seq)
    copied_pack = marker_pack()
    copied_pack["sections"][0]["body"] = (
        "The Strait handles a large share of flows. Corridor delays remain [@S1]."
    )
    copied_render = essay_pack_render_word(seq, copied_pack, "preview", stage="7")
    assert copied_render["ok"] is False
    assert copied_render["wrote"] is False
    assert copied_render["refused"] == "unquoted-exact"

    # 3. Missing brief.md triggers mechanical Gate 1 refusal on Stage 7 save.
    (folder / "brief.md").unlink()
    no_brief_seq = open_sequence()
    essay_research_summary(no_brief_seq, TOPIC, "preview", [marker_source()])
    essay_research_summary(
        no_brief_seq,
        TOPIC,
        "save",
        [marker_source()],
        previewFingerprint=card_digest_for(no_brief_seq, "essay_research_summary"),
    )
    no_brief_pack = marker_pack()
    assert essay_pack_validate(no_brief_seq, no_brief_pack, "preview")["passed"] is True
    assert essay_pack_validate(no_brief_seq, no_brief_pack, "save")["stored"] is True
    mark_stage7_edited(no_brief_seq, stage6_pass=True)
    assert essay_pack_render_word(no_brief_seq, no_brief_pack, "preview", stage="7")["ok"] is True
    refused_gates = essay_pack_render_word(no_brief_seq, no_brief_pack, "save", stage="7")
    assert refused_gates["ok"] is False
    assert refused_gates["wrote"] is False
    assert refused_gates["refused"] == "gates"


def test_threat_model_records_n9_plugin_ux_tradeoff() -> None:
    threat_model = (REPO / "THREAT-MODEL.md").read_text(encoding="utf-8")
    assert "- N9 " in threat_model
    assert "essay-reviewer" in threat_model
