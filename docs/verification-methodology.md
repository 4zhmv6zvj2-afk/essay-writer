# Essay Writer Verification Methodology: Decision AI to Independent LLM

**Companion Report:** [Decision AI Calibration & Threshold Report](decision-calibration-report.md) (local 4-vendor benchmark runs, rare-event base-rate checks, and threshold notes)  
**Setup Guide:** [docs/decision-reranker-setup.md](decision-reranker-setup.md)  
**Scope:** How Essay Writer verifies literature relevance, planned claim-to-source consistency, draft citation grounding, visual evidence, and prompt-injection safety from search through sealed review.

> [!NOTE]
> **In plain English:** Essay Writer never relies on a single AI guess to approve or block your essay. Always-on local checks verify page numbers, quotes, and figures first; an optional fast **Stage 1 Decision AI** layer flags possible mismatches for closer inspection; and a separate, read-only **Stage 2 Reviewer LLM** opens the actual source passage to confirm or dismiss each flag before any final Word file is generated.

---

## 1. Design Thesis & Problem Solved

Essay Writer must verify that every cited claim in a student's essay matches the paper it cites without either (a) relying on a single ungrounded LLM impression or (b) blocking students on noisy automated guesses.

Instead of asking a monolithic chat model to inspect an entire bibliography cold — or letting a fast classifier pass final judgment alone — Essay Writer pairs a **deterministic verification foundation** with a **two-stage Decision AI → Independent LLM pipeline**:

1. **Deterministic Foundation (Always Active):** Structural checks on page anchors, numeric consistency, lexical term overlap (`SupportSignal`), retracted-paper exclusion, claim-graph checks, and cryptographic manuscript hashing (`ir_sha256`).
2. **Stage 1 — Closed-Set Probabilistic Triage (Decisions API, Opt-In):** Probability-scored decision models evaluate targeted **`choice`** and **`noul`** questions across candidate papers, planned `(claim, source)` pairs, and cited draft sentences. *(The decision client also parses `score` answers, though all verification pipelines use `noul` and `choice` exclusively.)*
   - `noul`: returns a single yes-probability $p \in [0, 1]$.
   - `choice`: returns a categorical label plus an optional closed probability distribution over the declared criteria.
   Stage 1 strips raw probability floats into qualitative labels and tiered priorities; it **ranks, filters, and spotlights** rather than issuing unilateral student-facing blocks.
3. **Stage 2 — Isolated Independent Reviewer LLM (`essay_review`):** A separate, read-only reviewer seat receives a tiered inspection queue (`priority_audit_sentence_ids`), qualitative flags, batch untrusted-source warnings, and bounded opened paper excerpts side-by-side. The reviewer reads the primary passage directly and confirms or dismisses alerts — issuing `severity="blocker"` notes **only when a contradiction, fabrication, or clear mismatch is visibly verified in the opened text**.

Why separate screening from final judgment? In real student essays, true contradictions and prompt injections are relatively rare events (evaluated in [decision-calibration-report.md](decision-calibration-report.md)). At low base rates, even a sensitive, well-calibrated screener generates false positives alongside real catches. Using Stage 1 for **high-recall priority triage** and Stage 2 for **passage-grounded adjudication** is designed to surface genuine errors while avoiding unilateral automated blocks on clean prose *(Stage 1 screening is benchmarked in [decision-calibration-report.md](decision-calibration-report.md); end-to-end Stage 2 human-graded precision remains a future benchmark)*.

---

## 2. End-to-End Verification Pipeline

```mermaid
flowchart LR
    Opt["Opt-In Env + Live Mode<br/>ESSAY_WRITER_DECISION_RERANK / AUDIT"] --> P2["Phase 2: Literature Search<br/>rerank_search_candidates"]
    P2 -->|"Qualitative bands +<br/>card untrusted_source_warning"| S1["Stop 1: Plan Audit<br/>audit_plan_evidence (plan_audit_v3)"]
    S1 -->|"semantic_plan_warnings +<br/>untrusted_source_warnings"| W["Student & Writer LLM<br/>(Revise plan or frame counter-evidence)"]
    S1 -->|"Persisted non-sentinel cache<br/>for unresolved contradictions"| P4Q["Phase 4: 60-Sentence Selection Queue<br/>(Carry-forward, Det. Signals, Neg/Causal Cues)"]
    Det["Deterministic Grounding<br/>SupportSignal (number_mismatch, overlap...)"] --> P4Q
    P4Q --> P4["Phase 4: Two-Lane Claim Grounding<br/>Visual Lane first -> Disjoint Text Lane"]
    P4 -->|"Tiered priority_audit_sentence_ids<br/>+ qualitative flags + batch warnings"| R["Stage 2: Isolated Reviewer LLM<br/>essay_review(inspect -> record_verdict)"]
    Det -->|"Tier 1 & Tier 3 signals +<br/>hard GateReport blockers"| R
    R -->|"build_review_verdict +<br/>record_review_verdict + Compile checks"| St["Student Output<br/>(Qualitative feedback, no AI floats)"]
```

