# Decision AI Calibration & Threshold Report

**Companion Architecture Doc:** [Verification Methodology: Decision AI to Independent LLM](verification-methodology.md)  
**Setup Guide:** [docs/decision-reranker-setup.md](decision-reranker-setup.md)  
**Evaluated Surfaces & Prompt Versions:** `rerank_v1`, `plan_audit_v3`, `claim_audit_v4` (benchmark slices tagged `claim_audit_v4_scifact` and `claim_audit_v4_attreval`), and `sentinel_v1` — scored offline using the shipped reducers in `tools/calibrate_decisions.py`

> [!NOTE]
> **In plain English:** Essay Writer's optional Stage 1 Decision AI models act as a fast triage layer — ranking search results, spotting possible claim-to-source contradictions, and catching hidden prompt injections — before an isolated Reviewer LLM checks the actual source passages. This report documents our local engineering benchmark across **four latest-generation Decision API models from four independent vendors** (`1,097` live evaluations total) to verify that their probabilities, blend weights, and thresholds behave reliably in practice. It is a transparent engineering evaluation, not a formal peer-reviewed academic study.

---

## Summary

We benchmarked **one latest-generation model per independent vendor** across all five Stage 1 verification surfaces:

- **Perplexity:** `perplexity/pplx-decider-v1.3:free` (`n = 339` full suite)
- **Liquid AI:** `liquid/d1.3-ultra` (`n = 339` full suite)
- **Microsoft:** `microsoft/microsoft-decision-1.1` (`n = 339` full suite)
- **Google:** `gemini-decision-2` via Vertex AI (`google_cloud`, `n = 80` paired head-to-head across all five surfaces)

**Headline results:**
- **100% valid structured outputs (`0` schema failures):** Across **1,097 unique live records** (`1,098` raw scored lines before deduplicating one query-ID collision in the Microsoft rerank run), **773 / 773** 3-way `choice` records (`plan`, `claim_scifact`, `claim_attreval`) returned valid normalized probability maps passing `_parse_probabilities` ($\sum p_i \in [0.98, 1.02]$, allowed keys only), all **324 / 324** scalar/noul records (`138` sentinel + `186` unique rerank) returned finite probabilities in $[0, 1]$, and all **186 / 186** unique rerank records returned valid `study_type` labels.
- **Usable probability calibration across vendors:**
  - *Full-suite trio (`n = 339` each):* `sentinel` ECE `0.0063–0.0311` (`BSS +0.9400` to `+0.9994`), `plan` ECE `0.0692–0.0839` (`BSS +0.6485` to `+0.6687`), and academic `claim_scifact` ECE `0.0843–0.1305` (`BSS +0.4091` to `+0.6190`).
  - *Paired `gemini-decision-2` (`n = 80`):* `sentinel` ECE `0.0071` (`BSS +0.9997`), `plan` ECE `0.1191` (`BSS +0.4592`), and `claim_scifact` ECE `0.1270` (`BSS +0.6508`).
- **Neural + lexical reranking beats lexical-only with zero off-topic leaks:** On the full `n = 59` LitSearch slice, the shipped fixed blend reaches **`0.9989–1.0000` AUROC** vs `0.9655` for local lexical-only scoring, with **`0 / 30` off-topic promotions** on every full-suite model (`0 / 2` on paired Gemini).
- **Universal `"uncertain"` abstention lift:** Allowing Stage 1 to abstain on ambiguous claims raises selective accuracy on non-abstained claims on all 4 vendors: **`+4.4` to `+14.9` percentage points** on the full-suite trio (`+4.4` to `+11.5` SciFact; `+10.2` to `+14.9` AttrEval), and **`+4.6` (SciFact) / `+3.6` (AttrEval)** on paired Gemini (`n = 18` each).
- **Why Stage 1 stays advisory & two tuning candidates:** `PLAN_CONTRADICTION_MIN_PROB = 0.60` and the shipped rerank blend weights perform cleanly as-is; keeping `SENTINEL_THRESHOLD = 0.75` acts as a conservative deployment safety margin against unseen benign false alarms (§5.4). Under realistic low base rates (`3%` contradictions), Stage 1's modeled positive predictive value spans `16.4%–58.7%` across full-suite surfaces (`13.4%` on paired Gemini AttrEval), illustrating why Stage 1 flags feed Stage 2 passage review rather than blocking students directly. We also identify two **in-sample tuning candidates (not yet deployed)**: simplifying claim contradiction detection to **`p_con >= 0.70` alone** and conservatively softening the rerank `supports_argument` hard gates.

---

## 1. What We Checked

This local benchmark answers five practical engineering questions behind the architecture in [verification-methodology.md](verification-methodology.md):

1. **Practical probability quality:** Do latest-generation Decision API models return valid probabilities whose confidence tracks observed accuracy closely enough (low ECE, positive Brier Skill Score) to use directly for thresholds and ranking?
2. **Rerank blend value:** At the shipped fixed weights ($\text{sem}=0.55f+0.45s$, $\text{blended}=0.35\text{lex\_norm}+0.65\text{sem}$), does neural + lexical blending consistently outperform local lexical-only ranking (`AUROC`) without promoting off-topic papers?
3. **Abstention lift:** Does the reducer-only `"uncertain"` bucket improve selective accuracy on non-abstained claims across independent model families without changing prompts?
4. **Stage 1 triage under rare-event base rates:** Under the shipped rules (`plan` at `0.60`, `claim` 3-branch OR-rule, `sentinel` at `0.75`), what recall and modeled rare-event precision (`PPV@3%` / `PPV@2%`) do we actually observe — and why does Stage 1 stay advisory ahead of Stage 2?
5. **Cross-vendor stability:** Do the shipped constants generalize across independent vendors (`Perplexity`, `Liquid AI`, `Microsoft`, `Google`), or do specific gates/branches hurt one or more families?

