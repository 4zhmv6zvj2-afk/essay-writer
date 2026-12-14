"""First-run revise: install Grok Build when it is missing, and keep operator steps out of the friend paste."""

import ast
import subprocess

from essay_writer.install import first_run, first_run_host
from essay_writer.install.first_run import (
    GROK_INSTALL_HASH_MISMATCH,
    GROK_INSTALL_NEEDS_CONSENT,
    GROK_INSTALL_NEEDS_HASH,
    GROK_INSTALL_SHA256_ENV,
    GROK_MANUAL_INSTALL,
    _parse,
    enable_build_mcp,
    ensure_grok,
    first_run_prompt,
    install_uploaded_copy,
    package_root,
    write_bot_share,
)
from essay_writer.install.first_run import main as first_run_main
from essay_writer.install.setup import SETUP_PROMPT, _file_work_report
from essay_writer.tools import DOORS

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


def test_first_run_installs_agent_on_grok_bot_computer_only():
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


def test_the_public_package_does_not_ship_a_friend_prompt():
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
    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: False)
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

    monkeypatch.setattr("essay_writer.install.setup.grokbuild_binary", binary)
    monkeypatch.setattr("essay_writer.install.setup.grokbuild_version", version)
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.subprocess.run",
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
    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: True)
    mac = ensure_grok(installer=fake, allow_install=True)
    assert calls == []
    assert mac["ran_install"] is False
    assert mac["reason"] == "mac-no-install"

    for removed in ("attach_custom_mcp", "enable_mcp_server", "resolve_user_config"):
        assert not hasattr(first_run, removed), removed
        assert not hasattr(first_run_host, removed), removed
    assert not hasattr(first_run_host, "MCP_RESIDUAL")

    report = _file_work_report("cloud")
    assert "cursor_cli" not in report
    assert report["grokbuild"]["ran_install"] is False
    assert "unified" in report["grokbuild"]

    monkeypatch.setattr("essay_writer.install.setup.grokbuild_binary", lambda: "/opt/grok")
    monkeypatch.setattr(
        "essay_writer.install.setup.grokbuild_version", lambda _p: "grok 2.0.15 [unified]"
    )
    assert _file_work_report("cloud")["grokbuild"]["unified"] is True
    monkeypatch.setattr("essay_writer.install.setup.grokbuild_version", lambda _p: "grok 1.9.0")
    assert _file_work_report("cloud")["grokbuild"]["unified"] is False
    assert "https://x.ai/cli/unified/install.sh" in SETUP_PROMPT
    assert "cursor-agent update --channel grok" in SETUP_PROMPT
    assert "Never install grok on the Mac." in SETUP_PROMPT
    assert "agent login" not in SETUP_PROMPT
    assert "agent status" not in SETUP_PROMPT
    assert "agent --version" not in SETUP_PROMPT
    assert "grok login" in SETUP_PROMPT
    assert "grok whoami" in SETUP_PROMPT
    assert LOGIN_CARD in SETUP_PROMPT
    assert HOST_HANDOFF in SETUP_PROMPT
    assert "Wait for that yes before essay_setup confirm" in SETUP_PROMPT
    assert OLD_LOGIN_WINDOW not in SETUP_PROMPT
    setup = next(door["description"] for door in DOORS if door["tool"] == "essay_setup")
    assert "Do not install the Cursor CLI" not in setup
    assert "does not install grok" in setup
    assert "does not install on the Mac" in setup


def test_ac3_install_uploaded_copy_uses_the_same_installer(tmp_path, monkeypatch):
    """The first-run install path calls the installer only when grok is absent and consent is given."""
    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: False)
    calls: list[int] = []
    state = {"binary": None}

    def binary():
        return state["binary"]

    def fake():
        calls.append(1)
        state["binary"] = "/opt/grok"
        return {"returncode": 0}

    monkeypatch.setattr("essay_writer.install.setup.grokbuild_binary", binary)
    monkeypatch.setattr(
        "essay_writer.install.setup.grokbuild_version", lambda _path: "grok 2.0.0 [unified]"
    )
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


