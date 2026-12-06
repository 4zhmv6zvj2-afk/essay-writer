"""First-run revise: install the Cursor agent when it is missing, and keep operator steps out of the friend paste."""

import ast

from essay_writer.doors import DOORS
from essay_writer.first_run import (
    GROK_INSTALL_HASH_MISMATCH,
    GROK_INSTALL_NEEDS_CONSENT,
    GROK_INSTALL_NEEDS_HASH,
    GROK_INSTALL_SHA256_ENV,
    GROK_MANUAL_INSTALL,
    enable_mcp_server,
    ensure_grok,
    first_run_prompt,
    install_uploaded_copy,
    package_root,
    write_bot_share,
)
from essay_writer.first_run_cli import _parse
from essay_writer.setup import (
    CURSOR_SETUP_PROMPT,
    SHELL_CURSOR,
    _file_work_report,
)

LOGIN_CARD = (
    "I'll sign in to Grok Build on my computer. Open my computer and take over. "
    "On that screen, choose Allow or Continue. Tell me when you're signed in."
)
HOST_HANDOFF = "Open computer → Take over → I'm done"
GROK_BUILD_MANUAL_INSTALL = (
    "curl -fsS https://x.ai/cli/unified/install.sh -o grok-install.sh\n"
    "shasum -a 256 grok-install.sh  # Linux: sha256sum grok-install.sh\n"
    "bash grok-install.sh"
)
OLD_LOGIN_WINDOW = "A window will ask you to sign in to Cursor"
MAC_CARD = "Word copies go to Documents/Essay Bot — OK, another folder, later, or skip."
CONSENSUS_CARD = (
    "Open Consensus → API keys → New key → paste once on the secret card. Ask Free or Pro."
)


def _both(name: str) -> tuple[str, str]:
    root = package_root()
    packaged = root / "src" / "essay_writer" / name
    disk = (root / name).read_text(encoding="utf-8")
    copy = packaged.read_text(encoding="utf-8")
    assert disk == copy
    return disk, copy


def test_ac1_first_run_installs_agent_on_grok_bot_computer_only():
    """AC1. Both FIRST-RUN copies gate Grok Build install on consent. Mac stays uninstalled."""
    text, _copy = _both("FIRST-RUN.txt")
    assert text == first_run_prompt()
    assert GROK_BUILD_MANUAL_INSTALL in text
    assert "https://cursor.com/install" not in text
    assert "| bash" not in text
    assert GROK_INSTALL_NEEDS_CONSENT in text
    assert GROK_INSTALL_NEEDS_HASH in text
    assert GROK_INSTALL_HASH_MISMATCH in text
    assert GROK_INSTALL_SHA256_ENV in text
    assert "--install-grok" in text
    assert "--grok-sha256" in text
    assert "ESSAY_WRITER_ALLOW_GROK_INSTALL=1" in text
    assert "authorises the download only" in text
    assert "https://x.ai/cli/unified/install.sh" in text
    assert "grok --version" in text
    assert "grok 2." in text
    assert "[unified]" in text
    assert "cursor-agent update --channel grok" in text
    assert "grok mcp enable essay-writer" in text
    assert "grok mcp enable essay-reviewer" in text
    assert "Never install grok on the Mac." in text
    assert "agent login" not in text
    assert "agent --version" not in text
    assert "mid_office_shell" not in text
    assert "On this computer" in text
    assert "require-hashes" in text
    assert "pip install -e ." in text
    assert "hash mismatch or a network failure stops the install" in text


def test_ac2_the_public_package_does_not_ship_a_friend_prompt():
    """AC2. The friend prompt is local-only. FIRST-RUN is the public setup manual."""
    root = package_root()
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    manifest = (root / "MANIFEST.in").read_text(encoding="utf-8")
    assert "FRIEND-PROMPT" not in pyproject
    assert "FRIEND-PROMPT" not in manifest
    assert "FIRST-RUN.txt" in pyproject
    assert "FIRST-RUN.txt" in manifest


