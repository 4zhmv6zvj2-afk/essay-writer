"""Direct writes that are not a saved state file.

A new ``write_text``, ``write_bytes``, ``shutil.copy2``, ``shutil.copyfile``,
``shutil.move``, ``Path.touch``, ``os.write``, or ``open(..., "w")`` under
``src/essay_writer`` fails this test until the write goes through
``durable.replace_bytes`` or the reason is added here. Append logs, a
download, an archive extract, a staging tree, a photo move, the replace
helper's own temp write, and secret files created at 0600 stay on this list.
"""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

ROOT = Path(__file__).parents[1] / "src" / "essay_writer"

ALLOWED = {
    "install/camp_cite_bin.py": "streamed hash-verified binary download to temp staging file, then atomic replace",
    "install/update.py": "downloaded installer body, not sequence state",
    "install/first_run_install.py": "archive extract into a new tree",
    "_vendor/python_mcp_bootstrap.py": "vendored pin file, not sequence state",
    "diagnostics/pack_backup.py": "bytes inside a staging directory published by rename",
    "workspace/durable.py": "the replace helper writes its temp with os.write, then renames",
    "diagnostics/incident.py": "write_private_zip temp archive stream via os.fdopen at 0600, then atomic replace",
    "diagnostics/log_io.py": "append-only private incident and operator logs, created at 0600",
}

_NEEDLES = (
    "write_text(",
    "write_bytes(",
    "shutil.copy2(",
    "shutil.copyfile(",
    "shutil.move(",
    ".touch(",
    "os.write(",
)
_WRITE_OPEN = re.compile(r"""(?:open|fdopen)\([^)]*["']w""")


def test_direct_writes_stay_on_the_allowlist():
    found = set()
    for path in ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if any(needle in text for needle in _NEEDLES) or _WRITE_OPEN.search(text):
            found.add(path.relative_to(ROOT).as_posix())
    assert found == set(ALLOWED)
