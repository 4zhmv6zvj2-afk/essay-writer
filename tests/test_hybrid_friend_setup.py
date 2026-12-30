"""Hybrid friend setup. Stable ids: AC1, AC2, AC3."""

import json
import sys

from essay_writer.install.first_run import (
    _parse,
    attach_build_mcp,
    first_run_prompt,
    install_uploaded_copy,
    package_root,
    recommended_mac_handoff_dir,
    remember_mac_handoff_dir,
)
from essay_writer.install.setup import SETUP_PROMPT
from essay_writer.prompt_loader import text as prompt_text

FIRST_RUN_MAC_SPEECH = prompt_text("install/operator.md", "first_run_mac")


def test_default_install_attach_includes_essay_reviewer(tmp_path, monkeypatch):
    """AC1. Plain first_run attach merges essay-writer and essay-reviewer."""
    assert _parse([])["reviewer"] is True
    assert _parse(["--no-reviewer"])["reviewer"] is False

    project = tmp_path / "project"
    project.mkdir()
    enabled: list[str] = []

    def enable(name: str) -> dict:
        enabled.append(name)
        return {"identifier": name, "enabled": True}

    result = attach_build_mcp(project, enable=enable, include_user=False)
    assert result["ok"] is True
    assert result["servers"] == ["essay-writer", "essay-reviewer"]
    assert enabled == ["essay-writer", "essay-reviewer"]
    assert not (project / ".cursor" / "mcp.json").exists()
    config = (project / ".grok" / "config.toml").read_text(encoding="utf-8")
    assert "[mcp_servers.essay-reviewer]" in config

    calls: list = []

    def runner(command, cwd):
        calls.append((command, cwd))
        return {"returncode": 0, "stdout": "", "stderr": ""}

    source = tmp_path / "tree"
    source.mkdir()
    (source / "pyproject.toml").write_text(
        '[project]\nname = "essay-writer"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    (source / "requirements-build.txt").write_text(
        "setuptools==84.2.1 --hash=sha256:" + "0" * 64 + "\n", encoding="utf-8"
    )
    (source / "requirements-runtime.txt").write_text(
        "mcp==2.3.0 --hash=sha256:" + "0" * 64 + "\n", encoding="utf-8"
    )
    installed = install_uploaded_copy(
        source,
        pip_runner=runner,
        enable=enable,
        include_user=False,
        path_exposer=lambda: None,
        allow_grok_install=False,
    )
    assert installed["ok"] is True
    assert installed["mcp"]["servers"] == ["essay-writer", "essay-reviewer"]


def test_first_run_documents_mac_four_way_ask():
    """AC2. FIRST-RUN documents confirm, other path, later, and decline."""
    text = first_run_prompt()
    assert "Documents/Essay Bot" in text
    for phrase in ("confirm", "another path", "later", "decline"):
        assert phrase in text.casefold()
    assert "ESSAY_WRITER_MAC_DIR" in text
    assert "chat-only" in text.casefold()
    assert FIRST_RUN_MAC_SPEECH in SETUP_PROMPT


def test_ac3_readme_points_setup_at_first_run():
    """AC3. The public tree ships FIRST-RUN; the README tells Grok Bot to read it."""
    root = package_root()
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "essay-writer" in readme
    assert "FIRST-RUN.txt" in readme
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "FRIEND-PROMPT" not in pyproject


def test_remember_mac_handoff_dir_uses_setup_secrets(tmp_path, monkeypatch):
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr("essay_writer.workspace.paths.has_cloud_workspace", cloud.is_dir)
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    folder = tmp_path / "Documents" / "Essay Bot"
    remembered = remember_mac_handoff_dir(folder)
    assert remembered["ok"] is True
    recommended = recommended_mac_handoff_dir()
    if sys.platform == "darwin":
        assert recommended is not None
        assert recommended.name == "Essay Bot"
    else:
        assert recommended is None or recommended.name == "Essay Bot"
    secret = cloud / "Essay-writer" / "setup.secrets.json"
    assert secret.is_file()
    data = json.loads(secret.read_text(encoding="utf-8"))
    assert data["ESSAY_WRITER_MAC_DIR"] == str(folder.resolve())
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
