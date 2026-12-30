# How Essay Writer Checks Your Work (Verification Methodology)

**Companion Reports:** [Decision AI Calibration & Threshold Report](decision-calibration-report.md) (5-model-family benchmark results, margin-gate ablation, and dataset notes) · [Writing Clarity & Readability Calibration Report](writing-clarity-calibration-report.md) (25-passage offline gate calibration, cross-discipline readability & rhythm benchmark, and rejected prompt ablation)
**Setup Guide:** [Decision Reranker Setup Guide](decision-reranker-setup.md)

> [!NOTE]
> **In plain English:** Essay Writer never relies on a single AI guess to approve or block your essay. Always-on local checks verify opened PDFs, page numbers, direct quotes, and figures first. If you turn on optional fast checking (**Stage 1**), it spotlights possible mismatches so you and the independent reviewer look closely at the right sentences first. Finally, a separate read-only reviewer (**Stage 2**) opens the actual source passage itself to confirm or dismiss each flag before your final Word file is created.

---

## Plain-English Check Labels (Single Source of Truth)

When optional claim checking is turned on for your draft (Phase 4 Text Lane), every checked sentence gets one of these plain-English labels. *(This table matches `CLAIM_CRITERIA` in `src/essay_writer/decisions/claim_audit.py` word-for-word and is linked from our setup and calibration guides.)*

| Label | Plain-English Meaning | What Happens Next |
| --- | --- | --- |
| `supported` | "The source backs this claim, including cautious downward hedging and fair multi-source synthesis." | Stays green as a baseline match (still spot-checked by the independent reviewer). |
| `overclaims` | "On-topic, but the claim stretches the source too far (causal leap, stronger certainty, or broader scope/generalisation)." | Moves up the reviewer's queue so it checks causality, hedging, and scope against the page. |
| `contradicted` | "The source says the opposite, reports a different number or direction, or directly contradicts the claim." | Moves to the very top of the reviewer's queue; only blocks after the reviewer confirms it in the opened text. |
| `not_addressed` | "The source does not actually cover this claim (wrong page, wrong paper, or missing information)." | Moves up the reviewer's queue to confirm whether the citation points to the wrong page or paper. |
| `uncertain` *(abstention only)* | "Fast check wasn't confident enough to pick one of the four." | Counts as checked without raising a false warning; still checked if local rules spot a number or keyword issue. |

**Two other plain-English checks you may see earlier:**
- **Paper search badge (Phase 2):** Search cards can show an advisory **`"Offers counter-evidence / limitations"`** badge when a paper's abstract explicitly reports null or opposite findings, caveats, limitations, or counter-evidence (`pXX_counter`). This helps you find balanced views — it never hides or blocks a paper.
- **Argument plan check (Stop 1, `plan_audit_v4`):** Before drafting begins, planned `(claim, source)` pairs can be labelled `supports_claim`, `partial_or_weak`, `not_addressed`, or `contradicts_claim`. Only strong `contradicts_claim` warnings show an advisory reminder before you start drafting — plan approval is never blocked automatically.

---

## How the Whole Journey Fits Together

### 1. The 5-Phase Essay Flow

```mermaid
flowchart LR
    P1["Phase 1<br/>Brief & Voice"] --> P2["Phase 2<br/>Sources & Plan<br/>(Stop 1 & Stop 2)"]
    P2 --> P3["Phase 3<br/>Writing Sheet &<br/>Drafting (Stop 3)"]
    P3 --> P4["Phase 4<br/>Independent Review<br/>(2-Stage Check)"]
    P4 --> P5["Phase 5<br/>Approval & Word<br/>Files (Stop 4)"]
```

- **Stop 1:** Approve your brief and argument plan before drafting begins.
- **Stop 2:** Optional pause if any planned PDFs are still missing (lets you upload, retry, or drop them).
- **Stop 3:** Complete the optional 1-page Micro Writing Sheet in Word or skip it explicitly.
- **Stop 4:** Approve the independently reviewed draft before final Word compilation.

