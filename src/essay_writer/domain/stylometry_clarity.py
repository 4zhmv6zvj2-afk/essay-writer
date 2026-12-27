"""Pure, zero-I/O domain helpers for plain-first clarity audits and baseline refresh."""

from __future__ import annotations

from essay_writer.domain.ir import (
    GateFinding,
    SectionIR,
    SentenceUnit,
    StylometricProfile,
)
from essay_writer.domain.stylometry_cleaning import (
    clean_prose_for_metrics,
    tokenize_words,
)
from essay_writer.domain.stylometry_rules import (
    AI_DRAFTED_ORIGINS,
    DIARY_ENTRY_HEADING_RE,
    LEGACY_STANDARD_METRICS,
    MAX_AI_PARAGRAPH_WORDS,
    MAX_AI_SENTENCE_WORDS,
    METHODS_HEADING_RE,
    MIN_CLAUSE_OVERLOAD_COMMA_WORDS,
    MIN_CLAUSE_OVERLOAD_WORDS,
    MIN_DENSE_DRIFT_SENTENCES,
    MIN_DENSE_DRIFT_WORDS,
    MIN_PASSIVE_CLUSTER_LEN,
    NON_ANALYTICAL_HEADINGS,
    PASSIVE_RE,
    STANDARD_PROFILE_METRICS,
    TRUE_CLAUSE_SUBORDINATORS,
    StylometricBaselineMetrics,
)


def _profile_metrics(profile: StylometricProfile) -> StylometricBaselineMetrics:
    return StylometricBaselineMetrics(
        sentence_len_mean=profile.sentence_len_mean,
        sentence_len_std=profile.sentence_len_std,
        clause_depth_mean=profile.clause_depth_mean,
        nominalization_rate=profile.nominalization_rate,
        discourse_marker_rate=profile.discourse_marker_rate,
        passive_voice_ratio=profile.passive_voice_ratio,
        integral_citation_ratio=profile.integral_citation_ratio,
        long_word_rate=profile.long_word_rate,
    )


def refresh_legacy_standard_profile(profile: StylometricProfile) -> StylometricProfile:
    """Upgrade a persisted legacy standard baseline to the calibrated plain-first profile."""
    if profile.mode != "standard" or _profile_metrics(profile) != LEGACY_STANDARD_METRICS:
        return profile
    return StylometricProfile(
        mode=profile.mode,
        sample_hashes=profile.sample_hashes,
        sentence_len_mean=STANDARD_PROFILE_METRICS.sentence_len_mean,
        sentence_len_std=STANDARD_PROFILE_METRICS.sentence_len_std,
        clause_depth_mean=STANDARD_PROFILE_METRICS.clause_depth_mean,
        nominalization_rate=STANDARD_PROFILE_METRICS.nominalization_rate,
        discourse_marker_rate=STANDARD_PROFILE_METRICS.discourse_marker_rate,
        passive_voice_ratio=STANDARD_PROFILE_METRICS.passive_voice_ratio,
        integral_citation_ratio=STANDARD_PROFILE_METRICS.integral_citation_ratio,
        long_word_rate=STANDARD_PROFILE_METRICS.long_word_rate,
        scrubbed_excerpts=profile.scrubbed_excerpts,
    )


def _strip_parentheticals(text: str) -> str:
    if "(" not in text or ")" not in text:
        return text
    open_stack: list[int] = []
    spans: list[tuple[int, int]] = []
    for idx, ch in enumerate(text):
        if ch == "(":
            open_stack.append(idx)
        elif ch == ")" and open_stack:
            start = open_stack.pop()
            while spans and spans[-1][0] > start:
                spans.pop()
            spans.append((start, idx + 1))
    if not spans:
        return text
    parts: list[str] = []
    cursor = 0
    for start, end in spans:
        parts.append(text[cursor:start])
        parts.append(" ")
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def sentence_clarity_clause_metrics(clean_text: str) -> tuple[int, int, int, float]:
    """Return ``(true_subs, semicolons, commas, clarity_depth)`` outside parentheticals."""
    stripped = _strip_parentheticals(clean_text)
    words = tokenize_words(stripped)
    true_subs = sum(
        1 for idx, word in enumerate(words) if idx > 0 and word.lower() in TRUE_CLAUSE_SUBORDINATORS
    )
    semicolons = stripped.count(";")
    commas = stripped.count(",")
    clarity_depth = true_subs + semicolons + 0.5 * commas
    return true_subs, semicolons, commas, clarity_depth


def is_non_analytical_section(section: SectionIR) -> bool:
    """Report whether a section heading marks an introductory, closing, or diary section."""
    heading = section.heading.strip().casefold()
    if not heading:
        return False
    return any(tag in heading for tag in NON_ANALYTICAL_HEADINGS) or bool(
        DIARY_ENTRY_HEADING_RE.search(heading)
    )


