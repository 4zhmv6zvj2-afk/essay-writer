"""Mac handoff: the friend's Documents/Essay Bot folder and copies to it.

Everything here answers one question: where does a delivered Word or zip file
land on the friend's Mac, and how is that place remembered? The quarantine
clearing on a copy is scoped to paths the product generated.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from essay_writer.diagnostics.build_status import saved_pack_status
from essay_writer.install import mac_handoff
from essay_writer.install.host_env import RESIDUALS
from essay_writer.install.mac_handoff import (
    DELIVERABLE_SUFFIXES,
    KNOWN_MAC_DELIVERABLE_NAMES,
    MAC_DELIVERABLES_NAME,
    MAC_DIRNAME,
    MAC_FOUR_WAY_CARD,
    MAC_FOUR_WAY_FRIEND_SPEECH,
    MAC_HANDOFF_SECRET,
    MAC_NOT_MOUNTED_CHAT,
    MAC_RESIDUAL,
    MAX_DELIVERABLE_BYTES,
    RECOMMENDED_MAC_HANDOFF_NAME,
    STAGE_DELIVERABLES,
    UPGRADE_REREAD_MARKER,
    UPGRADE_REREAD_SPEECH,
    attach_friend_upgrade_fo_card,
    essay_id_from_deliverable_path,
    mac_deliverables_record,
    read_mac_handoff_dir,
    remember_mac_deliverable,
    sequence_mac_handoff_place,
    upgrade_reread_tip_sha,
)
from essay_writer.workspace.paths import work_dir

_STAGE_DELIVERABLES = STAGE_DELIVERABLES

__all__ = [
    "DELIVERABLE_SUFFIXES",
    "KNOWN_MAC_DELIVERABLE_NAMES",
    "MAC_DELIVERABLES_NAME",
    "MAC_DIRNAME",
    "MAC_FOUR_WAY_CARD",
    "MAC_FOUR_WAY_FRIEND_SPEECH",
    "MAC_HANDOFF_SECRET",
    "MAC_NOT_MOUNTED_CHAT",
    "MAC_RESIDUAL",
    "MAX_DELIVERABLE_BYTES",
    "RECOMMENDED_MAC_HANDOFF_NAME",
    "UPGRADE_REREAD_MARKER",
    "UPGRADE_REREAD_SPEECH",
    "attach_friend_upgrade_fo_card",
    "build_deliverable_handoff",
    "choose_mac_handoff",
    "copy_deliverable_to_mac",
    "ensure_sequence_mac_folder",
    "essay_id_from_deliverable_path",
    "friend_mac_home",
    "mac_deliverables_dir",
    "mac_deliverables_record",
    "module_mac_deliverables_dir",
    "module_shared_mac_deliverables_dir",
    "read_mac_handoff_dir",
    "recommended_mac_handoff_dir",
    "remember_mac_deliverable",
    "remember_mac_handoff_dir",
    "sequence_mac_candidates",
    "sequence_mac_deliverables_dir",
    "sequence_mac_handoff_place",
    "upgrade_reread_tip_sha",
    "visible_canonical_mac_handoff_dir",
    "write_stage_deliverables",
]


def _process_home() -> Path:
    """Home of this process. On Grok Bot that is the Linux computer, not the Mac."""
    return Path.home()


def _one_mounted_mac_home() -> Path | None:
    """One Mac home already visible on this computer. Never creates /Users."""
    users = Path("/Users")
    if not users.is_dir():
        return None
    found: list[Path] = []
    try:
        children = list(users.iterdir())
    except OSError:
        return None
    for child in children:
        if not child.is_dir() or child.name.startswith(".") or child.name in {"Shared", "root"}:
            continue
        if (child / "Documents").is_dir() or (child / "Library").is_dir():
            found.append(child)
    if len(found) == 1:
        return found[0]
    return None


def friend_mac_home(*, discover_mounted: bool = True) -> Path | None:
    """Home folder on the friend's Mac when this computer can already see it."""
    return mac_handoff.friend_mac_home(
        discover_mounted=discover_mounted,
        process_home_fn=_process_home,
        mounted_home_fn=_one_mounted_mac_home,
    )


def recommended_mac_handoff_dir() -> Path | None:
    """Documents/Essay Bot on the friend's Mac. Not the Grok Bot Linux home."""
    return mac_handoff.recommended_mac_handoff_dir(home_fn=friend_mac_home)


def visible_canonical_mac_handoff_dir() -> Path | None:
    """Documents/Essay Bot when this computer already sees that folder on the Mac."""
    return mac_handoff.visible_canonical_mac_handoff_dir(recommended_fn=recommended_mac_handoff_dir)


def remember_mac_handoff_dir(path: Path | str) -> dict[str, Any]:
    """Remember the Mac handoff folder for copy_to_mac and mac_deliverables_dir."""
    return mac_handoff.remember_mac_handoff_dir(
        path,
        home_fn=friend_mac_home,
        process_home_fn=_process_home,
    )


def choose_mac_handoff(choice: str, *, folder: str | None = None) -> dict[str, Any]:
    """Apply the four-way Mac card. OK and a named folder are created on the Mac."""
    return mac_handoff.choose_mac_handoff(
        choice,
        folder=folder,
        recommended_fn=recommended_mac_handoff_dir,
        remember_fn=remember_mac_handoff_dir,
    )


