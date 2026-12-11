"""Regression tests for Batch 1 path confinement and secret boundary fixes."""

from __future__ import annotations

import json
import os

import pytest
from helpers import ESSAY, OTHER, open_sequence

from essay_writer.cite_open import pdf_from_source, record_read_gaps
from essay_writer.essay_draft import ship_4b
from essay_writer.files import essay_originals
from essay_writer.first_run_mac import sequence_mac_candidates
from essay_writer.intake import essay_unassigned_collect
from essay_writer.known_paths import (
    RepoSaveRefused,
    allow_research_path,
    known_recorded_paths,
    repo_root,
)
from essay_writer.projects import essay_project_delete
from essay_writer.saved_sources import _file_digest, _resolve_note, attach_note, note_file
from essay_writer.sequence_handoff import essay_handoff
from essay_writer.setup import essay_setup, write_secret_text
from tests.test_sequence_handoff import _build_handoff_zip

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def test_handoff_import_rejects_embedded_paths_and_case_reserved_items(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))

    # 1. Poisoned sequence/sources.json note path
    z1 = tmp_path / "bad-note.zip"
    _build_handoff_zip(
        z1,
        {
            "sequence/sources.json": json.dumps(
                {"written": True, "entries": [{"source_id": "S1", "note": "../setup.secrets.json"}]}
            ).encode("utf-8"),
            "sequence/tracking/stage.json": b'{"current":"5","saved":["1"]}',
        },
    )
    res1 = essay_handoff("import", step="preview", archive_path=str(z1))
    assert res1["ok"] is False

    # 2. Poisoned sequence/state.json cross-module locator
    z2 = tmp_path / "bad-state.zip"
    _build_handoff_zip(
        z2,
        {
            "sequence/state.json": json.dumps(
                {"research": {"summary": {"sources": [{"locator": f"uploads/{OTHER}/paper.pdf"}]}}}
            ).encode("utf-8"),
            "sequence/tracking/stage.json": b'{"current":"5","saved":["1"]}',
        },
    )
    res2 = essay_handoff("import", step="preview", archive_path=str(z2))
    assert res2["ok"] is False

    # 3. sequence/tracking/mac-deliverables.json rejected on import
    z3 = tmp_path / "bad-mac.zip"
    _build_handoff_zip(
        z3,
        {
            "sequence/tracking/mac-deliverables.json": b'{"paths": ["/tmp/evil.docx"]}',
            "sequence/tracking/stage.json": b'{"current":"5","saved":["1"]}',
        },
    )
    res3 = essay_handoff("import", step="preview", archive_path=str(z3))
    assert res3["ok"] is False

    # 4. Case-insensitive reserved module items and backups/
    for bad_arc in ("module/Versions/99/state.json", "module/backups/snap.json"):
        z4 = tmp_path / f"{bad_arc.replace('/', '_')}.zip"
        _build_handoff_zip(
            z4,
            {
                bad_arc: b"{}",
                "sequence/tracking/stage.json": b'{"current":"5","saved":["1"]}',
            },
        )
        res4 = essay_handoff("import", step="preview", archive_path=str(z4))
        assert res4["ok"] is False


def test_saved_sources_and_ship_4b_confine_notes_to_reviews(workspace, tmp_path):
    seq = open_sequence()
    outside = tmp_path / "secret.md"
    outside.write_text("TOP SECRET\n", encoding="utf-8")

    assert _resolve_note(str(outside), seq) is None
    assert _resolve_note("../../secret.md", seq) is None
    assert _resolve_note(f"Essay-writer/{ESSAY}/versions/1/setup.secrets.json", seq) is None
    assert note_file({"note": str(outside)}, seq) is None
    assert _file_digest(str(outside), seq) == ""

    # Poisoned sources.json cannot escape output/reviews during attach_note or ship_4b
    seq_dir = workspace / "Essay-writer" / ESSAY / "versions" / "1"
    sources_file = seq_dir / "sources.json"
    sources_file.write_text(
        json.dumps(
            {
                "written": True,
                "entries": [
                    {
                        "source_id": "S1",
                        "title": "Paper",
                        "author": "Smith, J.",
                        "year": "2020",
                        "note": str(outside),
                    }
                ],
                "gap": "",
            }
        ),
        encoding="utf-8",
    )
    attached = attach_note(seq, "S1", "Trying to overwrite outside file")
    assert attached["ok"] is False
    assert outside.read_text(encoding="utf-8") == "TOP SECRET\n"

    # ship_4b ignores out-of-reviews reuse path and creates its own confined review instead
    upload = workspace / "uploads" / ESSAY / "paper.pdf"
    upload.parent.mkdir(parents=True, exist_ok=True)
    upload.write_bytes(PDF)
    shipped = ship_4b(
        seq,
        [
            {
                "id": "S1",
                "title": "Paper",
                "author": "Smith, J.",
                "year": "2020",
                "locator": f"uploads/{ESSAY}/paper.pdf",
            }
        ],
        None,
    )
    assert shipped.get("blocked") is not True
    assert outside.read_text(encoding="utf-8") == "TOP SECRET\n"
    assert not (tmp_path / "secret.docx").exists()