def _is_methods_section(section: SectionIR) -> bool:
    heading = section.heading.strip()
    return bool(heading and METHODS_HEADING_RE.search(heading))


def _cleaned_and_words(
    unit: SentenceUnit,
    cleaned_words_by_id: dict[int, tuple[str, list[str]]],
) -> tuple[str, list[str]]:
    cached = cleaned_words_by_id.get(id(unit))
    if cached is not None:
        return cached
    clean = clean_prose_for_metrics(unit.text)
    return clean, tokenize_words(clean)


def audit_long_wall_paragraph(
    section: SectionIR,
    cleaned_words_by_id: dict[int, tuple[str, list[str]]],
    profile: StylometricProfile,
) -> list[GateFinding]:
    """Flag AI-generated paragraphs > 225 words or single AI sentences above the profile-scaled cap."""
    effective_sent_cap = max(MAX_AI_SENTENCE_WORDS, round(profile.sentence_len_mean * 1.8))
    worst_wall_words = 0
    worst_wall_unit: SentenceUnit | None = None
    worst_sent_len = 0
    worst_sent_unit: SentenceUnit | None = None

    for para in section.paragraphs:
        ai_units = [u for u in para if u.origin in AI_DRAFTED_ORIGINS]
        if not ai_units:
            continue
        para_words = 0
        for unit in ai_units:
            _, words = _cleaned_and_words(unit, cleaned_words_by_id)
            wc = len(words)
            para_words += wc
            if wc > effective_sent_cap and wc > worst_sent_len:
                worst_sent_len = wc
                worst_sent_unit = unit
        if para_words > MAX_AI_PARAGRAPH_WORDS and para_words > worst_wall_words:
            worst_wall_words = para_words
            worst_wall_unit = ai_units[0]

    if worst_wall_unit is not None:
        return [
            GateFinding(
                code="stylometry-long-wall-paragraph",
                severity="advisory",
                gate_group="stylometry",
                section_id=section.section_id,
                sentence_id=worst_wall_unit.sentence_id,
                message=(
                    f"Assistant-drafted paragraph reaches {worst_wall_words} words "
                    f"(recommended ceiling {MAX_AI_PARAGRAPH_WORDS} words)."
                ),
                excerpt=worst_wall_unit.text[:180],
                remediation="Split the dense paragraph into two focused paragraphs at a clear analytical transition.",
            )
        ]
    if worst_sent_unit is not None:
        return [
            GateFinding(
                code="stylometry-long-wall-paragraph",
                severity="advisory",
                gate_group="stylometry",
                section_id=section.section_id,
                sentence_id=worst_sent_unit.sentence_id,
                message=(
                    f"Assistant-drafted sentence reaches {worst_sent_len} words "
                    f"(recommended ceiling {effective_sent_cap} words)."
                ),
                excerpt=worst_sent_unit.text[:180],
                remediation="Split the long sentence into two direct sentences so each clause carries one clear idea.",
            )
        ]
    return []


def audit_passive_cluster(
    section: SectionIR,
    cleaned_words_by_id: dict[int, tuple[str, list[str]]],
) -> list[GateFinding]:
    """Flag >= 4 contiguous AI-generated passive sentences in one paragraph (skipped in Methods)."""
    if _is_methods_section(section):
        return []
    for para in section.paragraphs:
        run: list[SentenceUnit] = []
        for unit in para:
            if unit.origin not in AI_DRAFTED_ORIGINS:
                run = []
                continue
            clean, _ = _cleaned_and_words(unit, cleaned_words_by_id)
            if clean and PASSIVE_RE.search(clean) is not None:
                run.append(unit)
                if len(run) >= MIN_PASSIVE_CLUSTER_LEN:
                    return [
                        GateFinding(
                            code="stylometry-passive-cluster",
                            severity="advisory",
                            gate_group="stylometry",
                            section_id=section.section_id,
                            sentence_id=run[0].sentence_id,
                            message=(
                                f"{len(run)} consecutive assistant-drafted sentences rely on passive voice."
                            ),
                            excerpt=run[0].text[:180],
                            remediation="Recast some passive clauses with concrete actors and active verbs for clearer argument flow.",
                        )
                    ]
            else:
                run = []
    return []


