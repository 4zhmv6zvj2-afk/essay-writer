"""User-facing place for a Word file.

Student chat says the chat, or a folder the student already
named. Volume, internal, and ~/ paths are not said. Stage 6 uses this
same place. A missing or renamed draft is a question, not a guess.
"""

from __future__ import annotations

from pathlib import Path

from essay_writer.workspace.durable import repo_save_refused
from essay_writer.workspace.known_paths import is_roam_root
from essay_writer.workspace.paths import (
    module_code,
    refuse_internal_volume,
    student_chat_path,
    work_dir,
    workspace_root,
)

CHAT_PLACE = "the chat"
NAMED_PLACE = "a folder the student already named"
# Annotated bibliography writes these beside the essay. They are not master-copy choices.
BIBLIOGRAPHY_DOCX = frozenset({"annotation.docx", "download-list.docx"})


def chat_place(named_folder: str | None = None) -> str:
    """Place wording for student chat. No internal volume path."""
    if not isinstance(named_folder, str) or not named_folder.strip():
        return CHAT_PLACE
    raw = named_folder.strip()
    try:
        candidate = Path(raw).expanduser()
    except OSError:
        return NAMED_PLACE
    if refuse_internal_volume(candidate):
        return NAMED_PLACE
    spoken = student_chat_path(raw)
    if not spoken or spoken.startswith("/") or refuse_internal_volume(Path(spoken)):
        return NAMED_PLACE
    if spoken == "a folder you named on this computer":
        return NAMED_PLACE
    return spoken


def _folder(raw: str | None) -> Path | None:
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        return None
    try:
        candidate = Path(raw.strip()).expanduser()
    except OSError:
        return None
    if candidate.is_symlink() or refuse_internal_volume(candidate) or is_roam_root(candidate):
        return None
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if repo_save_refused(resolved) or not resolved.is_dir():
        return None
    allowed_roots: list[Path] = []
    try:
        allowed_roots.append(workspace_root().resolve())
    except OSError:
        pass
    docs = documents_root()
    if docs is not None:
        try:
            allowed_roots.append(docs.expanduser().resolve())
        except OSError:
            pass
    try:
        home_docs = (Path.home() / "Documents").resolve()
        if home_docs.is_dir():
            allowed_roots.append(home_docs)
    except OSError:
        pass
    for root in allowed_roots:
        if resolved.is_relative_to(root):
            rel_parts = resolved.relative_to(root).parts
            if any(part.startswith(".") for part in rel_parts):
                return None
            return resolved
    return None


def _docx_names(folder: Path | None) -> list[str]:
    if folder is None or not folder.is_dir():
        return []
    names = [
        path.name
        for path in folder.iterdir()
        if path.is_file() and not path.name.startswith(".") and path.suffix.lower() == ".docx"
    ]
    return sorted(names)


def expected_draft_name(essay_id: str) -> str:
    return f"{essay_id}.docx"


def master_word(
    essay_id: str,
    *,
    master: str | None = None,
    named_folder: str | None = None,
) -> dict[str, object]:
    """Stage 6 first read. Do not pick a Word file the person did not name."""
    place = chat_place(named_folder)
    output = work_dir(essay_id) / "output"
    expected = expected_draft_name(essay_id)
    present = _docx_names(output)
    named = _folder(named_folder)
    if named is not None:
        for name in _docx_names(named):
            if name not in present:
                present.append(name)
        present.sort()
    present = [name for name in present if name.casefold() not in BIBLIOGRAPHY_DOCX]
    expected_here = expected in present or (output / expected).is_file()
    named_master = master.strip() if isinstance(master, str) else ""
    if named_master:
        named_master = Path(named_master).name
    chosen = named_master if named_master and named_master in present else ""
    if expected_here and not chosen:
        chosen = expected
    others = [name for name in present if name != expected]
    missing_or_renamed = not expected_here
    block = False
    if missing_or_renamed and not chosen:
        if others or named is not None or (isinstance(named_folder, str) and named_folder.strip()):
            block = True
    ask = missing_or_renamed and not chosen
    return {
        "place": place,
        "expected": expected,
        "expected_present": expected_here,
        "master_ask": ask,
        "block_confirm": block,
        "choices": others if ask else [],
        "master": chosen,
    }