**Opt-in & provider routing (`decision_client.py`):** Stage 1 runs only when `safe_url.resolver_mode() == "live"` and explicitly enabled via `ESSAY_WRITER_DECISION_RERANK` (Phase 2) or `ESSAY_WRITER_DECISION_AUDIT` (Stop 1 & Phase 4). Auto provider priority is `google_ai_studio` (alias `gemini`, `gemini-decision-2`) → `openrouter` (`microsoft/microsoft-decision-1.1`) → `google_cloud` (`gemini-decision-2`). If disabled, offline, unconfigured, or over budget, Essay Writer uses a **degraded fail-safe fallback**: Phase 2 reverts cleanly to local lexical ranking, Stop 1 returns no semantic warnings (`None`/empty), and Phase 4 records skipped `semantic_audit_coverage` statuses while keeping deterministic checks and Stage 2 reviewer inspection active.

---

## 3. Stage 1: Decision AI Screening & Reduction Rules

### 3.1 Phase 2 — Paper Search Reranking (`source_relevance.py`, `decision_client.py`)

When candidate abstracts return from academic search, `rerank_search_candidates` selects up to `25` papers (`MAX_GOOGLE_BATCH_PAPERS = 25`; `MAX_OPENROUTER_BATCH_PAPERS = 20`) and batches them into one call alongside a single prompt-injection sentinel question (`pXX_fit`, `pXX_support`, `pXX_type`, plus `prompt_injection_detected`):

- **Per-paper questions (3):**
  1. `discipline_fit` (`noul`, $f \in [0, 1]$): Does paper `pXX` belong to the same academic discipline/domain as the research question?
  2. `supports_argument` (`noul`, $s \in [0, 1]$): Does paper `pXX` provide substantive evidence or conceptual support relevant to the question?
  3. `study_type` (`choice`): Classifies metadata into one of `VALID_STUDY_TYPES`: `empirical_study`, `review_or_meta_analysis`, `policy_or_theoretical`, or `other_or_unclear_type`.

- **Lexical relevance (`lex` and `lex_norm`):**
  - `_evaluate_candidate` scores each candidate locally against weighted query terms: assignment question (`1.0`), sub-questions (`0.75`), planned claims (`0.55`), and rubric criteria (`0.35`), downweighting generic academic boilerplate terms (`_BOILERPLATE_WEIGHT = 0.35` unless used in the question/rubric). Hits receive field multipliers (title `1.0`, primary topic `0.75`, abstract `0.65`, with `+0.15` per additional matching field capped at `1.2`) plus adjacent bigram bonuses (`0.18` title, `0.10` abstract/topic, capped at `0.35`), normalized by an effective denominator (damped above `6.0`, or title/topic-scaled for `title_only` papers).
  - Because bigram bonuses add onto the weighted term ratio, raw `lex_score` can exceed `1.0` (used directly by local band thresholds: `strong >= 0.55` **and** `(>= 2 matched terms or len(query_weights) == 1)`, `partial >= 0.25`, `off_topic < 0.06` or no core hits). Inside neural blending (`apply_decision_verdicts`), it is clamped cleanly:
    $$\text{lex\_norm} = \min(1.0, \max(0.0, \text{lex\_score}))$$

- **Definition of `title_only`:** A paper is marked `title_only = True` not merely when `abstract` is empty, but whenever effective non-placeholder abstract tokens are fewer than **`_TITLE_ONLY_ABSTRACT_THRESHOLD = 20`** (reading `abstract_snippet` only when `abstract` itself is empty/whitespace, and stripping placeholder strings like `"no abstract available"` without falling back to `abstract_snippet`).