def test_ac4_install_and_attach_write_grok_build_only_not_cursor_mcp(monkeypatch, tmp_path):
    """AC4. Install and --attach-mcp write .grok/config.toml and grok mcp enable only."""
    home = tmp_path / "home"
    (home / ".cursor").mkdir(parents=True)
    (home / ".grok").mkdir(parents=True)
    monkeypatch.setattr("essay_writer.install.first_run_host.Path.home", lambda: home)
    monkeypatch.delenv("GROK_HOME", raising=False)
    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: False)
    monkeypatch.setattr("essay_writer.install.setup.grokbuild_binary", lambda: "/opt/grok")
    monkeypatch.setattr(
        "essay_writer.install.setup.grokbuild_version", lambda _path: "grok 2.0.0 [unified]"
    )

    ran: list[list[str]] = []
    real_run = subprocess.run

    class Completed:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(argv, **kwargs):
        if argv and argv[0] == "/opt/grok":
            ran.append(list(argv))
            return Completed()
        return real_run(argv, **kwargs)

    import shutil

    real_which = shutil.which
    monkeypatch.setattr(
        "essay_writer.install.first_run_host.shutil.which",
        lambda name: (
            "/opt/grok" if name == "grok" else (real_which(name) if name == "uv" else None)
        ),
    )
    monkeypatch.setattr("essay_writer.install.first_run_host.subprocess.run", fake_run)

    source = tmp_path / "tree"
    source.mkdir()
    (source / "pyproject.toml").write_text(
        '[project]\nname = "essay-writer"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    (source / "FIRST-RUN.txt").write_text("prompt", encoding="utf-8")
    (source / "requirements-build.txt").write_text(
        "setuptools==84.2.1 --hash=sha256:" + "0" * 64 + "\n", encoding="utf-8"
    )
    (source / "requirements-runtime.txt").write_text(
        "mcp==2.3.0 --hash=sha256:" + "0" * 64 + "\n", encoding="utf-8"
    )

    installed = install_uploaded_copy(
        source,
        pip_runner=lambda _cmd, _cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        attach=True,
        include_user=True,
        path_exposer=lambda: None,
        allow_grok_install=False,
    )
    assert installed["ok"] is True
    assert not (source / ".cursor" / "mcp.json").exists()
    assert not (home / ".cursor" / "mcp.json").exists()
    assert (source / ".grok" / "config.toml").is_file()
    assert (home / ".grok" / "config.toml").is_file()
    assert ran == [
        ["/opt/grok", "mcp", "enable", "essay-writer"],
        ["/opt/grok", "mcp", "enable", "essay-reviewer"],
    ]

    ran.clear()
    monkeypatch.setattr("essay_writer.install.host_env.package_root", lambda: source)
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.install_self_check",
        lambda: {"ok": True, "tool": "essay_health"},
    )
    monkeypatch.setattr(
        "essay_writer.install.first_run_mac.attach_friend_upgrade_fo_card",
        lambda payload, **_kwargs: payload,
    )
    assert first_run_main(["--attach-mcp"]) == 0
    assert not (source / ".cursor" / "mcp.json").exists()
    assert not (home / ".cursor" / "mcp.json").exists()
    assert ran == [
        ["/opt/grok", "mcp", "enable", "essay-writer"],
        ["/opt/grok", "mcp", "enable", "essay-reviewer"],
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
    assert "before essay_setup confirm" in first
    assert "run grok login while the person holds that desktop" in first
    assert "run grok whoami before essay_setup confirm" in first


def test_enable_build_mcp_runs_the_real_branch_with_a_fake_which_and_runner():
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


def test_enable_build_mcp_reports_a_runner_failure():
    def runner(_argv, **_kwargs):
        raise OSError("grok is gone")

    result = enable_build_mcp("essay-writer", which=lambda _name: "/opt/grok", runner=runner)
    assert result["enabled"] is False
    assert "grok is gone" in result["reason"]
