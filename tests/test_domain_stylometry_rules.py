"""Direct unit tests for essay_writer.domain.stylometry_rules."""

from __future__ import annotations

import re

from essay_writer.domain import stylometry, stylometry_clarity
from essay_writer.domain import stylometry_rules as rules


def test_reexport_identity_on_stylometry() -> None:
    expected_aliases = {
        "_AI_DRAFTED_ORIGINS": "AI_DRAFTED_ORIGINS",
        "_CONCLUSION_HEADING_RE": "CONCLUSION_HEADING_RE",
        "_DISCOURSE_MARKERS": "DISCOURSE_MARKERS",
        "_EM_DASH_RE": "EM_DASH_RE",
        "_FORMULAIC_OPENERS": "FORMULAIC_OPENERS",
        "_GENERIC_FILLER_PATTERNS": "GENERIC_FILLER_PATTERNS",
        "_INTEGRAL_YEAR_CITE_RE": "INTEGRAL_YEAR_CITE_RE",
        "_META_SIGNPOST_RE": "META_SIGNPOST_RE",
        "_MILD_DISCOURSE_TRANSITIONS": "MILD_DISCOURSE_TRANSITIONS",
        "_MIN_WORDY_CONSTRUCTIONS_PER_SECTION": "MIN_WORDY_CONSTRUCTIONS_PER_SECTION",
        "_NARRATIVE_CITE_COUNT_RE": "NARRATIVE_CITE_COUNT_RE",
        "_NOT_X_BUT_Y_RE": "NOT_X_BUT_Y_RE",
        "_PAREN_YEAR_CITE_RE": "PAREN_YEAR_CITE_RE",
        "_PASSIVE_RE": "PASSIVE_RE",
        "_POLISH_PRIORITY": "POLISH_PRIORITY",
        "_RLHF_CRUTCH_ANY_RE": "RLHF_CRUTCH_ANY_RE",
        "_RLHF_CRUTCH_RULES": "RLHF_CRUTCH_RULES",
        "_STOPWORDS": "STOPWORDS",
        "_SUBORDINATORS": "SUBORDINATORS",
        "_WORDY_CONSTRUCTION_RE": "WORDY_CONSTRUCTION_RE",
    }
    for priv_name, pub_name in expected_aliases.items():
        assert getattr(stylometry, priv_name) is getattr(rules, pub_name)
    assert not hasattr(stylometry, "_RLHF_CRUTCH_PATTERNS")

    moved_to_clarity = {
        "_DIARY_ENTRY_HEADING_RE": "DIARY_ENTRY_HEADING_RE",
        "_MAX_AI_PARAGRAPH_WORDS": "MAX_AI_PARAGRAPH_WORDS",
        "_MAX_AI_SENTENCE_WORDS": "MAX_AI_SENTENCE_WORDS",
        "_METHODS_HEADING_RE": "METHODS_HEADING_RE",
        "_MIN_PASSIVE_CLUSTER_LEN": "MIN_PASSIVE_CLUSTER_LEN",
        "_NON_ANALYTICAL_HEADINGS": "NON_ANALYTICAL_HEADINGS",
    }
    for priv_name, pub_name in moved_to_clarity.items():
        assert not hasattr(stylometry, priv_name)
        assert getattr(stylometry_clarity, pub_name) is getattr(rules, pub_name)


def test_baseline_metrics_named_tuple_contract() -> None:
    expected_fields = (
        "sentence_len_mean",
        "sentence_len_std",
        "clause_depth_mean",
        "nominalization_rate",
        "discourse_marker_rate",
        "passive_voice_ratio",
        "integral_citation_ratio",
        "long_word_rate",
    )
    assert rules.StylometricBaselineMetrics._fields == expected_fields
    assert isinstance(rules.STANDARD_PROFILE_METRICS, rules.StylometricBaselineMetrics)
    assert isinstance(rules.LEGACY_STANDARD_METRICS, rules.StylometricBaselineMetrics)
    assert rules.STANDARD_PROFILE_METRICS == (17.5, 7.0, 1.5, 4.2, 22.0, 0.16, 0.4, 7.5)
    assert rules.LEGACY_STANDARD_METRICS == (19.5, 6.8, 1.8, 5.5, 28.0, 0.22, 0.4, 9.0)
    assert rules.STANDARD_PROFILE_METRICS.sentence_len_mean == 17.5
    assert rules.STANDARD_PROFILE_METRICS.long_word_rate == 7.5
    assert rules.LEGACY_STANDARD_METRICS.sentence_len_mean == 19.5
    assert rules.LEGACY_STANDARD_METRICS.long_word_rate == 9.0


def test_rlhf_crutch_table_invariants_and_patterns() -> None:
    assert len(rules.RLHF_CRUTCH_RULES) >= 35
    assert rules.RLHF_CRUTCH_PATTERNS == tuple(
        (label, pat) for label, pat, _weight in rules.RLHF_CRUTCH_RULES
    )
    labels = {label for label, _pat, _weight in rules.RLHF_CRUTCH_RULES}
    assert rules.MILD_DISCOURSE_TRANSITIONS <= labels
    assert rules.MILD_DISCOURSE_TRANSITIONS == frozenset(
        {"Furthermore", "Moreover", "In conclusion"}
    )

    for label, pat, weight in rules.RLHF_CRUTCH_RULES:
        assert isinstance(label, str) and label
        assert isinstance(pat, re.Pattern)
        assert weight in {1, 2}

    assert rules.RLHF_CRUTCH_ANY_RE.search("We delve into the rich tapestry of data.")
    assert rules.RLHF_CRUTCH_ANY_RE.search("It could perhaps be argued that rates fell.")
    assert rules.RLHF_CRUTCH_ANY_RE.search("Furthermore, the sample remained small.")
    assert rules.RLHF_CRUTCH_ANY_RE.search("The survey sampled 120 households in 2024.") is None