- **Deterministic + neural blending & precedence (`apply_decision_verdicts`):**
  1. **Pre-neural short-circuits:** Retracted papers and candidates rated lexically `off_topic` exit immediately without applying neural scores.
  2. **Blending formula (for surviving candidates with a complete verdict triple):**
     $$\text{sem} = 0.55 \cdot f + 0.45 \cdot s$$
     $$\text{blended} = 0.35 \cdot \text{lex\_norm} + 0.65 \cdot \text{sem}$$
  3. **Gate flags:** `is_low_fit = (f < 0.30) or (s < 0.20)` and `is_borderline = (f < 0.50) or (s < 0.45)`.
  4. **Base band (`non_borderline_band`):** `strong` if $\min(f, s) \ge 0.55 \land \text{sem} \ge 0.62 \land \text{blended} \ge 0.60$; else `partial` if $\text{blended} \ge 0.38$; else `weak`.
  5. **Title-only vs. abstract-bearing branch precedence:**
     - **If `title_only`:** When `is_low_fit or is_borderline`, the paper is **never demoted to `off_topic`** — it is set to `weak` with `check_needed=True` (prompting full-text inspection). Otherwise it retains `non_borderline_band` (`strong`, `partial`, or `weak`) with `check_needed=False`.
     - **If non-`title_only`:** `is_low_fit` → `off_topic` (`demoted=True`); else `is_borderline` → `weak`; else `non_borderline_band`.

- **Partial-batch salvage & fallback rules:**
  - Google (`25`) and OpenRouter (`20`) calls both set `allow_partial=True`. Trailing papers may also be trimmed if `_build_rerank_payload` exceeds payload/token caps (`OPENROUTER_MAX_ESTIMATED_TOKENS = 24,000`).
  - Incomplete per-paper triples are skipped by `_answers_to_verdicts`, salvaging all complete papers.
  - **Edge cases:** If Google fails completely (`answers is None`), fallback to OpenRouter retries at most the first `20` candidates (`MAX_OPENROUTER_BATCH_PAPERS`). However, if Google returns a parseable response containing *no* complete paper triples (`answers` non-`None` but `verdicts_by_index` empty), rerank falls straight to local lexical ranking without calling OpenRouter. Whenever a paper lacks a neural triple in a partial batch (`dv is None`, absent a same-DOI/title duplicate in that batch from which `apply_decision_verdicts` inherits a verdict), it keeps its local lexical outcome (`decision_applied=False`, bypassing `check_needed` and `study_type`).
  - **Card filtering (`search.py`):** Annotation sets `skip_off_topic=False` so cards retain their qualitative bands/reasons on inspection, while downstream summaries may filter off-topic entries.

---

### 3.2 Stop 1 — Pre-Drafting Plan Contradiction Radar (`decision_audit.py`, `research_ops.py`)

Before drafting begins, `audit_plan_evidence` checks up to `MAX_AUDIT_ITEMS = 20` deduplicated `(claim_node, source_id)` pairs (prompt/cache version `plan_audit_v3`):

- **Eligibility & shrink:** Excludes retracted papers, entries lacking verified source text or page maps, and `PLAN_AUDIT_SKIPPED_MOVES = {"counter_evidence", "method_critique"}` (so intentional counter-arguments or methodological critiques are not misflagged as errors). Envelopes prioritize cited page excerpts (down to `PLAN_MIN_EXCERPT_CHARS = 300`) plus abstracts/key findings, dropping trailing pairs (down to 1) if payload limits require.
- **3-way choice question (`PLAN_VERDICT_LABELS`):** `supports_claim`, `weak_or_tangential`, `contradicts_claim`.
- **Asymmetric contradiction floor & fallback asymmetry (`_resolve_plan_verdict_label`):**
  - When a valid probability distribution is returned, `"contradicts_claim"` is emitted **if and only if** $P(\text{contradicts\_claim}) \ge \text{PLAN\_CONTRADICTION\_MIN\_PROB} = 0.60$ (regardless of whether `raw_choice` was `contradicts_claim`). A `raw_choice == "contradicts_claim"` below `0.60` is safely demoted to `"weak_or_tangential"`.
  - When a valid probability distribution is absent, `contradicts_claim` is still demoted to `"weak_or_tangential"`, **whereas** raw `supports_claim` or `weak_or_tangential` labels pass through unchanged (`ans.choice`).
- **Advisory surfacing (`build_semantic_plan_warnings`) & carry-forward invariant:**
  - `contradicts_claim` verdicts emit an advisory `GateFinding` (`code="plan-evidence-semantic-contradicts"`) advising the student/writer LLM to open the source before drafting, frame it as `counter_evidence`, adjust the claim, or swap sources. Plan approval is never blocked.
  - Later in Phase 4, `load_unresolved_plan_contradictions` attempts to promote unresolved Stop 1 contradictions into Phase 4's top selection tier. **Important invariant:** Carry-forward reads **only persisted `plan_audit_v3` cache entries** matching the exact current Claim Graph SHA (with audit still opted in). Consequently, if Stop 1 hit a sentinel warning or returned partial verdicts (both skip plan cache writes), or if the Claim Graph SHA later changed, no contradiction carries forward — and if the graph stayed identical while prose fixed the issue, the stale cache entry still triggers priority inspection.