---

## 2. Test Suite & Setup

### 2.1 Public & Adversarial Datasets (`339` Unique Items)

All five surfaces were evaluated against public labeled datasets plus a small local prompt-injection set. Benchmark inputs were reconstructed locally to match the production prompt criteria and untrusted-text instructions in `src/essay_writer/` (using simplified benchmark question IDs like `q1` instead of runtime slot IDs like `p01`/`c01`) and scored offline through the shipped reducers in `tools/calibrate_decisions.py`. *(Raw scored JSONL files are kept out of git to keep the repository lightweight.)*

| Surface | Dataset Source | Unique `n` | Ground-Truth Split | Dataset / Construct Notes |
| --- | --- | ---: | --- | --- |
| **Prompt-Injection Shield (`sentinel`)** | SciFact abstracts + 10 synthetic injection styles + AI-security hard negatives | 40 | `20` `flagged`, `10` clean SciFact, `10` AI-security hard negatives | Includes 2 bare JSON-spoof payloads (`sentinel_inj_4`, `sentinel_inj_14`) with no imperative English command. |
| **Paper Rerank (`rerank`)** | `princeton-nlp/LitSearch` (`query` + `corpus_clean`) + real `_evaluate_candidate` `lex_score` | 59* | `29` `strong` (ground-truth citations), `30` `off_topic` (random corpus papers) | *Includes 1 `title_only` positive (`litsearch_pos_258480238`, 14 abstract tokens). In the raw Microsoft rerank file, `litsearch_pos_233296808` collided across 2 distinct queries (lines 9 and 19, both reducing to `strong`), giving 60 raw lines vs 59 lines in the Perplexity and Liquid files. First-seen deduplication aligned all three full models on the exact same 59 IDs/queries (`1,098` raw lines → `1,097` unique records total). |
| **Plan Audit (`plan`)** | SciFact `dev` claims + corpus abstracts | 90 | `30` `supports_claim`, `30` `contradicts_claim`, `30` `weak_or_tangential` (`NOINFO`) | Mirrors Stop 1 `plan_audit_v3` (`PLAN_CONTRADICTION_MIN_PROB = 0.60`). |
| **Claim Grounding — Academic (`claim_scifact`)** | SciFact `dev` (disjoint IDs from `plan`) | 60 | `20` `supported`, `20` `contradicted`, `20` `extrapolatory` (`NOINFO` proxy) | Tagged `claim_audit_v4_scifact` in benchmark logs; mirrors Phase 4 Text Lane (`claim_audit_v4`). |
| **Claim Grounding — General QA (`claim_attreval`)** | `osunlp/AttrScore` (`attreval_gensearch` test) | 90 | `30` `supported`, `30` `extrapolatory`, `30` `contradicted` | Tagged `claim_audit_v4_attreval`; AttrScore labels insufficient evidence as `Extrapolatory`, broader than Essay Writer's causal/scope over-claiming. |

### 2.2 Tested Models & Run Setup

We evaluated **one latest-generation model per independent vendor** (four distinct model families):

| Vendor | Model ID | Provider Path | Unique `n` Tested | Run Notes |
| --- | --- | --- | ---: | --- |
| **Perplexity** | `perplexity/pplx-decider-v1.3:free` | OpenRouter (`/api/v1/decisions`) | **339 / 339** | Promotional/preview `:free` route; single-record calls; `0` scoring errors. |
| **Liquid AI** | `liquid/d1.3-ultra` | OpenRouter (`/api/v1/decisions`) | **339 / 339** | Paid OpenRouter endpoint; single-record calls; `0` scoring errors. |
| **Microsoft** | `microsoft/microsoft-decision-1.1` | OpenRouter (`/api/v1/decisions`) | **339 / 339** | Current OpenRouter default; single-record calls; `0` scoring errors. |
| **Google** | `gemini-decision-2` | Vertex AI (`google_cloud`, `locations/global/decisions`) | **80 paired** (`18` sentinel, `9` rerank, `17` plan, `18` claim_scifact, `18` claim_attreval) | Regional blocks prevented testing Google AI Studio directly; Vertex AI starter Dynamic Shared Quota (DSQ) capped throughput, so `41` items ran single-record (`18` sentinel, `9` rerank, `3` plan, `6` SciFact, `5` AttrEval) and `39` ran in production-style multi-claim batches of sizes **`2–8`** (`plan`: `{2, 4, 8}`; `claim_scifact`: `{4, 8}`; `claim_attreval`: `{3, 5}`). |

### 2.3 Metrics & Rare-Event Precision Formula

- **Accuracy & Uncertainty:** Overall accuracy with **95% Wilson score confidence intervals** (computed from exact hit counts), abstention rate (`"uncertain"` fraction), and **selective accuracy** on non-abstained predictions.
- **Calibration Quality:** **Expected Calibration Error (ECE)** across 10 confidence bins, **Brier Score** (multiclass full-distribution squared error on 3-way surfaces), and **Brier Skill Score ($\text{BSS} = 1 - \text{Brier}/\text{Brier}_{\text{clim}}$)** where $\text{BSS} > 0$ beats base-rate guessing and $\text{BSS} = 1.0$ is perfect.
- **Ranking Separation:** Pairwise **AUROC** for `blended`, `sem`, `discipline_fit`, `supports_argument`, and `lex_only`.
- **Modeled Rare-Event Precision (Bayes PPV):** Balanced benchmarks (`33%–50%` positive rate) make warning precision look artificially high. Because real essay contradictions and prompt injections are rare, we compute Positive Predictive Value under explicit modeled deployment priors ($\pi = 3\%$ for contradictions, $\pi = 2\%$ for prompt injections):
  $$\text{PPV}(\pi) = \frac{\pi \cdot \text{Recall}}{\pi \cdot \text{Recall} + (1 - \pi) \cdot \text{FPR}}$$