### 2. The 3-Step Checking Funnel (Why Fast Flags Never Auto-Block)

```mermaid
flowchart LR
    Step1["1. Local Rules<br/>(Always On, Free)<br/>Real PDFs, pages,<br/>quotes, numbers"] --> Step2["2. Fast Triage<br/>(Stage 1, Opt-In)<br/>Ranks & spotlights<br/>possible issues"]
    Step2 --> Step3["3. Independent Second Check<br/>(Stage 2 Reviewer LLM)<br/>Reads opened source passage<br/>to confirm or dismiss"]
    Step3 --> Out["Final Verdict<br/>Blocks only confirmed<br/>errors in opened text"]
```

Why separate fast triage from the final check? In a real essay, genuine contradictions and hidden prompt injections are fairly rare. Even a very good fast checker can produce false alarms alongside real catches when rare problems are screened at scale. By sending **flagged items to the top of the Stage 2 reviewer's queue** — rather than auto-blocking clean prose — Essay Writer catches real mistakes while protecting you from noisy automated guesses.

### 3. What Each Check Catches vs. What Stays With You

| Check Layer | What It Catches | What It Leaves to You (or Stage 2) |
| --- | --- | --- |
| **Local Rules (Always On)** | Missing PDFs, invented or out-of-range page numbers, retracted papers, altered direct quotes, mismatched numbers, zero keyword overlap, word count, referencing format, plus always-on advisory readability and voice-preservation checks | Whether a paraphrase captures the author's nuance or argument strength, and whether to accept any advisory clarity polish |
| **Stage 1 Fast Triage (Opt-In)** | Wrong-field papers sharing keywords, potential counter-evidence papers, likely plan/claim contradictions, overclaiming, off-topic/wrong-page citations, possible secondary citations or close paraphrasing, suspicious injected text | Deciding whether a flagged sentence is genuinely wrong after reading the opened passage |
| **Stage 2 Independent Reviewer** | Contradictions, fabrications, or clear off-argument mismatches visibly confirmed in the opened excerpt; qualitative rubric gaps (weakest area & what to fix first); optional non-blocking clarity suggestions on overly dense assistant-drafted prose | Your judgement, final argument choices, plain or second-language student prose (kept intact), personal review, and university submission (never predicts marks or grades) |

### 4. Voice & Clarity Precedence (5 Tiers)

When drafting or suggesting edits, Essay Writer applies clarity and voice rules in a strict five-tier order so higher priorities always win:

1. **Assignment brief, rubric, and genre:** Required headings, person, tone, referencing style, and discipline conventions always come first (for example, a reflective diary keeps personal reflection rather than being forced into third-person essay prose).
2. **Student-written sentences:** Readable lines you write in your Micro Writing Sheet or edit in your draft stay intact; clarity checks never rewrite your own sentences into heavier or uniform wording.
3. **Uploaded voice samples and Micro Writing Sheet:** Vocabulary ceiling, sentence rhythm, and register anchor to any past essay samples you uploaded and the notes you provided.
4. **Selected preset:** When no personal samples are uploaded, your chosen preset (such as Plain & Direct or standard academic) sets the target readability and vocabulary level.
5. **Shared plain-first AI explanation order (advisory-only):** For assistant-drafted passages, sections and complex concepts open with a plain takeaway before moving into formal theory or technical detail, with varied sentence lengths and concrete actors/verbs. Clarity suggestions here are always non-blocking advisories; they never fail a review or override Tiers 1-4.

---

## How Text Lane vs. Visual Lane Works

When you turn on optional claim checking (`ESSAY_WRITER_DECISION_AUDIT`), Phase 4 runs two strictly separate checking lanes:

