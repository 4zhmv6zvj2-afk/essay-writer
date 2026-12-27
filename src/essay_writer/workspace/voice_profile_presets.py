"""Voice-profile presets, validation, stylometric resolution, and atomic persistence."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypedDict

from essay_writer.domain.ir import StylometricProfile
from essay_writer.domain.stylometry import (
    compute_stylometric_profile,
    esl_plain_profile,
    standard_profile,
)
from essay_writer.workspace.durable import (
    RepoSaveRefused,
    is_link,
    refuse_repo_write,
    replace_text,
)
from essay_writer.workspace.paths import workspace_root
from essay_writer.workspace.voice_profile_text import (
    clean_ceiling_rules,
    clean_excerpts,
    clean_source_labels,
)
from essay_writer.workspace.zip_guard import ZipGuardError, read_file_bytes_bounded

VOICE_PROFILE_NAME = "voice-profile.json"
VOICE_PROFILE_VERSION = 1
VALID_MODES = frozenset({"preset", "sample"})
MAX_PROFILE_BYTES = 256 * 1024


class VoicePreset(TypedDict):
    id: str
    label: str
    summary: str
    ceiling: tuple[str, ...]


PRESETS: dict[str, VoicePreset] = {
    "esl_plain": {
        "id": "esl_plain",
        "label": "Plain & direct (ESL-friendly)",
        "summary": (
            "Everyday academic vocabulary, 1-2 clause linear sentences, simple everyday "
            "connectors, and grammatically clean English with zero planted errors."
        ),
        "ceiling": (
            "Use everyday academic vocabulary; prefer plain words over rare or ornate synonyms.",
            "Keep sentences linear with 1-2 clauses and clear subject-verb order.",
            "Use simple everyday connectors such as 'however', 'because', 'therefore', 'for example', and 'in addition'.",
            "Write grammatically clean, natural English with zero planted errors or broken phrasing.",
            "Explain claims directly instead of stacking abstract nouns or dense passive constructions.",
            "Keep the tone calm and factual without rhetorical hype or decorative metaphors.",
        ),
    },
    "standard": {
        "id": "standard",
        "label": "Standard academic",
        "summary": (
            "Plain-first, accessible university prose: open complex ideas with a clear takeaway "
            "before technical detail, use concrete actors and direct verbs, and vary sentence "
            "rhythm naturally without ornamental inflation."
        ),
        "ceiling": (
            "Write clear, direct university prose without ornamental inflation or thesaurus-heavy phrasing.",
            "Lead sections and complex concepts with a plain-English takeaway before formal theory, methods, or technical detail.",
            "Use concrete actors as subjects and direct verbs for actions instead of stacked abstract nouns.",
            "Vary sentence length naturally between crisp short lines and fuller analytical ones so every claim reads cleanly on a first pass.",
            "Briefly gloss specialist terms or acronyms on first use, and keep transitions plain and logical.",
            "Write grammatically clean, natural English with zero planted errors, stiff cliches, or dramatic rhetoric.",
        ),
    },
}

DEFAULT_SAMPLE_CEILING: tuple[str, ...] = (
    "Match the vocabulary level and sentence complexity shown in the student style samples.",
    "Keep sentences clear and direct without ornamental inflation or thesaurus-heavy phrasing.",
    "Write grammatically clean, natural English with zero planted errors or artificial mistakes.",
    "Treat the student style samples strictly as style reference, never as evidence or citable sources.",
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def voice_profile_path() -> Path:
    """Return ``<app_root>/voice-profile.json``, refusing symlinks and repo-checkout writes."""
    path = workspace_root() / VOICE_PROFILE_NAME
    if is_link(path):
        raise ValueError("Voice profile path must not be a symlink.")
    refuse_repo_write(path)
    return path


def read_bounded_bytes_no_symlink(path: Path, max_bytes: int) -> bytes | None:
    """Read raw bytes without following symlinks and within a strict byte ceiling."""
    try:
        return read_file_bytes_bounded(path, max_bytes=max_bytes, check_symlink_ancestors=False)
    except ZipGuardError as exc:
        if exc.code == "symlink":
            raise ValueError("Path must not be a symlink.") from exc
        return None
    except OSError:
        return None


def _read_bounded_utf8_no_symlink(path: Path, max_bytes: int) -> str | None:
    """Read UTF-8 text without following symlinks and within a strict byte ceiling."""
    raw = read_bounded_bytes_no_symlink(path, max_bytes)
    if raw is None:
        return None
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def _build_stylometric_profile(
    mode: str,
    preset: str | None,
    excerpts: Sequence[str],
    *,
    sample_hashes: Sequence[str] = (),
) -> StylometricProfile:
    if mode == "sample" and excerpts:
        return compute_stylometric_profile(
            excerpts,
            mode="student_samples",
            sample_hashes=sample_hashes,
        )
    if preset == "esl_plain":
        return esl_plain_profile()
    return standard_profile()


def _resolve_loaded_stylometric_profile(
    raw_stylo: object,
    mode: str,
    preset: str | None,
    excerpts: Sequence[str],
) -> StylometricProfile:
    if mode == "preset":
        return _build_stylometric_profile("preset", preset, ())
    if isinstance(raw_stylo, Mapping):
        try:
            return StylometricProfile.from_dict(raw_stylo)
        except (TypeError, ValueError):
            pass
    return _build_stylometric_profile(mode, preset, excerpts)


def _validate_loaded_profile(data: object) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    mode = data.get("mode")
    if not isinstance(mode, str) or mode not in VALID_MODES:
        return None

    preset = data.get("preset")
    if mode == "preset":
        if not isinstance(preset, str) or preset not in PRESETS:
            return None
    elif preset is not None and (not isinstance(preset, str) or preset not in PRESETS):
        return None

    raw_ceiling = data.get("ceiling")
    if not isinstance(raw_ceiling, list) or not all(isinstance(x, str) for x in raw_ceiling):
        return None
    raw_excerpts = data.get("excerpts")
    if not isinstance(raw_excerpts, list) or not all(isinstance(x, str) for x in raw_excerpts):
        return None
    raw_labels = data.get("source_labels", [])
    if not isinstance(raw_labels, list) or not all(isinstance(x, str) for x in raw_labels):
        return None

    updated_at = data.get("updated_at")
    if not isinstance(updated_at, str) or not updated_at.strip():
        return None

    try:
        ceiling = clean_ceiling_rules(raw_ceiling)
        excerpts = clean_excerpts(raw_excerpts)
        source_labels = clean_source_labels(raw_labels)
    except ValueError:
        return None

    if mode == "preset":
        if not ceiling or not isinstance(preset, str):
            return None
        ceiling = list(PRESETS[preset]["ceiling"])
        excerpts = []
    if mode == "sample" and not ceiling and not excerpts:
        return None

    version = data.get("version", VOICE_PROFILE_VERSION)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        return None

    stylometric_dict = _resolve_loaded_stylometric_profile(
        data.get("stylometric_profile"), mode, preset, excerpts
    ).to_dict()

    return {
        "version": version,
        "mode": mode,
        "preset": preset,
        "ceiling": ceiling,
        "excerpts": excerpts,
        "source_labels": source_labels,
        "updated_at": updated_at.strip(),
        "stylometric_profile": stylometric_dict,
    }


def load_stylometric_profile(
    profile: Mapping[str, Any] | None = None,
) -> StylometricProfile:
    """Return a typed StylometricProfile from a voice profile dict or disk, falling back cleanly."""
    loaded: Mapping[str, Any] | None = profile
    if loaded is None:
        try:
            loaded = load_voice_profile()
        except (ValueError, RepoSaveRefused):
            loaded = None
    if loaded is None:
        return standard_profile()
    raw_mode = loaded.get("mode")
    mode = str(raw_mode or "preset")
    preset_raw = loaded.get("preset")
    preset = preset_raw if isinstance(preset_raw, str) else None
    raw_excerpts = loaded.get("excerpts")
    excerpts = (
        [e for e in raw_excerpts if isinstance(e, str) and e.strip()]
        if isinstance(raw_excerpts, Sequence) and not isinstance(raw_excerpts, (str, bytes))
        else []
    )
    return _resolve_loaded_stylometric_profile(
        loaded.get("stylometric_profile"), mode, preset, excerpts
    )


def load_saved_stylometric_profile() -> StylometricProfile | None:
    """Return the saved StylometricProfile from disk, or None when no voice profile is stored."""
    try:
        loaded = load_voice_profile()
    except (ValueError, RepoSaveRefused):
        return None
    return None if loaded is None else load_stylometric_profile(loaded)


def load_voice_profile() -> dict[str, Any] | None:
    """Load and validate ``<app_root>/voice-profile.json``.

    Refuses symlinks and repo-checkout roots. Returns ``None`` when the file is
    missing, unreadable, invalid JSON, or fails structural validation.
    """
    path = voice_profile_path()
    if not path.exists() or not path.is_file():
        return None
    raw = _read_bounded_utf8_no_symlink(path, MAX_PROFILE_BYTES)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return _validate_loaded_profile(data)


def resolve_ceiling_and_excerpts(
    clean_mode: str,
    clean_preset: str | None,
    ceiling: Sequence[str] | None,
    cleaned_excerpts: list[str],
) -> tuple[list[str], list[str]]:
    if clean_mode == "preset" and clean_preset is not None:
        return list(PRESETS[clean_preset]["ceiling"]), []
    if ceiling is None:
        if clean_preset is not None:
            return list(PRESETS[clean_preset]["ceiling"]), cleaned_excerpts
        if cleaned_excerpts:
            return list(DEFAULT_SAMPLE_CEILING), cleaned_excerpts
        return [], cleaned_excerpts
    return clean_ceiling_rules(ceiling), cleaned_excerpts


def save_voice_profile(
    *,
    mode: str,
    preset: str | None = None,
    ceiling: list[str] | None = None,
    excerpts: list[str] | None = None,
    source_labels: list[str] | None = None,
    stylometric_profile: StylometricProfile | None = None,
) -> dict[str, Any]:
    """Validate, scrub, bound, and atomically save ``<app_root>/voice-profile.json``."""
    if stylometric_profile is not None and not isinstance(stylometric_profile, StylometricProfile):
        raise TypeError(
            "stylometric_profile must be StylometricProfile or None, "
            f"got {type(stylometric_profile).__name__}."
        )
    if not isinstance(mode, str) or mode.strip() not in VALID_MODES:
        raise ValueError(
            f"Unsupported voice profile mode: {mode!r}. Expected 'preset' or 'sample'."
        )
    clean_mode = mode.strip()

    clean_preset: str | None = None
    if clean_mode == "preset" or preset is not None:
        if not isinstance(preset, str) or preset.strip() not in PRESETS:
            raise ValueError(
                f"Unsupported voice profile preset: {preset!r}. "
                f"Expected one of: {', '.join(sorted(PRESETS))}."
            )
        clean_preset = preset.strip()

    cleaned_excerpts = clean_excerpts(excerpts)
    cleaned_labels = clean_source_labels(source_labels)
    cleaned_ceiling, cleaned_excerpts = resolve_ceiling_and_excerpts(
        clean_mode, clean_preset, ceiling, cleaned_excerpts
    )

    if clean_mode == "preset" and not cleaned_ceiling:
        raise ValueError("Preset voice profile requires at least one ceiling rule.")
    if clean_mode == "sample" and not cleaned_excerpts and not cleaned_ceiling:
        raise ValueError("Sample voice profile requires at least one excerpt or ceiling rule.")

    if clean_mode == "sample" and stylometric_profile is not None:
        stylometric = stylometric_profile
    else:
        stylometric = _build_stylometric_profile(clean_mode, clean_preset, cleaned_excerpts)

    record: dict[str, Any] = {
        "version": VOICE_PROFILE_VERSION,
        "mode": clean_mode,
        "preset": clean_preset,
        "ceiling": cleaned_ceiling,
        "excerpts": cleaned_excerpts,
        "source_labels": cleaned_labels,
        "updated_at": _utc_now_iso(),
        "stylometric_profile": stylometric.to_dict(),
    }

    target = voice_profile_path()
    payload = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
    if len(payload.encode("utf-8")) > MAX_PROFILE_BYTES:
        raise ValueError("Voice profile exceeds the size limit.")
    replace_text(target, payload, mkdir=True)
    return record


def clear_voice_profile() -> bool:
    """Delete ``<app_root>/voice-profile.json`` if present and not a symlink."""
    path = voice_profile_path()
    if not path.exists():
        return False
    if not path.is_file():
        raise ValueError("Voice profile path is not a regular file.")
    path.unlink()
    return True
