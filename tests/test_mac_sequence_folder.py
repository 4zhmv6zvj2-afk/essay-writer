"""Mac module + per-sequence Essay Bot folder. Stable ids: AC1–AC5."""

from __future__ import annotations

import inspect
from pathlib import Path

from helpers import (
    ESSAY,
    mac_handoff_sequence_dir,
    open_sequence,
    plant_gathered_source,
    write_upload,
)

from essay_writer.install.first_run import (
    build_deliverable_handoff,
    copy_deliverable_to_mac,
    ensure_sequence_mac_folder,
    module_shared_mac_deliverables_dir,
    sequence_mac_deliverables_dir,
)
from essay_writer.workspace.paths import sequence_number

REPO = Path(__file__).resolve().parents[1]


def _essay_bot(tmp_path) -> Path:
    return tmp_path / "Documents" / "Essay Bot"


def test_ensure_sequence_mac_folder_creates_module_essay_id_and_shared_folders(
    workspace, tmp_path, monkeypatch
):
    """AC1–AC2. ensure_sequence_mac_folder creates <module>/<essay_id>/ and <module>/shared/."""
    bot = _essay_bot(tmp_path)
    bot.mkdir(parents=True)
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(bot))
    write_upload(workspace)
    seq = open_sequence()
    record = ensure_sequence_mac_folder(seq)
    folder = mac_handoff_sequence_dir(bot, seq)
    shared = bot / ESSAY / "shared"
    assert folder.is_dir()
    assert shared.is_dir()
    assert record.get("ok") is True
    assert record.get("remembered") is True
    assert record.get("path") == str(folder.resolve())
    assert record.get("shared_path") == str(shared.resolve())
    assert sequence_mac_deliverables_dir(seq) == folder
    assert module_shared_mac_deliverables_dir(seq) == shared
    assert (bot / ESSAY).is_dir()


def test_ac3_handoff_copies_into_sequence_folder_not_flat_bot(workspace, tmp_path, monkeypatch):
    """AC3. Student Word and zip handoff copies into <module>/<essay_id>, not flat Essay Bot."""
    bot = _essay_bot(tmp_path)
    bot.mkdir(parents=True)
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(bot))
    seq = open_sequence()
    plant_gathered_source(seq)
    out = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output"
    out.mkdir(parents=True, exist_ok=True)
    (out / "annotation.docx").write_bytes(b"ann")
    (out / "papers.zip").write_bytes(b"zip")
    copied = copy_deliverable_to_mac(out / "annotation.docx")
    assert copied["copied"] is True
    seq_folder = mac_handoff_sequence_dir(bot, seq)
    assert copied["path"] == str((seq_folder / "annotation.docx").resolve())
    assert not (bot / "annotation.docx").exists()
    assert not (bot / seq / "annotation.docx").exists()
    handoff = build_deliverable_handoff(out)
    assert handoff["copied"] is True
    assert (seq_folder / "papers.zip").is_file()


def test_ac4_two_sequences_do_not_overwrite_fixed_deliverable_names(
    workspace, tmp_path, monkeypatch
):
    """AC4. Two sequences keep separate annotation.docx copies under their essay_id folders."""
    bot = _essay_bot(tmp_path)
    bot.mkdir(parents=True)
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(bot))
    write_upload(workspace)
    seq1 = open_sequence()
    seq2 = open_sequence()
    assert seq2 != seq1

    for seq, tag in ((seq1, b"one"), (seq2, b"two")):
        number = sequence_number(seq)
        out = workspace / "Essay-writer" / ESSAY / "versions" / str(number) / "output"
        out.mkdir(parents=True, exist_ok=True)
        (out / "annotation.docx").write_bytes(tag)
        copy_deliverable_to_mac(out / "annotation.docx")
    first = (mac_handoff_sequence_dir(bot, seq1) / "annotation.docx").read_bytes()
    second = (mac_handoff_sequence_dir(bot, seq2) / "annotation.docx").read_bytes()
    assert first == b"one"
    assert second == b"two"


def test_ac5_build_covered_mac_copy_and_sequence_folder_share_implementation():
    """AC5. Mac copy and sequence folder helpers share one implementation slice."""
    from essay_writer.install import first_run

    copy_src = inspect.getsource(copy_deliverable_to_mac)
    ensure_src = inspect.getsource(ensure_sequence_mac_folder)
    assert "_mac_copy_folder" in copy_src or "sequence_mac_deliverables_dir" in copy_src
    assert "module_shared_mac_deliverables_dir" in ensure_src
    assert "module_mac_deliverables_dir" in inspect.getsource(
        first_run.sequence_mac_deliverables_dir
    )