def audit_clause_overload(
    section: SectionIR,
    cleaned_words_by_id: dict[int, tuple[str, list[str]]],
) -> list[GateFinding]:
    """Flag at most one worst-offender AI sentence with stacked subordinate clauses."""
    best_unit: SentenceUnit | None = None
    best_rank: tuple[float, int, int] = (-1.0, -1, -1)
    best_stats: tuple[int, int, int, int] = (0, 0, 0, 0)

    for para in section.paragraphs:
        for unit in para:
            if unit.origin not in AI_DRAFTED_ORIGINS:
                continue
            clean, words = _cleaned_and_words(unit, cleaned_words_by_id)
            wc = len(words)
            if wc < MIN_CLAUSE_OVERLOAD_WORDS:
                continue
            true_subs, semicolons, commas, clarity_depth = sentence_clarity_clause_metrics(clean)
            stacked_sub_or_semi = true_subs + semicolons >= 3
            stacked_commas = (
                true_subs >= 2 and commas >= 4 and wc >= MIN_CLAUSE_OVERLOAD_COMMA_WORDS
            )
            if not (stacked_sub_or_semi or stacked_commas):
                continue
            rank = (clarity_depth, true_subs + semicolons, wc)
            if rank > best_rank:
                best_rank = rank
                best_unit = unit
                best_stats = (wc, true_subs, semicolons, commas)

    if best_unit is None:
        return []
    wc, true_subs, semicolons, commas = best_stats
    return [
        GateFinding(
            code="stylometry-clause-overload",
            severity="advisory",
            gate_group="stylometry",
            section_id=section.section_id,
            sentence_id=best_unit.sentence_id,
            message=(
                f"Assistant-drafted sentence stacks nested clauses ({wc} words, "
                f"{true_subs} subordinator(s), {semicolons} semicolon(s), {commas} comma(s))."
            ),
            excerpt=best_unit.text[:180],
            remediation="Split stacked clauses into two or three clear, direct sentences so each makes one point.",
        )
    ]


def audit_dense_prose_drift(
    section: SectionIR,
    cleaned_words_by_id: dict[int, tuple[str, list[str]]],
    profile: StylometricProfile,
) -> list[GateFinding]:
    """Flag at most one analytical paragraph where AI prose stays uniformly long and clause-heavy."""
    if is_non_analytical_section(section) or _is_methods_section(section):
        return []
    len_cap = max(profile.sentence_len_mean + 8.0, 26.0)
    depth_cap = max(profile.clause_depth_mean + 1.0, 2.5)
    best_unit: SentenceUnit | None = None
    best_rank: tuple[float, float] = (-1.0, -1.0)
    best_stats: tuple[int, float, float] = (0, 0.0, 0.0)

    for para in section.paragraphs:
        ai_units = [u for u in para if u.origin in AI_DRAFTED_ORIGINS]
        if len(ai_units) < MIN_DENSE_DRIFT_SENTENCES:
            continue
        lengths: list[int] = []
        depths: list[float] = []
        first_ai: SentenceUnit | None = None
        for unit in ai_units:
            clean, words = _cleaned_and_words(unit, cleaned_words_by_id)
            if not words:
                continue
            if first_ai is None:
                first_ai = unit
            lengths.append(len(words))
            depths.append(sentence_clarity_clause_metrics(clean)[3])
        if first_ai is None or len(lengths) < MIN_DENSE_DRIFT_SENTENCES:
            continue
        total_words = sum(lengths)
        if total_words < MIN_DENSE_DRIFT_WORDS:
            continue
        mean_len = total_words / len(lengths)
        mean_depth = sum(depths) / len(depths)
        if mean_len <= len_cap or mean_depth <= depth_cap:
            continue
        rank = (mean_depth, mean_len)
        if rank > best_rank:
            best_rank = rank
            best_unit = first_ai
            best_stats = (len(lengths), mean_len, mean_depth)

    if best_unit is None:
        return []
    sent_count, mean_len, mean_depth = best_stats
    return [
        GateFinding(
            code="stylometry-dense-prose-drift",
            severity="advisory",
            gate_group="stylometry",
            section_id=section.section_id,
            sentence_id=best_unit.sentence_id,
            message=(
                f"Assistant-drafted paragraph stays uniformly dense ({sent_count} sentences, "
                f"mean {mean_len:.1f} words > {len_cap:.1f}, mean clause depth {mean_depth:.2f} > {depth_cap:.2f})."
            ),
            excerpt=best_unit.text[:180],
            remediation=(
                "Lead complex concepts with a plain-English takeaway and mix shorter direct "
                "sentences with fuller analytical ones."
            ),
        )
    ]


def audit_clarity(
    section: SectionIR,
    cleaned_words_by_id: dict[int, tuple[str, list[str]]],
    profile: StylometricProfile,
) -> list[GateFinding]:
    """Run all plain-first readability and clarity checks on one manuscript section."""
    findings: list[GateFinding] = []
    findings.extend(audit_long_wall_paragraph(section, cleaned_words_by_id, profile))
    findings.extend(audit_passive_cluster(section, cleaned_words_by_id))
    findings.extend(audit_clause_overload(section, cleaned_words_by_id))
    findings.extend(audit_dense_prose_drift(section, cleaned_words_by_id, profile))
    return findings
