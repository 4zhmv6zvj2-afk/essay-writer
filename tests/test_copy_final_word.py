"""Copy a reviewed final Word file byte-for-byte only when its hash matches."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from docx import Document
from helpers import (
    ESSAY,
    mac_handoff_sequence_dir,
    marker_source,
    open_sequence,
    plant_review_word_hash,
    with_word_references,
    write_upload,
)

from essay_writer.stages import late_chain
from essay_writer.word.review import essay_review, stored_review_word_hashes
from essay_writer.word.word import word_manifest, write_docx
from essay_writer.workspace import user_place
from essay_writer.workspace.durable import RepoSaveRefused
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.paths import essay_dir, module_code, work_dir
from essay_writer.workspace.state import load_state, save_state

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
    drafted = essay_review(seq, "9", "PASS", "preview", constitution=CONSTITUTION)
    assert drafted["ok"] is True, drafted
    stored = essay_review(seq, "9", "PASS", "save", constitution=CONSTITUTION)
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
    expected_bytes = _save_docx(source, f"{CONSTITUTION} [@S1].")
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
    monkeypatch.setattr(user_place, "documents_root", lambda override=None: documents)
    seq = open_sequence()
    source = work_dir(seq) / "output" / f"{seq}.docx"
    expected_bytes = _save_docx(source, f"{CONSTITUTION} [@S1].")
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
    expected_bytes = _save_docx(source, f"{CONSTITUTION} [@S1].")
    _review_word(seq, source)

    missing_docs = tmp_path / "MissingDocuments"
    monkeypatch.setattr(user_place, "documents_root", lambda override=None: missing_docs)
    late_chain.copy_final_word(seq, source)

    seq_final = _sequence_final(seq)
    assert seq_final.is_file()
    assert seq_final.read_bytes() == expected_bytes
    assert not missing_docs.exists()

    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    monkeypatch.setattr(user_place, "documents_root", lambda override=None: None)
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
    _save_docx(source, f"{CONSTITUTION} [@S1].")
    _review_word(seq, source)

    seq_final = _sequence_final(seq)
    seq_final.parent.mkdir(parents=True, exist_ok=True)
    seq_final.write_bytes(b"existing-sequence-final")
    mac_final = mac_handoff_sequence_dir(documents, seq) / f"{module_code(seq)}-final.docx"
    mac_final.parent.mkdir(parents=True, exist_ok=True)
    mac_final.write_bytes(b"existing-student-final")

    _save_docx(source, f"{CONSTITUTION} Edited after review [@S1].")
    assert file_sha256(source) not in stored_review_word_hashes(work_dir(seq))

    late_chain.copy_final_word(seq, source)

    assert seq_final.read_bytes() == b"existing-sequence-final"
    assert mac_final.read_bytes() == b"existing-student-final"


def test_absent_review_hash_writes_neither_destination(workspace, monkeypatch, tmp_path) -> None:
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    seq = open_sequence()
    source = work_dir(seq) / "output" / f"{seq}.docx"
    _save_docx(source, f"{CONSTITUTION} [@S1].")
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
    _save_docx(source, f"{CONSTITUTION} [@S1].")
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
        "essay_writer.word.review_state.stored_review_word_hashes",
        lambda _folder: stored_hashes,
    )
    with pytest.raises(RepoSaveRefused):
        late_chain.copy_final_word(seq, source)
    assert not repo_work.exists()


def _base_pack(seq: str, body: str = "One corridor moved.") -> dict:
    return {
        "essay_id": seq,
        "title": "Chokepoints on the corridor",
        "referencing": "harvard",
        "assessment": "Individual report",
        "conclusion": "noted",
        "sections": [{"heading": "Notes", "body": body}],
    }


def _store_pack(seq: str, body: dict, *, research_sources: list | None = None) -> None:
    state = load_state(seq)
    if research_sources is not None:
        state["research"] = {"summary": {"sources": research_sources}, "full": None}
    state["saved_pack"] = body
    save_state(seq, state)


def test_stage10_has_no_rebuild_and_delivers_via_copy_final_word(
    workspace, monkeypatch, tmp_path
) -> None:
    from essay_writer.word import word

    assert not hasattr(late_chain, "_".join(("build", "finished", "word")))
    assert not hasattr(late_chain, "_".join(("", "saved", "draft", "lines", "for", "write")))

    seen: list[Path] = []
    real_write_docx = word.write_docx

    def spy_write_docx(essay_id, draft, report, path, **kwargs):
        seen.append(path)
        return real_write_docx(essay_id, draft, report, path, **kwargs)

    _brief()
    seq = open_sequence()
    draft_pack = with_word_references(_base_pack(seq, f"{CONSTITUTION} One corridor moved [@S1]."))
    prepared, report = word_manifest(seq, draft_pack, product_log=False)

    source = work_dir(seq) / "output" / f"{seq}.docx"
    real_write_docx(seq, prepared, report, source)
    original_bytes = source.read_bytes()
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _review_word(seq, source)

    copied_calls: list[tuple[str, Path]] = []
    real_copy = late_chain.copy_final_word

    def spy_copy(essay_id, src, **kwargs):
        copied_calls.append((essay_id, Path(src)))
        return real_copy(essay_id, src, **kwargs)

    monkeypatch.setattr(word, "write_docx", spy_write_docx)
    monkeypatch.setattr(late_chain, "copy_final_word", spy_copy)
    _store_pack(seq, draft_pack, research_sources=[marker_source()])
    result = late_chain.write_stage10(seq)
    assert result["ok"] is True, result
    assert result["sequence_written"] is True
    assert result["copied"] is True
    assert seen == []
    assert copied_calls == [(seq, source)]
    assert source.read_bytes() == original_bytes
    assert _sequence_final(seq).read_bytes() == original_bytes
    mac_dir = mac_handoff_sequence_dir(documents, seq)
    assert (mac_dir / f"{module_code(seq)}-final.docx").read_bytes() == original_bytes
    assert (mac_dir / f"{module_code(seq)}-comments.docx").is_file()
    assert result["findings_file"]["wrote"] is True

    reply = late_chain.finish_stage_reply(
        {"ok": True, "stored": True, "final_word": copy.deepcopy(result)},
        seq,
        "10",
    )
    assert reply["ok"] is True, reply
    assert seen == []
    assert copied_calls == [(seq, source)]


def test_stage10_failed_checks_leave_existing_word_unchanged_and_skip_copy(
    workspace, monkeypatch, tmp_path
) -> None:
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    monkeypatch.setattr(
        late_chain,
        "copy_final_word",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("copy_final_word called")),
    )

    # 1. Missing footer
    seq_footer = open_sequence()
    source_footer = work_dir(seq_footer) / "output" / f"{seq_footer}.docx"
    before_footer = _save_docx(source_footer, f"{CONSTITUTION} (Smith, 2020).")
    plant_review_word_hash(seq_footer, source_footer)
    _store_pack(seq_footer, with_word_references(_base_pack(seq_footer)))
    res_footer = late_chain.write_stage10(seq_footer)
    assert (res_footer["ok"], res_footer["sequence_written"], res_footer["refused"]) == (
        False,
        False,
        "footer",
    )
    assert source_footer.read_bytes() == before_footer
    assert not _sequence_final(seq_footer).exists()

    # 2. Empty references
    seq_refs = open_sequence()
    source_refs = work_dir(seq_refs) / "output" / f"{seq_refs}.docx"
    no_ref_pack = _base_pack(seq_refs)
    prepared_refs, report_refs = word_manifest(seq_refs, no_ref_pack, product_log=False)
    write_docx(seq_refs, prepared_refs, report_refs, source_refs)
    before_refs = source_refs.read_bytes()
    plant_review_word_hash(seq_refs, source_refs)
    _store_pack(seq_refs, with_word_references(no_ref_pack))
    res_refs = late_chain.write_stage10(seq_refs)
    assert (res_refs["ok"], res_refs["sequence_written"], res_refs["refused"]) == (
        False,
        False,
        "empty-references",
    )
    assert source_refs.read_bytes() == before_refs
    assert not _sequence_final(seq_refs).exists()

    # 3. Harvard reference check failure
    write_upload(
        workspace,
        ESSAY,
        "qin.md",
        "Qin, Y.\n2021\nStakeholder mapping\nJournal of Practice\n8\n1\n2-9\n10.1000/stake\n"
        "The Strait handles a large share of flows.\n",
    )
    seq_harvard = open_sequence()
    source_harvard = work_dir(seq_harvard) / "output" / f"{seq_harvard}.docx"
    qin_source = {
        "id": "src-1",
        "origin": "upload",
        "locator": f"uploads/{ESSAY}/qin.md",
        "author": "Qin, Y.",
        "year": "2021",
        "title": "Stakeholder mapping",
        "container": "Journal of Practice",
        "volume": "8",
        "issue": "1",
        "pages": "2-9",
        "doi": "10.1000/stake",
        "quote": "The Strait handles a large share of flows.",
    }
    bad_line = (
        "Qin, Y. (2021) 'Stakeholder mapping', Practice Notes, 8(1), pp. 99-100. "
        "Available at: doi:10.9999/made."
    )
    harvard_pack = {
        **_base_pack(seq_harvard, "The Strait flows (Qin, 2021)."),
        "sources": [qin_source],
        "references_markdown": bad_line,
    }
    _store_pack(seq_harvard, harvard_pack, research_sources=[qin_source])
    prepared_h, report_h = word_manifest(seq_harvard, harvard_pack, product_log=False)
    write_docx(seq_harvard, prepared_h, report_h, source_harvard)
    before_harvard = source_harvard.read_bytes()
    plant_review_word_hash(seq_harvard, source_harvard)
    res_harvard = late_chain.write_stage10(seq_harvard)
    assert (res_harvard["ok"], res_harvard["sequence_written"], res_harvard["refused"]) == (
        False,
        False,
        "harvard-references",
    )
    assert source_harvard.read_bytes() == before_harvard
    assert not _sequence_final(seq_harvard).exists()


def test_stage10_hash_mismatch_writes_no_final_files_and_keeps_source(
    workspace, monkeypatch, tmp_path
) -> None:
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    seq = open_sequence()
    source = work_dir(seq) / "output" / f"{seq}.docx"
    draft_pack = with_word_references(_base_pack(seq))
    prepared, report = word_manifest(seq, draft_pack, product_log=False)
    write_docx(seq, prepared, report, source)
    source_bytes = source.read_bytes()

    seq_final = _sequence_final(seq)
    seq_final.parent.mkdir(parents=True, exist_ok=True)
    seq_final.write_bytes(b"kept-sequence-final")
    mac_dir = mac_handoff_sequence_dir(documents, seq)
    mac_final = mac_dir / f"{module_code(seq)}-final.docx"
    mac_final.parent.mkdir(parents=True, exist_ok=True)
    mac_final.write_bytes(b"kept-student-final")
    _store_pack(seq, draft_pack, research_sources=[marker_source()])

    result = late_chain.write_stage10(seq)
    assert (result["ok"], result["sequence_written"], result["copied"], result["refused"]) == (
        False,
        False,
        False,
        "hash-mismatch",
    )
    assert source.read_bytes() == source_bytes
    assert seq_final.read_bytes() == b"kept-sequence-final"
    assert mac_final.read_bytes() == b"kept-student-final"
    assert not (mac_dir / f"{module_code(seq)}-comments.docx").exists()


def test_copy_final_word_refuses_when_draft_or_sources_change_after_pass(
    workspace, monkeypatch, tmp_path
) -> None:
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    seq = open_sequence()
    folder = work_dir(seq)
    draft_path = folder / "draft.json"
    sources_path = folder / "sources.json"
    initial_draft = '{"title": "Draft"}\n'
    initial_sources = '{"written": true, "entries": []}\n'
    draft_path.write_text(initial_draft, encoding="utf-8")
    sources_path.write_text(initial_sources, encoding="utf-8")

    source = folder / "output" / f"{seq}.docx"
    expected_bytes = _save_docx(source, f"{CONSTITUTION} [@S1].")
    _review_word(seq, source)

    seq_final = _sequence_final(seq)
    seq_final.parent.mkdir(parents=True, exist_ok=True)
    seq_final.write_bytes(b"kept-sequence-final")
    mac_final = mac_handoff_sequence_dir(documents, seq) / f"{module_code(seq)}-final.docx"
    mac_final.parent.mkdir(parents=True, exist_ok=True)
    mac_final.write_bytes(b"kept-student-final")

    draft_path.write_text('{"title": "Edited"}\n', encoding="utf-8")
    res_draft = late_chain.copy_final_word(seq, source)
    assert res_draft["ok"] is False
    assert res_draft["copied"] is False
    assert res_draft["sequence_written"] is False
    assert seq_final.read_bytes() == b"kept-sequence-final"
    assert mac_final.read_bytes() == b"kept-student-final"

    draft_path.write_text(initial_draft, encoding="utf-8")
    sources_path.write_text(
        '{"written": true, "entries": [{"short_id": "S1"}]}\n', encoding="utf-8"
    )
    res_sources = late_chain.copy_final_word(seq, source)
    assert res_sources["ok"] is False
    assert res_sources["copied"] is False
    assert res_sources["sequence_written"] is False
    assert seq_final.read_bytes() == b"kept-sequence-final"
    assert mac_final.read_bytes() == b"kept-student-final"

    sources_path.write_text(initial_sources, encoding="utf-8")
    res_ok = late_chain.copy_final_word(seq, source)
    assert res_ok["ok"] is True
    assert res_ok["copied"] is True
    assert res_ok["sequence_written"] is True
    assert seq_final.read_bytes() == expected_bytes
    assert mac_final.read_bytes() == expected_bytes


def test_copy_final_word_keeps_word_only_pass_without_record_fingerprint(
    workspace, monkeypatch, tmp_path
) -> None:
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    seq = open_sequence()
    folder = work_dir(seq)
    source = folder / "output" / f"{seq}.docx"
    expected_bytes = _save_docx(source, f"{CONSTITUTION} [@S1].")
    plant_review_word_hash(seq, source)

    (folder / "draft.json").write_text('{"title": "Word-only"}\n', encoding="utf-8")
    (folder / "sources.json").write_text('{"written": true}\n', encoding="utf-8")

    res = late_chain.copy_final_word(seq, source)
    assert res["ok"] is True
    assert res["copied"] is True
    assert res["sequence_written"] is True
    assert _sequence_final(seq).read_bytes() == expected_bytes
    mac_final = mac_handoff_sequence_dir(documents, seq) / f"{module_code(seq)}-final.docx"
    assert mac_final.read_bytes() == expected_bytes


def test_copy_final_word_fails_when_written_destination_bytes_differ(
    workspace, monkeypatch, tmp_path
) -> None:
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    seq = open_sequence()
    source = work_dir(seq) / "output" / f"{seq}.docx"
    _save_docx(source, f"{CONSTITUTION} [@S1].")
    _review_word(seq, source)

    seq_final = _sequence_final(seq)
    mac_final = mac_handoff_sequence_dir(documents, seq) / f"{module_code(seq)}-final.docx"
    real_replace = late_chain.replace_bytes

    def _tamper_mac(path: Path, data: bytes) -> None:
        if path == mac_final:
            real_replace(path, b"tampered-copy")
        else:
            real_replace(path, data)

    monkeypatch.setattr(late_chain, "replace_bytes", _tamper_mac)
    res_mac = late_chain.copy_final_word(seq, source)
    assert res_mac["ok"] is False
    assert res_mac["copied"] is False

    def _tamper_seq(path: Path, data: bytes) -> None:
        if path == seq_final:
            real_replace(path, b"tampered-sequence")
        else:
            real_replace(path, data)

    monkeypatch.setattr(late_chain, "replace_bytes", _tamper_seq)
    res_seq = late_chain.copy_final_word(seq, source)
    assert res_seq["ok"] is False
    assert res_seq["sequence_written"] is False
