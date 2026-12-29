import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest
from pty_support import pty_reason, pty_required


def _detect_host_camp_cite_cli() -> str | None:
    explicit = os.environ.get("CAMP_CITE_CLI_PATH", "").strip()
    if explicit:
        return explicit
    try:
        from camp_cite.styles.harvard_ctr._lean_locator import locate_camp_cite_cli

        return str(locate_camp_cite_cli())
    except Exception:
        return None


_HOST_CAMP_CITE_CLI_PATH: str | None = _detect_host_camp_cite_cli()
if _HOST_CAMP_CITE_CLI_PATH and not os.environ.get("CAMP_CITE_CLI_PATH", "").strip():
    os.environ["CAMP_CITE_CLI_PATH"] = _HOST_CAMP_CITE_CLI_PATH


@pytest.fixture(autouse=True)
def _isolated_incident_cache():
    """Reset cached incident metadata before and after every test."""
    from essay_writer.diagnostics import incident

    with incident._CACHE_LOCK:
        incident._CACHE.clear()
    yield
    with incident._CACHE_LOCK:
        incident._CACHE.clear()


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory):
    """Isolate HOME, Path.home, and default workspace root for every test."""
    from essay_writer.decisions.adapter import clear_decision_token_cache
    from essay_writer.decisions.audit_cache import reset_audit_cache_for_tests
    from essay_writer.mcp.camp_cite_autofetch import reset_autofetch_state
    from essay_writer.workspace import paths as essay_paths
    from essay_writer.workspace.setup_adoption import folder_from_setup

    isolated_home = tmp_path_factory.mktemp("home")
    isolated_root = tmp_path_factory.mktemp("workspace")
    real_live_workspace_root = essay_paths.live_workspace_root

    def _isolated_live_workspace_root() -> Path:
        if os.environ.get("ESSAY_WRITER_ROOT"):
            return real_live_workspace_root()
        saved = essay_paths.load_saved_setup()
        app = folder_from_setup(saved) if saved else None
        if app:
            return Path(app).expanduser().resolve()
        return isolated_root.resolve()

    clear_decision_token_cache()
    reset_audit_cache_for_tests()
    reset_autofetch_state()
    with pytest.MonkeyPatch.context() as mp:
        if _HOST_CAMP_CITE_CLI_PATH and not os.environ.get("CAMP_CITE_CLI_PATH", "").strip():
            mp.setenv("CAMP_CITE_CLI_PATH", _HOST_CAMP_CITE_CLI_PATH)
        mp.setenv("HOME", str(isolated_home))
        mp.setenv("USERPROFILE", str(isolated_home))
        mp.setenv("APPDATA", str(isolated_home / "AppData" / "Roaming"))
        mp.setenv("LOCALAPPDATA", str(isolated_home / "AppData" / "Local"))
        if sys.platform == "win32":
            iso_temp = isolated_home / "AppData" / "Local" / "Temp"
            iso_temp.mkdir(parents=True, exist_ok=True)
            mp.setenv("TEMP", str(iso_temp))
            mp.setenv("TMP", str(iso_temp))
            tempfile.tempdir = None
        mp.setenv("ESSAY_WRITER_ROOT", str(isolated_root))
        mp.setenv("ESSAY_WRITER_RESOLVERS", "off")
        mp.setenv("CAMP_CITE_NO_AUTO_DOWNLOAD", "1")
        mp.setenv("CLOUDSDK_CONFIG", str(isolated_home / ".config" / "gcloud"))
        for var in (
            "GOOGLE_CLOUD_PROJECT",
            "GEMINI_API_KEY",
            "OPENROUTER_API_KEY",
            "ESSAY_WRITER_DECISION_MODEL",
            "ESSAY_WRITER_DECISION_RERANK",
            "ESSAY_WRITER_DECISION_AUDIT",
            "ESSAY_WRITER_DECISION_FREE_ONLY",
            "ESSAY_WRITER_DECISION_PROVIDER",
            "GOOGLE_APPLICATION_CREDENTIALS",
        ):
            mp.delenv(var, raising=False)
        mp.setattr(
            Path,
            "home",
            classmethod(
                lambda cls: Path(os.environ["HOME"]) if os.environ.get("HOME") else isolated_home
            ),
        )
        mp.setattr(essay_paths, "live_workspace_root", _isolated_live_workspace_root)
        try:
            yield isolated_home
        finally:
            clear_decision_token_cache()
            reset_audit_cache_for_tests()
            reset_autofetch_state()
            if sys.platform == "win32":
                tempfile.tempdir = None


