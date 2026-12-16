# ADR-0001: Keep `camp_cite` style modules self-contained

- **Status:** accepted
- **Date:** 2026-12-16

## Context

`src/camp_cite/styles/` implements multiple academic referencing handbooks (`harvard_ctr`, `apa7`, `harvard_au`), each with distinct rules for author ordering, et al. thresholds, corporate authors, secondary citations, punctuation, italics, and same-author/same-year disambiguation.

While these style packages share mechanical parsing and formatting primitives, their handbook-specific rules frequently diverge in subtle ways (for example, `and` vs. `&` thresholds, comma placement before `&`, initial spacing, date suffix ordering, and edition/locator phrasing). Abstracting handbook rules into a single parameterized formatter creates tight coupling where fixing an edge case for one handbook risks introducing regressions in another.

## Decision

Each referencing style package under `src/camp_cite/styles/` (`harvard_ctr/`, `apa7/`, `harvard_au/`, and any future handbook) remains self-contained for its handbook-specific author formatting, in-text citation, reference list, and disambiguation rules.

- **Shared:** Small, handbook-agnostic mechanical helpers (such as name tokenization, identifier normalization, page parsing, casing utilities, and low-level parsing primitives in `camp_cite/names.py`, `camp_cite/identifiers.py`, `camp_cite/pages.py`, `camp_cite/casing.py`, and `camp_cite/styles/_parse_common.py`) may be shared across styles.
- **Isolated:** Handbook-specific author rules, punctuation, sorting, and disambiguation logic stay local to each style module rather than being generalized behind cross-style conditionals.

## Consequences

- Fixing a handbook edge case in one style cannot silently regress another style's formatting or audit output.
- Each style package can be read, audited against its published handbook, and extended independently.
- Some structural similarity across style modules is accepted intentionally as the cost of preventing cross-handbook regressions.