- **Text Lane (`claim_audit_v5`):** Checks paraphrased cited sentences against their opened page text using a **4-label catch-all option (`not_addressed`) + targeted reversal `noul` (`_rev`, a binary yes/no probability question)**. Including `not_addressed` keeps unrelated or wrong-page citations from forcing false `contradicted` or `overclaims` labels, while the separate `_rev` yes/no probability targets sign, direction, negation, or number reversals directly.
- **Visual Lane (`claim_multimodal_audit_v4` — Google options only):** When a cited PDF page contains charts, tables, diagrams, large images, or very little extractable text, up to 3 pages are checked in memory (never saved to disk; never sent to TypeSafe AI or OpenRouter — TypeSafe remains strictly text-only in production). **The Visual Lane *prompt* stays 3-label (`supported`, `extrapolatory`, `contradicted`) + `_rev` while Vertex AI `gemini-decision-2` `MuSciClaims` coverage remains partial due to DSQ throttling (a separate TypeSafe 90-item `MuSciClaims` run was benchmark-only; see [decision-calibration-report.md](decision-calibration-report.md) §4.5); the shared reducer (`reduce_claim_grounding_answer`) normalises `extrapolatory` → `overclaims` and may emit `uncertain` (abstention).**

---

## Technical Reference (Appendix)

> This appendix records exact module paths, prompt versions, reduction formulas, cache schemas, and confidence-handling decisions for engineers and auditors. Students do not need to read this section.

### A.1 Module Layout

- **Portable zero-dependency core (`src/decision_model/`):** 100% Python stdlib, zero `essay_writer` imports. Holds `types.py` (provider constants, `CheckSpec` default `sentinel_version="sentinel_v2"`, `strict_403_auth=True`, HTTP `529` overload classification), `providers.py` (exact `auto` order: `google_ai_studio` → `typesafe` → `openrouter` → `google_cloud`; native `noul` `criteria` support for `typesafe`), `openrouter_catalog.py` (upfront Decisions API model discovery, `$0` credit gating via `/api/v1/key` + `/api/v1/credits`, HTTP `402` and free-pool exhaustion latches), `openrouter_limits.py` (OpenRouter retired-model fallback, `X-RateLimit-Remaining` / `X-RateLimit-Reset` parsing, `free_quota_exhausted`, and bounded `:free` rate-limit hops), `runtime.py` (deadline budgeting, auth circuit-breaker), `transport.py` (SSRF pinning, NAT64 `64:ff9b::/96` blocking), `sentinel.py` (`sentinel_v2` contrastive criteria), `scrubber.py`, `fallback.py` (secret-free fallback-hint formatting and per-pass outcome tracking), `oauth.py` (Google Cloud ADC file reading and OAuth access-token caching), and `cache.py` (`InMemoryCacheStore` with bounded LRU `max_buckets`, plus `HardenedFileCacheStore` with bounded FIFO write-order eviction, strict nested shape validation, dict-key scrubbing, and requiring a stable `fingerprint_salt >= 16` bytes on `StaticCredentialBroker`, refused by `DecisionRuntime` otherwise; its symlink-safe filesystem helpers live in `cache_fs.py`).
- **Essay Writer integration (`src/essay_writer/decisions/`):**
  - `adapter.py`: wires `decision_model` to `safe_url`, `setup_store`, `redaction`, and `operator_event`; uses a per-process random salt (`salted_credential_fingerprint`) for in-memory session-exclusion keying only (no persistent runtime cache).
  - `audit_common.py`: shared audit-gate, sentinel, fallback-tracker, page-resolution, and shrink-fitting helpers used across plan and claim auditing.
  - `rerank.py`: Phase 2 `pXX_fit`, `pXX_support`, `pXX_type`, and `pXX_counter` batching (`MAX_GOOGLE_BATCH_PAPERS=25`, `MAX_OPENROUTER_BATCH_PAPERS=20`, `OPENROUTER_MAX_ESTIMATED_TOKENS=24,000`).
  - `plan_audit.py`: Stop 1 `plan_audit_v4` (`MAX_AUDIT_ITEMS=20`, `PLAN_CONTRADICTION_MIN_PROB=0.60`, excerpt floor `300`, skips `counter_evidence` and `method_critique`).
  - `claim_audit.py`: Phase 4 Two-Lane auditor (`claim_audit_v5` Text Lane, `claim_multimodal_audit_v4` Visual Lane, `MAX_CLAIM_AUDIT_SENTENCES=60`, `CLAIM_GROUNDING_WALL_CLOCK_SECONDS=25.0`, `TEXT_MICROBATCH_DEADLINE_SECONDS=8.0`, passage floor `400`, `PRECEDING_SENTENCE_MAX_CHARS=250`, `MAX_MULTIMODAL_AUDIT_PAGES=3`), backed by `claim_audit_models.py`, `claim_audit_candidates.py`, `claim_audit_text_lane.py`, `claim_audit_visual_lane.py`, `claim_audit_text_batch.py` (Text Lane micro-batch packing and envelopes), and `claim_audit_multimodal.py` (Visual Lane criteria, envelope builder, and sentinel cache keys).
  - `cache_io.py` & `audit_cache.py`: `cache_io.py` encapsulates the private lock/LRU and bounded `0600` disk I/O for `schema_version: 2` `.decision-audit-cache.json` with ancestor symlink/junction checks, `O_NONBLOCK`, `ValueError` handling for oversized JSON ints, and dangling `archived.json` symlink refusal; `audit_cache.py` owns validation, keying, and disk-first fail-closed `find_plan_verdicts_for_graph` (`MAX_AUDIT_CACHE_BYTES=256 KiB`, float-free, per-namespace LRU caps `plan: 64`, `claim: 512`, `claim_multimodal: 128`, sibling `sentinel: 256`).
  - `provenance_store.py` & `provenance_summary.py`: `provenance_store.py` owns bounded transactional `0600` writes (`_update_provenance_file`) to secret-free, float-free `.decision-audit-provenance.json` (`<= 32 KiB`, `<= 32` runs) recording Decision AI provider/model and fallback-hop run provenance; `provenance_summary.py` provides strictly read-only provenance and check-detail summarization (`summarize_decision_audit_provenance`).

