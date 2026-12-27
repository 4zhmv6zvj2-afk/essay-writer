"""Voice-profile action handlers for the ``essay_intake`` MCP tool."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from mcp import types

from essay_writer.domain.ir import StylometricProfile
from essay_writer.domain.stylometry import (
    compute_stylometric_profile,
    esl_plain_profile,
    standard_profile,
)
from essay_writer.mcp.action_helpers import legacy_result
from essay_writer.mcp.common import (
    coerce_bool,
    make_result,
    optional_str,
    run_two_step_action,
    store_for,
)
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.workspace.voice_profile import (
    DEFAULT_SAMPLE_CEILING,
    MAX_EXCERPTS,
    MAX_SOURCE_LABELS,
    collect_voice_sample_inputs,
    load_stylometric_profile,
    save_voice_profile,
    scrub_voice_sample,
)
from essay_writer.workspace.voice_profile_text import (
    clean_excerpts,
    clean_source_labels,
    select_representative,
)

_MAX_SAMPLE_HASH_CHARS = 64


def _voice_profile_error(
    action: str,
    essay_id: str | None,
    summary: str,
    next_step: str,
) -> types.CallToolResult:
    return make_result(
        tool="essay_intake",
        action=action,
        ok=False,
        error_code="voice-profile",
        summary=summary,
        next_step=next_step,
        essay_id=essay_id,
    )


def _parse_optional_source_labels(
    action: str,
    args: Mapping[str, Any],
    essay_id: str | None,
) -> tuple[list[str] | None, types.CallToolResult | None]:
    raw_labels = args.get("source_labels")
    if raw_labels is None:
        return None, None
    try:
        return clean_source_labels(raw_labels), None
    except ValueError as exc:
        return None, _voice_profile_error(
            action,
            essay_id,
            str(exc),
            "Send source_labels as a list of short label strings, then try again.",
        )


def _clean_explicit_sample_hashes(raw_hashes: object) -> list[str]:
    if isinstance(raw_hashes, (str, bytes)) or not isinstance(raw_hashes, Sequence):
        raise ValueError("sample_hashes must be a list of strings.")
    cleaned: list[str] = []
    for item in raw_hashes:
        if not isinstance(item, str):
            raise ValueError("Each sample hash must be a string.")
        stripped = item.strip()
        if not stripped:
            continue
        if len(stripped) > _MAX_SAMPLE_HASH_CHARS:
            raise ValueError(
                f"Each sample hash must be at most {_MAX_SAMPLE_HASH_CHARS} characters."
            )
        cleaned.append(stripped)
        if len(cleaned) >= MAX_SOURCE_LABELS:
            break
    return cleaned


def _build_profile_from_explicit_dict(raw_profile: Mapping[str, Any]) -> StylometricProfile:
    raw_dict = dict(raw_profile)
    if "scrubbed_excerpts" in raw_dict and raw_dict["scrubbed_excerpts"] is not None:
        raw_excerpts = raw_dict["scrubbed_excerpts"]
        if isinstance(raw_excerpts, (str, bytes)) or not isinstance(raw_excerpts, Sequence):
            raise ValueError("scrubbed_excerpts must be a list of strings.")
        raw_dict["scrubbed_excerpts"] = clean_excerpts([str(item) for item in raw_excerpts])
    if "sample_hashes" in raw_dict and raw_dict["sample_hashes"] is not None:
        raw_dict["sample_hashes"] = _clean_explicit_sample_hashes(raw_dict["sample_hashes"])
    return StylometricProfile.from_dict(raw_dict)


def _save_explicit_profile_globally(
    profile: StylometricProfile,
    source_labels: list[str] | None,
) -> dict[str, Any]:
    if profile.mode == "esl_plain":
        return save_voice_profile(mode="preset", preset="esl_plain")
    if profile.mode == "standard":
        return save_voice_profile(mode="preset", preset="standard")
    excerpts_for_global = list(profile.scrubbed_excerpts)
    return save_voice_profile(
        mode="sample",
        excerpts=excerpts_for_global,
        ceiling=None if excerpts_for_global else list(DEFAULT_SAMPLE_CEILING),
        source_labels=source_labels,
        stylometric_profile=profile,
    )


def _collect_sample_profile(
    action: str,
    args: Mapping[str, Any],
    essay_id: str | None,
    explicit_labels: list[str] | None,
) -> tuple[StylometricProfile, list[str], list[str]] | types.CallToolResult:
    raw_sample_paths = args.get("sample_paths")
    raw_sample_text = args.get("sample_text")
    has_sample_paths = raw_sample_paths is not None
    sample_text_for_collect = (
        raw_sample_text
        if raw_sample_text is not None
        and (not isinstance(raw_sample_text, str) or bool(raw_sample_text.strip()))
        else None
    )
    collected = collect_voice_sample_inputs(raw_sample_paths, sample_text_for_collect)
    if isinstance(collected, dict):
        return legacy_result(
            "essay_intake",
            action,
            collected,
            ok_summary="Saved your writing voice baseline.",
            err_summary="Could not read the writing sample.",
            err_next_step=(
                "Choose a valid .docx, .md, or .txt writing sample or paste a paragraph "
                "of your own writing."
            ),
            essay_id=essay_id,
            error_code_fallback="voice-profile",
        )
    extracted_excerpts, file_hashes, derived_labels = collected
    scrubbed_excerpts = [
        cleaned for item in extracted_excerpts if (cleaned := scrub_voice_sample(item))
    ]
    if not scrubbed_excerpts and not has_sample_paths and isinstance(raw_sample_text, str):
        fallback_sample = scrub_voice_sample(raw_sample_text)
        if fallback_sample:
            scrubbed_excerpts = [fallback_sample]
    if not scrubbed_excerpts:
        return _voice_profile_error(
            action,
            essay_id,
            "No usable body paragraphs were found in the writing sample.",
            "Provide a past essay with at least one full paragraph of your own writing, or choose a preset.",
        )

    sample_hashes = tuple(dict.fromkeys(digest for _name, digest in file_hashes if digest))
    profile = compute_stylometric_profile(
        scrubbed_excerpts,
        mode="student_samples",
        sample_hashes=sample_hashes,
    )
    global_excerpts = select_representative(scrubbed_excerpts, MAX_EXCERPTS)
    effective_labels = explicit_labels if explicit_labels is not None else derived_labels
    return profile, global_excerpts, effective_labels


def action_voice_profile_read(
    action: str,
    args: Mapping[str, Any],
    essay_id: str | None,
    *,
    essay_voice_profile_fn: Callable[..., Mapping[str, Any]],
) -> types.CallToolResult:
    """Read global and sequence-scoped voice profiles without writing."""
    legacy_res = essay_voice_profile_fn(action="read")
    seq_profile = None
    if essay_id:
        ro_store = store_for(essay_id, args, read_only=True)
        if ro_store.exists():
            seq_profile = ro_store.load_profile()
    global_profile = load_stylometric_profile()
    active_profile = seq_profile or global_profile
    mode_label = active_profile.mode.replace("_", " ")
    data: dict[str, Any] = {
        "voice_profile": legacy_res,
        "stylometric_profile": active_profile.to_dict(),
    }
    legacy_profile = legacy_res.get("profile") if isinstance(legacy_res, Mapping) else None
    legacy_stylo = (
        legacy_profile.get("stylometric_profile") if isinstance(legacy_profile, Mapping) else None
    )
    has_legacy_excerpts = (
        isinstance(legacy_profile, Mapping) and bool(legacy_profile.get("excerpts"))
    ) or (isinstance(legacy_stylo, Mapping) and bool(legacy_stylo.get("scrubbed_excerpts")))
    if active_profile.scrubbed_excerpts or has_legacy_excerpts:
        data["untrusted"] = True
        data["untrusted_notice"] = UNTRUSTED_FENCE
    return make_result(
        tool="essay_intake",
        action=action,
        ok=True,
        summary=f"Your active writing voice profile is set to {mode_label}.",
        essay_id=essay_id,
        data=data,
    )


def action_voice_profile_save(
    action: str,
    args: Mapping[str, Any],
    essay_id: str | None,
) -> types.CallToolResult:
    """Save a voice profile from samples, explicit profile dict, or preset."""
    raw_profile = args.get("profile")
    raw_sample_paths = args.get("sample_paths")
    raw_sample_text = args.get("sample_text")
    has_sample_input = raw_sample_paths is not None or (
        raw_sample_text is not None
        and (not isinstance(raw_sample_text, str) or bool(raw_sample_text.strip()))
    )
    save_global = coerce_bool(args.get("save_global"), default=True)
    explicit_labels, labels_error = _parse_optional_source_labels(action, args, essay_id)
    if labels_error is not None:
        return labels_error

    legacy_saved: dict[str, Any] | None = None
    if isinstance(raw_profile, Mapping):
        profile = _build_profile_from_explicit_dict(raw_profile)
        if save_global:
            legacy_saved = _save_explicit_profile_globally(profile, explicit_labels)
    elif has_sample_input:
        collected = _collect_sample_profile(action, args, essay_id, explicit_labels)
        if isinstance(collected, types.CallToolResult):
            return collected
        profile, global_excerpts, effective_labels = collected
        if save_global:
            legacy_saved = save_voice_profile(
                mode="sample",
                excerpts=global_excerpts,
                source_labels=effective_labels,
                stylometric_profile=profile,
            )
    else:
        preset = optional_str(args, "preset")
        mode = optional_str(args, "mode")
        profile = (
            esl_plain_profile()
            if (preset == "esl_plain" or mode == "esl_plain")
            else standard_profile()
        )
        if save_global:
            legacy_saved = save_voice_profile(
                mode="preset",
                preset="esl_plain" if profile.mode == "esl_plain" else "standard",
            )

    if essay_id:
        store = store_for(essay_id, args)
        store.save_profile(profile, actor="student")

    data: dict[str, Any] = {
        "stylometric_profile": profile.to_dict(),
        "global_voice_profile": legacy_saved,
    }
    has_saved_excerpts = isinstance(legacy_saved, Mapping) and bool(legacy_saved.get("excerpts"))
    if raw_sample_paths is not None or profile.scrubbed_excerpts or has_saved_excerpts:
        data["untrusted"] = True
        data["untrusted_notice"] = UNTRUSTED_FENCE
    return make_result(
        tool="essay_intake",
        action=action,
        ok=True,
        summary="Saved your writing voice baseline so the draft stays natural and consistent.",
        essay_id=essay_id,
        data=data,
    )


def action_voice_profile_clear(
    action: str,
    args: Mapping[str, Any],
    essay_id: str | None,
    *,
    essay_voice_profile_fn: Callable[..., Mapping[str, Any]],
) -> types.CallToolResult:
    """Clear the global voice profile and, when completed with ``essay_id``, the sequence profile."""
    requested_step = optional_str(args, "step")
    res = run_two_step_action(
        lambda step, fp: essay_voice_profile_fn(
            action="clear",
            step=step,
            previewFingerprint=fp,
        ),
        requested_step=requested_step,
        preview_fingerprint=optional_str(args, "previewFingerprint"),
        auto_save=True,
    )
    clear_completed = (
        res.get("ok") is True
        and requested_step != "preview"
        and res.get("step") != "preview"
        and (res.get("step") == "save" or res.get("stored") is True or res.get("wrote") is True)
    )
    seq_cleared = False
    if clear_completed and essay_id:
        store = store_for(essay_id, args)
        if store.exists():
            seq_cleared = store.clear_profile(actor="student")
    result_payload: dict[str, Any] = dict(res)
    if seq_cleared and result_payload.get("cleared") is False:
        result_payload["cleared"] = True
        result_payload["wrote"] = True
        result_payload["next"] = "Cleared your saved writing voice profile."
    return legacy_result(
        "essay_intake",
        action,
        result_payload,
        ok_summary="Cleared your saved writing voice profile.",
        err_summary="Could not clear the writing voice profile.",
        err_next_step="Check your voice profile and try clearing again.",
        essay_id=essay_id,
        extra_data={"sequence_profile_cleared": seq_cleared} if essay_id else None,
    )
