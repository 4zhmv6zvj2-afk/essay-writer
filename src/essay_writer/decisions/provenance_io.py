"""Low-level file-guard and serialization helpers for Decision AI provenance storage."""

from __future__ import annotations

import json
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from decision_model.types import ALLOWED_DIAG_PROVIDERS
from essay_writer.decisions import cache_io
from essay_writer.workspace.paths import ARCHIVED_NAME, is_link


def target_is_archived(target_dir: Path, essay_id: str | None) -> bool:
    """Return True when the target directory or essay ID is archived (fail closed on OSError)."""
    if essay_id is not None:
        return cache_io.is_archived_dir(target_dir, essay_id)
    marker = target_dir / ARCHIVED_NAME
    try:
        return is_link(marker) or marker.exists()
    except OSError:
        return True


def is_regular_or_missing(path: Path) -> bool:
    """Return True only when ``path`` is a regular file or does not exist (never a symlink)."""
    if is_link(path):
        return False
    try:
        st = path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode)


def fit_provenance_payload(
    *,
    schema_version: int,
    max_bytes: int,
    clean_runs: list[dict[str, Any]],
    clean_verdicts: dict[str, Any] | None,
    clean_claim_checks: dict[str, Any] | None,
    allow_empty: bool = False,
) -> str | None:
    """Serialize provenance state and drop oldest runs/optional slots until under ``max_bytes``."""

    def _encode() -> str:
        doc: dict[str, Any] = {
            "schema_version": schema_version,
            "provenance_runs": clean_runs,
        }
        if clean_verdicts is not None:
            doc["draft_source_verdicts"] = clean_verdicts
        if clean_claim_checks is not None:
            doc["draft_claim_checks"] = clean_claim_checks
        return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"

    while clean_runs or clean_verdicts is not None or clean_claim_checks is not None:
        payload_text = _encode()
        if len(payload_text.encode("utf-8")) <= max_bytes:
            return payload_text
        if clean_runs:
            clean_runs.pop(0)
        elif clean_verdicts is not None:
            clean_verdicts = None
        else:
            clean_claim_checks = None
    return _encode() if allow_empty else None


def build_fallback_hops(
    tracker_snapshot: Mapping[str, Any],
    *,
    canonical_provider: Any,
    sanitize_hop: Any,
) -> list[dict[str, Any]]:
    """Build allowlisted, float-free fallback hop records from a tracker snapshot."""
    raw_failures, raw_successes = (
        tracker_snapshot.get("failures"),
        tracker_snapshot.get("success_providers"),
    )
    fell_back_to_local = tracker_snapshot.get("fell_back_to_local") is True
    if not isinstance(raw_failures, list) or not raw_failures:
        return []
    success_providers = (
        [p for p in raw_successes if isinstance(p, str) and p in ALLOWED_DIAG_PROVIDERS]
        if isinstance(raw_successes, list)
        else []
    )
    hops: list[dict[str, Any]] = []
    for item in raw_failures:
        if not isinstance(item, Mapping):
            continue
        failed_p, outcome = item.get("provider"), item.get("outcome")
        if not isinstance(failed_p, str) or failed_p not in ALLOWED_DIAG_PROVIDERS:
            continue
        canon_failed = canonical_provider(failed_p)
        backup_used = next((p for p in success_providers if p != failed_p), None)
        canon_backup = canonical_provider(backup_used) if backup_used else None
        if canon_failed is None or (backup_used is not None and canon_backup is None):
            continue
        canon_backup = None if canon_backup == canon_failed else canon_backup
        hop = sanitize_hop(
            {
                "failed_provider": canon_failed,
                "outcome": outcome,
                "backup_used": canon_backup,
                "fallback_to_local": fell_back_to_local,
            }
        )
        if hop is not None:
            hops.append(hop)
    return hops
