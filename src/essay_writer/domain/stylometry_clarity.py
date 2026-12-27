"""Pure domain helpers for plain-first stylometric baseline refresh."""

from __future__ import annotations

from essay_writer.domain.ir import StylometricProfile
from essay_writer.domain.stylometry_rules import (
    LEGACY_STANDARD_METRICS,
    STANDARD_PROFILE_METRICS,
)


def _profile_metrics(profile: StylometricProfile) -> tuple[float, ...]:
    return (
        profile.sentence_len_mean,
        profile.sentence_len_std,
        profile.clause_depth_mean,
        profile.nominalization_rate,
        profile.discourse_marker_rate,
        profile.passive_voice_ratio,
        profile.integral_citation_ratio,
        profile.long_word_rate,
    )


def refresh_legacy_standard_profile(profile: StylometricProfile) -> StylometricProfile:
    """Upgrade a persisted legacy standard baseline to the calibrated plain-first profile."""
    if profile.mode != "standard" or _profile_metrics(profile) != LEGACY_STANDARD_METRICS:
        return profile
    return StylometricProfile(
        mode=profile.mode,
        sample_hashes=profile.sample_hashes,
        sentence_len_mean=STANDARD_PROFILE_METRICS[0],
        sentence_len_std=STANDARD_PROFILE_METRICS[1],
        clause_depth_mean=STANDARD_PROFILE_METRICS[2],
        nominalization_rate=STANDARD_PROFILE_METRICS[3],
        discourse_marker_rate=STANDARD_PROFILE_METRICS[4],
        passive_voice_ratio=STANDARD_PROFILE_METRICS[5],
        integral_citation_ratio=STANDARD_PROFILE_METRICS[6],
        long_word_rate=STANDARD_PROFILE_METRICS[7],
        scrubbed_excerpts=profile.scrubbed_excerpts,
    )
