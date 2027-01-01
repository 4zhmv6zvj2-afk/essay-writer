"""Manifest, run-ID extraction, health snapshot, and verification helpers for ``debug.zip``."""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path

from essay_writer.diagnostics import redaction
from essay_writer.diagnostics import vnext_health as diagnostics_health
from essay_writer.diagnostics.redaction import valid_log_essay_id
from essay_writer.workspace.paths import relative, work_dir

SNAPSHOT_FILENAME = "health-land.json"
FERRY_FILENAME = "ferry.json"
# Chat paste truncates near this size. Zip members are never sliced to it.
CHAT_PASTE_CEILING = 32 * 1024

_KV_ESSAY = re.compile(r"\b(?:essay_id|sequence_id)=([A-Za-z0-9-]+)")
_JSON_ESSAY = re.compile(r'"(?:essay_id|sequence_id)"\s*:\s*"([^"]+)"')
_FOR_ESSAY = re.compile(r"\bfor ([A-Za-z0-9-]+)\b")
_KV_PACK = re.compile(r"\bpack_path=(\S+)")
_JSON_PACK = re.compile(r'"pack_path"\s*:\s*"([^"]+)"')
_PROSE_PACK = re.compile(r"Pack path ([^.]+)\.")


def _tool_count() -> int:
    return len(diagnostics_health.VNEXT_HEALTH_DOORS)


def health_land_snapshot() -> bytes | None:
    """Short alive and land record. None when land is unknown or health is down."""
    land = redaction.land_sha()
    if not isinstance(land, str) or not land.strip() or land.strip().casefold() == "unknown":
        return None
    try:
        health = diagnostics_health.vnext_essay_health()
    except Exception:
        return None
    if not isinstance(health, dict) or health.get("alive") is not True:
        return None
    payload = {"alive": True, "land": land.strip(), "tools": _tool_count()}
    return (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _clean_export_token(value: str) -> str:
    return value.strip().strip("\"'").rstrip(".,;")


def _essay_ids_in_text(text: str) -> set[str]:
    found: set[str] = set()
    for pattern in (_KV_ESSAY, _JSON_ESSAY, _FOR_ESSAY):
        for match in pattern.finditer(text):
            valid = valid_log_essay_id(_clean_export_token(match.group(1)))
            if valid:
                found.add(valid)
    return found


def _pack_paths_in_text(text: str) -> set[str]:
    found: set[str] = set()
    for pattern in (_KV_PACK, _JSON_PACK, _PROSE_PACK):
        for match in pattern.finditer(text):
            token = _clean_export_token(match.group(1))
            if not token or ".." in token or len(token) > 240:
                continue
            if "/" not in token and not token.endswith("pack.json"):
                continue
            found.add(token)
    return found


def _disk_pack_paths(essay_ids: set[str]) -> set[str]:
    found: set[str] = set()
    for essay_id in essay_ids:
        path = work_dir(essay_id) / "pack.json"
        try:
            if path.is_file():
                found.add(relative(path))
        except OSError:
            continue
    return found


def _health_run_ids() -> tuple[set[str], set[str]]:
    """Essay and pack ids already on the health record. Empty when health is down."""
    try:
        health = diagnostics_health.vnext_essay_health()
    except Exception:
        return set(), set()
    if not isinstance(health, dict) or health.get("alive") is not True:
        return set(), set()
    essay_ids: set[str] = set()
    pack_paths: set[str] = set()
    for item in health.get("packs") or []:
        if not isinstance(item, dict):
            continue
        for key in ("essay_id", "version_id", "last_sequential_id"):
            valid = valid_log_essay_id(item.get(key))
            if valid:
                essay_ids.add(valid)
    for item in health.get("local_packs") or []:
        if not isinstance(item, dict):
            continue
        valid = valid_log_essay_id(item.get("essay_id"))
        if valid:
            essay_ids.add(valid)
        name = item.get("name")
        if isinstance(name, str):
            token = name.strip()
            if token and ".." not in token and len(token) <= 240:
                pack_paths.add(token)
    return essay_ids, pack_paths


def _ids_from_members(members: list[tuple[str, bytes]]) -> tuple[list[str], list[str]]:
    essay_ids: set[str] = set()
    pack_paths: set[str] = set()
    for name, payload in members:
        if name == SNAPSHOT_FILENAME:
            continue
        text = payload.decode("utf-8", errors="replace")
        essay_ids |= _essay_ids_in_text(text)
        pack_paths |= _pack_paths_in_text(text)
    health_ids, health_packs = _health_run_ids()
    essay_ids |= health_ids
    pack_paths |= health_packs
    pack_paths |= _disk_pack_paths(essay_ids)
    return sorted(essay_ids), sorted(pack_paths)


def ferry_manifest(members: list[tuple[str, bytes]]) -> tuple[bytes, list[str], list[str]]:
    """Ids and member hashes. The manifest does not include its own bytes."""
    essay_ids, pack_paths = _ids_from_members(members)
    records = [
        {
            "bytes": len(payload),
            "name": name,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        for name, payload in members
    ]
    body = {
        "chat_paste_ceiling": CHAT_PASTE_CEILING,
        "complete": True,
        "essay_ids": essay_ids,
        "ferry": "zip",
        "members": records,
        "pack_paths": pack_paths,
        "paste": False,
        "sliced": False,
    }
    raw = (json.dumps(body, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    return raw, essay_ids, pack_paths


def zip_matches(path: Path, members: list[tuple[str, bytes]]) -> bool:
    """True when every stored member equals the bytes that were packed."""
    try:
        with zipfile.ZipFile(path) as archive:
            if archive.namelist() != [name for name, _payload in members]:
                return False
            for name, payload in members:
                info = archive.getinfo(name)
                if info.file_size != len(payload):
                    return False
                if archive.read(name) != payload:
                    return False
    except (OSError, zipfile.BadZipFile, KeyError):
        return False
    return True