def test_ac3_installer_runs_only_when_agent_is_absent(monkeypatch):
    """AC3. Consent gates a fake installer. Version is required before enable."""
    monkeypatch.setattr("essay_writer.first_run_mac._on_mac", lambda: False)
    monkeypatch.delenv("ESSAY_WRITER_ALLOW_GROK_INSTALL", raising=False)
    calls: list[str] = []
    state = {"binary": None, "version": None}

    def binary():
        return state["binary"]

    def version(_path):
        return state["version"]

    def fake():
        calls.append("installer")
        state["binary"] = "/opt/grok"
        state["version"] = "grok 2.0.0 [unified]"
        return {"returncode": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr("essay_writer.setup.grokbuild_binary", binary)
    monkeypatch.setattr("essay_writer.setup.grokbuild_version", version)
    monkeypatch.setattr(
        "essay_writer.first_run_install.subprocess.run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("grok or curl must not run here")
        ),
    )

    needs_consent = ensure_grok(installer=fake)
    assert calls == []
    assert needs_consent["ran_install"] is False
    assert needs_consent["reason"] == GROK_INSTALL_NEEDS_CONSENT
    assert needs_consent["consent_required"] is True
    assert needs_consent["manual_install"] == GROK_MANUAL_INSTALL

    missing = ensure_grok(installer=fake, allow_install=True)
    assert calls == ["installer"]
    assert missing["ran_install"] is True
    assert missing["ok"] is True
    assert missing["version"] == "grok 2.0.0 [unified]"

    calls.clear()
    present = ensure_grok(installer=fake, allow_install=True)
    assert calls == []
    assert present["ran_install"] is False

    state["binary"] = None
    state["version"] = None
    monkeypatch.setattr("essay_writer.first_run_mac._on_mac", lambda: True)
    mac = ensure_grok(installer=fake, allow_install=True)
    assert calls == []
    assert mac["ran_install"] is False
    assert mac["reason"] == "mac-no-install"

    monkeypatch.setattr("essay_writer.setup.cursor_cli_binary", lambda: "/opt/agent")
    monkeypatch.setattr("essay_writer.setup.cursor_cli_version", lambda _path: None)
    blocked = enable_mcp_server("essay-writer")
    assert blocked["enabled"] is False
    assert blocked["reason"] == "agent-version-missing"

    report = _file_work_report(SHELL_CURSOR, "cloud")
    assert report["cursor_cli"]["ran_install"] is False
    assert report["grokbuild"]["ran_install"] is False
    assert "https://x.ai/cli/unified/install.sh" in CURSOR_SETUP_PROMPT
    assert "cursor-agent update --channel grok" in CURSOR_SETUP_PROMPT
    assert "Never install grok on the Mac." in CURSOR_SETUP_PROMPT
    assert "agent login" not in CURSOR_SETUP_PROMPT
    assert "agent --version" not in CURSOR_SETUP_PROMPT
    assert LOGIN_CARD in CURSOR_SETUP_PROMPT
    assert HOST_HANDOFF in CURSOR_SETUP_PROMPT
    assert "Wait for that yes before essay.setup confirm" in CURSOR_SETUP_PROMPT
    assert OLD_LOGIN_WINDOW not in CURSOR_SETUP_PROMPT
    setup = next(door["description"] for door in DOORS if door["tool"] == "essay.setup")
    assert "Do not install the Cursor CLI" not in setup
    assert "does not install grok" in setup
    assert "does not install on the Mac" in setup


