import os
import shutil
from pathlib import Path

import pytest
from pty_support import pty_reason, pty_required


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory, monkeypatch):
    """Isolate HOME and Path.home for tests that do not use the workspace fixture."""
    isolated_home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(isolated_home))
    monkeypatch.setattr(
        Path,
        "home",
        classmethod(
            lambda cls: Path(os.environ["HOME"]) if os.environ.get("HOME") else isolated_home
        ),
    )
    return isolated_home


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """One run folder. A mid-office reader still finishing stays on the previous folder."""
    from essay_writer.diagnostics.build_status import reset_status
    from essay_writer.workspace.paths import workspace_root_lock

    real_which = shutil.which

    with workspace_root_lock():
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("ESSAY_WRITER_ROOT", str(tmp_path))
        monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
        monkeypatch.setattr(
            "essay_writer.install.setup.shutil.which",
            lambda name, *args, **kwargs: (
                None if name in {"agent", "grok"} else real_which(name, *args, **kwargs)
            ),
        )
        reset_status()
    (tmp_path / "uploads").mkdir()
    (tmp_path / "Essay-writer").mkdir()
    yield tmp_path
    with workspace_root_lock():
        reset_status()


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