@pytest.fixture
def workspace(tmp_path):
    """One run folder. A mid-office reader still finishing stays on the previous folder."""
    from essay_writer.decisions.adapter import clear_decision_token_cache
    from essay_writer.decisions.audit_cache import reset_audit_cache_for_tests
    from essay_writer.mcp.camp_cite_autofetch import reset_autofetch_state
    from essay_writer.workspace.paths import workspace_root_lock

    real_which = shutil.which

    clear_decision_token_cache()
    reset_audit_cache_for_tests()
    reset_autofetch_state()
    with pytest.MonkeyPatch.context() as mp:
        with workspace_root_lock():
            mp.setenv("HOME", str(tmp_path))
            mp.setenv("USERPROFILE", str(tmp_path))
            mp.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
            mp.setenv("LOCALAPPDATA", str(tmp_path / "AppData" / "Local"))
            if sys.platform == "win32":
                ws_temp = tmp_path / "AppData" / "Local" / "Temp"
                ws_temp.mkdir(parents=True, exist_ok=True)
                mp.setenv("TEMP", str(ws_temp))
                mp.setenv("TMP", str(ws_temp))
                tempfile.tempdir = None
            mp.setenv("ESSAY_WRITER_ROOT", str(tmp_path))
            mp.setenv("ESSAY_WRITER_RESOLVERS", "off")
            mp.setenv("CAMP_CITE_NO_AUTO_DOWNLOAD", "1")
            mp.setenv("CLOUDSDK_CONFIG", str(tmp_path / ".config" / "gcloud"))
            for var in (
                "GOOGLE_CLOUD_PROJECT",
                "GEMINI_API_KEY",
                "OPENROUTER_API_KEY",
                "ESSAY_WRITER_DECISION_MODEL",
                "ESSAY_WRITER_DECISION_RERANK",
                "ESSAY_WRITER_DECISION_AUDIT",
                "ESSAY_WRITER_DECISION_FREE_ONLY",
                "ESSAY_WRITER_DECISION_PROVIDER",
                "GOOGLE_APPLICATION_CREDENTIALS",
            ):
                mp.delenv(var, raising=False)
            mp.setattr(Path, "home", classmethod(lambda cls: tmp_path))
            mp.setattr(
                "essay_writer.install.setup.shutil.which",
                lambda name, *args, **kwargs: (
                    None if name in {"agent", "grok"} else real_which(name, *args, **kwargs)
                ),
            )
        (tmp_path / "uploads").mkdir()
        (tmp_path / "Essay-writer").mkdir()
        try:
            yield tmp_path
        finally:
            clear_decision_token_cache()
            reset_audit_cache_for_tests()
            reset_autofetch_state()
            if sys.platform == "win32":
                tempfile.tempdir = None


@pytest.fixture
def requires_pty() -> None:
    """Skip when this host refuses a pty; fail instead when CI requires one."""
    reason = pty_reason()
    if reason is None:
        return
    if pty_required():
        pytest.fail(
            f"{reason}. These ACs need a real terminal, and CI must provide one.",
            pytrace=False,
        )
    pytest.skip(
        f"{reason}. Run pytest in a normal terminal for these ACs, "
        "or set ESSAY_WRITER_REQUIRE_PTY=1 to fail instead of skip.",
    )
