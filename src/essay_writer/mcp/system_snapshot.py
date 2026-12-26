"""Redacted sequence snapshot discovery and serialization for support bundles."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from essay_writer.diagnostics import redaction
from essay_writer.domain.ir import SCHEMA_VERSION
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.paths import SETUP_DIRNAME, workspace_root

SENSITIVE_KEY_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "api_key",
        "apikey",
        "authorization",
        "bearer",
        "cookie",
        "email",
        "mailto",
        "password",
        "secret",
        "token",
    }
)


def scrub_json_value(value: Any) -> Any:
    """Recursively redact secrets, emails, tokens, and local home/volume paths."""
    stored_pattern = redaction.compile_stored_secret_pattern()

    def _walk(node: Any) -> Any:
        if isinstance(node, str):
            return redaction.scrub_with_pattern(node, stored_pattern, preserve_paths=False)
        if isinstance(node, Mapping):
            cleaned: dict[str, Any] = {}
            for k, v in node.items():
                key_str = str(k)
                lowered = key_str.casefold()
                if any(tok in lowered for tok in SENSITIVE_KEY_TOKENS):
                    cleaned[key_str] = redaction.REDACTED
                else:
                    cleaned[key_str] = _walk(v)
            return cleaned
        if isinstance(node, list | tuple):
            return [_walk(item) for item in node]
        return node

    return _walk(value)


def discover_sequence_dbs() -> list[tuple[str, Path]]:
    """Find non-symlink sequence.db files under Essay-writer/ for automatic support bundles."""
    essay_root = workspace_root() / SETUP_DIRNAME
    if essay_root.is_symlink() or not essay_root.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for db_file in sorted(essay_root.rglob(SEQUENCE_DB_NAME)):
        if db_file.is_symlink() or not db_file.is_file():
            continue
        cur = db_file.parent
        symlinked = False
        while cur != essay_root and cur.parent != cur:
            if cur.is_symlink():
                symlinked = True
                break
            cur = cur.parent
        if symlinked:
            continue
        rel = db_file.relative_to(essay_root).parts
        if len(rel) >= 4 and rel[1] == "versions" and rel[2].isdigit():
            seq_id = f"{rel[0]}-{rel[2]}"
        elif len(rel) >= 2:
            seq_id = rel[0]
        else:
            seq_id = "sequence"
        found.append((seq_id, db_file))
    return found


def build_scrubbed_sequence_snapshot(
    essay_id: str | None,
    db_path: Path | None = None,
) -> bytes:
    """Build a redaction-scrubbed sequence-snapshot.json payload for support bundles."""
    if essay_id:
        store = SequenceStore.open_readonly(essay_id, db_path=db_path)
        raw_snap = store.export_debug_snapshot()
        scrubbed = scrub_json_value(raw_snap)
    else:
        discovered = discover_sequence_dbs()
        if len(discovered) == 1:
            seq_id, path = discovered[0]
            raw_snap = SequenceStore.open_readonly(seq_id, db_path=path).export_debug_snapshot()
            scrubbed = scrub_json_value(raw_snap)
        else:
            snapshots = [
                scrub_json_value(
                    SequenceStore.open_readonly(seq_id, db_path=path).export_debug_snapshot()
                )
                for seq_id, path in discovered
            ]
            scrubbed = {
                "schema_version": SCHEMA_VERSION,
                "exists": bool(snapshots),
                "sequences": snapshots,
            }
    encoded = (json.dumps(scrubbed, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )
    return redaction.redact_bytes(encoded)
