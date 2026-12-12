"""Regression tests for Run 2 Medium Batch 1 (M01, M02, M07-M10, M14-M16, M23)."""

from __future__ import annotations

import io
import json
import zipfile

from helpers import ESSAY, open_sequence, write_upload

from essay_writer import known_paths, sequence_handoff


def test_m07_m08_known_paths_repo_fallback_and_case_insensitive_versions(
    workspace, tmp_path, monkeypatch
) -> None:
    write_upload(workspace)
    seq1 = open_sequence()
    seq2 = open_sequence()
    assert seq1 != seq2

    # Mixed-case "VeRsIoNs" sibling sequence path must be blocked
    sibling_upper = (
        workspace / "Essay-writer" / ESSAY / "VeRsIoNs" / "2" / "tracking" / "stage.json"
    )
    sibling_upper.parent.mkdir(parents=True, exist_ok=True)
    sibling_upper.write_text("{}\n", encoding="utf-8")
    assert known_paths._is_cross_essay_product_path(seq1, sibling_upper) is True

    # Simulate workspace == repo_root() fallback
    fake_repo = workspace
    (fake_repo / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (fake_repo / "src" / "essay_writer").mkdir(parents=True, exist_ok=True)
    (fake_repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    monkeypatch.setattr(known_paths, "repo_root", lambda: fake_repo)

    assert known_paths.allow_research_path(seq1, str(fake_repo / ".env"))["allowed"] is False
    assert (
        known_paths.allow_research_path(seq1, str(fake_repo / "Essay-writer" / "incident.jsonl"))[
            "allowed"
        ]
        is False
    )
    assert known_paths.allow_research_path(seq1, str(sibling_upper))["allowed"] is False


def test_m14_m15_sequence_handoff_case_insensitive_and_blocks_mac_deliverables(
    workspace, tmp_path
) -> None:
    write_upload(workspace)
    seq = open_sequence()

    manifest = {
        "format": sequence_handoff.HANDOFF_FORMAT,
        "version": sequence_handoff.HANDOFF_VERSION,
        "essay_id": seq,
        "module": ESSAY,
        "sequence": 1,
        "stage": "1",
        "files": [{"arcname": "sequence/mac-deliverables.json", "sha256": "0" * 64, "bytes": 2}],
    }
    bad_deliv = json.dumps({"paths": ["/Volumes/Data/secret.docx"]}).encode("utf-8")
    err_root = sequence_handoff._validate_embedded_json_paths(
        "sequence/MAC-DELIVERABLES.JSON", bad_deliv, ESSAY
    )
    assert err_root is not None

    bad_state = json.dumps({"word": {"path": "/Users/alice/secret.docx"}}).encode("utf-8")
    err_case = sequence_handoff._validate_embedded_json_paths(
        "SEQUENCE/STATE.JSON", bad_state, ESSAY
    )
    assert err_case is not None

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("sequence/mac-deliverables.json", bad_deliv)
    zpath = tmp_path / "handoff.zip"
    zpath.write_bytes(buf.getvalue())
    _parsed, refused = sequence_handoff._inspect_archive(zpath)
    assert refused is not None
    assert refused["ok"] is False