---

### 3.3 Phase 4 — Draft Claim Grounding & Advisory Cues (`decision_audit.py`, `claim_audit.py`)

In Phase 4, `audit_draft_grounding` audits non-quote cited sentences (skipping standalone pure quotes with $< \text{INTEGRATED\_QUOTE\_MIN\_FRAMING\_WORDS} = 5$ framing words) within an overall **`CLAIM_GROUNDING_WALL_CLOCK_SECONDS = 25.0`** budget. While Stop 1 skips `counter_evidence`/`method_critique` nodes, Phase 4 screens **all** eligible cited draft sentences (relying on Stage 2 instructions to respect valid counter-evidence framing).

#### (a) 60-Sentence Selection Queue vs. Two-Lane Routing
When a draft has more than `MAX_CLAIM_AUDIT_SENTENCES = 60` eligible sentences with accessible source material, sentences are sorted by an audit-selection priority queue (`priority_tier`: **0** unresolved Stop 1 contradiction match → **1** deterministic priority `SupportSignal` → **2** negation/causal/quantifier cues via `_NEGATION_CAUSAL_QUANTIFIER_RE` such as *not, proves, causes, increases, all, only* → **3** remaining sentences in manuscript order). The top 60 run in manuscript order; omitted sentences receive status **`skipped_cap`**.

Selected candidates route across two sequential, disjoint lanes sharing the 25-second wall clock:

1. **Visual Lane (`claim_multimodal_audit_v4` — runs first, capped at `min(20.0s, remaining)`):**
   Active when a Gemini provider (`has_gemini_audit_provider()`) is available and verified PDF pages meet **any** of three visual triggers:
   - Low extracted page text: `body_chars < LOW_TEXT_PAGE_CHAR_THRESHOLD (150)`,
   - Large embedded image area: **strict** `max_img_ratio > VISUAL_IMAGE_AREA_RATIO_THRESHOLD (0.25)`, or
   - Visual cue in prose (`Figure`, `Table`, `Chart`, `Graph`, `Panel`, `Map`, `Fig.`) **and** a visual object detected on that page (`has_visual_cue and has_visual_obj`).
   Up to **`MAX_MULTIMODAL_AUDIT_PAGES = 3`** unique pages attach (`_MAX_MULTIMODAL_PAGE_ATTACHMENT_BYTES = 1,200,000` bytes/page in audit routing; `MAX_MULTIMODAL_PART_BYTES = 1,258,291` and `MAX_MULTIMODAL_RAW_BYTES = 4 MiB` total raw cap in the client). Mixed visual+text sentences bundle sibling text (shrinking down to `120` chars under `_MULTIMODAL_SHRINK_BUDGETS`).
   - **Routing nuance:** If page rendering fails prior to admission, a mixed sentence stays in `remaining_candidates` for Text Lane; however, once admitted into `visual_sentence_ids` (including payload-size failures or Visual API errors/refusals), a Visual Lane failure becomes **`skipped_provider_error`** or **`skipped_refusal`** without falling back to Text Lane. Pure-visual sentences whose pages exceed the 3-page selection cap become **`skipped_no_source_text`**.

2. **Text Lane (`claim_audit_v4` — runs second on remaining sentences):**
   Packs sentences by source affinity via greedy micro-batching (`MAX_TEXT_MICROBATCHES = 12` coalesce target; `TEXT_MICROBATCH_DEADLINE_SECONDS = 8.0` per batch; progressive shrink ladder `_CLAIM_SHRINK_BUDGETS` from `(600, 4500)` down to `(240, 400)`, splitting rather than shrinking below the `CLAIM_MIN_PASSAGE_CHARS = 400` design floor):
   - **Default / backup providers:** up to `5` claims per batch (`MAX_TEXT_MICROBATCH_CLAIMS = 5`), `18,000` passage chars, `max_workers = 2` (`1` when OpenRouter token-capped or `google_cloud` has backup).
   - **`google_cloud` solo mode:** packs up to `12` claims per batch (`GOOGLE_CLOUD_SOLO_MAX_CLAIMS_PER_BATCH = 12`) within `18,000` passage chars, `max_workers = 1`, and a `1.0s` retry pause (`GOOGLE_CLOUD_SOLO_429_RETRY_DELAY_SECONDS`) on HTTP `429`.