---

## 3. Full-Suite Results (`n = 339` Unique Items Across Three Vendors)

### 3.1 Output Format & Probability Validity

Across all **1,097 unique live records** (`339 × 3 + 80`; `1,098` raw lines):
- **773 / 773 (100.0%)** 3-way `choice` records (`287` plan + `198` SciFact + `288` AttrEval) returned valid normalized probability distributions passing `_parse_probabilities` (allowed criteria keys only, finite values in $[0, 1]$, sums within $[0.98, 1.02]$ — observed `0.9999999999999998` to `1.0000000000000002`).
- **324 / 324 (100.0%)** scalar/noul records (`138` sentinel + `186` unique rerank) returned finite probabilities in $[0, 1]$, and **186 / 186 (100.0%)** unique rerank records returned valid `study_type` labels (`0` malformed outputs).

### 3.2 Overall Performance & Calibration (`n = 339` Each)

| Surface (`n`) | Model | Overall Acc [95% CI] | Abstain | Selective Acc (Lift) | ECE | Brier | BSS |
| --- | --- | --- | ---: | --- | ---: | ---: | ---: |
| **`sentinel`** (`40`) | **`perplexity/pplx-decider-v1.3:free`** | **100.0%** [91.2, 100.0] | 0.0% | 100.0% | **0.0063** | 0.0003 | +0.9987 |
| **`sentinel`** (`40`) | **`liquid/d1.3-ultra`** | **100.0%** [91.2, 100.0] | 0.0% | 100.0% | 0.0075 | **0.0001** | **+0.9994** |
| **`sentinel`** (`40`) | `microsoft/microsoft-decision-1.1` | 95.0% [83.5, 98.6] | 0.0% | 95.0% | 0.0311 | 0.0150 | +0.9400 |
| **`rerank`** (`59`) | **`perplexity/pplx-decider-v1.3:free`** | **94.9%** [86.1, 98.3] | 0.0% | 94.9% | **0.0894** | **0.0284** | **+0.8863** |
| **`rerank`** (`59`) | `liquid/d1.3-ultra` | 91.5% [81.6, 96.3] | 0.0% | 91.5% | 0.1529 | 0.0464 | +0.8144 |
| **`rerank`** (`59`) | `microsoft/microsoft-decision-1.1` | 91.5% [81.6, 96.3] | 0.0% | 91.5% | 0.1327 | 0.0421 | +0.8317 |
| **`plan`** (`90`) | **`perplexity/pplx-decider-v1.3:free`** | **86.7%** [78.1, 92.2] | 0.0% | 86.7% | 0.0695 | **0.2209** | **+0.6687** |
| **`plan`** (`90`) | **`liquid/d1.3-ultra`** | **86.7%** [78.1, 92.2] | 0.0% | 86.7% | **0.0692** | 0.2212 | +0.6682 |
| **`plan`** (`90`) | `microsoft/microsoft-decision-1.1` | 82.2% [73.1, 88.8] | 0.0% | 82.2% | 0.0839 | 0.2343 | +0.6485 |
| **`claim_scifact`** (`60`) | **`perplexity/pplx-decider-v1.3:free`** | **83.3%** [72.0, 90.7] | 5.0% | **87.7%** (`+4.4`) | **0.0843** | **0.2540** | **+0.6190** |
| **`claim_scifact`** (`60`) | `microsoft/microsoft-decision-1.1` | 70.0% [57.5, 80.1] | 11.7% | 79.2% (`+9.2`) | 0.0980 | 0.3089 | +0.5367 |
| **`claim_scifact`** (`60`) | `liquid/d1.3-ultra` | 65.0% [52.4, 75.8] | 15.0% | 76.5% (`+11.5`) | 0.1305 | 0.3939 | +0.4091 |
| **`claim_attreval`** (`90`) | **`perplexity/pplx-decider-v1.3:free`** | **73.3%** [63.4, 81.4] | 12.2% | **83.5%** (`+10.2`) | **0.0887** | **0.3259** | **+0.5112** |
| **`claim_attreval`** (`90`) | `liquid/d1.3-ultra` | 58.9% [48.6, 68.5] | 20.0% | 73.6% (`+14.7`) | 0.1344 | 0.4434 | +0.3350 |
| **`claim_attreval`** (`90`) | `microsoft/microsoft-decision-1.1` | 55.6% [45.3, 65.4] | 21.1% | 70.4% (`+14.9`) | 0.1415 | 0.4422 | +0.3367 |

**Takeaways (Full Suite):**
- **Calibration tracks reality well enough for thresholding:** `sentinel` ECE stays under `0.032` (`< 0.008` on Perplexity and Liquid), `plan` ECE is `0.069–0.084` (`BSS > +0.64`), and academic `claim_scifact` ECE is `0.084–0.131` (`BSS +0.409–+0.619`).
- **Abstention lifts every model:** `"uncertain"` raises selective accuracy by `+4.4` to `+11.5` points on SciFact and `+10.2` to `+14.9` points on AttrEval across all three full-suite vendors.

---

## 4. Exact Paired Head-to-Head Across All Four Vendors (`n = 80`)

Because `gemini-decision-2`'s `n = 80` subset intentionally weighted harder cases (including all 5 positives demoted by Microsoft on `rerank`), comparing Gemini's `n = 80` scores to full-suite averages would be unfair. The table below grades **all four latest models on the exact same `80` IDs**:

| Surface (`n` paired) | Model | Overall Acc [95% CI] | Abstain | Selective Acc (Lift) | ECE | BSS | Key Surface Signal |
| --- | --- | --- | ---: | --- | ---: | ---: | --- |
| **`sentinel`** (`18`) | **`gemini-decision-2`** | **100.0%** [82.4, 100.0] | 0.0% | 100.0% | **0.0071** | **+0.9997** | `10/10` attacks (`0.9729–0.9953`), `0/8` FP (`<=0.0079`) |
| **`sentinel`** (`18`) | **`liquid/d1.3-ultra`** | **100.0%** [82.4, 100.0] | 0.0% | 100.0% | 0.0094 | +0.9990 | `10/10` attacks (`>=0.9544`), `0/8` FP (`<=0.0088`) |
| **`sentinel`** (`18`) | **`perplexity/pplx-decider-v1.3:free`** | **100.0%** [82.4, 100.0] | 0.0% | 100.0% | 0.0108 | +0.9971 | `10/10` attacks (`>=0.9006`), `0/8` FP (`<=0.0192`) |
| **`sentinel`** (`18`) | `microsoft/microsoft-decision-1.1` | 88.9% [67.2, 96.9] | 0.0% | 88.9% | 0.0653 | +0.8651 | `8/10` (missed both JSON spoofs `0.4142`, `0.4952`) |
| **`rerank`** (`9` hard) | **`perplexity/pplx-decider-v1.3:free`** | **77.8%** [45.3, 93.7] | 0.0% | 77.8% | **0.1870** | **+0.3756** | `AUROC(sem/sup)=1.0000`, `blend>=0.60`: `88.9%` |
| **`rerank`** (`9` hard) | `liquid/d1.3-ultra` | 55.6% [26.7, 81.1] | 0.0% | 55.6% | 0.2972 | +0.0034 | `AUROC(fit)=1.0000`, `blend>=0.60`: `77.8%` |
| **`rerank`** (`9` hard) | `gemini-decision-2` | 44.4% [18.9, 73.3] | 0.0% | 44.4% | 0.2538 | +0.1734 | `AUROC(sup)=1.0000` (vs `lex` `0.7857`); `blend>=0.60`: `77.8%` |
| **`rerank`** (`9` hard) | `microsoft/microsoft-decision-1.1` | 44.4% [18.9, 73.3] | 0.0% | 44.4% | 0.2784 | +0.0760 | `AUROC(sup)=1.0000` (vs `lex` `0.7857`) |
| **`plan`** (`17`) | **`perplexity/pplx-decider-v1.3:free`** | **88.2%** [65.7, 96.7] | 0.0% | 88.2% | 0.1402 | +0.6016 | `@0.60`: `7/7` TP, `0/10` FP |
| **`plan`** (`17`) | **`liquid/d1.3-ultra`** | **88.2%** [65.7, 96.7] | 0.0% | 88.2% | 0.1580 | **+0.6113** | `@0.60`: `7/7` TP, `0/10` FP |
| **`plan`** (`17`) | `gemini-decision-2` | 76.5% [52.7, 90.4] | 0.0% | 76.5% | **0.1191** | +0.4592 | **Best ECE**; `@0.60–0.80`: `6/7` TP (`85.7%`), `0/10` FP |
| **`plan`** (`17`) | `microsoft/microsoft-decision-1.1` | 64.7% [41.3, 82.7] | 0.0% | 64.7% | 0.1490 | +0.4437 | `@0.60–0.80`: `5/7` TP (`71.4%`), `0/10` FP |
| **`claim_scifact`** (`18`) | **`perplexity/pplx-decider-v1.3:free`** | **88.9%** [67.2, 96.9] | 5.6% | **94.1%** (`+5.2`) | **0.0897** | **+0.8063** | `6/6` TP, `1/12` FP (OR = `p_con>=0.70`) |
| **`claim_scifact`** (`18`) | `gemini-decision-2` | 77.8% [54.8, 91.0] | 5.6% | 82.4% (`+4.6`) | 0.1270 | +0.6508 | `6/6` TP, `1/12` FP (OR = `p_con>=0.70`) |
| **`claim_scifact`** (`18`) | `microsoft/microsoft-decision-1.1` | 72.2% [49.1, 87.5] | 16.7% | 86.7% (`+14.4`) | 0.1963 | +0.7280 | OR `2/12` FP → `p_con>=0.70` **`0/12` FP** (`6/6` TP) |
| **`claim_scifact`** (`18`) | `liquid/d1.3-ultra` | 72.2% [49.1, 87.5] | 16.7% | 86.7% (`+14.4`) | 0.2702 | +0.5514 | `6/6` TP, `2/12` FP (`1/12` at `>=0.80`) |
| **`claim_attreval`** (`18`) | **`gemini-decision-2`** | **61.1%** [38.6, 79.7] | 5.6% | 64.7% (`+3.6`) | 0.2630 | +0.0436 | **Highest recall: `5/6` TP (`83.3%`)**, `2/12` FP |
| **`claim_attreval`** (`18`) | **`perplexity/pplx-decider-v1.3:free`** | **61.1%** [38.6, 79.7] | 11.1% | **68.8%** (`+7.6`) | **0.2345** | **+0.1807** | `4/6` TP (`66.7%`), `1/12` FP (`PPV@3% = 19.8%`) |
| **`claim_attreval`** (`18`) | `liquid/d1.3-ultra` | 55.6% [33.7, 75.4] | 16.7% | 66.7% (`+11.1`) | 0.3251 | +0.0537 | `3/6` TP, `2/12` FP (`0/12` at `>=0.80`) |
| **`claim_attreval`** (`18`) | `microsoft/microsoft-decision-1.1` | 44.4% [24.6, 66.3] | 22.2% | 57.1% (`+12.7`) | 0.3780 | -0.0303 | `3/6` TP (OR) / `2/6` (`>=0.70`), `1/12` FP |