def test_citation_and_style_regex_shapes() -> None:
    assert len(rules.NARRATIVE_CITE_COUNT_RE.findall("@S1 and @S12 but not @S0 or @S1０")) == 2
    assert rules.PAREN_YEAR_CITE_RE.search("(Smith et al., 2024a)")
    assert rules.INTEGRAL_YEAR_CITE_RE.search("Smith et al. (2024) argued")
    assert rules.PASSIVE_RE.search("The policy was quickly implemented.")
    assert rules.PASSIVE_RE.search("The team implemented the policy.") is None
    assert rules.NOT_X_BUT_Y_RE.search("not only faster but also cheaper")
    assert rules.NOT_X_BUT_Y_RE.search("not merely a cost, but a shift")
    assert len(rules.EM_DASH_RE.findall("a — b -- c")) == 2
    assert rules.DIARY_ENTRY_HEADING_RE.search("Week 3 Placement Log")
    assert rules.CONCLUSION_HEADING_RE.search("Final Assessment")
    assert rules.METHODS_HEADING_RE.search("Research Design")
    assert rules.WORDY_CONSTRUCTION_RE.search("Due to the fact that funding fell")
    assert rules.META_SIGNPOST_RE.search("This section will discuss housing.")
    assert rules.META_SIGNPOST_RE.search("Housing prices rose steadily.") is None


def test_openers_markers_filler_lexicons_and_thresholds() -> None:
    assert len(rules.DISCOURSE_MARKERS) == 23
    assert all(isinstance(pat, re.Pattern) for pat in rules.DISCOURSE_MARKERS)
    assert any(pat.search("On the other hand, exports fell.") for pat in rules.DISCOURSE_MARKERS)

    assert len(rules.FORMULAIC_OPENERS) == 5
    opener_names = [name for name, _pat in rules.FORMULAIC_OPENERS]
    assert opener_names == ["enumerative", "additive", "conclusive", "key-point", "meta-pointer"]
    assert all(
        pat.search(sample)
        for (_name, pat), sample in zip(
            rules.FORMULAIC_OPENERS,
            [
                "Firstly, taxes rose.",
                "Furthermore, wages lagged.",
                "In conclusion, supply fell.",
                "Another key point is timing.",
                "It is important to note this.",
            ],
            strict=True,
        )
    )

    assert len(rules.GENERIC_FILLER_PATTERNS) == 4
    assert all(isinstance(pat, re.Pattern) for pat in rules.GENERIC_FILLER_PATTERNS)
    assert any(pat.search("In recent years, costs grew.") for pat in rules.GENERIC_FILLER_PATTERNS)

    assert len(rules.SUBORDINATORS) == 14
    assert {"although", "because", "which", "that"} <= rules.SUBORDINATORS
    assert all(word == word.lower() for word in rules.SUBORDINATORS)

    assert len(rules.NON_ANALYTICAL_HEADINGS) == 16
    assert "introduction" in rules.NON_ANALYTICAL_HEADINGS
    assert "placement log" in rules.NON_ANALYTICAL_HEADINGS
    assert all(heading == heading.lower() for heading in rules.NON_ANALYTICAL_HEADINGS)

    assert rules.AI_DRAFTED_ORIGINS == frozenset({"assistant", "student_expanded"})

    assert len(rules.STOPWORDS) == 46
    assert {"about", "their", "which", "would"} <= rules.STOPWORDS
    assert all(word == word.lower() for word in rules.STOPWORDS)

    assert rules.MAX_AI_PARAGRAPH_WORDS == 225
    assert rules.MAX_AI_SENTENCE_WORDS == 40
    assert rules.MIN_WORDY_CONSTRUCTIONS_PER_SECTION == 3
    assert rules.MIN_PASSIVE_CLUSTER_LEN == 4

    assert len(rules.TRUE_CLAUSE_SUBORDINATORS) == 15
    assert {"although", "because", "whereas", "which", "notwithstanding"} <= (
        rules.TRUE_CLAUSE_SUBORDINATORS
    )
    assert "that" not in rules.TRUE_CLAUSE_SUBORDINATORS
    assert "since" not in rules.TRUE_CLAUSE_SUBORDINATORS
    assert all(word == word.lower() for word in rules.TRUE_CLAUSE_SUBORDINATORS)
    assert rules.MIN_CLAUSE_OVERLOAD_WORDS == 28
    assert rules.MIN_CLAUSE_OVERLOAD_COMMA_WORDS == 34
    assert rules.MIN_DENSE_DRIFT_SENTENCES == 4
    assert rules.MIN_DENSE_DRIFT_WORDS == 90

    assert rules.POLISH_PRIORITY["voice-seed-dropped"] == 100
    assert rules.POLISH_PRIORITY["stylometry-passive-cluster"] == 48
    assert rules.POLISH_PRIORITY["stylometry-dense-prose-drift"] == 46
    assert rules.POLISH_PRIORITY["stylometry-clause-overload"] == 44
    assert (
        rules.POLISH_PRIORITY["stylometry-clause-overload"]
        < rules.POLISH_PRIORITY["stylometry-dense-prose-drift"]
        < rules.POLISH_PRIORITY["stylometry-passive-cluster"]
    )
    assert len(rules.POLISH_PRIORITY) == 14
    assert max(rules.POLISH_PRIORITY.values()) == rules.POLISH_PRIORITY["voice-seed-dropped"]