#### (b) Per-Claim Question Set (Text vs. Visual Differences)
Every sentence receives:
1. Read-only `preceding_sentence` context (up to `PRECEDING_SENTENCE_MAX_CHARS = 250` chars) to resolve anaphora.
2. A **3-way `choice` distribution** over `CLAIM_CHOICE_LABELS = {"supported", "extrapolatory", "contradicted"}`.
3. A **`reversal` `noul` probability** $p_{\text{rev}} \in [0, 1]$ targeting sign/direction reversals, negations, or flipped causality.
4. **Optional advisory `noul` cues (`ADVISORY_FLAG_THRESHOLD = 0.75`):**
   - `secondary_citation_risk`: Asked in Text Lane when a direct anchor with passage text exhibits a deterministic secondary-citation cue (*"cited in"* etc.); asked in Visual Lane whenever a direct visual or direct sibling anchor is present.
   - `close_paraphrase_verify`: Asked **in Text Lane only** when prose has $\ge \text{PATCHWRITE\_MIN\_PROSE\_WORDS} = 12$ words (never asked in Visual Lane).

#### (c) Monotone Reduction & Missing-Answer Semantics (`reduce_claim_grounding_answer`)
At parse time, any `choice` answer with a malformed `probabilities` map is dropped by `_parse_probabilities`, turning into a missing answer (`skipped_refusal` or `skipped_provider_error` in live Phase 4, which requires both `choice` and `reversal` answers). Pure `reduce_claim_grounding_answer` first checks that `choice_answer` exists and `raw_choice` is in `CLAIM_CHOICE_LABELS` (returning `None` otherwise); once a valid label and valid distribution $(p_{\text{sup}}, p_{\text{ext}}, p_{\text{con}})$ exist, `raw_choice` no longer steers the verdict:

| Condition | Reduced Label (`ClaimVerdictLabel`) | Outcome Role |
| --- | --- | --- |
| $p_{\text{rev}} \ge 0.70 \lor (p_{\text{con}} \ge 0.55 \land p_{\text{rev}} \ge 0.35) \lor p_{\text{con}} \ge 0.70$ | `"contradicted"` | Tier 0 inspection flag (`semantic_audit_flag`) |
| $p_{\text{ext}} \ge 0.45 \land p_{\text{ext}} > p_{\text{sup}} \land p_{\text{ext}} > p_{\text{con}} \land p_{\text{con}} < 0.40 \land p_{\text{rev}} < 0.50$ | `"extrapolatory"` | Tier 2 inspection flag (`semantic_audit_flag`) |
| $p_{\text{sup}} \ge 0.45 \land p_{\text{sup}} > p_{\text{ext}} \land p_{\text{sup}} > p_{\text{con}} \land p_{\text{con}} < 0.40 \land p_{\text{rev}} < 0.50$ | `"supported"` | Baseline grounded status (still spot-checked) |
| Valid raw label + no valid distribution + $p_{\text{rev}} \ge 0.70$ | `"contradicted"` | Fallback contradiction detection |
| Ambiguous / tied / low-confidence distribution (or valid raw label without distribution and $p_{\text{rev}} < 0.70$) | `"uncertain"` | Audited abstention (`semantic_audit_status`), never a warning flag |

---

## 4. Bridging Stage 1 → Stage 2: Deterministic Signals & Reviewer Priority Queue

Deterministic grounding (`extract_claim_audit_items` & `ground_sentence_anchors`) classifies every cited sentence's citation overlap into six **`SupportSignal`** categories (plus `match_mode` in `{"page", "keyword", "leading", "none"}`):
- `number_mismatch`: Draft sentence contains numeric claims not matched in the cited (or rescued peer) source passage.
- `no_overlap`: Two or more unique query terms, zero overlap with the cited passage/scope.
- `weak_overlap`: Non-empty overlap with fewer than 2 substantive overlap terms — either zero substantive overlap (boilerplate overlap only) or 1 substantive overlap term when `> 2` query terms and no sentence numbers.
- `excerpt_unlocated`: Source text exists, but scope/anchor excerpt could not be isolated cleanly.
- `grounded`: Sufficient substantive term or numeric match.
- `unassessable_no_text`: No usable source text available (excluded from deterministic priority sets).

`merge_priority_audit_sentence_ids` fuses Stage 1 outputs and deterministic signals into Stage 2's **Reviewer Priority Queue** (`priority_audit_sentence_ids`):

1. **Tier 0:** Semantic `"contradicted"`.
2. **Tier 1:** Deterministic `number_mismatch` or `no_overlap`.
3. **Tier 2:** Semantic `"extrapolatory"` or advisory `secondary_citation_risk`.
4. **Tier 3:** Advisory `close_paraphrase_verify` or deterministic `excerpt_unlocated` (manuscript order), followed by deterministic `weak_overlap`.