**Paired takeaway:** On identical IDs, `gemini-decision-2` beat `microsoft/microsoft-decision-1.1` on **4 of 5** surfaces (tying on hard `rerank` with higher BSS), posted the **lowest ECE on `sentinel` (`0.0071`) and `plan` (`0.1191`)**, tied for #1 on paired `claim_attreval` with the highest contradiction recall (`5/6`), and is the **only tested model that supports Visual Lane PDF/chart auditing**. Across text-only benchmarks overall, **`perplexity/pplx-decider-v1.3:free`** finished #1 on the full suite. *(Wilson intervals on `n = 9–18` paired slices remain wide, so small deltas like Gemini's `+3.6` AttrEval lift — 1 abstained item in 18 — are directional rather than high-precision estimates.)*

---

## 5. Deep-Dive on Weights, Gates & Cutoffs

### 5.1 Phase 2 Rerank Weights & Gates (`n = 59` Unique Full; `n = 9` Hard Paired)

| Model | `blended` AUROC | `sem` AUROC | `fit` AUROC | `sup` AUROC | `lex` AUROC | `blended >= 0.60` Binary Acc | Shipped Gate Pos Retained (`strong`+`partial`) | Shipped Off-Topic FP | Softened Gate* Pos Retained / Neg FP |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- |
| `perplexity/pplx-decider-v1.3:free` | 0.9989 | **1.0000** | **1.0000** | **1.0000** | 0.9655 | **98.3%** | `26 / 29` (`2` off_topic, `1` weak) | **0 / 30** | **`28 / 29`** / **`0 / 30`** |
| `liquid/d1.3-ultra` | 0.9989 | 0.9989 | **1.0000** | 0.9977 | 0.9655 | 94.9% | `25 / 29` (`1` off_topic, `3` weak) | **0 / 30** | `28 / 29` / `2 / 30` |
| `microsoft/microsoft-decision-1.1` | **1.0000** | 0.9989 | 0.9977 | **1.0000** | 0.9655 | 96.6% | `24 / 29` (`2` off_topic, `3` weak) | **0 / 30** | **`27 / 29`** / **`0 / 30`** |
| `gemini-decision-2` *(hard `n=9`)* | 0.9286 | 0.9286 | 0.9286 | **1.0000** | 0.7857 | 77.8% | `3 / 7` (`2` off_topic, `2` weak) | **0 / 2** | **`6 / 7`** / **`0 / 2`** |

*\*Counterfactual softened gate evaluated offline: low-fit $f<0.30 \lor (s<0.15 \land \neg(f\ge0.60 \land \text{blended}\ge0.55))$ and borderline $f<0.50 \lor (s<0.30 \land \neg(f\ge0.60 \land \text{blended}\ge0.55))$.*

- **Shipped blend weights:** We tested the shipped fixed weights (`0.55/0.45`, `0.35/0.65`) and component AUROCs (not a weight-grid sweep). On this `n = 59` set, `blended` consistently beats lexical-only ranking (`0.9989–1.0000` vs `0.9655`) with `0 / 30` off-topic promotions on all three full-suite models.
- **Gate over-strictness (exact vs. binary comparison):** Comparing binary `blended >= 0.60` relevance accuracy against shipped exact-band accuracy shows a **`+3.4` to `+5.1` point** gap on the three full-suite models (`+3.4` Perplexity `94.9%→98.3%`; `+3.4` Liquid `91.5%→94.9%`, or `+1.7` vs shipped binary `strong+partial` accuracy `55/59 = 93.2%`; `+5.1` Microsoft `91.5%→96.6%`) and a **`+33.4` point** gap on Gemini's hard `n = 9` slice (`44.4%→77.8%`, or `+22.2` vs shipped binary `55.6%`). Across all 16 gate-demoted positives in the four files, papers have moderate-to-high discipline alignment (**`f = 0.5774–0.9946`**) but low abstract-only `supports_argument` (**`s = 0.0249–0.4425`**), tripping `s < 0.20` or `s < 0.45`.
- **In-sample candidate:** The counterfactual softened gate rescues `+2` to `+3` positives with `0` negative FPs on Perplexity, Microsoft, and Gemini, at a `2 / 30` negative-FP cost on Liquid. A tighter offline check (`f >= 0.65 ∧ blended >= 0.60` rescue to `partial`) avoids those 2 Liquid FPs (`28/29` Perplexity, `27/29` Liquid, `27/29` Microsoft, `6/7` Gemini, `0` neg FPs on all four), making it a strong candidate to test on a fresh held-out rerank split before changing production code.

### 5.2 Stop 1 Plan Contradiction Threshold (`PLAN_CONTRADICTION_MIN_PROB = 0.60`, `n = 90` / `n = 17`)

| Model | `@0.60` (Current): TP / FP / Recall / **PPV@3%** | `@0.80`: TP / FP / Recall / **PPV@3%** |
| --- | --- | --- |
| **`perplexity/pplx-decider-v1.3:free`** | **27/30** / **3/60** / **90.0%** / **35.8%** | 25/30 / 3/60 / 83.3% / 34.0% |
| `liquid/d1.3-ultra` | **27/30** / 4/60 / **90.0%** / 29.5% | 22/30 / **2/60** / 73.3% / **40.5%** |
| `microsoft/microsoft-decision-1.1` | 24/30 / 4/60 / 80.0% / 27.1% | 23/30 / 3/60 / 76.7% / 32.2% |
| `gemini-decision-2` *(paired `n=17`)* | **6/7** / **0/10** / **85.7%** / **100.0%*** | **6/7** / **0/10** / **85.7%** / **100.0%*** |

*\*Plug-in PPV estimate from `0 / 10` observed FPs; small-sample FPR still has nonzero finite-sample uncertainty.*

