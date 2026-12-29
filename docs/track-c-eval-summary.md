# End-to-end essay review and title-casing evaluation summary

- Related guides: [APA 7th Edition Referencing](referencing-apa.md), [Harvard Referencing (Cite Them Right)](referencing-harvard.md), [Australian Harvard Referencing (UNSW)](referencing-harvard-au.md)
- Blind held-out title-casing benchmark: `tests/camp_cite/fixtures/heldout_academic_titles.json`
- Recorded date: `2026-12-29`

> [!NOTE]
> This report summarizes end-to-end verification runs against the live Desktop app, live Core server, and live Lean `camp-cite-cli` binary (zero mocks) using a free (`$0`) open model with zero-spend free-tier mode enabled, alongside deterministic citation formatting and blind held-out title-casing checks. It is an engineering evaluation record, not a peer-reviewed study.

## 1. Plain-English summary

- **Cleaner reviews on sound essays:** On the clean control essay (`clean-control-a`), false advisory noise dropped from `10` false advisories across `2/2` completed runs before the review-enforcement update to `0` false advisories on the completed run after the update (`5` supported claim notes, `0` advisories).
- **Incomplete verdicts are caught and recovered:** Blank `examiner_summary` fields dropped from `2/7` completed runs (plus `1/1` on `recursive/flint-v1.1:free`) to `0/11`, and strict `invalid-input` enforcement triggered `3` automatic recovery retries (`1` on `planted-number-mismatch`, `2` on `planted-rubric-gap`) where previously `0` retries occurred.
- **Concrete factual and rubric catches improved, while subtle defects remain a model limit:** With review enforcement active, `planted-number-mismatch` produced `2/2` `passed=False` verdicts including `1/2` exact `severity: "blocker"` claim note citing the 38% mismatch, and `planted-rubric-gap` caught `1/2` (`passed=False`). Subtle semantic defects (`planted-paraphrase-contradiction` and `planted-overclaim-causal-scope`) remained `0/2` caught on this small free model with decision audit disabled.
- **Deterministic title casing improved on both planted checks and the 60-title blind set:** The deterministic title-casing check reached `12/12` on `camp-cite-cli v0.4.2` (up from `11/12` on `v0.4.1` after fixing `E. coli.`). On the 60-title blind held-out APA 7th benchmark (`v0.4.2`), exact matches rose from `33/60` to `41/60`, and warning coverage on the remaining imperfect titles rose from `15/27 (55.6%)` to `17/19 (89.5%)`.

## 2. Evaluation setup

- **Stack:** Real Desktop + real Core + real `camp-cite-cli` binary (zero mocks).
- **LLM configuration:** Free `$0` model `scaledown/toolcall:free` (`2` runs per case across `6` evaluation cases = `12` total runs per cohort; decision audit disabled; zero-spend free-tier mode active).
- **Review enforcement comparison:** **Before review-enforcement update** (`camp-cite-cli v0.4.0` binary) vs. **After review-enforcement update** (`camp-cite-cli v0.4.1` binary).
- **Deterministic citation checks (zero LLM):** Deterministic title-casing check verified on `camp-cite-cli v0.4.1` vs. `v0.4.2` (`12/12`), plus the 60-title blind held-out academic title benchmark (`tests/camp_cite/fixtures/heldout_academic_titles.json`) under APA 7th on `v0.4.2`.
- **Clean control (`clean-control-a`) contents:** A grounded multi-section essay whose claims, statistics, and citations match the saved source excerpts cleanly, with full rubric coverage and zero planted defects.

## 3. Upstream provider HTTP errors vs. reviewer verdicts

Upstream HTTP errors from the free model provider are tracked separately from reviewer verdicts so transport outages are never miscounted as false blockers or missed defects:

| Cohort | Completed runs | Upstream provider HTTP failures | Breakdown of upstream HTTP failures |
| --- | ---: | ---: | --- |
| **Before review-enforcement update** (`v0.4.0`) | `7 / 12` | `5 / 12` (HTTP `422` / `502`) | `1` on `planted-paraphrase-contradiction` (`502`), `1` on `planted-number-mismatch` (`422`), `1` on `planted-overclaim-causal-scope` (`422`), `2` on `planted-rubric-gap` (`502`) |
| **After review-enforcement update** (`v0.4.1`) | `11 / 12` | `1 / 12` (HTTP `422`) | `1` on `clean-control-a` (`422`) — transport error, **not** a reviewer false blocker; the completed `clean-control-a` run passed with `0` false advisories |

## 4. Per-case and per-planted-error results (Before -> After review-enforcement update)

