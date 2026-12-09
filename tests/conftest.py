import shutil
from pathlib import Path

import pytest
from pty_support import pty_reason, pty_required


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """One run folder. A mid-office reader still finishing stays on the previous folder."""
    from essay_writer.build_status import reset_status
    from essay_writer.paths import workspace_root_lock

    real_which = shutil.which

    class _WorkspacePath(type(Path())):
        @classmethod
        def home(cls) -> Path:
            return tmp_path

    with workspace_root_lock():
        monkeypatch.setenv("ESSAY_WRITER_ROOT", str(tmp_path))
        monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
        monkeypatch.setattr(
            "essay_writer.setup.shutil.which",
            lambda name, *args, **kwargs: (
                None if name in {"agent", "grok"} else real_which(name, *args, **kwargs)
            ),
        )
        monkeypatch.setattr("essay_writer.setup.Path", _WorkspacePath)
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