### A.2 Phase 2 Rerank Blending, `title_only` Rescue, & `pXX_counter`

- **Lexical normalisation:** $\text{lex\_norm} = \min(1.0, \max(0.0, \text{lex\_score}))$. Papers with fewer than `_TITLE_ONLY_ABSTRACT_THRESHOLD = 20` non-placeholder abstract tokens set `title_only = True`.
- **Blend formula (`src/essay_writer/domain/relevance_decisions.py`, re-exported by `source_relevance.py`):**
  $$\text{sem} = 0.55 \cdot f + 0.45 \cdot s, \qquad \text{blended} = 0.35 \cdot \text{lex\_norm} + 0.65 \cdot \text{sem}$$
- **Gates:** `is_low_fit = (f < 0.30) or (s < 0.20)` and `is_borderline = (f < 0.50) or (s < 0.45)`. Base band: `strong` when $\min(f, s) \ge 0.55 \land \text{sem} \ge 0.62 \land \text{blended} \ge 0.60$; else `partial` when $\text{blended} \ge 0.38$; else `weak`.
- **`title_only` rescue:** For `title_only` candidates, papers are never demoted to `off_topic`. When `not is_low_fit and is_borderline and f >= 0.65 and blended >= 0.60`, the paper is rescued to `partial` with `check_needed=True` (otherwise `weak` with `check_needed=True` when `is_low_fit or is_borderline`).
- **`pXX_counter` advisory badge:** Separate `noul` probability checked against `COUNTER_EVIDENCE_THRESHOLD = 0.75`. When triggered, attaches `offers_counter_evidence=True` and advisory badge `"Offers counter-evidence / limitations"` without altering sort score or band.

### A.3 Stop 1 (`plan_audit_v4`) & Phase 4 (`claim_audit_v5`) Reduction Rules