def test_ac3_install_uploaded_copy_uses_the_same_installer(tmp_path, monkeypatch):
    """The first-run install path calls the installer only when grok is absent and consent is given."""
    monkeypatch.setattr("essay_writer.first_run_mac._on_mac", lambda: False)
    calls: list[int] = []
    state = {"binary": None}

    def binary():
        return state["binary"]

    def fake():
        calls.append(1)
        state["binary"] = "/opt/grok"
        return {"returncode": 0}

    monkeypatch.setattr("essay_writer.setup.grokbuild_binary", binary)
    monkeypatch.setattr(
        "essay_writer.setup.grokbuild_version", lambda _path: "grok 2.0.0 [unified]"
    )
    source = tmp_path / "tree"
    source.mkdir()
    (source / "pyproject.toml").write_text(
        '[project]\nname = "essay-writer"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    (source / "requirements-runtime.txt").write_text(
        "mcp==2.3.0 --hash=sha256:" + "0" * 64 + "\n", encoding="utf-8"
    )

    def runner(_command, _cwd):
        return {"returncode": 0, "stdout": "", "stderr": ""}

    installed = install_uploaded_copy(
        source,
        pip_runner=runner,
        attach=False,
        grok_installer=fake,
        allow_grok_install=True,
        path_exposer=lambda: None,
    )
    assert installed["ok"] is True
    assert calls == [1]
    assert installed["grok_cli"]["ran_install"] is True

    calls.clear()
    again = install_uploaded_copy(
        source,
        pip_runner=runner,
        attach=False,
        grok_installer=fake,
        allow_grok_install=True,
        path_exposer=lambda: None,
    )
    assert calls == []
    assert again["grok_cli"]["ran_install"] is False


def test_ac4_enable_uses_home_agent_off_path(monkeypatch, tmp_path):
    """AC4. mcp enable uses ~/.local/bin/agent when that directory is off PATH."""
    home = tmp_path / "home"
    agent = home / ".local" / "bin" / "agent"
    agent.parent.mkdir(parents=True)
    agent.write_text("#!/bin/sh\necho agent-test-version\n", encoding="utf-8")
    agent.chmod(0o755)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setattr("essay_writer.setup.shutil.which", lambda _name: None)
    monkeypatch.setattr("essay_writer.setup.Path.home", lambda: home)
    monkeypatch.setattr("essay_writer.setup.cursor_cli_version", lambda _path: "agent-test-version")
    ran: list[list[str]] = []

    def fake_run(argv, **_kwargs):
        ran.append(list(argv))

        class Completed:
            returncode = 0
            stdout = ""
            stderr = ""

        return Completed()

    monkeypatch.setattr("essay_writer.first_run_host.subprocess.run", fake_run)

    writer = enable_mcp_server("essay-writer")
    reviewer = enable_mcp_server("essay-reviewer")
    assert writer["enabled"] is True
    assert writer["returncode"] == 0
    assert reviewer["enabled"] is True
    assert ran == [
        [str(agent), "mcp", "enable", "essay-writer"],
        [str(agent), "mcp", "enable", "essay-reviewer"],
    ]


def test_ac5_share_file_is_written_and_the_host_tool_is_not_called(tmp_path):
    """AC5. FIRST-RUN writes the share file only; host publish stays operator-only."""
    text, _copy = _both("FIRST-RUN.txt")
    assert "The package only writes that file." in text
    assert "host publishing stays operator-only" in text
    assert "Do not narrate MCP attach to the friend." in text
    assert "CreateBotShareJson" not in text

    project = tmp_path / "project"
    project.mkdir()
    share = write_bot_share(project)
    assert share.name == "essay-bot.share.json"
    assert share.parent.name == ".grok"
    body = share.read_text(encoding="utf-8")
    assert "CreateBotShareJson" not in body

    root = package_root() / "src" / "essay_writer"
    for path in root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
                assert name != "CreateBotShareJson"


def test_ac6_reviewer_mac_four_way_and_secret_skip_stay():
    """AC6. Reviewer stays on, the Mac four-way ask stays, and the secret skip warning stays."""
    assert _parse([])["reviewer"] is True
    text = first_run_prompt()
    assert "essay-reviewer" in text
    assert "--no-reviewer" in text
    for phrase in ("confirm", "another path", "later", "decline"):
        assert phrase in text.casefold()
    assert "ESSAY_WRITER_MAC_DIR" in text
    assert "chat-only" in text.casefold()
    assert "Ordinary setup collects the Consensus key" in text
    assert "setup secret card" in text
    assert "show the warning before the skip is accepted" in text
    assert "acknowledge_skipped_searches" in text


