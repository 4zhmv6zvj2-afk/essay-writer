import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import ESSAY, open_sequence, picked, write_upload

from essay_writer.brief import vision
from essay_writer.diagnostics.health import essay_health
from essay_writer.install.setup import SETUP_PROMPT, essay_setup
from essay_writer.server import INSTRUCTIONS
from essay_writer.word import docx_primitives
from essay_writer.workspace import projects
from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.intake import essay_intake, essay_unassigned_collect
from essay_writer.workspace.known_paths import repo_root
from essay_writer.workspace.paths import (
    essay_dir,
    kb1_module_dir,
    kb1_sequence_dir,
    read_last_saved,
    recommended_paths,
    sequence_dir,
    uploads_dir,
    work_dir,
)
from essay_writer.workspace.projects import (
    _replace_token,
    essay_project_archive,
    essay_project_delete,
    essay_project_unarchive,
    essay_projects,
    essay_sequence_new,
)
from essay_writer.workspace.state import load_state, save_state

MODULE = "MOD1011AA"


def _docx(path: Path, paragraphs: list[str], headings: list[str] | None = None) -> None:
    document = Document()
    for heading in headings or []:
        document.add_heading(heading, level=1)
    for text in paragraphs:
        document.add_paragraph(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(path))


def _confirm_new(parent: str | None = None) -> dict:
    draft = essay_sequence_new(MODULE, "preview", parent)
    assert draft["ok"] is True
    assert draft["wrote"] is False
    return essay_sequence_new(
        MODULE, "save", parent, previewFingerprint=draft["previewFingerprint"]
    )


def test_instructions_ask_for_a_sequence_before_writing():
    text = INSTRUCTIONS.casefold()
    assert "essay_projects" in text
    assert "mod1011aa-5" in text
    assert "essay_version_new" in text


def test_sequence_rewrite_leaves_a_longer_number_alone():
    text = "MOD1011AA-1 and MOD1011AA-10 versions/1/output versions/10"
    updated = _replace_token(text, "MOD1011AA-1", "MOD1011AA-2")
    updated = _replace_token(updated, "versions/1", "versions/2")
    assert updated == "MOD1011AA-2 and MOD1011AA-10 versions/2/output versions/10"


def test_setup_prompt_does_not_clone_and_names_the_cloud_folders():
    text = SETUP_PROMPT.casefold()
    assert "nothing is cloned" in text
    assert "git clone" not in text
    assert "grok build" in text
    assert "agent login" not in text
    assert "/workspace/essay-writer/app" in text
    assert "/workspace/essay-writer/kb1" in text
    assert "grok --version" in text
    assert "install_grokbuild true" not in text


def test_setup_creates_folders_without_installing(tmp_path, monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(tmp_path / "ledger"))
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "missing-cloud")
    app = tmp_path / "app"
    kb1 = tmp_path / "KB1"
    refused = essay_setup(install_grokbuild=True, app_path=str(app), kb1_path=str(kb1))
    assert refused["ok"] is False
    assert not app.exists()
    draft = essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="preview",
        acknowledge_skipped_searches=True,
    )
    assert draft["ok"] is True
    assert draft["wrote"] is False
    assert not app.exists()
    assert not kb1.exists()
    assert not (tmp_path / "setup.json").exists()
    result = essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="save",
        acknowledge_skipped_searches=True,
    )
    assert result["ok"] is True
    assert "clone" not in result
    assert "repo" not in result
    assert result["app_path"] == str(app.resolve())
    assert app.is_dir()
    assert (app / "Essay-writer").is_dir()
    assert (app / "uploads").is_dir()
    assert (app / "loose").is_dir()
    assert kb1.is_dir()
    assert result["grokbuild"]["ran_install"] is False
    assert result["grokbuild"]["where"] == "user-local"
    assert result["where"] == "user-local"
    record = json.loads((tmp_path / "setup.json").read_text(encoding="utf-8"))
    assert record["app_path"] == str(app.resolve())
    assert record["app"] == str(app.resolve())
    assert record["app_path"] != "open"
    assert record["kb1"] == str(kb1.resolve())
    assert not any(kb1.iterdir())


def test_recommended_paths_use_the_cloud_workspace(monkeypatch, tmp_path):
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", cloud)
    app, kb1 = recommended_paths()
    assert app == cloud / "Essay-writer" / "app"
    assert kb1 == cloud / "Essay-writer" / "KB1"


def test_recommended_paths_without_a_cloud_workspace(monkeypatch, tmp_path):
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "missing")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert recommended_paths() is None
    assert not (tmp_path / "Documents").exists()