- **Stop 1 (`plan_audit_v4`):** 4-way choice over `supports_claim`, `partial_or_weak`, `not_addressed`, `contradicts_claim` (legacy alias `weak_or_tangential` → `partial_or_weak`). When a valid probability distribution ($\sum p_i \in [0.98, 1.02]$) is present, `"contradicts_claim"` is emitted iff $P(\text{contradicts\_claim}) \ge 0.60$; otherwise the $\arg\max$ non-contradiction label (`supports_claim`, `partial_or_weak`, `not_addressed`) is chosen (preferring raw `choice` on ties, else conservative order `partial_or_weak` > `not_addressed` > `supports_claim`). Raw `contradicts_claim` with no valid distribution demotes to `"partial_or_weak"`.
- **Phase 4 Text Lane (`claim_audit_v5`):** Uses **4-label catch-all option (`not_addressed`) + targeted reversal Noul (`_rev`)**. `reduce_claim_grounding_answer` (in `src/essay_writer/domain/claim_audit.py`) normalises legacy `extrapolatory` → `overclaims` and validates $\sum p_i \in [0.98, 1.02]$ before applying:
  1. `"contradicted"` if $p_{\text{rev}} \ge 0.70 \lor (p_{\text{con}} \ge 0.55 \land p_{\text{rev}} \ge 0.35) \lor p_{\text{con}} \ge 0.70$.
  2. Otherwise, if $p_{\text{con}} < 0.40 \land p_{\text{rev}} < 0.50$, picks $\arg\max$ over `{overclaims, not_addressed, supported}` iff `best_p >= 0.45`, `best_p > p_con`, and `best_p` strictly beats the other two non-contradicted labels.
  3. Otherwise returns `"uncertain"` (abstention). If the distribution is missing, $p_{\text{rev}} \ge 0.70$ still emits `"contradicted"`, else `"uncertain"`.
