"""Copy a reviewed final Word file byte-for-byte only when its hash matches."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from docx import Document
from helpers import ESSAY, mac_handoff_sequence_dir, open_sequence, with_word_references

from essay_writer import late_chain
from essay_writer.canon import file_sha256
from essay_writer.known_paths import RepoSaveRefused
from essay_writer.paths import essay_dir, module_code, work_dir
from essay_writer.review import essay_review, stored_review_word_hashes
from essay_writer.state import load_state, save_state
from essay_writer.word import word_manifest

REPO = Path(__file__).resolve().parents[1]
CONSTITUTION = "This is a report. How do chokepoints constrain the corridor?"


def _brief() -> None:
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Genre: report\nQuestion: How do chokepoints constrain the corridor?\n",
        encoding="utf-8",
    )


def _save_docx(path: Path, text: str) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_paragraph(text)
    document.save(str(path))
    return path.read_bytes()


def _sequence_final(seq: str) -> Path:
    project = module_code(seq)
    return work_dir(seq) / "output" / f"{project}-10" / f"{project}-final.docx"


def _review_word(seq: str, source: Path) -> str:
    _brief()
    drafted = essay_review(seq, "9", "PASS", "draft", constitution=CONSTITUTION)
    assert drafted["ok"] is True, drafted
    stored = essay_review(seq, "9", "PASS", "confirm", constitution=CONSTITUTION)
    assert stored["stored"] is True, stored
    digest = file_sha256(source)
    assert digest in stored_review_word_hashes(work_dir(seq))
    return digest


def test_matching_review_hash_copies_exact_bytes_to_sequence_and_mac_handoff(
    workspace, monkeypatch, tmp_path
) -> None:
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    seq = open_sequence()
    source = work_dir(seq) / "output" / f"{seq}.docx"
    expected_bytes = _save_docx(source, f"{CONSTITUTION} (Smith, 2020).")
    _review_word(seq, source)

    late_chain.copy_final_word(seq, source)

    seq_final = _sequence_final(seq)
    mac_final = mac_handoff_sequence_dir(documents, seq) / f"{module_code(seq)}-final.docx"
    assert seq_final.is_file()
    assert mac_final.is_file()
    assert seq_final.read_bytes() == expected_bytes
    assert mac_final.read_bytes() == expected_bytes


def test_matching_review_hash_copies_to_existing_documents_root_without_mac_handoff(
    workspace, monkeypatch, tmp_path
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    documents = tmp_path / "Documents"
    documents.mkdir()
    monkeypatch.setattr(late_chain, "documents_root", lambda override=None: documents)
    seq = open_sequence()
    source = work_dir(seq) / "output" / f"{seq}.docx"
    expected_bytes = _save_docx(source, f"{CONSTITUTION} (Smith, 2020).")
    _review_word(seq, source)

    late_chain.copy_final_word(seq, source)

    seq_final = _sequence_final(seq)
    doc_final = documents / f"{module_code(seq)}-10" / f"{module_code(seq)}-final.docx"
    assert seq_final.is_file()
    assert doc_final.is_file()
    assert seq_final.read_bytes() == expected_bytes
    assert doc_final.read_bytes() == expected_bytes


def test_unmounted_student_folder_writes_only_sequence_final(
    workspace, monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", "open")
    seq = open_sequence()
    source = work_dir(seq) / "output" / f"{seq}.docx"
    expected_bytes = _save_docx(source, f"{CONSTITUTION} (Smith, 2020).")
    _review_word(seq, source)

    missing_docs = tmp_path / "MissingDocuments"
    monkeypatch.setattr(late_chain, "documents_root", lambda override=None: missing_docs)
    late_chain.copy_final_word(seq, source)

    seq_final = _sequence_final(seq)
    assert seq_final.is_file()
    assert seq_final.read_bytes() == expected_bytes
    assert not missing_docs.exists()

    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    monkeypatch.setattr(late_chain, "documents_root", lambda override=None: None)
    seq_final.unlink()
    late_chain.copy_final_word(seq, str(source))
    assert seq_final.is_file()
    assert seq_final.read_bytes() == expected_bytes


def test_changed_source_writes_neither_destination_and_preserves_existing(
    workspace, monkeypatch, tmp_path
) -> None:
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    seq = open_sequence()
    source = work_dir(seq) / "output" / f"{seq}.docx"
    _save_docx(source, f"{CONSTITUTION} (Smith, 2020).")
    _review_word(seq, source)

    seq_final = _sequence_final(seq)
    seq_final.parent.mkdir(parents=True, exist_ok=True)
    seq_final.write_bytes(b"existing-sequence-final")
    mac_final = mac_handoff_sequence_dir(documents, seq) / f"{module_code(seq)}-final.docx"
    mac_final.parent.mkdir(parents=True, exist_ok=True)
    mac_final.write_bytes(b"existing-student-final")

    _save_docx(source, f"{CONSTITUTION} Edited after review (Smith, 2020).")
    assert file_sha256(source) not in stored_review_word_hashes(work_dir(seq))

    late_chain.copy_final_word(seq, source)

    assert seq_final.read_bytes() == b"existing-sequence-final"
    assert mac_final.read_bytes() == b"existing-student-final"


def test_absent_review_hash_writes_neither_destination(workspace, monkeypatch, tmp_path) -> None:
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    seq = open_sequence()
    source = work_dir(seq) / "output" / f"{seq}.docx"
    _save_docx(source, f"{CONSTITUTION} (Smith, 2020).")
    assert stored_review_word_hashes(work_dir(seq)) == set()

    late_chain.copy_final_word(seq, source)

    assert not _sequence_final(seq).exists()
    mac_final = mac_handoff_sequence_dir(documents, seq) / f"{module_code(seq)}-final.docx"
    assert not mac_final.exists()

    seq_final = _sequence_final(seq)
    seq_final.parent.mkdir(parents=True, exist_ok=True)
    seq_final.write_bytes(b"kept-seq")
    mac_final.parent.mkdir(parents=True, exist_ok=True)
    mac_final.write_bytes(b"kept-mac")
    late_chain.copy_final_word(seq, source)
    assert seq_final.read_bytes() == b"kept-seq"
    assert mac_final.read_bytes() == b"kept-mac"


def test_destination_inside_code_checkout_raises_repo_save_refused_and_writes_nothing(
    workspace, monkeypatch
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", "open")
    seq = open_sequence()
    source = work_dir(seq) / "output" / f"{seq}.docx"
    _save_docx(source, f"{CONSTITUTION} (Smith, 2020).")
    _review_word(seq, source)

    repo_dest = REPO / "src" / "essay_writer" / "_refused_copy_final_word_test"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(repo_dest))
    with pytest.raises(RepoSaveRefused):
        late_chain.copy_final_word(seq, source)

    assert not _sequence_final(seq).exists()
    assert not repo_dest.exists()

    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", "open")
    repo_work = REPO / "src" / "essay_writer" / "_refused_work_dir_test"
    real_work_dir = late_chain.work_dir

    def _work_dir(essay_id: str) -> Path:
        if essay_id == seq:
            return repo_work
        return real_work_dir(essay_id)

    stored_hashes = stored_review_word_hashes(real_work_dir(seq))
    monkeypatch.setattr(late_chain, "work_dir", _work_dir)
    monkeypatch.setattr(
        "essay_writer.review.stored_review_word_hashes",
        lambda _folder: stored_hashes,
    )
    with pytest.raises(RepoSaveRefused):
        late_chain.copy_final_word(seq, source)
    assert not repo_work.exists()


def test_build_finished_word_calls_write_docx_and_stage10_does_not_call_copy_final_word(
    workspace, monkeypatch, tmp_path
) -> None:
    from essay_writer import word

    seen: list[Path] = []
    real_write_docx = word.write_docx

    def spy_write_docx(essay_id, pack, report, path, **kwargs):
        seen.append(path)
        return real_write_docx(essay_id, pack, report, path, **kwargs)

    monkeypatch.setattr(word, "write_docx", spy_write_docx)
    _brief()
    seq = open_sequence()
    pack = with_word_references(
        {
            "essay_id": seq,
            "title": "Chokepoints on the corridor",
            "referencing": "harvard",
            "assessment": "Individual report",
            "conclusion": "noted",
            "sections": [{"heading": "Notes", "body": "One corridor moved."}],
        }
    )
    prepared, report = word_manifest(seq, pack, product_log=False)
    built_path = tmp_path / "built.docx"
    late_chain.build_finished_word(seq, prepared, report, built_path)
    assert seen == [built_path]

    def forbid_copy(*_args, **_kwargs):
        raise AssertionError("copy_final_word must not be called by stage 10 write or reply")

    monkeypatch.setattr(late_chain, "copy_final_word", forbid_copy)
    state = load_state(seq)
    state["saved_pack"] = pack
    save_state(seq, state)
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    result = late_chain.write_stage10(seq)
    assert result["ok"] is True, result

    reply = late_chain.finish_stage_reply(
        {"ok": True, "stored": True, "final_word": copy.deepcopy(result)},
        seq,
        "10",
        armed=False,
    )
    assert reply["ok"] is True, reply