def test_roll_forward_parent_allocates_last_plus_one_not_parent_plus_one(workspace):
    for parent_number in (1, 4):
        if parent_number == 1:
            assert _confirm_new()["version_id"] == f"{MODULE}-1"
        else:
            save_state(
                f"{MODULE}-{parent_number}",
                {
                    "essay_id": f"{MODULE}-{parent_number}",
                    "sequence": parent_number,
                    "sequence_id": f"{MODULE}-{parent_number}",
                    "research": {"summary": None, "full": None},
                    "validations": {},
                    "word": {},
                    "revisions": [],
                    "shelf": {},
                },
            )
            (sequence_dir(MODULE, parent_number)).mkdir(parents=True, exist_ok=True)
    for number in range(5, 16):
        (sequence_dir(MODULE, number)).mkdir(parents=True, exist_ok=True)
        (sequence_dir(MODULE, number) / "state.json").write_text("{}\n", encoding="utf-8")
    pick = essay_projects("roll-forward", MODULE)
    assert pick["sequence_pick"] is True
    assert pick["next_sequence_id"] == f"{MODULE}-16"
    assert f"{MODULE}-4" in pick["versions"]
    draft = essay_sequence_new(MODULE, "preview", f"{MODULE}-4")
    assert draft["parent"] == f"{MODULE}-4"
    assert draft["version_id"] == f"{MODULE}-16"
    opened = essay_sequence_new(
        MODULE, "save", f"{MODULE}-4", previewFingerprint=draft["previewFingerprint"]
    )
    assert opened["version_id"] == f"{MODULE}-16"
    child = json.loads((sequence_dir(MODULE, 16) / "state.json").read_text(encoding="utf-8"))
    assert child["branched_from"] == f"{MODULE}-4"


def test_continue_lists_latest_sequence_only(workspace):
    assert _confirm_new()["version_id"] == f"{MODULE}-1"
    assert _confirm_new()["version_id"] == f"{MODULE}-2"
    report = essay_projects("continue")
    row = report["rows"][0]
    assert row["essay_id"] == f"{MODULE}-2"
    assert "module" not in row
    assert "version_id" not in row
    assert row["version"] == 2
    assert row["stage"] == "open"
    assert row["roll_forward_ask"] is True
    listed = essay_projects("archive")
    assert listed["modules"] == [MODULE]
    assert all("-" not in name for name in listed["modules"])


def test_clone_keeps_uploads_shared_and_branches_sequence_files(workspace):
    _confirm_new()
    upload = uploads_dir(MODULE) / "paper.md"
    upload.parent.mkdir(parents=True)
    upload.write_text("shared paper\n", encoding="utf-8")
    note = kb1_module_dir(MODULE) / "paper.md"
    note.parent.mkdir(parents=True)
    note.write_text("vault paper\n", encoding="utf-8")
    essay = kb1_sequence_dir(MODULE, 1) / "essay.md"
    essay.parent.mkdir(parents=True)
    essay.write_text("sequence one\n", encoding="utf-8")
    state_path = sequence_dir(MODULE, 1) / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["research"]["summary"] = {"topic": "ports"}
    state_path.write_text(json.dumps(state), encoding="utf-8")
    cloned = _confirm_new()
    assert cloned["version_id"] == f"{MODULE}-2"
    assert upload.read_text(encoding="utf-8") == "shared paper\n"
    assert list(uploads_dir(MODULE).rglob("*")) == [upload]
    child = json.loads((sequence_dir(MODULE, 2) / "state.json").read_text(encoding="utf-8"))
    parent = json.loads(state_path.read_text(encoding="utf-8"))
    assert child["research"]["summary"]["topic"] == "ports"
    assert child["branched_from"] == f"{MODULE}-1"
    assert parent["sequence_id"] == f"{MODULE}-1"
    assert (kb1_sequence_dir(MODULE, 2) / "essay.md").read_text(
        encoding="utf-8"
    ) == "sequence one\n"
    assert (kb1_module_dir(MODULE) / "paper.md").read_text(encoding="utf-8") == "vault paper\n"


def test_clone_rewrites_ids_inside_copied_files(workspace):
    _confirm_new()
    output = sequence_dir(MODULE, 1) / "output" / f"{MODULE}-1.docx"
    _docx(
        output,
        [f"{MODULE}-1", f"{MODULE}-10", "versions/1/output", "versions/10"],
    )
    note = kb1_sequence_dir(MODULE, 1) / "essay.md"
    note.parent.mkdir(parents=True)
    note.write_text(f"see {MODULE}-1 and {MODULE}-10\n", encoding="utf-8")
    assert _confirm_new()["version_id"] == f"{MODULE}-2"
    assert not (sequence_dir(MODULE, 2) / "output" / f"{MODULE}-2.docx").exists()
    child = sequence_dir(MODULE, 2) / "reference" / f"{MODULE}-2-earlier.docx"
    lines = [
        paragraph.text for paragraph in Document(str(child)).paragraphs if paragraph.text.strip()
    ]
    assert lines == [f"{MODULE}-2", f"{MODULE}-10", "versions/2/output", "versions/10"]
    assert (kb1_sequence_dir(MODULE, 2) / "essay.md").read_text(encoding="utf-8") == (
        f"see {MODULE}-2 and {MODULE}-10\n"
    )
    parent = "\n".join(paragraph.text for paragraph in Document(str(output)).paragraphs)
    assert f"{MODULE}-1" in parent
    assert "versions/1/output" in parent


def test_archive_hides_module_until_unarchived(workspace):
    _confirm_new()
    draft = essay_project_archive(MODULE, "preview")
    assert draft["wrote"] is False
    assert archived_marker_absent()
    essay_project_archive(MODULE, "save")
    assert essay_projects("continue")["rows"] == []
    assert essay_projects("unarchive")["modules"] == [MODULE]
    essay_project_unarchive(MODULE, "preview")
    essay_project_unarchive(MODULE, "save")
    assert essay_projects("continue")["rows"][0]["essay_id"] == f"{MODULE}-1"