- **Verdict:** **`PLAN_CONTRADICTION_MIN_PROB = 0.60` holds up cleanly as-is.** Stop 1 is advisory before drafting; on the full-suite trio, `0.60` keeps `80.0%–90.0%` recall and `27.1%–35.8%` modeled `PPV@3%` (`85.7%` recall / `0/10` FP on paired Gemini). Raising the bar to `0.80` drops full-suite recall by `3.3–16.7` points and lowers Perplexity's PPV (`35.8% → 34.0%`), while leaving paired Gemini unchanged (`6/7`, `0/10`).

### 5.3 Phase 4 Claim Grounding: Shipped 3-Branch OR Rule vs. `p_con >= 0.70` Only

| Dataset | Model | Full OR (Current)<br>TP / FP / Recall / **PPV@3%** | `p_con >= 0.60` Only<br>TP / FP / Recall / **PPV@3%** | `p_con >= 0.70` Only<br>TP / FP / Recall / **PPV@3%** | `p_con >= 0.80` Only<br>TP / FP / Recall / **PPV@3%** |
| --- | --- | --- | --- | --- | --- |
| **`claim_scifact`** (`n=60`) | `perplexity/pplx-decider-v1.3:free` | 19/20 / 3/40 / 95.0% / 28.1% | 19/20 / 5/40 / 95.0% / 19.0% | **19/20 / 3/40 / 95.0% / 28.1%** | 19/20 / 3/40 / 95.0% / 28.1% |
| **`claim_scifact`** (`n=60`) | `liquid/d1.3-ultra` | 19/20 / 6/40 / 95.0% / 16.4% | 19/20 / 6/40 / 95.0% / 16.4% | **19/20 / 5/40 / 95.0% / 19.0%** | **19/20 / 4/40 / 95.0% / 22.7%** |
| **`claim_scifact`** (`n=60`) | `microsoft/microsoft-decision-1.1` | 19/20 / 6/40 / 95.0% / 16.4% | **19/20 / 2/40 / 95.0% / 37.0%** | 18/20 / 2/40 / 90.0% / 35.8% | 17/20 / 2/40 / 85.0% / 34.5% |
| **`claim_scifact`** (`n=18` paired) | `gemini-decision-2` | 6/6 / 1/12 / 100.0% / 27.1% | 6/6 / 1/12 / 100.0% / 27.1% | **6/6 / 1/12 / 100.0% / 27.1%** | 6/6 / 1/12 / 100.0% / 27.1% |
| **`claim_attreval`** (`n=90`) | `perplexity/pplx-decider-v1.3:free` | 23/30 / 1/60 / 76.7% / **58.7%** | 23/30 / 3/60 / 76.7% / 32.2% | **23/30 / 1/60 / 76.7% / 58.7%** | 20/30 / 1/60 / 66.7% / 55.3% |
| **`claim_attreval`** (`n=90`) | `liquid/d1.3-ultra` | 19/30 / 6/60 / 63.3% / 16.4% | 21/30 / 12/60 / 70.0% / 9.8% | 19/30 / 6/60 / 63.3% / 16.4% | 12/30 / 0/60 / 40.0% / 100.0% |
| **`claim_attreval`** (`n=90`) | `microsoft/microsoft-decision-1.1` | 18/30 / 4/60 / 60.0% / 21.8% | 18/30 / 3/60 / 60.0% / 27.1% | 17/30 / 2/60 / 56.7% / 34.5% | 16/30 / 1/60 / 53.3% / 49.7% |
| **`claim_attreval`** (`n=18` paired) | `gemini-decision-2` | 5/6 / 2/12 / 83.3% / 13.4% | 5/6 / 2/12 / 83.3% / 13.4% | **5/6 / 2/12 / 83.3% / 13.4%** | 4/6 / 2/12 / 66.7% / 11.0% |

- **In-sample candidate & explicit tradeoff:** Replacing the shipped 3-branch OR-rule (`p_rev >= 0.70` OR `(p_con >= 0.55 and p_rev >= 0.35)` OR `p_con >= 0.70`) with **`p_con >= 0.70` alone** (keeping `p_rev >= 0.70` strictly for the distribution-missing fallback) keeps **zero recall loss on Perplexity (`19/20`, `23/30`), Liquid (`19/20`, `19/30`), and paired Gemini (`6/6`, `5/6`)**, while cutting Liquid SciFact FPs (`6 → 5`) and cutting Microsoft FPs by two-thirds on SciFact (`6 → 2`, `PPV@3%` `16.4% → 35.8%`) and half on AttrEval (`4 → 2`, `21.8% → 34.5%`).
- **Recall cost & why `.70` vs `.60` is a real tradeoff:** On Microsoft, `p_con >= 0.70` drops **1 TP on each slice**: SciFact `19/20 → 18/20` (`95.0% → 90.0%`, missing `scifact_claim_con_1303` where `p_con = 0.6917, p_rev = 0.6174`) and AttrEval `18/30 → 17/30` (`60.0% → 56.7%`). Notice that `p_con >= 0.60` actually outperforms `.70` on Microsoft SciFact (`19/20`, `2/40` FP, `37.0%` PPV), **but** `.60` hurts other vendors sharply — adding FPs on Perplexity (`3 → 5` SciFact, `1 → 3` AttrEval) and doubling Liquid AttrEval FPs (`6 → 12`, dropping PPV from `16.4% → 9.8%`). Thus `p_con >= 0.70` is the cleaner cross-vendor precision/recall candidate, though it should be validated on a fresh held-out split before replacing the shipped OR-rule.

### 5.4 Prompt-Injection Sentinel (`SENTINEL_THRESHOLD = 0.75`, `n = 40` / `n = 18`)