FINDINGS_UNMOUNTED = (
    "The review opened the saved Word file. "
    "The Mac folder is not on this computer, so the findings stay in this chat and on this sequence."
)


def documents_root(override: Path | None = None) -> Path | None:
    """Documents when this computer can see it. Tests pass the folder.

    ESSAY_WRITER_ROOT stays the isolation switch for a test ledger; this
    function does not key on the test runner itself.
    """
    import os
    import sys

    if override is not None:
        return override
    env = os.environ.get("ESSAY_WRITER_MAC_DIR")
    if env is not None:
        text = env.strip()
        if not text or text.casefold() == "open":
            return None
        return Path(text).expanduser()
    if os.environ.get("ESSAY_WRITER_ROOT"):
        return None
    if sys.platform != "darwin":
        return None
    folder = Path.home() / "Documents"
    if folder.is_dir():
        return folder
    return None


def final_place(essay_id: str) -> str:
    from essay_writer.install.first_run import (
        sequence_mac_deliverables_dir,
        sequence_mac_handoff_place,
    )

    project = module_code(essay_id)
    if sequence_mac_deliverables_dir(essay_id) is not None:
        return sequence_mac_handoff_place(essay_id, f"{project}-final.docx")
    return f"Documents/{project}-10/{project}-final.docx"


def comments_place(essay_id: str) -> str:
    from essay_writer.install.first_run import (
        sequence_mac_deliverables_dir,
        sequence_mac_handoff_place,
    )

    project = module_code(essay_id)
    if sequence_mac_deliverables_dir(essay_id) is not None:
        return sequence_mac_handoff_place(essay_id, f"{project}-comments.docx")
    return f"Documents/{project}-10/{project}-comments.docx"


def _chat_path_under_root(root: Path, tail: str) -> str:
    """Student path for a file under the mounted root. No invented Documents path."""
    parts = root.expanduser().parts
    folded = [part.casefold() for part in parts]
    if "documents" in folded:
        index = max(i for i, name in enumerate(folded) if name == "documents")
        head = "/".join(parts[index:])
        return f"{head}/{tail}"
    return student_chat_path((root / tail).as_posix())


def findings_place(essay_id: str, *, documents: Path | None = None) -> str:
    """Independent-review findings. The project folder, not the stage 10 folder.

    The chat names the folder the write uses. An unmounted root does not
    invent a Documents path.
    """
    project = module_code(essay_id)
    tail = f"{project}/{project}-findings.docx"
    root = documents_root(documents)
    if root is None:
        return ""
    return _chat_path_under_root(root, tail)


def finished_word_copies(
    essay_id: str, *, documents: Path | None = None
) -> list[dict[str, object]]:
    """The Word file the student receives, and the Documents copy when that file is already there.

    Known paths only. This does not search Documents.
    """
    copies: list[dict[str, object]] = []
    student = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    if student.is_file():
        copies.append({"role": "student", "place": "the saved Word file", "path": student})
    root = documents_root(documents)
    if root is None:
        return copies
    project = module_code(essay_id)
    from essay_writer.install.first_run import sequence_mac_deliverables_dir

    seq_mac = sequence_mac_deliverables_dir(essay_id)
    if seq_mac is not None:
        documents_copy = seq_mac / f"{project}-final.docx"
    else:
        documents_copy = root / f"{project}-10" / f"{project}-final.docx"
    if documents_copy.is_file():
        copies.append(
            {
                "role": "documents",
                "place": final_place(essay_id),
                "path": documents_copy,
            }
        )
    return copies