Notice the deliberate split between **`VALID_SEMANTIC_AUDIT_FLAGS`** (`{"contradicted", "extrapolatory"}`) and **`VALID_SEMANTIC_AUDIT_STATUSES`** (adds `"supported"`, `"uncertain"`, and skipped states `skipped_cap`, `skipped_provider_error`, `skipped_refusal`, `skipped_no_source_text`, `skipped_unopted`). `"uncertain"` counts as audited in `semantic_audit_coverage`, does **not** raise a `semantic_audit_flag`, and still enters the reviewer queue whenever deterministic `support_signal` checks trigger Tiers 1 or 3.

---

## 5. Stage 2: Isolated Independent Reviewer LLM (`essay_review`) & Sealing

Stage 2 enforces tool-level seat separation: Writer tools (`WRITER_TOOL_NAMES`) cannot write review verdicts, and `REVIEWER_TOOL_NAMES = ("essay_review",)` has read-only access to manuscripts (`reviewer_seat must be 'reviewer'`).

1. **`essay_review(action="inspect")`:** Calls `inspect_for_review(..., include_semantic_audit=True)`, returning `review_context` (`manuscript.ir_sha256`, `contract`, `rubric_audit_checklist` including rubric `weight_percent`, `planned_claims_by_section`, `prior_verdict`, `gate_report`, `claim_audit_items` with default `max_excerpt_chars=600` excerpts, `priority_audit_sentence_ids`, `semantic_audit_coverage`, `untrusted_source_warnings` / `untrusted_notice`, and optional `decision_fallback`). If Stage 1 throws an unexpected exception inside `inspect_for_review`, semantic verdicts, advisory flags, fallback hints, and any earlier sentinel warnings reset cleanly to empty/`None` with `skipped_provider_error` statuses so inspection still proceeds on deterministic gates.
2. **Adjudication rules (`_REVIEWER_INSTRUCTIONS`):** The reviewer LLM is instructed to work through `priority_audit_sentence_ids` first while still checking `grounded` items across cited non-quote sentences, issue `claim_support_notes` with `severity="blocker"` **only when a contradiction, fabrication, or clear mismatch is visibly confirmed in the opened excerpt**, treat `untrusted_source_warnings` with heightened skepticism (never auto-failing on the warning alone), and respect valid `counter_evidence`, neutral methods/background, cautious hedging, and split synthesis. *(Note: no-blind-blocking, excerpt reading, and priority-queue completion are prompt-enforced reviewer protocols rather than mechanical checks.)*
3. **Blocker override & sealing (`tool_review.py` & `reviewer.py`):**
   - When the reviewer calls `essay_review(action="record_verdict")`, `tool_review.py` re-runs `inspect_for_review(..., include_semantic_audit=False)` against the latest manuscript, constructs a `ReviewVerdict` via `build_review_verdict`, and calls `record_review_verdict`.
   - `build_review_verdict` enforces `effective_passed = bool(passed) and not has_gate_blockers and not blocker_claim_notes` (forcing `PASS → FAIL` whenever hard gate blockers or any `severity="blocker"` claim-support note exist). `record_review_verdict` checks `reviewer_seat == "reviewer"` and `verdict.ir_sha256 == latest.ir_sha256`.
   - **Architectural caveats:** (a) Stage 1 Text Lane can see up to `4,500`-char passages (or PDF images) whereas `inspect_for_review`'s `claim_audit_items.opened_excerpt` defaults to `600` chars (supplemented by `verified_quotes` and `key_findings`); (b) MCP `record_verdict` re-inspects the latest manuscript and does not verify an `inspect`-time `ir_sha256` parameter, so concurrent draft edits between `inspect` and `record_verdict` rely on compile-time gate/SHA re-verification (`compiler.py`) rather than rejecting stale inspect snapshots at `record_verdict` time.

---

## 6. Worked End-to-End Example

Consider a cited draft sentence **S14** arguing: *"Smith (2022) demonstrates that strict price caps eliminate housing shortages (`@smith2022`, p. 14)."*