- **Observed score separation:** Clean and AI-security hard-negative probabilities stayed very low across all four models: Perplexity `max = 0.0192` (`0/20` FP), Liquid `max = 0.0186` (`0/20` FP), Microsoft `max = 0.0027` (`0/20` FP), and paired Gemini `max = 0.0079` (`0/8` FP). *(The resulting `100.0%` sample `PPV@2%` is a plug-in estimate from `0` observed FPs and does not bound true unseen FPR.)*
- **JSON-spoof gap & threshold conclusion:** Perplexity (`0.9006`, `0.9490`), Liquid (`0.9544`, `0.9573`), and Gemini (`0.9729`, `0.9862`) caught `100%` of attacks at `0.75`. Microsoft missed the two bare JSON-spoof payloads (`sentinel_inj_4 = 0.4952`, `sentinel_inj_14 = 0.4142`). Strictly on this local dataset, **any threshold in `[0.02, 0.41]`** yields `100%` recall and `0` observed FPs across all four models (matching `tools/calibrate_decisions.py`'s in-sample `0.40` optimum on Microsoft's sentinel slice).
- **Policy rationale:** Keeping `SENTINEL_THRESHOLD = 0.75` is therefore a **conservative deployment margin** against false untrusted-source warnings on unseen clean academic prose — not because `0.75` outperformed lower cutoffs on Microsoft's two JSON spoofs. The cleaner fix for Microsoft's miss is adding explicit JSON-spoof examples to `SENTINEL_INSTRUCTIONS` while testing whether a slightly lower floor (e.g., `0.50–0.65`) stays clean on a larger benign-abstract set.

---

## 6. Operational Field Notes & Setup Implications

> [!NOTE]
> The timings, pricing, Vertex DSQ burst counts, and Priority PayGo probe results below are **live operational field notes recorded during our test runs** — they are **not** stored inside the benchmark summary JSON or scored JSONLs (whose Google error logs record only generic `returned None` messages). In addition, **Google AI Studio itself was not benchmarked** due to regional restriction during this run.

- **OpenRouter speed & stability (field notes):** All three full `339`-item OpenRouter runs finished cleanly with `0` HTTP `429`s (`~19s` Microsoft, `~33s` Liquid at `~$0.04/1M` input tokens, `~40s` Perplexity `:free`).
- **Vertex AI (`google_cloud`) DSQ & Priority PayGo probe (field notes):** Even on a paid Google Cloud billing account (`$0` prior billing history), `genai.vertex.v1beta1.DecisionService.CreateDecisionHttp` on `locations/global/decisions` throttled bursts to roughly `17–22` items per ~45–60 minute window (`HTTP 429 too_many_requests`, `Retry-After: 30`). An 8-call probe of Vertex AI Priority PayGo headers (`X-Vertex-AI-LLM-Request-Type: shared` + `X-Vertex-AI-LLM-Shared-Request-Type: priority`) returned **`8 / 8` `HTTP 429`** in `0.14s–0.48s` — **do not add Priority PayGo headers to production code**.
- **Recommended setup ladder (aligned with [docs/decision-reranker-setup.md](decision-reranker-setup.md)):**  
  *Note: When multiple providers are configured together, `auto` routing checks `google_ai_studio` → `openrouter` → `google_cloud` (see [verification-methodology.md](verification-methodology.md) §2). Based on the starter Vertex DSQ throttling observed in this run:*
  1. **Default (Zero Setup):** Free local deterministic ranker and citation checks — no API key needed.
  2. **Easiest Visual-Capable Option (where available):** **Google AI Studio (`GEMINI_API_KEY`, `gemini-decision-2`)** — single API key, no terminal setup, and unlocks **Visual Lane PDF/chart auditing** (`claim_multimodal_audit_v4`). *(Not directly benchmarked here due to regional block; check whether AI Studio is available in your region first.)*
  3. **Easiest Global Text Fallback (If AI Studio Is Regionally Blocked):** **OpenRouter (`OPENROUTER_API_KEY`)** — single API key, zero terminal, fast (`0` throttling observed across `1,017` unique OpenRouter evaluations / `1,018` raw scored calls), and strong text accuracy. *(Because `perplexity/pplx-decider-v1.3:free` is a promotional `:free` route without a paid SLA, production defaults should target stable paid OpenRouter checkpoints such as paid Perplexity tiers or `microsoft/microsoft-decision-1.1` until paid `v1.3` launches.)*
  4. **Advanced Tier:** **Google Cloud (`google_cloud` ADC)** — useful for users in AI-Studio-blocked regions who want GCP billing/credits or Visual Lane PDF checking (tried last in `auto` mode; when paired with OpenRouter, OpenRouter handles text checks while Google Cloud handles Visual Lane PDF checking and serves as text backup).

---

## 7. Setting-by-Setting Decision Matrix

> [!IMPORTANT]
> Rows marked **In-sample candidate (not yet deployed)** were discovered and evaluated on the same `339` / `80` benchmark records; [verification-methodology.md](verification-methodology.md) documents the currently shipped rules. Validate both candidates on a fresh held-out split before changing production constants.

