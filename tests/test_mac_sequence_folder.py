"""Mac module + per-sequence Essay Bot folder. Stable ids: AC1–AC5."""

from __future__ import annotations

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


def test_ac5_build_covered_mac_copy_and_sequence_folder_share_implementation(
    workspace, tmp_path, monkeypatch
):
    """AC5. Mac copy, sequence folder, and module/shared helpers track one Mac handoff root."""
    from essay_writer.install import first_run

    write_upload(workspace)
    seq = open_sequence()
    out = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output"
    out.mkdir(parents=True, exist_ok=True)
    deliverable = out / "annotation.docx"
    deliverable.write_bytes(b"ann-v1")

    bot_one = _essay_bot(tmp_path)
    bot_two = tmp_path / "Documents" / "Essay Bot Two"
    for bot in (bot_one, bot_two):
        bot.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(bot))

        seq_dir = first_run.sequence_mac_deliverables_dir(seq)
        mod_dir = first_run.module_mac_deliverables_dir(ESSAY)
        shared_dir = first_run.module_shared_mac_deliverables_dir(seq)
        assert seq_dir is not None and mod_dir is not None and shared_dir is not None
        assert seq_dir.parent == mod_dir
        assert shared_dir.parent == mod_dir

        ensured = ensure_sequence_mac_folder(seq)
        assert ensured["ok"] is True
        assert Path(ensured["path"]) == seq_dir.resolve()
        assert Path(ensured["module_path"]) == mod_dir.resolve()
        assert Path(ensured["shared_path"]) == shared_dir.resolve()
        assert seq_dir.is_dir() and shared_dir.is_dir()

        copied = copy_deliverable_to_mac(deliverable)
        assert copied["copied"] is True
        copied_path = Path(copied["path"])
        assert copied_path.parent == seq_dir.resolve()
        assert copied_path == (seq_dir / "annotation.docx").resolve()
        assert copied_path.read_bytes() == b"ann-v1"

    assert (bot_one / ESSAY / seq / "annotation.docx").is_file()
    assert (bot_two / ESSAY / seq / "annotation.docx").is_file()
    assert (bot_two / ESSAY / "shared").is_dir()