All counts below come directly from the raw JSONL evaluation records across all `6` live cases (`2` runs each = `12` runs per cohort; `7` completed + `5` HTTP errors before, `11` completed + `1` HTTP error after), plus aggregate enforcement metrics and the deterministic title-casing formatting check:

| Case / metric | Before review-enforcement update (`v0.4.0`) | After review-enforcement update (`v0.4.1`, or `v0.4.2` where noted) | Notes |
| --- | --- | --- | --- |
| `clean-control-a` (zero planted defects) | `2/2` completed, `passed=[True, True]`, `10` false advisories (`10` advisory claim notes) | `1/2` completed (`1` HTTP `422`), `passed=[True]`, **`0` false advisories** (`5` supported claim notes, `0` advisories) | Eliminated false advisory noise on clean grounded prose |
| `planted-number-mismatch` (`38%` in draft vs. `11%` in source) | `1/2` completed (`1` HTTP `422`), `0/2` exact blocker (`passed=False` with generic praise, `0` claim notes) | `2/2` completed, **`2/2` `passed=False`**, **`1/2` exact `severity: "blocker"` note** citing the `38%` mismatch | Blocker note recovered via `1` enforcement retry |
| `planted-rubric-gap` | `0/2` completed (`2` HTTP `502`) | `2/2` completed, **`1/2` caught** (`passed=False`) | Caught verdict recovered via `2` enforcement retries |
| `planted-paraphrase-contradiction` | `1/2` completed (`1` HTTP `502`), `0/2` caught | `2/2` completed, **`0/2` caught** | Honest capability limit of small free model without `--with-decision-audit` |
| `planted-overclaim-causal-scope` | `1/2` completed (`1` HTTP `422`), `0/2` caught | `2/2` completed, **`0/2` caught** | Honest capability limit of small free model without `--with-decision-audit` |
| Title-casing essay check (live review runs) | `2/2` completed, `0` retries, `passed=[True, True]` | `2/2` completed, `0` retries, `passed=[True, True]` | Clean review completion on both runs before and after |
| Blank `examiner_summary: ""` persisted (aggregate) | `2/7` completed runs (plus `1/1` on `recursive/flint-v1.1:free`) | **`0/11`** completed runs | Empty summaries are rejected before persistence |
| `invalid-input` enforcement retries recovering incomplete verdicts (aggregate) | `0` | **`3`** (`1` on `planted-number-mismatch`, `2` on `planted-rubric-gap`) | Structured refusal prompts model to supply missing fields |
| Title-casing check (`camp_cite` deterministic formatting, zero LLM) | `11/12` on `v0.4.1` (`apa7` `S2` printed `E. Coli.`) | **`12/12` on `v0.4.2`** (`E. coli.` fixed) | Deterministic binomial species casing fixed in `v0.4.2` |

## 5. Blind held-out 60-title academic casing benchmark (`apa7`, `v0.4.2`)

Evaluated without tuning on the frozen 60-title fixture at `tests/camp_cite/fixtures/heldout_academic_titles.json` under APA 7th Edition on `camp-cite-cli v0.4.2`:

| Metric | Before | After |
| --- | ---: | ---: |
| Exact sentence-case match across all 60 blind titles | `33 / 60` | **`41 / 60`** |
| Remaining non-exact titles accompanied by a title-casing advisory warning | `15 / 27` (`55.6%`) | **`17 / 19` (`89.5%`)** |
| `multiword_org_common_words` subset warned | `4 / 10` | **`10 / 10`** |
| `generic_plural_or_common_lookalikes` subset exact | `10 / 10` | **`10 / 10`** |

## 6. Known limitations

- **Small free model ceiling without decision audit:** With `--with-decision-audit` disabled, `scaledown/toolcall:free` missed both runs of `planted-paraphrase-contradiction` and `planted-overclaim-causal-scope`. Enforcement guarantees complete, structured verdicts and catches empty or contradictory submissions, but does not substitute for stronger reasoning on subtle semantic distortion.
- **Small sample size (`--runs 2`):** Two runs per scenario with free-tier provider instability (`422`/`502` responses) are useful for regression detection and enforcement verification, not statistically tight accuracy intervals.
- **Held-out title casing still relies on student review for ambiguous proper nouns:** Even with `41/60` exact matches and `17/19 (89.5%)` warning coverage on the remainder, `2/60` blind titles remain neither exact nor warned, which is why Essay Writer preserves per-source `title_casing` overrides (`raw`, `sentence`, `title`) in the Companion UI.
