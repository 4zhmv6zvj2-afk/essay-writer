"""Path and setup notes."""

import hashlib
import zipfile
from pathlib import Path

from test_projects import MODULE, _confirm_new

from essay_writer.install.first_run import (
    copy_deliverable_to_mac,
    grok_config_home,
    install_uploaded_copy,
)
from essay_writer.install.first_run_mac import MAC_NOT_MOUNTED_CHAT
from essay_writer.install.host_env import RESIDUALS
from essay_writer.shells import front_office_call
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.student_voice import say
from essay_writer.workspace.projects import essay_project_delete

REPO = Path(__file__).resolve().parents[1]


def _outside(workspace: Path) -> Path:
    folder = workspace.parent / f"{workspace.name}-mac"
    folder.mkdir(exist_ok=True)
    return folder


def test_delete_workspace_only_names_leave_behind(workspace):
    _confirm_new()
    draft = essay_project_delete(MODULE, "preview")
    assert draft["computer_list"] == []
    assert draft.get("leave_behind_notice")
    assert "mounted" in draft["leave_behind_notice"].casefold()
    assert "invent-forbid" not in (draft["leave_behind_notice"]).casefold()
    assert "invent-forbid" not in (draft["next"].replace("Confirm card", "")).casefold()


def test_delete_refuses_invisible_path_with_leave_behind(workspace):
    missing = workspace.parent / "nowhere" / f"{MODULE}.docx"
    refused = essay_project_delete(MODULE, "preview", where="local", localPaths=[str(missing)])
    assert refused["ok"] is False
    assert refused.get("leave_behind") is True
    assert "mounted" in refused["reason"].casefold()


def test_front_office_call_scrubs_delete_chat(workspace):
    _confirm_new()
    body = front_office_call(
        "essay_project_delete",
        {"module": MODULE, "step": "preview"},
    )
    assert body["ok"] is True
    assert "invent-forbid" not in (body.get("next", "").replace("Confirm card", "")).casefold()
    assert "invent-forbid" not in (body.get("leave_behind_notice", "")).casefold()


def test_stage_launch_documents_context_window_on_rules():
    launch = stage_launch("critical-review")
    command = launch["command"]
    rules = command[command.index("--rules") + 1]
    assert "Context window 256000" in rules
    assert command[-2] == rules
    assert command[-1] == "--no-memory"
    assert launch["context_residual_id"] == "context-flag"
    assert RESIDUALS["context-flag"] in launch["context_residual"]


def test_install_json_separates_code_folder_from_grok_home(tmp_path, monkeypatch):
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", cloud)
    monkeypatch.setenv("GROK_HOME", str(tmp_path / "grok-home"))
    upload = tmp_path / "essay-writer.zip"
    with zipfile.ZipFile(upload, "w") as archive:
        archive.writestr("essay-writer-main/pyproject.toml", '[project]\nname = "essay-writer"\n')
        archive.writestr(
            "essay-writer-main/requirements-build.txt",
            "setuptools==84.2.1 --hash=sha256:" + "0" * 64 + "\n",
        )
        archive.writestr(
            "essay-writer-main/requirements-runtime.txt",
            "mcp==2.3.0 --hash=sha256:" + "0" * 64 + "\n",
        )
        archive.writestr("essay-writer-main/src/essay_writer/__init__.py", "")

    def run(command, cwd):
        return {"returncode": 0, "stdout": "", "stderr": ""}

    result = install_uploaded_copy(
        upload,
        pip_runner=run,
        attach=False,
        upload_sha256=hashlib.sha256(upload.read_bytes()).hexdigest(),
        path_exposer=lambda: None,
        allow_grok_install=False,
    )
    assert result["grok_config_home"] == grok_config_home()
    assert result["code_install_folder"] == result["root"]
    assert result["unpack_parent"] == str(cloud / "essay-writer-install")
    assert ".grok" not in Path(result["unpack_parent"]).name


def test_mac_not_mounted_returns_plain_next(tmp_path, monkeypatch):
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    # Fake the mounted-home discovery so a test never reads the real home.
    monkeypatch.setattr(
        "essay_writer.install.first_run_mac.mac_deliverables_dir", lambda **_kwargs: None
    )
    doc = tmp_path / "essay.docx"
    doc.write_bytes(b"x")
    missing = copy_deliverable_to_mac(doc)
    spoken = say(MAC_NOT_MOUNTED_CHAT)
    assert missing["reason"] == "mac-not-mounted"
    assert missing.get("next") == spoken
    assert "invent-forbid" not in (missing["next"]).casefold()
    for line in (MAC_NOT_MOUNTED_CHAT, spoken):
        assert "ESSAY_WRITER_MAC_DIR" not in line
        assert "not available now" in line
        assert "stays in the chat and on this sequence" in line
        assert "ask the person installing the tool to set up the Mac folder" in line


def test_docs_batch_d_index_and_cites():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "FIRST-RUN.txt" in readme
    samples = (REPO / "docs" / "samples-study.md").read_text(encoding="utf-8")
    assert "scaffold" not in samples.casefold()
    assert (
        "out of scope" in samples.casefold()
        or "out of product scope"
        in (REPO / "docs" / "report-writing-helpers.md").read_text(encoding="utf-8").casefold()
    )