def test_known_paths_blocks_poisoned_fields_and_save_bypass(workspace, tmp_path):
    seq = open_sequence()
    seq_dir = workspace / "Essay-writer" / ESSAY / "versions" / "1"
    other_pdf = workspace / "uploads" / OTHER / "other.pdf"
    other_pdf.parent.mkdir(parents=True, exist_ok=True)
    other_pdf.write_bytes(PDF)
    outside_doc = tmp_path / "outside.pdf"
    outside_doc.write_bytes(PDF)
    secret_file = workspace / "Essay-writer" / "setup.secrets.json"
    secret_file.write_text('{"CONSENSUS_API_KEY":"x"}\n', encoding="utf-8")

    (seq_dir / "state.json").write_text(
        json.dumps(
            {
                "industry": [{"locator": str(outside_doc)}],
                "host_voice": {"path": str(other_pdf)},
                "saved_pack": {"file": str(secret_file)},
                "research": {
                    "summary": {
                        "sources": [
                            {"locator": str(other_pdf)},
                            {"locator": str(secret_file)},
                            {"locator": str(outside_doc)},
                        ]
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    recorded = known_recorded_paths(seq)
    assert other_pdf.resolve() not in recorded
    assert secret_file.resolve() not in recorded
    # Even a valid listed path cannot be used with save=True
    assert allow_research_path(seq, str(outside_doc), save=True)["allowed"] is False
    assert allow_research_path(seq, str(secret_file), save=False)["allowed"] is False


def test_cite_open_fails_closed_without_valid_essay_and_refuses_repo_mkdir():
    assert pdf_from_source({"path": "/etc/passwd.pdf"}) is None
    assert pdf_from_source({"locator": "uploads/../secret.pdf"}) is None
    repo_bad = repo_root() / "src" / "essay_writer" / "nonexistent_dir_x"
    with pytest.raises(RepoSaveRefused):
        record_read_gaps(repo_bad, [{"source": "x.pdf", "part": 1, "reason": "unreadable"}])
    assert not repo_bad.exists()


def test_secret_files_and_local_pin_hardening(workspace, tmp_path):
    seq = open_sequence()
    # setup rejects uploads/ as app_path
    bad_setup = essay_setup(
        app_path=str(workspace / "uploads" / ESSAY / "sub"),
        kb1_path=str(workspace / "KB1"),
        step="preview",
    )
    assert bad_setup["ok"] is False

    # write_secret_text refuses symlinks and repo paths
    target = tmp_path / "real.json"
    target.write_text("keep\n", encoding="utf-8")
    link = tmp_path / "sym.json"
    os.symlink(target, link)
    with pytest.raises(OSError):
        write_secret_text(link, "overwrite\n")
    assert target.read_text(encoding="utf-8") == "keep\n"
    with pytest.raises(RepoSaveRefused):
        write_secret_text(repo_root() / "src" / "essay_writer" / "setup.secrets.json", "{}")

    # essay_originals & essay_files_sort ignore setup.secrets.json
    mod_uploads = workspace / "uploads" / ESSAY
    mod_uploads.mkdir(parents=True, exist_ok=True)
    (mod_uploads / "setup.secrets.json").write_text('{"CONSENSUS_API_KEY": "secret"}\n')
    listing = essay_originals(seq, "list")
    assert all(item["name"] != "setup.secrets.json" for item in listing["uploads"])
    read_secret = essay_originals(seq, "read", "setup.secrets.json")
    assert read_secret["ok"] is False

    (workspace / "uploads" / "setup.secrets.json").write_text("{}")
    loose = essay_unassigned_collect("preview")
    assert "setup.secrets.json" not in loose["files"]

    # projects._local_pin rejects .. and repo files; sequence_mac_candidates filters unsafe paths
    del_traversal = essay_project_delete(
        ESSAY, "preview", where="local", localPaths=[f"{tmp_path}/a/../b.docx"]
    )
    assert del_traversal["ok"] is False
    del_repo = essay_project_delete(
        ESSAY, "preview", where="local", localPaths=[str(repo_root() / "README.md")]
    )
    assert del_repo["ok"] is False

    seq_dir = workspace / "Essay-writer" / ESSAY / "versions" / "1"
    (seq_dir / "tracking").mkdir(parents=True, exist_ok=True)
    (seq_dir / "tracking" / "mac-deliverables.json").write_text(
        json.dumps(
            {
                "paths": [
                    f"{tmp_path}/a/../escape.docx",
                    str(repo_root() / "src" / "evil.docx"),
                    str(workspace / "Essay-writer" / ESSAY / "state.json"),
                ]
            }
        ),
        encoding="utf-8",
    )
    candidates = sequence_mac_candidates(seq)
    assert candidates == []