def mac_deliverables_dir(*, read_remembered: bool | None = None) -> Path | None:
    """Mac handoff root: ESSAY_WRITER_MAC_DIR, else visible Documents/Essay Bot on the Mac."""
    return mac_handoff.mac_deliverables_dir(
        read_remembered=read_remembered,
        read_fn=read_mac_handoff_dir,
        visible_fn=visible_canonical_mac_handoff_dir,
    )


def module_mac_deliverables_dir(module: str) -> Path | None:
    """Documents/Essay Bot/<module> when the Mac handoff root is remembered."""
    return mac_handoff.module_mac_deliverables_dir(module, mac_dir_fn=mac_deliverables_dir)


def module_shared_mac_deliverables_dir(essay_id: str) -> Path | None:
    """Documents/Essay Bot/<module>/shared for module-common Mac copies."""
    return mac_handoff.module_shared_mac_deliverables_dir(essay_id, mac_dir_fn=mac_deliverables_dir)


def sequence_mac_deliverables_dir(essay_id: str) -> Path | None:
    """Documents/Essay Bot/<module>/<essay_id> when the Mac handoff root is remembered."""
    if not isinstance(essay_id, str) or not essay_id.strip():
        return None
    parent = module_mac_deliverables_dir(mac_handoff.essay_paths.module_code(essay_id.strip()))
    if parent is None:
        return None
    return parent / essay_id.strip()


def ensure_sequence_mac_folder(essay_id: str) -> dict[str, Any]:
    """Create module, shared, and per-sequence Mac folders. Stage 1 Confirm calls this."""
    return mac_handoff.ensure_sequence_mac_folder(
        essay_id,
        mac_dir_fn=mac_deliverables_dir,
        shared_dir_fn=module_shared_mac_deliverables_dir,
    )


def sequence_mac_candidates(essay_id: str) -> list[str]:
    """Saved copy_to_mac paths, then exact default names in the Mac handoff folder."""
    return mac_handoff.sequence_mac_candidates(essay_id, mac_dir_fn=mac_deliverables_dir)


def copy_deliverable_to_mac(source: Path, *, mac_dir: Path | None = None) -> dict[str, Any]:
    """Copy an existing .docx or .zip onto the Mac. Other files stay where they are."""
    return mac_handoff.copy_deliverable_to_mac(
        source,
        mac_dir=mac_dir,
        mac_dir_fn=mac_deliverables_dir,
        seq_dir_fn=sequence_mac_deliverables_dir,
        remember_fn=remember_mac_deliverable,
        max_bytes=MAX_DELIVERABLE_BYTES,
        open_fn=os.open,
    )


def _mac_missing(result: dict[str, Any]) -> bool:
    if result.get("reason") == "mac-not-mounted":
        return True
    files = result.get("files")
    if isinstance(files, list):
        return any(isinstance(item, dict) and _mac_missing(item) for item in files)
    return False


def write_stage_deliverables(essay_id: str) -> list[str]:
    """Write the annotated bibliography and critical review files from sources already stored."""
    from essay_writer.word.essay_draft import deliver_saved_sources

    if not deliver_saved_sources(essay_id):
        return []
    return list(_STAGE_DELIVERABLES)


def _stage_files(essay_id: str) -> list[Path]:
    """The four stage files already in output/. A missing name stays missing."""
    folder = work_dir(essay_id) / "output"
    return [folder / name for name in _STAGE_DELIVERABLES if (folder / name).is_file()]


def _copy_many(paths: list[Path], *, mac_dir: Path | None) -> dict[str, Any]:
    copies = [dict(copy_deliverable_to_mac(path, mac_dir=mac_dir)) for path in paths]
    return {
        "ok": all(item.get("ok", False) for item in copies) if copies else True,
        "copied": any(item.get("copied") for item in copies),
        "files": copies,
        "source": str(paths[0].parent) if paths else "",
    }


def build_deliverable_handoff(source: Path, *, mac_dir: Path | None = None) -> dict[str, Any]:
    """Copy existing annotated bibliography and critical review files for a sequence. Otherwise copy one docx or zip."""
    essay_id = essay_id_from_deliverable_path(source)
    if essay_id:
        staged = _stage_files(essay_id)
        result = _copy_many(staged, mac_dir=mac_dir)
        result["handoff"] = "stage-deliverables"
        result["essay_id"] = essay_id
        result["deliverables"] = [path.name for path in staged]

        result["status"] = saved_pack_status(essay_id)
        ids: list[str] = []
        notes: list[str] = []
        if _mac_missing(result):
            ids.append("mac-handoff")
            notes.append(RESIDUALS["mac-handoff"])
        result["residual_ids"] = ids
        extra = " ".join(notes)
        prior = result.get("residual")
        result["residual"] = (
            f"{prior} {extra}".strip() if isinstance(prior, str) and prior else extra
        )
        return result

    result = dict(copy_deliverable_to_mac(source, mac_dir=mac_dir))
    result["handoff"] = "copy_deliverable_to_mac"
    ids = ["deliverable-packing"]
    notes = [RESIDUALS["deliverable-packing"]]
    if _mac_missing(result):
        ids.append("mac-handoff")
        notes.append(RESIDUALS["mac-handoff"])
    result["residual_ids"] = ids
    extra = " ".join(notes)
    prior = result.get("residual")
    result["residual"] = f"{prior} {extra}".strip() if isinstance(prior, str) and prior else extra
    return result