def archived_marker_absent() -> bool:
    return not (sequence_dir(MODULE, 1).parent.parent / "archived.json").is_file()


def test_delete_waits_for_confirm_and_refuses_a_changed_list(workspace):
    _confirm_new()
    upload = uploads_dir(MODULE) / "paper.md"
    upload.parent.mkdir(parents=True)
    upload.write_text("keep until confirm\n", encoding="utf-8")
    (kb1_module_dir(MODULE) / "paper.md").parent.mkdir(parents=True)
    (kb1_module_dir(MODULE) / "paper.md").write_text("vault\n", encoding="utf-8")
    draft = essay_project_delete(MODULE, "preview")
    assert draft["wrote"] is False
    assert draft["versions"] == [f"{MODULE}-1"]
    assert upload.is_file()
    _confirm_new()
    refused = essay_project_delete(MODULE, "save")
    assert refused["ok"] is False
    assert upload.is_file()
    fresh = essay_project_delete(MODULE, "preview")
    deleted = essay_project_delete(MODULE, "save", **picked(fresh))
    assert deleted["deleted"] is True
    assert not sequence_dir(MODULE, 1).exists()
    assert not uploads_dir(MODULE).exists()
    assert not kb1_module_dir(MODULE).exists()


def test_loose_file_is_held_then_a_paper_is_shared(workspace):
    readme = workspace / "uploads" / "README.md"
    readme.write_text("stay\n", encoding="utf-8")
    loose = workspace / "uploads" / "note.md"
    loose.write_text("a paper\n", encoding="utf-8")
    draft = essay_unassigned_collect("preview")
    assert draft["wrote"] is False
    assert loose.is_file()
    assert readme.is_file()
    held = essay_unassigned_collect("save")
    assert held["files"] == ["note.md"]
    assert not loose.exists()
    assert readme.read_text(encoding="utf-8") == "stay\n"
    draft = essay_intake("note.md", "preview", MODULE)
    assert draft["kind"] == "supporting"
    assert draft["wrote"] is False
    filed = essay_intake("note.md", "save", MODULE)
    assert filed["wrote"] is True
    assert (uploads_dir(MODULE) / "note.md").read_text(encoding="utf-8") == "a paper\n"
    rows = essay_projects("continue")["rows"]
    assert rows == [
        {
            "essay_id": MODULE,
            "next": f"I can't find a sequence for {MODULE}. Start a new one?",
        }
    ]


def test_changed_word_draft_branches_and_updates_references(workspace):
    _confirm_new()
    original = [
        "The port handles containers.",
        "Reference List",
        "Smith, A. (2020) Port pricing. Journal of Ports.",
    ]
    output = sequence_dir(MODULE, 1) / "output" / f"{MODULE}-1.docx"
    _docx(output, original, headings=["Findings"])
    save_state(
        f"{MODULE}-1",
        {
            "essay_id": MODULE,
            "sequence": 1,
            "sequence_id": f"{MODULE}-1",
            "research": {
                "summary": {
                    "sources": [{"id": "src-1", "title": "Port pricing", "authors": ["Smith"]}]
                },
                "full": None,
            },
            "validations": {},
            "word": {
                "pack-1": {
                    "path": f"Essay-writer/{MODULE}/versions/1/output/{MODULE}-1.docx",
                }
            },
            "revisions": [],
            "shelf": {},
            "reference_index": [],
            "unresolved_references": [],
        },
    )
    parent_hash = output.read_bytes()
    incoming = workspace / "loose" / "draft.docx"
    _docx(
        incoming,
        [
            "The port handles containers and barges.",
            "Reference List",
            "Smith, A. (2020) Port pricing. Journal of Ports.",
            "Unknown, B. (1999) Missing paper.",
        ],
        headings=["Findings", "Barges"],
    )
    draft = essay_intake("draft.docx", "preview", MODULE)
    assert draft["kind"] == "output"
    assert draft["wrote"] is False
    assert draft["essay_id"] == f"{MODULE}-2"
    assert "version_id" not in draft
    assert draft["summary"]["headings_added"] == ["Barges"]
    filed = essay_intake("draft.docx", "save", MODULE)
    assert filed["essay_id"] == f"{MODULE}-2"
    assert "version_id" not in filed
    assert filed["wrote"] is True
    assert output.read_bytes() == parent_hash
    child_state = json.loads((sequence_dir(MODULE, 2) / "state.json").read_text(encoding="utf-8"))
    assert child_state["branched_from"] == f"{MODULE}-1"
    assert child_state["reference_index"][0]["source_id"] == "src-1"
    assert child_state["unresolved_references"] == ["Unknown, B. (1999) Missing paper."]
    assert child_state["word"]["upload"]["path"].endswith(f"{MODULE}-2.docx")
    assert child_state["word"]["pack-1"]["path"].endswith(f"versions/2/output/{MODULE}-2.docx")
    assert (uploads_dir(MODULE) / "draft.docx").exists() is False