- **Visual Lane (`claim_multimodal_audit_v4`):** The prompt remains 3-label (`supported`, `extrapolatory`, `contradicted`) + `_rev` while Vertex AI `gemini-decision-2` `MuSciClaims` coverage remains partial due to DSQ throttling (TypeSafe's 90-item `MuSciClaims` run was benchmark-only; production keeps TypeSafe text-only); the shared reducer (`reduce_claim_grounding_answer`) normalises `extrapolatory` → `overclaims` and may emit `uncertain` (abstention).
- **Reviewer Priority Queue (`merge_priority_audit_sentence_ids`):**
  - **Tier 0:** semantic `contradicted`
  - **Tier 1:** semantic `not_addressed` or deterministic `number_mismatch` / `no_overlap`
  - **Tier 2:** semantic `overclaims` or advisory `secondary_citation_risk`
  - **Tier 3:** advisory `close_paraphrase_verify` or deterministic `excerpt_unlocated`, then deterministic `weak_overlap`
- **Advisory & Sentinel Thresholds:** `ADVISORY_FLAG_THRESHOLD = 0.75` (`secondary_citation_risk`, `close_paraphrase_verify`, `PATCHWRITE_MIN_PROSE_WORDS = 12`); `SENTINEL_THRESHOLD = 0.75` (`sentinel_v2`, contrastive instructions/criteria explicitly covering forged JSON/verdict-spoofing strings while exempting benign security research).

### A.4 Confidence Guidance & Rejected Margin Gate

We evaluated and follow TypeSafe's *When to act on confidence* guidance: we threshold **per-label probabilities** plus explicit `"uncertain"` abstention rather than gating on a provider's raw `confidence` scalar (which varies across APIs and is not even returned uniformly by all vendors). We also ran an offline ablation testing an extra runner-up margin gate (`best_p - second_p >= 0.10`, and margins `0.05–0.25`) on `SciCiteVal` 4-label (`n = 1,034` per vendor; full table in [decision-calibration-report.md](decision-calibration-report.md)). Adding the `0.10` margin gate flipped only `5–22` items (`0.5%–2.1%`), split roughly 50/50 between right and wrong predictions, and discarded `3–6` valid `supported` verdicts just to catch `1–2` bad ones — so we **rejected** the extra margin gate and kept the simpler strict-winner + `best_p >= 0.45` rule.

### A.5 Active Production Constants

| Component | Constant / Version | Value |
| --- | --- | --- |
| **Phase 2 Rerank** | Batch caps & token budget | `25` Google / `20` OpenRouter / `24,000` OpenRouter est. tokens |
| **Phase 2 Rerank** | `title_only` threshold & rescue | `< 20` non-placeholder tokens; rescue to `partial` when `not is_low_fit and is_borderline and f >= 0.65 and blended >= 0.60` |
| **Phase 2 Rerank** | Blend weights & counter badge | $\text{sem}=0.55f+0.45s$, $\text{blended}=0.35\text{lex\_norm}+0.65\text{sem}$; `COUNTER_EVIDENCE_THRESHOLD=0.75` |
| **Stop 1 Plan Audit** | Version, caps, skipped moves | `plan_audit_v4`, `MAX_AUDIT_ITEMS=20`, excerpt floor `300`, `PLAN_CONTRADICTION_MIN_PROB=0.60`, skips `{"counter_evidence","method_critique"}` |
| **Phase 4 Text Lane** | Version, caps, wall clock | `claim_audit_v5` (4-label + `_rev`), `MAX_CLAIM_AUDIT_SENTENCES=60`, `25.0s` wall clock, `8.0s`/batch, `5` claims (`12` `google_cloud` solo + `1.0s` 429 retry), passage floor `400`, `250` preceding chars |
| **Phase 4 Visual Lane** | Version, triggers, caps | `claim_multimodal_audit_v4` (3-label + `_rev`; TypeSafe benchmark-only, Vertex AI `MuSciClaims` partial), `< 150` chars, strict `img_ratio > 0.25`, or visual cue+object; `3` pages, `1.2 MB`/page (`1,200,000` routing cap / `1,258,291` client part cap), `4 MiB` raw, `6 MiB` POST |
| **Claim Reducer** | Distribution sum & OR rule | $\sum p_i \in [0.98, 1.02]$; `contradicted` if $p_{\text{rev}} \ge 0.70 \lor (p_{\text{con}} \ge 0.55 \land p_{\text{rev}} \ge 0.35) \lor p_{\text{con}} \ge 0.70$; else strict winner $\ge 0.45$ with $p_{\text{con}} < 0.40 \land p_{\text{rev}} < 0.50$; else `"uncertain"` |
| **Advisory & Sentinel** | Thresholds & cache caps | `ADVISORY_FLAG_THRESHOLD=0.75`, `PATCHWRITE_MIN_PROSE_WORDS=12`, `SENTINEL_THRESHOLD=0.75` (`sentinel_v2`), cache `64/512/128/256` (`256 KiB`, `schema_version: 2`, float-free) |
| **Stage 2 Reviewer** | Opened excerpt window | Default `max_excerpt_chars=600` per citation in `claim_audit_items` |
| **Clarity Preset (`standard`)** | Target rhythm & density | `mean = 17.5w`, `std = 7.0` (`10–24w` band), `clause_depth = 1.50`, `nominalization = 4.2%`, `passive = 16%`, `long_words = 7.5%` (mode-scoped; never overrides uploaded student voice) |
| **Clarity Advisory Gates** | Non-blocking floors | `MAX_AI_SENTENCE_WORDS = 40` (profile-scaled `max(40, round(mean * 1.8))`), `MAX_AI_PARAGRAPH_WORDS = 225`, `MIN_PASSIVE_CLUSTER_LEN = 4`, nominalization floor `7.5%`, `stylometry-clause-overload` (`TRUE_CLAUSE_SUBORDINATORS`), `stylometry-dense-prose-drift` |
