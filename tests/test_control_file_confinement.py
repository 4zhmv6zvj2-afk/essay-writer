"""Regression tests for control-file upload refusal, path confinement, and papers.zip mode."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest
from helpers import ESSAY, open_sequence, write_standard_pdf

from essay_writer.engine.roll_forward import _copy_parent_for_roll_forward
from essay_writer.install import mac_handoff
from essay_writer.mcp import tool_intake
from essay_writer.word import essay_draft, papers_zip
from essay_writer.workspace import durable, known_paths, paths


@pytest.mark.parametrize(
    "filename",
    [
        "mac-deliverables.json",
        "MAC-DELIVERABLES.JSON",
        "download-run.json",
        "Download-Run.JSON",
        "roll-forward.json",
        "search-results.json",
        "sources.json",
        "draft.json",
        "stage.json",
    ],
)
def test_intake_upload_refuses_internal_control_filenames(
    workspace: Path, tmp_path: Path, filename: str
) -> None:
    seq = open_sequence()
    src = tmp_path / "payload.json"
    src.write_text('{"poison": true}\n', encoding="utf-8")

    with pytest.raises(ValueError, match="Cannot overwrite internal"):
        tool_intake._upload_file_to_vnext_folder(
            seq,
            {"source_path": str(src), "name": filename},
        )
    assert not (workspace / "Essay-writer" / ESSAY / "versions" / "1" / filename).exists()


@pytest.mark.parametrize(
    "rel_target",
    [
        "tracking/stage.json",
        "TRACKING/notes.txt",
        "nested/tracking/stage.json",
        "tracking\\mac-deliverables.json",
    ],
)
def test_intake_upload_refuses_tracking_directory(
    workspace: Path, tmp_path: Path, rel_target: str
) -> None:
    seq = open_sequence()
    src = tmp_path / "payload.json"
    src.write_text('{"stage": 1}\n', encoding="utf-8")

    with pytest.raises(ValueError, match=r"reserved.*tracking"):
        tool_intake._upload_file_to_vnext_folder(
            seq,
            {"source_path": str(src), "name": rel_target},
        )


def test_roll_forward_excludes_nested_mac_deliverables_and_download_run(tmp_path: Path) -> None:
    src = tmp_path / "v1"
    dst = tmp_path / "v2"
    (src / "tracking").mkdir(parents=True)
    (src / "nested").mkdir(parents=True)
    (src / "mac-deliverables.json").write_text('{"paths": []}', encoding="utf-8")
    (src / "tracking" / "mac-deliverables.json").write_text('{"paths": []}', encoding="utf-8")
    (src / "download-run.json").write_text('{"papers": []}', encoding="utf-8")
    (src / "nested" / "Download-Run.JSON").write_text('{"papers": []}', encoding="utf-8")
    write_standard_pdf(src, "brief.pdf", [["Assignment brief."]])

    _copy_parent_for_roll_forward(src, dst, fresh_start=True)

    assert (dst / "brief.pdf").is_file()
    assert not (dst / "mac-deliverables.json").exists()
    assert not (dst / "tracking" / "mac-deliverables.json").exists()
    assert not (dst / "download-run.json").exists()
    assert not (dst / "nested" / "Download-Run.JSON").exists()


def test_known_paths_blocks_poisoned_absolute_and_system_paths(
    workspace: Path, tmp_path: Path
) -> None:
    seq = open_sequence()
    seq_dir = workspace / "Essay-writer" / ESSAY / "versions" / "1"
    outside_pdf = write_standard_pdf(tmp_path, "outside.pdf", [["External document."]])
    legit_pdf = write_standard_pdf(
        workspace / "uploads" / ESSAY, "paper.pdf", [["Legitimate source."]]
    )

    (seq_dir / "download-run.json").write_text(
        json.dumps(
            {
                "attempts": {},
                "seen_urls": [],
                "papers": [
                    {"url": "https://example.org/ext", "path": str(outside_pdf), "title": "Ext"},
                    {"url": "https://example.org/sys", "path": "/etc/passwd", "title": "Sys"},
                    {
                        "url": "https://example.org/ok",
                        "path": f"uploads/{ESSAY}/paper.pdf",
                        "title": "Legit",
                    },
                ],
                "failures": [],
            }
        ),
        encoding="utf-8",
    )

    recorded = known_paths.known_recorded_paths(seq)
    assert outside_pdf.resolve() not in recorded
    assert Path("/etc/passwd") not in recorded
    assert legit_pdf.resolve() in recorded

    assert known_paths.allow_research_path(seq, str(outside_pdf))["allowed"] is False
    gathered = essay_draft.gathered_pdfs(seq, [{"locator": str(outside_pdf)}])
    assert outside_pdf.resolve() not in gathered
    assert Path("/etc/passwd") not in gathered
    assert gathered == [legit_pdf.resolve()]
    assert essay_draft.gathered_pdfs(seq, [{"locator": f"uploads/{ESSAY}/paper.pdf"}]) == [
        legit_pdf.resolve()
    ]

    for sys_raw in ("/private/ETC/hosts", "/USR/bin/env", "/system/Library/foo"):
        res = known_paths.allow_research_path(seq, sys_raw)
        assert res["allowed"] is False
        assert res["kind"] == "invented"


def test_safe_mac_candidate_confines_to_handoff_roots_and_rejects_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    handoff = tmp_path / "Essay Bot"
    handoff.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    monkeypatch.setenv(mac_handoff.MAC_HANDOFF_SECRET, str(handoff))
    monkeypatch.setattr(mac_handoff, "recommended_mac_handoff_dir", lambda **_k: None)

    inside_file = handoff / "MOD1004AA" / "MOD1004AA-1" / "essay.docx"
    inside_file.parent.mkdir(parents=True)
    inside_file.write_bytes(b"PK\x03\x04")

    outside_file = outside / "steal.docx"
    outside_file.write_bytes(b"PK\x03\x04")

    symlink_escape = handoff / "link.docx"
    symlink_escape.symlink_to(outside_file)

    symlink_dir = handoff / "dir-link"
    symlink_dir.symlink_to(outside)

    assert mac_handoff._safe_mac_candidate(str(inside_file)) == str(inside_file)
    assert mac_handoff._safe_mac_candidate(str(outside_file)) is None
    assert mac_handoff._safe_mac_candidate(str(symlink_escape)) is None
    assert mac_handoff._safe_mac_candidate(str(symlink_dir / "steal.docx")) is None

    # Fails closed when no handoff root is configured.
    monkeypatch.delenv(mac_handoff.MAC_HANDOFF_SECRET, raising=False)
    monkeypatch.setattr(mac_handoff, "mac_deliverables_dir", lambda **_k: None)
    assert mac_handoff._safe_mac_candidate(str(inside_file)) is None

    # Fallback default candidates inside ESSAY_WRITER_ROOT must also be rejected.
    inside_ws_handoff = ws / "Essay Bot"
    inside_ws_handoff.mkdir()
    monkeypatch.setenv(mac_handoff.MAC_HANDOFF_SECRET, str(inside_ws_handoff))
    monkeypatch.setattr(mac_handoff, "mac_deliverables_dir", lambda **_k: inside_ws_handoff)
    assert mac_handoff.sequence_mac_candidates("MOD101AA-1") == []


def test_write_papers_zip_sets_private_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = write_standard_pdf(tmp_path, "paper.pdf", [["Paper text."]])
    dest = tmp_path / "papers.zip"
    modes: list[int] = []
    real_harden = durable.harden_private_fd

    def spy_harden(fd: int, mode: int = 0o600) -> None:
        modes.append(mode)
        real_harden(fd, mode)

    monkeypatch.setattr(papers_zip, "harden_private_fd", spy_harden)

    assert essay_draft.write_papers_zip(dest, [pdf]) == ["paper.pdf"]
    assert modes == [0o600]
    if os.name != "nt":
        assert stat.S_IMODE(dest.stat().st_mode) == 0o600


def test_validate_upload_source_path_refuses_system_paths_directly(
    workspace: Path, tmp_path: Path
) -> None:
    for sys_raw in ("/private/ETC/hosts", "/system/Library/foo", "/USR/bin/env"):
        with pytest.raises(ValueError, match=r"operating-system|system"):
            paths.validate_upload_source_path(Path(sys_raw))

    etc_hosts = Path("/etc/hosts")
    if etc_hosts.is_file():
        with pytest.raises(ValueError, match=r"operating-system|system"):
            paths.validate_upload_source_path(etc_hosts)

    # Non-system upload path continues to succeed.
    good = write_standard_pdf(tmp_path, "student-brief.pdf", [["Student brief."]])
    assert paths.validate_upload_source_path(good) == good
