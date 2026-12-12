"""Regression tests for security audit Batch 4: reviewer-seat and Stage 6/7 gate hardening."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

from helpers import open_sequence, plant_saved_draft

from essay_writer import __version__
from essay_writer.sequence_handoff import HANDOFF_FORMAT, HANDOFF_VERSION, essay_handoff
from essay_writer.specialists.grok_bot import standard_opening
from essay_writer.state import load_state, save_state
from essay_writer.word.review import CLAIM_CHECKS, NORTH_STAR, eqr_verdict

REPO = Path(__file__).resolve().parents[1]
QUESTION = "How do chokepoints constrain the corridor?"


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


def test_threat_model_records_n9_plugin_ux_tradeoff() -> None:
    threat_model = (REPO / "THREAT-MODEL.md").read_text(encoding="utf-8")
    assert "- N9 " in threat_model
    assert "essay-reviewer" in threat_model