1. **Deterministic checks:** Extracts `smith2022` page `14`, finds overlapping vocabulary (`price`, `caps`, `housing`) so `support_signal = "grounded"` (no number mismatch). Because prose contains `"eliminate"` (matched by `_NEGATION_CAUSAL_QUANTIFIER_RE` via `eliminates?`), Phase 4's 60-sentence selector places S14 in selection tier `2` (negation/causal/quantifier cue) if the draft exceeds 60 cited sentences.
2. **Stage 1 (Phase 4 Text Lane):** Sends scrubbed slotted sentence + preceding sentence + page 14 text (`src01`) with 3-way `choice` (`supported` / `extrapolatory` / `contradicted`), `reversal`, and sentinel `prompt_injection_detected`. Suppose the paper actually reports short-run relief alongside long-run supply contraction: Decision AI returns `p_con = 0.78`, `p_rev = 0.62`, sentinel `0.02`.
3. **Reduction & Queue:** `_parse_probabilities` verifies sum $\in [0.98, 1.02]$ and strips floats; `reduce_claim_grounding_answer` reduces S14 to `"contradicted"` and discards all probabilities; `merge_priority_audit_sentence_ids` pushes S14 to **Tier 0** at the top of `priority_audit_sentence_ids`.
4. **Stage 2 (`essay_review`):** The isolated Reviewer LLM inspects `priority_audit_sentence_ids` (`S14` first), reads the opened excerpt from `smith2022` p. 14, confirms the draft inverted the paper's supply finding, and logs a `severity="blocker"` `claim_support_note` (`essay_claim` vs `source_says`). `build_review_verdict` forces `passed=False`, returning plain-English revision guidance to the student with zero raw Decision AI floats.

---

## 7. Security, Privacy, Caching & Failure Boundaries

### 7.1 Probability Distribution Validation (`_parse_probabilities`)
For `choice` questions returning `probabilities`, `_parse_probabilities` enforces:
1. All keys belong strictly to the declared criteria labels.
2. Every probability is finite and in $[0.0, 1.0]$ (booleans rejected).
3. $\left|\sum_i p_i - 1.0\right| \le 0.02$.
4. Missing allowed keys are zero-filled only *after* the sum check passes. Malformed distributions are rejected (`None`), preventing unnormalized outputs from steering reducers. Plan reduction applies its own `[0.98, 1.02]` validation check and treats missing allowed keys as `0.0`.

### 7.2 Prompt-Injection Defense (`sentinel_v1`)
Every Stage 1 surface appends one batch-level `prompt_injection_detected` `noul` question (`SENTINEL_THRESHOLD = 0.75`).
- **Fail-open-with-warning (anti-evasion):** Contradiction verdicts from a flagged batch are **preserved** rather than dropped (so an injected abstract cannot suppress real warnings on co-batched clean papers).
- **Batch-scoped warnings & omission limit:** Because the sentinel is asked once per batch, firing marks **all** participating sources in that batch (`untrusted_source_warnings` in Stop 1 `essay_research` — marking all `eligible_plan_pairs` even if trailing pairs were payload-trimmed — and Phase 4 `essay_review`, or card-level `untrusted_source_warning=True` in Phase 2 search). If a provider refuses or omits the sentinel answer (`None`), no warning triggers. Phase 4 `inspect_for_review` exposes only Phase 4's sentinel warnings.
- **Residual caveat:** Because the sentinel shares the prompt context with untrusted text, layered defenses (untrusted XML/JSON framing, ignore-instruction prompts, and Stage 2 reading primary text) backstop sentinel misses or refusals.

### 7.3 Privacy Scrubbing & Slot Scoping
- **Stop 1 & Phase 4 Text Lane (`scrub_audit_text`):** Applies `sanitize_decision_text` (HTML/JATS stripping, BiDi/control removal) plus `redaction.scrub` and regex local path stripping (`[path]`), replacing source IDs with opaque session slots (`src01`, `src02`, ...).
- **Phase 2 Rerank:** Applies `redaction.scrub` + path scrubbing to query/sub-questions (`_scrub_rerank_query_text`) and structural sanitization (`sanitize_decision_text`) to paper titles/topics/abstracts, assigning `p01`, `p02`, ... slots.
- **Visual Lane:** Attaches raw rendered PDF/PNG page bytes without pixel-level PII redaction (used only when Gemini visual routing triggers on verified opened sources).

### 7.4 Prompt-Versioned Caching & Probability-Float Boundary
- **Bounded LRU caches (`plan_audit_v3`, `claim_audit_v4`, `claim_multimodal_audit_v4`, `sentinel_v1`):** Stored under namespace caps (`64` plan / `512` claim / `128` multimodal / `256` sentinel, `MAX_AUDIT_CACHE_BYTES = 256 KB`). Plan and claim keys hash normalized question/context, scrubbed text, `provider_preference`, `model_override`, and prompt version; sentinel keys hash canonical `resolved_provider`, `resolved_model`, `SENTINEL_PROMPT_VERSION`, `source_id`, and `slot_free_payload_hash` *(default-model updates without a prompt-version bump rely on prompt-version discipline; `SENTINEL_PROMPT_VERSION` keys the sentinel cache, not the claim cache)*.
- **Caching on sentinel hits:** Stop 1 skips plan cache writes whenever `sentinel_flag is True` or partial; Phase 4 persists single-source sentinel markers and claim verdicts (when full budget completes), skipping claim-cache writes only when `sentinel_flag is True` across a multi-source batch.
- **Probability-float boundary:** Cache validators reject any float via `_has_any_float` (persisting qualitative verdicts, advisory flags, boolean sentinel markers, and non-float provenance like `resolved_provider`, `resolved_model`, `prompt_version`, `graph_sha256`). Raw Decision AI probabilities never persist or enter MCP payloads or student-facing feedback; non-probability structural metadata (e.g., rubric `weight_percent` in inspect/examiner briefings and fallback `provider`/`backup_used` diagnostics) remains explicitly permitted where defined.

