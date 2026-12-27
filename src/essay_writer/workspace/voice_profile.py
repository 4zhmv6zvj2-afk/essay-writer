"""Standalone per-student voice-profile store and confirm-gated action handlers."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from essay_writer.install.mac_handoff import mac_deliverables_dir
from essay_writer.student_voice import speak
from essay_writer.workspace.confirm import (
    PREVIEW,
    SAVE,
    card_digest,
    confirm_ready,
    consume_draft,
    guard_write_door,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.durable import RepoSaveRefused
from essay_writer.workspace.paths import documents_root, workspace_root
from essay_writer.workspace.voice_profile_presets import (
    DEFAULT_SAMPLE_CEILING,
    MAX_PROFILE_BYTES,
    PRESETS,
    VALID_MODES,
    VOICE_PROFILE_NAME,
    VOICE_PROFILE_VERSION,
    VoicePreset,
    clear_voice_profile,
    load_saved_stylometric_profile,
    load_stylometric_profile,
    load_voice_profile,
    read_bounded_bytes_no_symlink,
    save_voice_profile,
    voice_profile_path,
)
from essay_writer.workspace.voice_profile_samples import (
    collect_sample_inputs,
    extract_sample_excerpts,
    sample_allowed_roots,
    validate_sample_path_raw,
)
from essay_writer.workspace.voice_profile_text import (
    BARE_WORD_COUNT_RE,
    EMAIL_RE,
    INLINE_STUDENT_ID_RE,
    MAX_CEILING_RULE_CHARS,
    MAX_CEILING_RULES,
    MAX_EXCERPT_CHARS,
    MAX_EXCERPT_WORDS,
    MAX_EXCERPTS,
    MAX_SOURCE_LABEL_CHARS,
    MAX_SOURCE_LABELS,
    MAX_TEXT_SAMPLE_BYTES,
    REF_SECTION_RE,
    is_header_line,
    is_reference_entry,
    scrub_voice_sample,
    strip_inline_sensitive_tokens,
)

VOICE_PROFILE_TOOL = "essay_voice_profile"
_VOICE_LEDGER_ID = "voice-profile"

_BARE_WORD_COUNT_RE = BARE_WORD_COUNT_RE
_EMAIL_RE = EMAIL_RE
_INLINE_STUDENT_ID_RE = INLINE_STUDENT_ID_RE
_REF_SECTION_RE = REF_SECTION_RE
_is_header_line = is_header_line
_is_reference_entry = is_reference_entry
_strip_inline_sensitive_tokens = strip_inline_sensitive_tokens

__all__ = [
    "DEFAULT_SAMPLE_CEILING",
    "MAX_CEILING_RULES",
    "MAX_CEILING_RULE_CHARS",
    "MAX_EXCERPTS",
    "MAX_EXCERPT_CHARS",
    "MAX_EXCERPT_WORDS",
    "MAX_PROFILE_BYTES",
    "MAX_SOURCE_LABELS",
    "MAX_SOURCE_LABEL_CHARS",
    "MAX_TEXT_SAMPLE_BYTES",
    "PRESETS",
    "VALID_MODES",
    "VOICE_PROFILE_NAME",
    "VOICE_PROFILE_TOOL",
    "VOICE_PROFILE_VERSION",
    "VoicePreset",
    "clear_voice_profile",
    "collect_voice_sample_inputs",
    "essay_voice_profile",
    "extract_sample_excerpts",
    "load_saved_stylometric_profile",
    "load_stylometric_profile",
    "load_voice_profile",
    "save_voice_profile",
    "scrub_voice_sample",
    "voice_profile_path",
]


def _sample_allowed_roots() -> list[tuple[Path, Path]]:
    return sample_allowed_roots(
        workspace_root_fn=workspace_root,
        documents_root_fn=documents_root,
        mac_deliverables_dir_fn=mac_deliverables_dir,
    )


def _vp_refuse(message: str, next_step: str) -> dict[str, Any]:
    return refuse("voice-profile", message, next=next_step)


def _validate_sample_path(raw: object) -> tuple[Path | None, dict[str, Any] | None]:
    validated, err = validate_sample_path_raw(
        raw,
        workspace_root_fn=workspace_root,
        allowed_roots_fn=_sample_allowed_roots,
    )
    if err is not None:
        return None, _vp_refuse(err[0], err[1])
    return validated, None


def collect_voice_sample_inputs(
    sample_paths: Any, sample_text: Any = None
) -> tuple[list[str], list[list[str]], list[str]] | dict[str, Any]:
    return collect_sample_inputs(
        sample_paths, sample_text, validate_path_fn=_validate_sample_path, refuse_fn=_vp_refuse
    )


def _voice_profile_read() -> dict[str, Any]:
    try:
        profile = load_voice_profile()
    except (ValueError, RepoSaveRefused) as exc:
        return _vp_refuse(
            str(exc) or "Could not read the saved voice profile.",
            "Check the workspace folder, then try reading the voice profile again.",
        )
    return {
        "ok": True,
        "configured": profile is not None,
        "profile": profile,
        "presets": sorted(PRESETS),
    }


def _voice_profile_clear(step: str | None, preview_fingerprint: str | None) -> dict[str, Any]:
    phase = phase_refusal(step)
    if phase is not None:
        return phase
    blocked = guard_write_door(workspace_root())
    if blocked is not None:
        return blocked
    try:
        target = voice_profile_path()
        existing = load_voice_profile()
    except (ValueError, RepoSaveRefused) as exc:
        return refuse(
            "voice-profile",
            str(exc) or "The voice profile location cannot be modified.",
            next="Check the workspace folder, then try clearing the voice profile again.",
        )
    exists = target.is_file()
    existing_sha = ""
    if exists:
        try:
            existing_bytes = read_bounded_bytes_no_symlink(target, MAX_PROFILE_BYTES)
            existing_sha = hashlib.sha256(existing_bytes).hexdigest() if existing_bytes else ""
        except (OSError, ValueError):
            existing_sha = ""
    payload: dict[str, Any] = {"action": "clear"}
    fingerprint: dict[str, Any] = {"action": "clear", "exists": exists, "sha256": existing_sha}
    shown: dict[str, Any] = {
        "action": "clear",
        "exists": exists,
        "configured": existing is not None,
    }
    root = workspace_root()
    if step == PREVIEW:
        draft_digest = save_draft(
            _VOICE_LEDGER_ID,
            VOICE_PROFILE_TOOL,
            payload,
            fingerprint,
            root=root,
            shown=shown,
        )
        preview_fp = card_digest(payload, shown)
        next_line = (
            "Your saved voice profile is ready to clear. Confirm to remove it."
            if exists
            else "No saved voice profile is on disk. Confirm to finish."
        )
        return speak(
            {
                "ok": True,
                "action": "clear",
                "step": PREVIEW,
                "wrote": False,
                "stored": False,
                "exists": exists,
                "configured": existing is not None,
                "digest": draft_digest,
                "previewFingerprint": preview_fp,
                "next": next_line,
            }
        )

    ready = confirm_ready(
        _VOICE_LEDGER_ID,
        VOICE_PROFILE_TOOL,
        payload,
        fingerprint,
        root=root,
        card_digest=preview_fingerprint,
        require_card=True,
        card_shown=False,
    )
    if ready.get("ok") is False:
        return ready
    try:
        cleared = clear_voice_profile()
    except (ValueError, RepoSaveRefused, OSError) as exc:
        return refuse(
            "voice-profile",
            str(exc) or "Could not clear the saved voice profile.",
            next="Check the workspace folder permissions, then try clearing again.",
        )
    consume_draft(_VOICE_LEDGER_ID, VOICE_PROFILE_TOOL, payload, root=root)
    return speak(
        {
            "ok": True,
            "action": "clear",
            "step": SAVE,
            "wrote": cleared,
            "stored": True,
            "cleared": cleared,
            "configured": False,
            "digest": str(ready["digest"]),
            "previewFingerprint": str(ready["previewFingerprint"]),
            "next": (
                "Cleared your saved voice profile. You can set a new one any time."
                if cleared
                else "No saved voice profile was on disk."
            ),
        }
    )


def essay_voice_profile(
    action: str = "read",
    step: str | None = None,
    previewFingerprint: str | None = None,
) -> dict[str, Any]:
    """Read or clear (Confirm two-step) the student voice profile."""
    if not isinstance(action, str) or action.strip() not in {"read", "clear"}:
        return refuse(
            "voice-profile",
            "Choose read or clear for the voice profile.",
            next="Send action as read or clear, then try again.",
        )
    clean_action = action.strip()
    if clean_action == "read":
        return _voice_profile_read()
    return _voice_profile_clear(step, previewFingerprint)