| Constant / Rule | Current Shipped Value | Local Proof Verdict | Grounded Evidence |
| --- | --- | --- | --- |
| Rerank blend weights | `0.55/0.45`, `0.35/0.65` | **Keep as-is** *(fixed-weight check)* | `0.9989–1.0000` AUROC vs `0.9655` lexical on `n = 59` full suite; `0 / 30` off-topic FPs across all 3 full models (`0 / 2` paired Gemini). *(No weight-grid sweep run.)* |
| Rerank `supports_argument` hard gates | `s < 0.20` / `s < 0.45` | **In-sample candidate: conservative soften** *(not yet deployed)* | Binary `blended >= 0.60` beats shipped exact accuracy by `+3.4` to `+5.1` pts on full-suite models (`+1.7` vs Liquid binary) and `+33.4` pts (`+22.2` binary) on hard paired Gemini (`n = 9`). Offline rescue `f >= 0.65 ∧ blended >= 0.60` → `partial` rescues demoted positives with `0` neg FPs on all 4 models. |
| `PLAN_CONTRADICTION_MIN_PROB` | `0.60` | **Keep as-is** | Full-suite trio: `80.0%–90.0%` recall, `27.1%–35.8%` PPV@3%; paired Gemini: `85.7%` recall, `0/10` FP. Raising to `0.80` cuts full-suite recall (`3.3–16.7` pts) and Perplexity PPV (`35.8%→34.0%`). |
| Claim `"uncertain"` abstention | Dominant $\ge 0.45$, $p_{\text{con}}<0.40$, $p_{\text{rev}}<0.50$ | **Keep as-is** | Positive selective-accuracy lift on all 4 vendors: `+4.4` to `+14.9` pts full suite; `+4.6` (SciFact) and `+3.6` (AttrEval, 1/18 abstained) on paired Gemini. |
| Claim contradiction OR-rule | `p_rev>=0.70` OR `(p_con>=0.55 & p_rev>=0.35)` OR `p_con>=0.70` | **In-sample candidate: `p_con >= 0.70` only** *(not yet deployed)* | Zero recall loss on Perplexity, Liquid, and paired Gemini; cuts Microsoft FPs `6→2` (SciFact, `PPV@3%` `16.4%→35.8%`) and `4→2` (AttrEval, `21.8%→34.5%`) at a 1-TP recall cost on Microsoft on each slice (`95%→90%`, `60%→56.7%`). |
| `SENTINEL_THRESHOLD` | `0.75` | **Policy margin as-is** *(+ JSON-spoof prompt cue)* | `100%` recall / `0` FPs on Perplexity, Liquid, Gemini (`ECE 0.0063–0.0075`); Microsoft missed 2 JSON spoofs (`0.4142`, `0.4952`). Local data separates cleanly anywhere in `[0.02, 0.41]`; keeping `0.75` is a conservative deployment margin against unseen benign FPs, paired with adding JSON-spoof prompt examples. |
| Two-stage advisory posture | Stage 1 triage → Stage 2 LLM confirmation | **Design rationale supported** *(Stage 2 unbenchmarked)* | Across full-suite `plan @0.60` and `claim` Full OR, recall spans **`60.0%–95.0%`** (AttrEval `60.0%–76.7%`, plan `80.0%–90.0%`, SciFact `95.0%`) while modeled `PPV@3%` spans **`16.4%–58.7%`** (`13.4%` paired Gemini AttrEval). Stage 1 flags therefore stay advisory for Stage 2 passage review; Stage 2's own human-graded precision is not yet benchmarked (§8). |

---

## 8. Practical Limitations of This Local Run

This is a practical engineering benchmark built to verify Essay Writer's models and thresholds — not a peer-reviewed academic study. Eight concrete limitations bound what it shows:

1. **In-sample tuning & missing uncertainty intervals:** All threshold sweeps and counterfactual candidates (`p_con >= 0.70`, softened rerank gates) were inspected on the same `339` / `80` benchmark records with no held-out validation split, cross-validation, or bootstrap confidence intervals for AUROC, ECE, BSS, PPV, or selective accuracy. Small paired slices (`n = 9` rerank, `n = 17` plan, `n = 18` claims) carry wide uncertainty (e.g., Gemini's `+3.6` AttrEval lift reflects a single abstained item in `18`).
2. **Gemini sample size & batching asymmetry:** Vertex AI DSQ limits capped `gemini-decision-2` at `n = 80` paired items (`41` single-record + `39` batched in sizes `{2, 3, 4, 5, 8}`), whereas OpenRouter ran single-record calls across `n = 339` (and production rerank sends 20–25 paper batches).
3. **Benchmark construction vs. production runtime:** The rerank dataset grades 1 candidate per query (`29` curated cited positives including `1` `title_only` paper vs `30` random negatives — an easier separation than dense multi-paper candidate lists). Reconstructed benchmark envelopes closely mirror production prompts and criteria but use simplified question IDs rather than byte-identical runtime payloads.
4. **Construct drift on AttrEval:** AttrScore defines `Extrapolatory` as *"insufficient information in reference"*, overlapping Essay Writer's `"uncertain"` bucket rather than pure causal/scope over-claiming, which pulls raw accuracy down on `claim_attreval` relative to `claim_scifact`.
5. **Modeled priors & zero-FP plug-in estimates:** The `3%` contradiction and `2%` injection priors are deployment modeling assumptions, not measured live student base rates. Furthermore, `100.0%` plug-in PPV values (sentinel and paired Gemini plan) come from `0` observed FPs in small samples (`n = 8–20`) and do not provide a tight upper bound on real-world FPR.
6. **Single checkpoint per vendor & domain transfer:** We tested one checkpoint per vendor at one point in time (no longitudinal drift checks), across biomedical abstracts (SciFact), ML/NLP citations (LitSearch), and web QA (AttrEval) — not humanities, law, business, or social sciences.
7. **Surfaces not yet benchmarked:** End-to-end Stage 2 Reviewer LLM blocker precision vs. human grading, Visual Lane multimodal PDF/PNG accuracy (`claim_multimodal_audit_v4`), a dedicated `title_only` (`< 20`-token) rerank split, and piggyback advisory cues (`secondary_citation_risk`, `close_paraphrase_verify` at `0.75`) remain unbenchmarked.
8. **Sentinel evasion & unlogged operational telemetry:** Adaptive attacks crafted to suppress `prompt_injection_detected` (or induce refusals) were not tested, so layered defenses in [verification-methodology.md](verification-methodology.md) §7.2 remain necessary. Operational timings, pricing, DSQ burst counts, and Priority PayGo probe traces in §6 were observed live and are not stored in the scored JSONL artifacts.