def test_reference_list_paper_stays_on_the_module(workspace):
    _confirm_new()
    output = sequence_dir(MODULE, 1) / "output" / f"{MODULE}-1.docx"
    _docx(
        output,
        [
            "The port handles containers.",
            "Counted words: 1200",
            "Reference List",
            "Smith, A. (2020) Port pricing.",
        ],
    )
    incoming = workspace / "loose" / "paper.docx"
    _docx(
        incoming,
        [
            "A journal article about hull design.",
            "Reference List",
            "Lee, C. (2019) Hull form.",
        ],
    )
    draft = essay_intake("paper.docx", "preview", MODULE)
    assert draft["kind"] == "supporting"
    assert draft["version_id"] is None
    assert draft["wrote"] is False


def test_health_follows_the_latest_sequence_and_hides_archived(workspace):
    _confirm_new()
    state_path = sequence_dir(MODULE, 1) / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["research"]["summary"] = {"topic": "ports"}
    state_path.write_text(json.dumps(state), encoding="utf-8")
    report = essay_health()
    assert report["opening"] == [
        "new",
        "continue",
        "roll-forward",
        "archive",
        "unarchive",
        "delete",
    ]
    assert report["packs"][0]["essay_id"] == f"{MODULE}-1"
    assert "version_id" not in report["packs"][0]
    assert report["packs"][0]["stage"] == "research"
    essay_project_archive(MODULE, "preview")
    essay_project_archive(MODULE, "save")
    assert essay_health()["essay_ids"] == []


def test_unchanged_word_file_does_not_start_a_sequence(workspace):
    _confirm_new()
    output = sequence_dir(MODULE, 1) / "output" / f"{MODULE}-1.docx"
    _docx(output, ["The port handles containers.", "Reference List"])
    incoming = workspace / "loose" / "same.docx"
    incoming.parent.mkdir()
    shutil.copy2(output, incoming)
    report = essay_intake("same.docx", "save", MODULE)
    assert report["summary"]["same_file"] is True
    assert report["wrote"] is False
    assert not sequence_dir(MODULE, 2).exists()


def test_deleting_only_sequence_clears_last_saved_and_keeps_module_brief(workspace):
    _confirm_new()
    brief = essay_dir(MODULE) / "brief.md"
    brief.write_text("module brief\n", encoding="utf-8")
    target = f"{MODULE}-1"
    assert read_last_saved(MODULE) == 1

    draft = essay_project_delete(MODULE, "preview", version=target)
    assert draft["ok"] is True
    assert draft["scope"] == "sequence"
    assert draft["version"] == target

    deleted = essay_project_delete(MODULE, "save", version=target, **picked(draft))
    assert deleted["ok"] is True
    assert deleted["deleted"] is True
    assert deleted["scope"] == "sequence"
    assert not sequence_dir(MODULE, 1).exists()
    assert read_last_saved(MODULE) is None
    assert brief.read_text(encoding="utf-8") == "module brief\n"

    replay = essay_project_delete(MODULE, "save", version=target, **picked(draft))
    assert replay["ok"] is False


def test_secret_files_and_local_pin_hardening(workspace, tmp_path):
    seq = open_sequence()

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

    # projects._local_pin rejects .. and repo files
    del_traversal = essay_project_delete(
        ESSAY, "preview", where="local", localPaths=[f"{tmp_path}/a/../b.docx"]
    )
    assert del_traversal["ok"] is False
    del_repo = essay_project_delete(
        ESSAY, "preview", where="local", localPaths=[str(repo_root() / "README.md")]
    )
    assert del_repo["ok"] is False


def test_vision_and_rewrite_docx_bounds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    photo = tmp_path / "photo.png"
    photo.write_bytes(b"\x89PNG")
    sidecar = Path(str(photo) + ".txt")
    sidecar.write_text("a" * (vision.MAX_READING_CHARS * 4 + 10), encoding="utf-8")
    with pytest.raises(ValueError):
        vision.saved_photo_words(photo)

    # External relationship in rewrite_docx_token should not crash.
    assert not hasattr(projects, "_rewrite_docx")
    doc_path = tmp_path / "ext.docx"
    doc = Document()
    doc.add_paragraph("MOD1004AA-1 sample")
    doc.save(doc_path)

    class _FakeRel:
        is_external = True
        reltype = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header"

    real_open = docx_primitives.open_docx_safe

    def _patched_open(p: Any) -> Any:
        d = real_open(p)
        d.part.rels["rId999"] = _FakeRel()
        return d

    monkeypatch.setattr(docx_primitives, "open_docx_safe", _patched_open)
    docx_primitives.rewrite_docx_token(doc_path, "MOD1004AA-1", "MOD1004AA-2")


def test_m13_cloned_sequence_strips_eqr_validations_word_and_stage7(workspace) -> None:
    write_upload(workspace, name="smith.md")
    seq1 = open_sequence()
    state = load_state(seq1)
    state["eqr"] = {"6": {"verdict": "PASS"}, "9": {"verdict": "PASS"}}
    state["word"] = {"wrote": True, "path": "x"}
    state["validations"] = {"digest-1": {"ok": True}}
    save_state(seq1, state)

    (work_dir(seq1) / "tracking").mkdir(parents=True, exist_ok=True)
    (work_dir(seq1) / "tracking" / "stage7.json").write_text('{"edited": true}\n', encoding="utf-8")
    (work_dir(seq1) / "draft.json").write_text('{"sections": []}\n', encoding="utf-8")

    projects.clone_sequence(ESSAY, 1, 2, reason="test-clone")
    child_state = json.loads((sequence_dir(ESSAY, 2) / "state.json").read_text(encoding="utf-8"))
    assert "eqr" not in child_state
    assert child_state["validations"] == {}
    assert not (sequence_dir(ESSAY, 2) / "tracking" / "stage7.json").exists()
    assert not (sequence_dir(ESSAY, 2) / "draft.json").exists()


