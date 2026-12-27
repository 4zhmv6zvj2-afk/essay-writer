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
    resolve_ceiling_and_excerpts,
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
    clean_excerpts,
    clean_source_labels,
    is_header_line,
    is_reference_entry,
    scrub_voice_sample,
    select_representative,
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


def _voice_profile_save(
    *,
    step: str | None,
    mode: str | None,
    preset: str | None,
    sample_paths: list[str] | None,
    sample_text: str | None,
    ceiling: list[str] | None,
    source_labels: list[str] | None,
    preview_fingerprint: str | None,
) -> dict[str, Any]:
    phase = phase_refusal(step)
    if phase is not None:
        return phase
    blocked = guard_write_door(workspace_root())
    if blocked is not None:
        return blocked
    try:
        voice_profile_path()
    except (ValueError, RepoSaveRefused) as exc:
        return refuse(
            "voice-profile",
            str(exc) or "The voice profile path cannot be saved.",
            next="Check the workspace folder, then try saving the voice profile again.",
        )

    if not isinstance(mode, str) or mode.strip() not in VALID_MODES:
        return refuse(
            "voice-profile",
            "Choose either preset or sample mode for the voice profile.",
            next="Send mode as preset or sample, then show the preview again.",
        )
    clean_mode = mode.strip()

    clean_preset: str | None = None
    if clean_mode == "preset":
        if not isinstance(preset, str) or preset.strip() not in PRESETS:
            return refuse(
                "voice-profile",
                f"Choose a supported preset: {', '.join(sorted(PRESETS))}.",
                next="Choose esl_plain or standard, then show the preview again.",
            )
        clean_preset = preset.strip()
    elif preset is not None:
        if not isinstance(preset, str) or preset.strip() not in PRESETS:
            return refuse(
                "voice-profile",
                f"Choose a supported preset: {', '.join(sorted(PRESETS))}.",
                next="Choose esl_plain or standard, or omit preset for sample mode.",
            )
        clean_preset = preset.strip()

    extracted_excerpts: list[str] = []
    file_hashes: list[list[str]] = []
    derived_labels: list[str] = []
    if clean_mode == "sample":
        collected = collect_voice_sample_inputs(sample_paths, sample_text)
        if isinstance(collected, dict):
            return collected
        extracted_excerpts, file_hashes, derived_labels = collected

    try:
        cleaned_excerpts = clean_excerpts(
            select_representative(extracted_excerpts, MAX_EXCERPTS) if extracted_excerpts else []
        )
        cleaned_labels = clean_source_labels(
            source_labels if source_labels is not None else derived_labels
        )
        cleaned_ceiling, cleaned_excerpts = resolve_ceiling_and_excerpts(
            clean_mode, clean_preset, ceiling, cleaned_excerpts
        )
    except ValueError as exc:
        return refuse(
            "voice-profile",
            str(exc),
            next="Fix the voice profile inputs and show the preview again.",
        )

    if clean_mode == "preset" and not cleaned_ceiling:
        return refuse(
            "voice-profile",
            "A preset voice profile needs at least one ceiling rule.",
            next="Choose esl_plain or standard, then show the preview again.",
        )
    if clean_mode == "sample" and not cleaned_excerpts and not cleaned_ceiling:
        return refuse(
            "voice-profile",
            "No usable body paragraphs were found in the writing sample.",
            next="Provide a past essay with at least one full paragraph of your own writing, or choose a preset.",
        )

    payload: dict[str, Any] = {
        "action": "save",
        "mode": clean_mode,
        "preset": clean_preset,
        "ceiling": cleaned_ceiling,
        "excerpts": cleaned_excerpts,
        "source_labels": cleaned_labels,
    }
    fingerprint: dict[str, Any] = {
        **payload,
        "files": file_hashes,
    }
    shown: dict[str, Any] = {
        "action": "save",
        "mode": clean_mode,
        "preset": clean_preset,
        "ceiling": cleaned_ceiling,
        "excerpt_count": len(cleaned_excerpts),
        "source_labels": cleaned_labels,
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
        return speak(
            {
                "ok": True,
                "action": "save",
                "step": PREVIEW,
                "wrote": False,
                "stored": False,
                "mode": clean_mode,
                "preset": clean_preset,
                "ceiling": cleaned_ceiling,
                "excerpts": cleaned_excerpts,
                "excerpt_count": len(cleaned_excerpts),
                "source_labels": cleaned_labels,
                "digest": draft_digest,
                "previewFingerprint": preview_fp,
                "next": "Review this voice profile preview and confirm to save it for future drafts.",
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
        record = save_voice_profile(
            mode=clean_mode,
            preset=clean_preset,
            ceiling=cleaned_ceiling,
            excerpts=cleaned_excerpts,
            source_labels=cleaned_labels,
        )
    except (ValueError, RepoSaveRefused, OSError) as exc:
        return refuse(
            "voice-profile",
            str(exc) or "Could not save the voice profile.",
            next="Check the workspace folder permissions, then try saving again.",
        )
    consume_draft(_VOICE_LEDGER_ID, VOICE_PROFILE_TOOL, payload, root=root)
    return speak(
        {
            "ok": True,
            "action": "save",
            "step": SAVE,
            "wrote": True,
            "stored": True,
            "configured": True,
            "profile": record,
            "digest": str(ready["digest"]),
            "previewFingerprint": str(ready["previewFingerprint"]),
            "next": "Saved your voice profile. Future drafts and edits will stay within this level.",
        }
    )


def essay_voice_profile(
    action: str = "read",
    step: str | None = None,
    mode: str | None = None,
    preset: str | None = None,
    sample_paths: list[str] | None = None,
    sample_text: str | None = None,
    ceiling: list[str] | None = None,
    source_labels: list[str] | None = None,
    previewFingerprint: str | None = None,
) -> dict[str, Any]:
    """Read, save (Confirm two-step), or clear (Confirm two-step) the student voice profile."""
    if not isinstance(action, str) or action.strip() not in {"read", "save", "clear"}:
        return refuse(
            "voice-profile",
            "Choose read, save, or clear for the voice profile.",
            next="Send action as read, save, or clear, then try again.",
        )
    clean_action = action.strip()
    if clean_action == "read":
        return _voice_profile_read()
    if clean_action == "clear":
        return _voice_profile_clear(step, previewFingerprint)
    return _voice_profile_save(
        step=step,
        mode=mode,
        preset=preset,
        sample_paths=sample_paths,
        sample_text=sample_text,
        ceiling=ceiling,
        source_labels=source_labels,
        preview_fingerprint=previewFingerprint,
    )