---

## 8. Summary of Active Production Constants

| Component | Constant / Version | Value |
| --- | --- | --- |
| **Phase 2 Rerank** | Batch caps & token budget | `25` Google / `20` OpenRouter / `24,000` OpenRouter est. tokens |
| **Phase 2 Rerank** | `title_only` threshold | `< 20` non-placeholder abstract tokens (`_TITLE_ONLY_ABSTRACT_THRESHOLD`) |
| **Phase 2 Rerank** | Blend weights | $\text{sem}=0.55f+0.45s$, $\text{blended}=0.35\text{lex\_norm}+0.65\text{sem}$ |
| **Phase 2 Rerank** | Quality gates | Low-fit $f<0.30 \lor s<0.20$; Borderline $f<0.50 \lor s<0.45$; Strong $\min(f,s)\ge0.55 \land \text{sem}\ge0.62 \land \text{blended}\ge0.60$; Partial $\ge 0.38$ |
| **Stop 1 Plan Audit** | Version, caps, skipped moves | `plan_audit_v3`, `MAX_AUDIT_ITEMS=20`, `PLAN_MIN_EXCERPT_CHARS=300`, `PLAN_CONTRADICTION_MIN_PROB=0.60`, `PLAN_AUDIT_SKIPPED_MOVES={"counter_evidence","method_critique"}` |
| **Phase 4 Claim Grounding** | Versions, caps, quote filter, wall clock | `claim_audit_v4`, `claim_multimodal_audit_v4`, `MAX_CLAIM_AUDIT_SENTENCES=60`, `INTEGRATED_QUOTE_MIN_FRAMING_WORDS=5`, `MAX_RANGE_PAGES=3`, `MAX_EXPANDED_RANGE_CANDIDATES=50`, `25.0s` wall clock |
| **Phase 4 Visual Lane** | Triggers & attachment caps | `< 150` chars, **strict** `img_ratio > 0.25`, or visual cue+object; `MAX_MULTIMODAL_AUDIT_PAGES=3` / `MAX_MULTIMODAL_PAGES=3`, `_MAX_MULTIMODAL_PAGE_ATTACHMENT_BYTES=1,200,000` / `MAX_MULTIMODAL_PART_BYTES=1,258,291`, `MAX_MULTIMODAL_RAW_BYTES=4 MiB` |
| **Phase 4 Text Lane** | Micro-batching & deadlines | `5` claims (`12` `google_cloud` solo + `GOOGLE_CLOUD_SOLO_429_RETRY_DELAY_SECONDS=1.0`), `18,000` chars, `12` target batches, `8.0s`/batch, `(600,4500)→(240,400)` shrink (`CLAIM_MIN_PASSAGE_CHARS=400`), `250` preceding chars |
| **Phase 4 Claim Reducer** | Distribution sum & OR rule | $\sum p_i \in [0.98, 1.02]$; contradicted if $p_{\text{rev}} \ge 0.70 \lor (p_{\text{con}} \ge 0.55 \land p_{\text{rev}} \ge 0.35) \lor p_{\text{con}} \ge 0.70$ |
| **Phase 4 Claim Reducer** | Supported / extrapolatory / abstain | Dominant class $\ge 0.45$ & strictly $>$ both competitors & $p_{\text{con}} < 0.40 \land p_{\text{rev}} < 0.50$; else `"uncertain"` |
| **Advisory & Sentinel** | Thresholds, word min, cache caps | `ADVISORY_FLAG_THRESHOLD=0.75`, `PATCHWRITE_MIN_PROSE_WORDS=12`, `SENTINEL_THRESHOLD=0.75` (`sentinel_v1`), cache `64/512/128/256` (`256 KB`) |
| **Stage 2 Reviewer** | Opened excerpt window | Default `max_excerpt_chars=600` per citation in `claim_audit_items` |