def test_inspect_state_reports_damage_without_raising_and_logs_telemetry(workspace) -> None:
    from essay_writer.diagnostics.incident import incident_path
    from essay_writer.workspace.state import inspect_state

    seq = open_sequence(MODULE)
    path = work_dir(seq) / "state.json"

    for payload in (b"{not json", b"[]\n", b"null\n", b"\xff\xfe"):
        path.write_bytes(payload)
        inspected = inspect_state(seq)
        assert inspected.damaged is True
        assert path.read_bytes() == payload

    path.write_text('{"custom_legacy_key": true}\n', encoding="utf-8")
    drifted = inspect_state(seq)
    assert drifted.damaged is False
    assert drifted.state["custom_legacy_key"] is True
    assert drifted.state["shelf"] == {}

    codes = {
        json.loads(line)["code"]
        for line in incident_path().read_text(encoding="utf-8").splitlines()
    }
    assert {"state-damaged", "state-field-filled", "state-unknown-field"} <= codes


def test_continue_and_health_treat_non_object_state_as_unreadable_and_log_damage(
    workspace,
) -> None:
    from essay_writer.diagnostics.incident import incident_path

    assert _confirm_new()["version_id"] == f"{MODULE}-1"
    state_path = sequence_dir(MODULE, 1) / "state.json"
    state_path.write_text("[]\n", encoding="utf-8")

    row = essay_projects("continue")["rows"][0]
    assert row["essay_id"] == f"{MODULE}-1"
    assert row["state"] == "unreadable"
    assert "stage" not in row

    pack_row = essay_health()["packs"][0]
    assert pack_row["essay_id"] == f"{MODULE}-1"
    assert pack_row["state"] == "unreadable"
    assert "stage" not in pack_row
    assert state_path.read_text(encoding="utf-8") == "[]\n"

    codes = [
        json.loads(line)["code"]
        for line in incident_path().read_text(encoding="utf-8").splitlines()
    ]
    assert "state-damaged" in codes


def test_projects_and_intake_refuse_damaged_parent_state(workspace) -> None:
    from essay_writer.workspace.state import DamagedState

    assert _confirm_new()["version_id"] == f"{MODULE}-1"
    output = sequence_dir(MODULE, 1) / "output" / f"{MODULE}-1.docx"
    _docx(output, ["The port handles containers.", "Reference List"])
    incoming = workspace / "loose" / "draft.docx"
    _docx(incoming, ["The port handles containers and barges.", "Reference List"])

    state_path = sequence_dir(MODULE, 1) / "state.json"
    for bad in ("{not json", "[]\n"):
        state_path.write_text(bad, encoding="utf-8")

        refused_new = essay_sequence_new(MODULE, "preview", f"{MODULE}-1")
        assert refused_new["ok"] is False
        assert refused_new["refused"] == "state"
        assert refused_new["wrote"] is False
        assert refused_new["stored"] is False
        assert state_path.read_text(encoding="utf-8") == bad

        with pytest.raises(DamagedState):
            projects.clone_sequence(MODULE, 1, 2, reason="test-damaged")
        assert not sequence_dir(MODULE, 2).exists()

        refused_intake_preview = essay_intake("draft.docx", "preview", MODULE)
        assert refused_intake_preview["ok"] is False
        assert refused_intake_preview["refused"] == "state"
        assert refused_intake_preview["wrote"] is False
        assert incoming.is_file()

        refused_intake_save = essay_intake("draft.docx", "save", MODULE)
        assert refused_intake_save["ok"] is False
        assert refused_intake_save["refused"] == "state"
        assert refused_intake_save["wrote"] is False
        assert incoming.is_file()


def test_projects_and_intake_honour_state_lock(workspace, monkeypatch) -> None:
    from contextlib import contextmanager

    from essay_writer.workspace import state as workspace_state

    assert not hasattr(projects, "load_sequence_state")
    assert not hasattr(projects, "save_sequence_state")

    locked_ids: list[str] = []
    real_lock = workspace_state.state_lock

    @contextmanager
    def tracking_lock(essay_id: str):
        locked_ids.append(essay_id)
        with real_lock(essay_id):
            yield

    monkeypatch.setattr(workspace_state, "state_lock", tracking_lock)
    monkeypatch.setattr(projects, "state_lock", tracking_lock)
    from essay_writer.workspace import intake as workspace_intake

    monkeypatch.setattr(workspace_intake, "state_lock", tracking_lock)

    # Fresh sequence via essay_sequence_new
    assert _confirm_new()["version_id"] == f"{MODULE}-1"
    assert f"{MODULE}-1" in locked_ids

    # Clone via essay_sequence_new takes parent state_lock while copying
    locked_ids.clear()
    assert _confirm_new()["version_id"] == f"{MODULE}-2"
    assert f"{MODULE}-1" in locked_ids

    # Intake roll-forward takes child state_lock across read-modify-write
    output = sequence_dir(MODULE, 2) / "output" / f"{MODULE}-2.docx"
    _docx(output, ["The port handles containers.", "Reference List"])
    incoming = workspace / "loose" / "draft.docx"
    _docx(incoming, ["The port handles containers and barges.", "Reference List"])
    locked_ids.clear()
    assert essay_intake("draft.docx", "preview", MODULE)["ok"] is True
    filed = essay_intake("draft.docx", "save", MODULE)
    assert filed["ok"] is True
    assert filed["essay_id"] == f"{MODULE}-3"
    assert f"{MODULE}-2" in locked_ids
    assert f"{MODULE}-3" in locked_ids