def test_login_consensus_and_mac_cards_are_in_first_run():
    """Takeover login card, host handoff, Grok Build login, Consensus, Mac."""
    first, _packaged = _both("FIRST-RUN.txt")
    assert LOGIN_CARD in first
    assert HOST_HANDOFF in first
    assert OLD_LOGIN_WINDOW not in first
    assert "Wait for that yes before" in first
    assert "setup confirm" in first
    assert "grok whoami" in first
    assert "grok login" in first
    assert "agent login" not in first
    assert "agent status" not in first
    assert "CURSOR_API_KEY" not in first
    assert "mid_office_shell" not in first
    assert "https://cursor.com/install" not in first
    assert "Do not put a key in chat." in first
    assert "Do not put a login URL in chat." in first
    assert MAC_CARD in first
    assert CONSENSUS_CARD in first
    assert "before essay.setup confirm" in first
    assert "run grok login while the person holds that desktop" in first
    assert "run grok whoami before essay.setup confirm" in first


def test_enable_mcp_server_runs_the_real_branch_with_a_fake_runner():
    """The real enable branch is exercised: binary lookup, version, argv, returncode."""
    ran: list[list[str]] = []

    class Completed:
        returncode = 0
        stdout = ""
        stderr = ""

    def runner(argv, **_kwargs):
        ran.append(list(argv))
        return Completed()

    enabled = enable_mcp_server(
        "essay-writer",
        binary=lambda: "/opt/agent",
        version=lambda _path: "agent 1.2.3",
        runner=runner,
    )
    assert enabled == {"identifier": "essay-writer", "enabled": True, "returncode": 0}
    assert ran == [["/opt/agent", "mcp", "enable", "essay-writer"]]

    class Failed:
        returncode = 1
        stdout = ""
        stderr = "no"

    refused = enable_mcp_server(
        "essay-reviewer",
        binary=lambda: "/opt/agent",
        version=lambda _path: "agent 1.2.3",
        runner=lambda argv, **_kwargs: Failed(),
    )
    assert refused["enabled"] is False
    assert refused["returncode"] == 1

    assert enable_mcp_server("x", binary=lambda: None)["reason"] == "agent-cli-missing"
    missing_version = enable_mcp_server(
        "x", binary=lambda: "/opt/agent", version=lambda _path: None
    )
    assert missing_version["reason"] == "agent-version-missing"
    assert missing_version["path"] == "/opt/agent"


def test_enable_build_mcp_runs_the_real_branch_with_a_fake_which_and_runner():
    from essay_writer.first_run import enable_build_mcp

    ran: list[list[str]] = []

    class Completed:
        returncode = 0
        stdout = ""
        stderr = ""

    def runner(argv, **_kwargs):
        ran.append(list(argv))
        return Completed()

    enabled = enable_build_mcp("essay-writer", which=lambda name: "/opt/grok", runner=runner)
    assert enabled["enabled"] is True
    assert ran == [["/opt/grok", "mcp", "enable", "essay-writer"]]
    assert enable_build_mcp("x", which=lambda _name: None)["reason"] == "grok-cli-missing"

    class Failed:
        returncode = 2
        stdout = ""
        stderr = "no"

    refused = enable_build_mcp(
        "essay-reviewer", which=lambda _name: "/opt/grok", runner=lambda *_a, **_k: Failed()
    )
    assert refused["enabled"] is False
    assert refused["returncode"] == 2


def test_enable_mcp_server_reports_a_runner_failure():
    def runner(_argv, **_kwargs):
        raise OSError("agent is gone")

    result = enable_mcp_server(
        "essay-writer",
        binary=lambda: "/opt/agent",
        version=lambda _path: "agent 1.2.3",
        runner=runner,
    )
    assert result["enabled"] is False
    assert "agent is gone" in result["reason"]