def test_continue_row_includes_writing_stage_title_and_updated_at(workspace) -> None:
    assert _confirm_new()["version_id"] == f"{MODULE}-1"
    seq_folder = sequence_dir(MODULE, 1)
    tracking_dir = seq_folder / "tracking"
    tracking_dir.mkdir(parents=True, exist_ok=True)
    stage_path = tracking_dir / "stage.json"
    stage_path.write_text(
        json.dumps(
            {
                "current": "critical-review",
                "saved": ["1", "2", "3", "annotated-bibliography"],
                "closed": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (seq_folder / "draft.json").write_text(
        json.dumps({"title": "Maritime Port Decarbonisation in Europe", "sections": []}) + "\n",
        encoding="utf-8",
    )

    older = datetime(2026, 12, 12, 9, 30, 0, tzinfo=UTC).timestamp()
    newer = datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC).timestamp()
    os.utime(seq_folder / "state.json", (older, older))
    os.utime(stage_path, (newer, newer))

    row = essay_projects("continue")["rows"][0]
    assert row["essay_id"] == f"{MODULE}-1"
    assert "module" not in row
    assert "version_id" not in row
    assert row["version"] == 1
    assert row["stage"] == "open"
    assert row["writing_stage"] == "critical-review"
    assert row["stage_title"] == "Critical review"
    assert row["title"] == "Maritime Port Decarbonisation in Europe"
    assert row["updated_at"] == "2026-12-13T12:00:00+00:00"
    assert row["roll_forward_ask"] is True


def test_continue_row_stage_title_neutral_and_genre_aware(workspace) -> None:
    neutral_mod = "TST2022AA"
    neutral_prev = essay_sequence_new(neutral_mod, "preview")
    assert neutral_prev["ok"] is True
    assert (
        essay_sequence_new(
            neutral_mod, "save", previewFingerprint=neutral_prev["previewFingerprint"]
        )["version_id"]
        == f"{neutral_mod}-1"
    )
    tracking = sequence_dir(neutral_mod, 1) / "tracking"
    tracking.mkdir(parents=True, exist_ok=True)
    (tracking / "stage.json").write_text(
        json.dumps({"current": "3", "saved": ["1", "2"], "closed": False}) + "\n",
        encoding="utf-8",
    )

    row = essay_projects("continue")["rows"][0]
    assert row["writing_stage"] == "3"
    assert row["stage_title"] == "Write the plan"
    assert "title" not in row

    (essay_dir(neutral_mod) / "brief.md").write_text(
        "# Assignment Brief\nFormat: report\nTitle: Cold-Chain Resilience in Coastal Logistics\n",
        encoding="utf-8",
    )
    report_row = essay_projects("continue")["rows"][0]
    assert report_row["writing_stage"] == "3"
    assert report_row["stage_title"] == "Write a report plan"
    assert report_row["title"] == "Cold-Chain Resilience in Coastal Logistics"


def test_continue_row_title_fallbacks_scrubbing_and_bounding(workspace) -> None:
    assert _confirm_new()["version_id"] == f"{MODULE}-1"
    seq_folder = sequence_dir(MODULE, 1)
    state_path = seq_folder / "state.json"

    # 1. brief.txt Title line (including markdown bold label) when draft/state have no title
    brief_txt = essay_dir(MODULE) / "brief.txt"
    brief_txt.write_text(
        "Module Overview\n**Title:** *Green Ammonia Bunkering*\n", encoding="utf-8"
    )
    assert essay_projects("continue")["rows"][0]["title"] == "Green Ammonia Bunkering"
    brief_txt.unlink()

    # 2. brief.md heading fallback (skipping bare placeholder headings)
    brief_md = essay_dir(MODULE) / "brief.md"
    brief_md.write_text("# Assignment Brief\n## Port Electrification Strategy\n", encoding="utf-8")
    assert essay_projects("continue")["rows"][0]["title"] == "Port Electrification Strategy"

    # 3. state.json research topic wins over brief.md
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["research"]["summary"] = {"topic": "Container Terminal Automation"}
    state_path.write_text(json.dumps(state), encoding="utf-8")
    assert essay_projects("continue")["rows"][0]["title"] == "Container Terminal Automation"

    # 4. draft.json title wins over state.json topic and brief.md, and is scrubbed & bounded
    messy_title = (
        "Maritime\tDecarbonisation\nStudy from /Users/student/private/notes.md "
        "with EQR review " + ("analysis " * 20)
    )
    (seq_folder / "draft.json").write_text(
        json.dumps({"title": messy_title, "sections": []}) + "\n",
        encoding="utf-8",
    )
    scrubbed = essay_projects("continue")["rows"][0]["title"]
    assert "\n" not in scrubbed
    assert "\t" not in scrubbed
    assert "/Users/student" not in scrubbed
    assert "EQR" not in scrubbed
    assert len(scrubbed) <= 120
    assert scrubbed.startswith("Maritime Decarbonisation Study")

    # 5. Placeholder or empty titles are omitted
    brief_md.write_text("# Assignment Brief\n", encoding="utf-8")
    state["research"]["summary"] = {"topic": "   "}
    state_path.write_text(json.dumps(state), encoding="utf-8")
    (seq_folder / "draft.json").write_text(
        json.dumps({"title": "Draft", "sections": []}) + "\n",
        encoding="utf-8",
    )
    assert "title" not in essay_projects("continue")["rows"][0]


def test_continue_row_handles_corrupt_stage_and_draft_json_safely(workspace) -> None:
    assert _confirm_new()["version_id"] == f"{MODULE}-1"
    seq_folder = sequence_dir(MODULE, 1)
    tracking = seq_folder / "tracking"
    tracking.mkdir(parents=True, exist_ok=True)
    stage_path = tracking / "stage.json"
    (seq_folder / "draft.json").write_text("{not valid json", encoding="utf-8")

    for bad_stage in ("{corrupt", "[]\n", json.dumps({"current": "unknown-stage"})):
        stage_path.write_text(bad_stage, encoding="utf-8")
        row = essay_projects("continue")["rows"][0]
        assert row["essay_id"] == f"{MODULE}-1"
        assert row["stage"] == "open"
        assert "writing_stage" not in row
        assert "stage_title" not in row
        assert "title" not in row
        assert "updated_at" in row

    # Damaged state.json stays unreadable and does not attach progress metadata
    (seq_folder / "state.json").write_text("{corrupt", encoding="utf-8")
    damaged = essay_projects("continue")["rows"][0]
    assert damaged["state"] == "unreadable"
    assert "stage" not in damaged
    assert "writing_stage" not in damaged
    assert "stage_title" not in damaged
    assert "title" not in damaged
    assert "updated_at" not in damaged


def test_continue_row_updated_at_picks_newest_state_or_tracking_mtime(workspace) -> None:
    assert _confirm_new()["version_id"] == f"{MODULE}-1"
    seq_folder = sequence_dir(MODULE, 1)
    tracking = seq_folder / "tracking"
    tracking.mkdir(parents=True, exist_ok=True)
    stage_path = tracking / "stage.json"
    stage_path.write_text(json.dumps({"current": "2"}) + "\n", encoding="utf-8")
    note_path = tracking / "2.md"
    note_path.write_text("# Stage 2\n", encoding="utf-8")

    t1 = datetime(2026, 12, 10, 8, 0, 0, tzinfo=UTC).timestamp()
    t2 = datetime(2026, 12, 11, 10, 15, 0, tzinfo=UTC).timestamp()
    t3 = datetime(2026, 12, 12, 14, 45, 0, tzinfo=UTC).timestamp()
    os.utime(seq_folder / "state.json", (t1, t1))
    os.utime(stage_path, (t2, t2))
    os.utime(note_path, (t3, t3))

    assert essay_projects("continue")["rows"][0]["updated_at"] == "2026-12-12T14:45:00+00:00"

    t4 = datetime(2026, 12, 13, 18, 0, 0, tzinfo=UTC).timestamp()
    os.utime(seq_folder / "state.json", (t4, t4))
    assert essay_projects("continue")["rows"][0]["updated_at"] == "2026-12-13T18:00:00+00:00"


def test_version_new_save_requires_preview_fingerprint(workspace) -> None:
    preview = essay_sequence_new(MODULE, "preview")
    assert preview["ok"] is True
    missing_fp = essay_sequence_new(MODULE, "save")
    assert missing_fp["ok"] is False
    assert missing_fp["refused"] == "preview"
    assert not sequence_dir(MODULE, 1).exists()

    saved = essay_sequence_new(MODULE, "save", previewFingerprint=preview["previewFingerprint"])
    assert saved["ok"] is True
    assert saved["version_id"] == f"{MODULE}-1"


def test_clone_parks_word_clears_stale_drops_and_sanitizes_state(workspace) -> None:
    from essay_writer.diagnostics.incident import incident_path
    from essay_writer.stages.writing_basics import STAGE_ORDER
    from essay_writer.workspace.roll_forward import read_roll_record

    p0 = essay_sequence_new(MODULE, "preview")
    assert p0["ok"] is True
    s0 = essay_sequence_new(MODULE, "save", previewFingerprint=p0["previewFingerprint"])
    assert s0["ok"] is True
    parent = s0["version_id"]
    parent_dir = sequence_dir(MODULE, 1)

    # Plant rich parent state: validations, shelf, user_feedback, revisions, saved_pack, first_draft.
    state = load_state(parent)
    state["validations"] = {"pack-1": {"ok": True}}
    state["shelf"] = {"copy-1": {"title": "Old copy"}}
    state["user_feedback"] = [{"note": "Parent feedback"}]
    state["revisions"] = [{"message": "Parent rev"}]
    state["saved_pack"] = {"essay_id": parent, "sections": [{"heading": "Intro", "body": "Parent"}]}
    state["first_draft"] = {"path": "first-draft.md", "sha256": "deadbeef"}
    state["research"]["summary"] = {"topic": "ports", "sources": []}
    state["research"]["full"] = {"topic": "ports", "sources": []}
    save_state(parent, state)

    # Plant parent tracking stages 1..8, draft files, output .docx, and stale dropped roll-forward.json.
    tracking = parent_dir / "tracking"
    tracking.mkdir(parents=True, exist_ok=True)
    for st in STAGE_ORDER[:9]:
        (tracking / f"{st}.md").write_text(
            f"# Stage {st}\nStatus: final\n\n## Final look\n\nStage {st} note for {parent}\n",
            encoding="utf-8",
        )
    (tracking / "stage.json").write_text(
        json.dumps({"current": "9", "saved": list(STAGE_ORDER[:9]), "files": {}, "closed": False})
        + "\n",
        encoding="utf-8",
    )
    (tracking / "stage7.json").write_text(
        json.dumps({"questions": ["Q1"]}) + "\n", encoding="utf-8"
    )
    (parent_dir / "draft.json").write_text(json.dumps({"title": "Parent"}) + "\n", encoding="utf-8")
    (parent_dir / "first-draft.md").write_text("Parent draft\n", encoding="utf-8")
    _docx(parent_dir / "output" / f"{parent}.docx", [f"Body for {parent}"])
    # Stale roll-forward.json where all papers were dropped (download-run.json has no papers).
    (parent_dir / "roll-forward.json").write_text(
        json.dumps(
            {
                "essay_id": parent,
                "papers": [{"id": "doi:10.1/dropped", "choice": "drop"}],
            }
        )
        + "\n",
        encoding="utf-8",
    )

    # 1. Clone at start_stage="1": parks output/<child>.docx, clears stale drop entries while
    #    preserving inherited_locks (joint-state invariant), clears validations/shelf/feedback/revisions/saved_pack/first_draft,
    #    and emits NO state-field-filled telemetry on load_state.
    p1 = essay_sequence_new(MODULE, "preview", parent=parent, start_stage="1")
    assert p1["ok"] is True, p1
    s1 = essay_sequence_new(
        MODULE,
        "save",
        parent=parent,
        start_stage="1",
        previewFingerprint=p1["previewFingerprint"],
    )
    assert s1["ok"] is True, s1
    child1 = s1["version_id"]
    c1_dir = sequence_dir(MODULE, 2)
    assert not (c1_dir / "output" / f"{child1}.docx").exists()
    assert (c1_dir / "reference" / f"{child1}-earlier.docx").is_file()
    assert not (c1_dir / "draft.json").exists()
    assert not (c1_dir / "first-draft.md").exists()

    roll1 = read_roll_record(c1_dir)
    assert roll1 is not None
    assert roll1.get("papers") == []
    assert roll1.get("inherited_locks"), "inherited_locks must survive clearing stale drop entries"

    raw_c1_state = json.loads((c1_dir / "state.json").read_text(encoding="utf-8"))
    assert raw_c1_state["validations"] == {}
    assert raw_c1_state["shelf"] == {}
    assert raw_c1_state["revisions"] == []
    assert "user_feedback" not in raw_c1_state
    assert "saved_pack" not in raw_c1_state
    assert "first_draft" not in raw_c1_state

    inc = incident_path()
    if inc.is_file():
        inc.unlink()
    load_state(child1)
    codes = (
        [json.loads(line)["code"] for line in inc.read_text(encoding="utf-8").splitlines()]
        if inc.is_file()
        else []
    )
    assert "state-field-filled" not in codes

    # 2. Clone at start_stage="8": keeps output/<child>.docx, saved_pack, first_draft, user_feedback, revisions;
    #    always clears shelf.
    p8 = essay_sequence_new(MODULE, "preview", parent=parent, start_stage="8")
    assert p8["ok"] is True, p8
    s8 = essay_sequence_new(
        MODULE,
        "save",
        parent=parent,
        start_stage="8",
        previewFingerprint=p8["previewFingerprint"],
    )
    assert s8["ok"] is True, s8
    child8 = s8["version_id"]
    c8_dir = sequence_dir(MODULE, 3)
    assert (c8_dir / "output" / f"{child8}.docx").is_file()
    raw_c8_state = json.loads((c8_dir / "state.json").read_text(encoding="utf-8"))
    assert raw_c8_state["shelf"] == {}
    assert raw_c8_state["user_feedback"] == [{"note": "Parent feedback"}]
    assert raw_c8_state["revisions"] == [{"message": "Parent rev"}]
    assert raw_c8_state["saved_pack"]["sections"][0]["heading"] == "Intro"
    assert raw_c8_state["first_draft"]["sha256"] == "deadbeef"

    # 3. Cloning after dropping all papers when no inherited_locks exist removes roll-forward.json.
    (c1_dir / "roll-forward.json").write_text(
        json.dumps({"essay_id": child1, "papers": [{"id": "doi:10.1/old", "choice": "drop"}]})
        + "\n",
        encoding="utf-8",
    )
    p_clean = essay_sequence_new(MODULE, "preview", parent=child1, start_stage="1")
    assert p_clean["ok"] is True, p_clean
    s_clean = essay_sequence_new(
        MODULE,
        "save",
        parent=child1,
        start_stage="1",
        previewFingerprint=p_clean["previewFingerprint"],
    )
    assert s_clean["ok"] is True, s_clean
    assert read_roll_record(sequence_dir(MODULE, 4)) is None
