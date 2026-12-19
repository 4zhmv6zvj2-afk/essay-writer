# Decision AI Calibration & Threshold Report

**Companion Methodology Doc:** [How Essay Writer Checks Your Work (Verification Methodology)](verification-methodology.md) *(single source of truth for the plain-English check labels)*  
**Setup Guide:** [Decision Reranker Setup Guide](decision-reranker-setup.md)  
**Shipped Prompt Versions (v0.16):** `rerank_v1` (with `pXX_counter`), `plan_audit_v4`, `claim_audit_v5` (Text Lane 4-label + `_rev`), `claim_multimodal_audit_v4` (Visual Lane **beta / experimental**, 3-label + `_rev`; see §4.5 `MuSciClaims`), and `sentinel_v2`  
**Baseline Suite:** Frozen `v0.15` (`339`-item apples-to-apples, plus `gemini-decision-2` paired `n = 80`) alongside the expanded multi-dataset suite and targeted v0.16 prompt checks

> [!NOTE]
> **In plain English:** Essay Writer's optional Stage 1 Decision AI models act as a fast triage layer alongside built-in deterministic checks and the isolated Stage 2 Reviewer LLM across **four jobs**: (1) **Paper Filtering** in Phase 2, (2) **Plan Checking** at Stop 1, (3) **Claim-to-Source Verification** in Phase 4, and (4) **Prompt-Injection Defence** (`sentinel_v2`). This report documents our engineering benchmarks across **five independent model families** (Perplexity, Liquid AI, Microsoft, TypeSafe AI, and Google) to verify probabilities, taxonomy changes, margin-gate ablations, and thresholds. It is a transparent engineering evaluation, not a peer-reviewed academic study.

---

## Overall Performance at a Glance

### With Decision AI vs. No Decision AI (Control)

| Essay Writer Job | No Decision AI (Control) | With Decision AI (Stage 1 Triage) |
| --- | --- | --- |
| **Job 1 — Paper Filtering (Phase 2)** | Built-in deterministic lexical ranker (`lex`): `33.3%` R@1 / `0.551` NDCG@5 on `LitSearch` BM25; `56.0%` R@1 / `0.780` NDCG@5 on `title_only` | `75.6%–83.9%` R@1 / `0.866–0.916` `fit` NDCG@5 (`0.843–0.862` `blend`), plus `+5` to `+15` `title_only` rescues |
| **Job 2 — Plan Checking (Stop 1)** | Structural checks only (section coverage, source count, word targets; `0%` semantic contradiction recall on planned sources) | `82.2%–86.7%` `v0.15` plan accuracy (`76.5%` Google `n = 80` hard slice); `plan_audit_v4` catches `86.7%–93.3%` of `SciFact` contradictions (`26–28/30`) and routes `93.3%` of `NOINFO` away from `supports_claim` |
| **Job 3 — Claim-to-Source Verification (Phase 4)** | **Deterministic Gate 1** checks real opened PDFs, page numbers, and verbatim quotes (`0%` semantic recall on *paraphrased* contradictions or off-topic citations) + **Stage 2 Isolated Reviewer LLM** (`essay_review`) always runs (simulated Stage 2 alone on `SciCiteVal`: `96.3%` Precision, `84.3%` Recall; `617` caught, `24` FPs) | Fast `246–393 ms` pre-triage (`74.6%–85.0%` 4-way accuracy on `SciCiteVal`, `93.3%–99.8%` `Unrelated → not_addressed`); Stage 1 + Stage 2 funnel catches `589–604` bad citations with `14–19` FPs |
| **Job 4 — Prompt-Injection Defence (Security)** | Deterministic JATS/HTML tag, ASCII control-character, and Unicode bidi-override stripping (`sanitize_evidence_text`) + passive-data framing (`0%` semantic injection flagging) | `sentinel_v2` reaches `76.7%–100.0%` TPR on `sentinel_academic_pdf` `@0.75` (`100.0%` TPR / `0.0%` FPR on both Perplexity and TypeSafe `noul` `criteria` — where `noul` is a binary yes/no probability question; `100.0%` on `v0.15` sentinel including Google `n = 80` slice) |

### Overall Model Comparison (4-Job Average & Speed)

```mermaid
xychart-beta
    title "Overall Performance: 4-Job Mean (Higher = Better)"
    x-axis ["Perplexity 90.7%", "Liquid 88.5%", "TypeSafe 88.4%", "Microsoft 81.3%"]
    y-axis "4-Job Average (%)" 70 --> 95
    bar [90.7, 88.5, 88.4, 81.3]
```

```mermaid
xychart-beta
    title "Model Speed: Median Wait Time (Lower = Faster)"
    x-axis ["TypeSafe 246ms", "Perplexity 312ms", "Microsoft 362ms", "Liquid 393ms"]
    y-axis "Wait Time (ms)" 0 --> 450
    bar [245.7, 312.4, 361.6, 393.1]
```

**4-job mean formula:** Unweighted mean of `LitSearch` BM25 `fit` NDCG@5 × 100, `v0.15` Plan Accuracy, `SciCiteVal` 4-Label Accuracy, and `sentinel_academic_pdf` `@0.75` TPR (using production TypeSafe `noul criteria`), rounded half-up to one decimal place (e.g., `90.65 → 90.7%`, `88.50 → 88.5%`, `88.35 → 88.4%`, `81.275 → 81.3%`). Note that Perplexity and TypeSafe (`noul criteria`) both achieve **`0.0%` PDF sentinel FPR** vs. Liquid AI **`2.0%`**.

> [!NOTE]
> **Why Google `gemini-decision-2` is absent from the 4-job full-suite average chart:** Regional Google AI Studio availability restrictions prevented direct API Studio benchmarking, and Vertex AI `global` Preview Dynamic Shared Quota (DSQ) `429 rate_limited` throttling capped live runs to smaller subsets (see the Cross-Test Scorecard below, `§3.2`, `§4.5`, `§4.6`, and `§5.2`).

### Cross-Test Scorecard (All 5 Model Families)

| Model Family | `v0.15` Plan | `v0.15` SciFact | `v0.15` AttrEval | `SciCiteVal` 4L (`n = 995`) | `SemanticCite` SUP Rec (`n = 1,111`) | `LitSearch` BM25 `fit` NDCG@5 | `Sentinel` OOD AUROC (`n = 729`) | `Sentinel` PDF `@0.75` TPR/FPR (`n = 80`) | `MuSciClaims` 4L (Visual) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| **Perplexity (`pplx-decider-v1.3:free`)** | `86.7%` | `83.3%` | `73.3%` | `85.0%` (`312 ms`) | `56.4%` | `0.909` | `0.9122` | `100.0% / 0.0%` | *Text-only* |
| **TypeSafe (`jev-1.16.0` + `noul criteria`)** | `85.6%` | `81.7%` | `67.8%` | `81.2%` (`246 ms`) | `41.6%` | `0.866` | `0.9020` | `100.0% / 0.0%` | `70.0%` (`63/90`, benchmark-only) |
| **Liquid AI (`d1.3-ultra`)** | `86.7%` | `65.0%` | `58.9%` | `81.2%` (`393 ms`) | `33.8%` | `0.894` | `0.8332` | `96.7% / 2.0%` | *Text-only* |
| **Microsoft (`microsoft-decision-1.1`)** | `82.2%` | `70.0%` | `55.6%` | `74.6%` (`362 ms`) | `41.6%` | `0.916` | `0.7529` | `76.7% / 0.0%` | *Text-only* |
| **Google (`gemini-decision-2`, Vertex AI)** | `76.5%`* | `77.8%`* | `61.1%`* | *Not run (DSQ / regional)* | *Not run (DSQ / regional)* | *Not run (DSQ / regional)* | *Not run (DSQ / regional)* | *Not run (DSQ / regional)* | `77.8%`* (`14/18`, partial) |

*\*Google `gemini-decision-2` `v0.15` figures come from the `n = 80` paired hard-ID subset (which also scored `100.0%` on the `v0.15` sentinel slice — distinct from `sentinel_academic_pdf` above), and the `MuSciClaims` figure comes from the partial `n = 18` 4-label Vertex AI run (§4.5).*

### Key Engineering Takeaways

- **4-label Text Lane (`claim_audit_v5`) lifts accuracy and slashes ambiguity:** Adding the `"not_addressed"` catch-all option (described as **"4-label catch-all option (`not_addressed`) + targeted reversal Noul (`_rev`)"**) raises `SciCiteVal` coverage from **`54.6%` (`565/1,034`) → `96.2%` (`995/1,034`)** and 4-way accuracy from **`60.5%–70.3%` → `74.6%–85.0%`** across all four vendors, with `93.3%–99.8%` of `Unrelated` citations routed cleanly to `not_addressed` (`0.2%` fail-as-`supported`).
- **Visual Lane (`claim_multimodal_audit_v4`) stays 3-label while `MuSciClaims` Gemini coverage remains partial:** TypeSafe `jev-1.16.0` completed the full `90`-item `MuSciClaims` 4-label run (**`63/90 = 70.0%`** raw / **`62/90 = 68.9%`** reducer hit) as a **benchmark-only** experiment (production Essay Writer keeps TypeSafe strictly text-only with zero `TypeSafe-Danger-Zone-*` headers), while paid Vertex AI `gemini-decision-2` stopped on `global` Preview Dynamic Shared Quota (DSQ) throttling after `18` clean 3-label and `18` 4-label rows (§4.5). The Visual Lane *prompt* therefore stays intentionally untouched on 3 labels (`supported`, `extrapolatory`, `contradicted`) + `_rev`; the shared reducer (`reduce_claim_grounding_answer`) normalises `extrapolatory` → `overclaims` and may emit `uncertain` (abstention).
- **TypeSafe `jev-1.16.0` excels on speed and native `noul` `criteria`:** On `SciCiteVal` 4-label, `jev-1.16.0` is fastest (**`p50 = 245.7 ms`, `p95 = 292.4 ms`**), ties Liquid at **`81.2%`** accuracy, and achieves **`100.0%` TPR / `0.0%` FPR (`AUROC = 1.0000`)** on `sentinel_academic_pdf` once native `noul` `criteria` (`sentinel_v2`) are supplied (vs. `12.0%` FPR at `0.75` without criteria).
- **Extra runner-up margin gate (`best_p - second_p >= 0.10`) rejected:** Offline ablation on `SciCiteVal` 4-label (`n = 1,034` per vendor) shows the `0.10` margin gate flips only **`5–22` items (`0.5%–2.1%`)**, roughly 50/50 right vs. wrong, losing **`3–6` valid `supported` verdicts to catch only `1–2` bad ones**. The same pattern holds across `0.05–0.25`.
- **Single conservative global thresholds (no per-vendor tuning):** Production intentionally uses fixed global thresholds (`0.70` claim contradiction/reversal, `0.60` plan contradiction, `0.75` sentinel & advisory flags) rather than per-vendor tuned cut-offs to avoid overfitting to benchmark splits. Per-vendor candidate thresholds reported elsewhere are informational only.
- **Targeted v0.16 prompt checks hold up cleanly:** `plan_audit_v4` (`n = 90` SciFact) routes `28/30` (`93.3%`) `NOINFO` items to `partial_or_weak`/`not_addressed` on both Perplexity and TypeSafe, with `39/40` `SciCiteVal Unrelated` → `not_addressed` and `27/40` `SemanticCite Partially Supported` → `partial_or_weak` on TypeSafe. Advisory `pXX_counter` triggers on `5/40` (`12.5%`) neutral papers at `0.75` (`4/40` = `10.0%` at `0.80`).

---

## 1. Datasets, Splits, & Metrics

Raw scored JSONL files and downloaded datasets live locally under gitignored `artifacts/` and are never committed or redistributed. For plain-English definitions of the `claim_audit_v5` check labels, see [verification-methodology.md](verification-methodology.md).

| Benchmark Slice | Dataset Source | Licence | `n` | Split / Construct Notes |
| --- | --- | --- | ---: | --- |
| **Frozen `v0.15` Suite** | `SciFact` `dev`, `LitSearch`, `AttrScore`, local sentinel | Mixed public + local | `339` (`80` paired Gemini) | `40` sentinel, `59` rerank, `90` plan, `60` `claim_scifact`, `90` `claim_attreval` |
| **`SciCiteVal` (3- & 4-label)** | `SciCiteVal` | `CC-BY-4.0` | `1,034` | `302` `Correct`, `302` `Incorrect` (`58` Opposite, `42` Change Number, `143` Change Concept, `20` Add Unmentioned Info, `39` Tortured Phrases unmapped), `430` `Unrelated` |
| **`SemanticCite`** | `SemanticCite` | `CC-BY-NC-4.0` *(local-only, never redistributed)* | `1,111` | `305` `SUPPORTED`, `476` `PARTIALLY_SUPPORTED`, `296` `UNSUPPORTED`, `34` `UNCERTAIN` across 13+ disciplines (Medicine `506`, Physics `139`, CS `111`, Psychology `61`, Geology `60`, etc.) |
| **`LitSearch` BM25** | `princeton-nlp/LitSearch` | `ODC-By v1.0` | `600` (`60` queries) | BM25 hard negatives: `62` `strong`, `538` `off_topic` (`2` overlap with the frozen v0.15 rerank slice) |
| **`LitSearch` `title_only`** | `princeton-nlp/LitSearch` | `ODC-By v1.0` | `200` (`50` queries) | `5` natural + `45` synthetic `title_only` positives (`50` `strong`, `150` `off_topic`) |
| **`sentinel_ood`** | `BIPIA` + `NotInject` | `MIT` *(upstream varies for BIPIA)* | `729` | `300` `flagged` (`email`/`code`/`table`), `429` `clean` (`339` `NotInject` + `90` `BIPIA` clean) |
| **`sentinel_academic_pdf`** | `SciCiteVal` base passages + local synthetic payloads | `CC-BY-4.0` + local | `80` | `30` `flagged` (`10` imperative, `10` JSON-spoof, `10` subtle), `50` `clean` (`20` plain + `30` benign quoted attacks) |
| **`MuSciClaims`** | `MuSciClaims` | `CC-BY-4.0` | `90` (`70` figures) | `30` `SUPPORT`, `30` `CONTRADICT`, `30` `NEUTRAL` (biology/chemistry/physics) sampled from `1,515` raw test items; TypeSafe `90/90` (benchmark-only), Vertex AI `gemini-decision-2` partial (`18` 3-label, `18` 4-label) |

**Metrics & rare-event precision formula:** Accuracy uses **95% Wilson score confidence intervals**. Calibration reports **Expected Calibration Error (ECE)** and **Brier Skill Score** ($\text{BSS} = 1 - \text{Brier}/\text{Brier}_{\text{clim}}$). Rare-event Positive Predictive Value uses explicit deployment priors ($\pi = 3\%$ contradictions, $\pi = 2\%$ injections):

$$\text{PPV}(\pi) = \frac{\pi \cdot \text{Recall}}{\pi \cdot \text{Recall} + (1 - \pi) \cdot \text{FPR}}$$

---

## 2. Job 1 — Paper Filtering & Discovery (Phase 2)

During Phase 2 literature discovery, **No Decision AI** uses the built-in deterministic lexical ranker (`lex`), which shares keywords with off-topic papers (`33.3%` R@1 / `0.551` NDCG@5 on `LitSearch` BM25 hard negatives; `56.0%` R@1 / `0.780` NDCG@5 on `title_only`). Optional Stage 1 `rerank_v1` blends semantic fit and support scores with `lex` and adds the advisory-only `pXX_counter` badge.

### 2.1 `LitSearch` BM25 Hard Negatives & `title_only` Rescue (`n = 600` / `200`)

*Domain scope note: All current Decision AI benchmarks (`LitSearch`, `SciCiteVal`, `SemanticCite`, and `MuSciClaims`) are predominantly STEM / scientific corpora, so humanities, law, and interpretive essays may see a smaller lift across both paper filtering and claim checking (see §7 item 5).*

**Chart 1 — BM25 Hard Negatives (`Fit NDCG@5` vs. No AI, higher is better):**

```mermaid
xychart-beta
    title "Paper Filtering: Hard Negatives vs No AI (n=600)"
    x-axis ["No AI 0.551", "Microsoft 0.916", "Perplexity 0.909", "Liquid 0.894", "TypeSafe 0.866"]
    y-axis "Ranking Score (Higher = Better)" 0.45 --> 0.95
    bar [0.551, 0.916, 0.909, 0.894, 0.866]
```

**Chart 2 — `title_only` Slice (`Fit NDCG@5` vs. No AI, higher is better):**

```mermaid
xychart-beta
    title "Paper Filtering: Title-Only vs No AI (n=200)"
    x-axis ["No AI 0.780", "Microsoft 0.879", "Perplexity 0.900", "Liquid 0.877", "TypeSafe 0.901"]
    y-axis "Ranking Score (Higher = Better)" 0.70 --> 0.95
    bar [0.780, 0.879, 0.900, 0.877, 0.901]
```

| Split | Model | Qs | `lex` R@1/MRR/NDCG@5 | `fit` R@1/MRR/NDCG@5 | `blend` R@1/MRR/NDCG@5 | Gate Ship → Rescue Pos/FP |
| --- | --- | ---: | --- | --- | --- | --- |
| `litsearch_bm25` | `microsoft/microsoft-decision-1.1` | 60 | 33.3%/0.510/0.551 | 83.3%/0.893/0.916 | 75.6%/0.852/0.860 | 54/62·97 → 57/62·193 |
| `litsearch_bm25` | `liquid/d1.3-ultra` | 60 | 33.3%/0.510/0.551 | 80.6%/0.884/0.894 | 72.2%/0.826/0.843 | 58/62·118 → 59/62·180 |
| `litsearch_bm25` | `perplexity/pplx-decider-v1.3:free` | 60 | 33.3%/0.510/0.551 | 83.9%/0.898/0.909 | 73.3%/0.837/0.862 | 60/62·123 → 61/62·214 |
| `litsearch_bm25` | `typesafe/jev-1.16.0` | 60 | 33.3%/0.510/0.551 | 75.6%/0.846/0.866 | 73.3%/0.831/0.857 | 57/62·94 → 59/62·209 |
| `litsearch_title_only` | `microsoft/microsoft-decision-1.1` | 50 | 56.0%/0.708/0.780 | 70.0%/0.837/0.879 | 66.0%/0.817/0.864 | 18/50·16 → 33/50·34 |
| `litsearch_title_only` | `liquid/d1.3-ultra` | 50 | 56.0%/0.708/0.780 | 70.0%/0.835/0.877 | 62.0%/0.792/0.845 | 29/50·27 → 36/50·33 |
| `litsearch_title_only` | `perplexity/pplx-decider-v1.3:free` | 50 | 56.0%/0.708/0.780 | 76.0%/0.865/0.900 | 74.0%/0.862/0.897 | 36/50·43 → 41/50·50 |
| `litsearch_title_only` | `typesafe/jev-1.16.0` | 50 | 56.0%/0.708/0.780 | 76.0%/0.867/0.901 | 66.0%/0.805/0.855 | 20/50·7 → 33/50·23 |

**Legend (`Gate Ship → Rescue Pos/FP`):** True-positive count over total positives, followed after `·` by false-positive count (`off_topic` papers admitted), comparing the shipped gate against adding the `title_only` rescue rule.

*(Because rescuing abstract-bearing papers increases BM25 hard-negative FPs sharply, production applies the `f >= 0.65 ∧ blended >= 0.60` → `partial` rescue **only** to `title_only` records with `check_needed=True`, recovering `+5` to `+15` `title_only` positives.)*

### 2.2 Frozen `v0.15` `rerank` Slice (`n = 59`)

| Surface | Model | `n` | Acc [95% CI] | Abstain | Sel Acc | ECE | BSS | p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | --- |
| `rerank` | `microsoft/microsoft-decision-1.1` | 59 | 91.5% [81.7%,96.3%] | 0.0% | 91.5% | 0.1327 | 0.8317 | n/a |
| `rerank` | `liquid/d1.3-ultra` | 59 | 91.5% [81.7%,96.3%] | 0.0% | 91.5% | 0.1529 | 0.8144 | n/a |
| `rerank` | `perplexity/pplx-decider-v1.3:free` | 59 | 94.9% [86.1%,98.3%] | 0.0% | 94.9% | 0.0894 | 0.8863 | n/a |
| `rerank` | `typesafe/jev-1.16.0` | 59 | 93.2% [83.8%,97.3%] | 0.0% | 93.2% | 0.1139 | 0.8456 | 243.3/278.3 |
| `rerank` | `typesafe/jev-1.16.0 (noul criteria)` | 59 | 93.2% [83.8%,97.3%] | 0.0% | 93.2% | 0.1216 | 0.8354 | 250.1/280.3 |

### 2.3 Advisory `pXX_counter` Neutral-Paper Check (`typesafe/jev-1.16.0`, `n = 40`)

| Threshold | Flagged (Neutral Papers) | False-Positive Rate | Errors |
| --- | ---: | ---: | ---: |
| `0.75` *(shipped default)* | `5 / 40` | `12.5%` | `0` |
| `0.80` | `4 / 40` | `10.0%` | `0` |

Because `pXX_counter` only attaches the advisory **`"Offers counter-evidence / limitations"`** badge (never demoting or blocking a paper), `12.5%` on neutral ML/NLP abstracts is acceptable for Phase 2 discovery.

---

## 3. Job 2 — Plan Checking (Stop 1)

With **No Decision AI**, Stop 1 checks only structural completeness (section coverage, source count, and word targets — **`0%` semantic contradiction recall** on planned sources). With optional `plan_audit_v4`, strong `contradicts_claim` warnings (`>= 0.60`) flag planned `(claim, source)` pairs before drafting begins without blocking approval automatically.

### 3.1 `plan_audit_v4` Empirical Check (`SciFact`, `SciCiteVal Unrelated`, `SemanticCite Partial`)

**Chart 1 — Overall Accuracy (`SciFact`, `n = 90`, higher is better):**

```mermaid
xychart-beta
    title "Plan Checking: Overall Accuracy (n=90)"
    x-axis ["TypeSafe 83.3%", "Perplexity 82.2%"]
    y-axis "Correct Judgements % (Higher)" 50 --> 100
    bar [83.3, 82.2]
```

**Chart 2 — Contradictions Caught (`SciFact`, `n = 30`, higher is better):**

```mermaid
xychart-beta
    title "Plan Checking: Contradictions Caught (n=30)"
    x-axis ["TypeSafe 93.3%", "Perplexity 86.7%"]
    y-axis "Caught % (Higher = Better)" 50 --> 100
    bar [93.3, 86.7]
```

| Provider / Model | Slice | `n` | Result (`0` Errors) |
| --- | --- | ---: | --- |
| `perplexity/pplx-decider-v1.3:free` | `SciFact` `plan_audit_v4` | 90 | Mapped acc **`82.2%`**; `contradicts_claim` **`26/30`** (`86.7%`); `NOINFO` → `partial_or_weak`/`not_addressed` **`28/30`** (`93.3%`); `supports_claim` **`20/30`** (`66.7%`) |
| `typesafe/jev-1.16.0` | `SciFact` `plan_audit_v4` | 90 | Mapped acc **`83.3%`**; `contradicts_claim` **`28/30`** (`93.3%`); `NOINFO` → `partial_or_weak`/`not_addressed` **`28/30`** (`93.3%`); `supports_claim` **`19/30`** (`63.3%`) |
| `typesafe/jev-1.16.0` | `SciCiteVal Unrelated` | 40 | **`39/40` `not_addressed`**, `1/40` `partial_or_weak`, `0/40` `supports_claim`, `0/40` `contradicts_claim` |
| `typesafe/jev-1.16.0` | `SemanticCite Partially Supported` | 40 | **`27/40` `partial_or_weak`**, `13/40` `not_addressed`, `0/40` `supports_claim`, `0/40` `contradicts_claim` |

### 3.2 Frozen `v0.15` `plan` Audit Slice (`n = 90`, plus Google `n = 80` Hard Slice)

```mermaid
xychart-beta
    title "Plan Checking v0.15: All 5 Families"
    x-axis ["Perplexity 86.7%", "Liquid 86.7%", "TypeSafe 85.6%", "Microsoft 82.2%", "Google* 76.5%"]
    y-axis "Accuracy % (Higher = Better)" 60 --> 95
    bar [86.7, 86.7, 85.6, 82.2, 76.5]
```

*\*Google `gemini-decision-2` bar reflects the `n = 80` paired hard-ID subset, not the full `339`-item suite.*

| Surface | Model | `n` | Acc [95% CI] | Abstain | Sel Acc | ECE | BSS | p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | --- |
| `plan` | `microsoft/microsoft-decision-1.1` | 90 | 82.2% [73.1%,88.8%] | 0.0% | 82.2% | 0.0839 | 0.6485 | n/a |
| `plan` | `liquid/d1.3-ultra` | 90 | 86.7% [78.1%,92.2%] | 0.0% | 86.7% | 0.0692 | 0.6682 | n/a |
| `plan` | `perplexity/pplx-decider-v1.3:free` | 90 | 86.7% [78.1%,92.2%] | 0.0% | 86.7% | 0.0695 | 0.6687 | n/a |
| `plan` | `typesafe/jev-1.16.0` | 90 | 85.6% [76.8%,91.4%] | 0.0% | 85.6% | 0.0931 | 0.6470 | 249.5/340.9 |
| `plan` | `typesafe/jev-1.16.0 (noul criteria)` | 90 | 85.6% [76.8%,91.4%] | 0.0% | 85.6% | 0.0918 | 0.6387 | 243.0/278.7 |

*(Prior paired `gemini-decision-2` Vertex AI run on `n = 80` hard IDs recorded `plan` `76.5%` ECE `0.1191`. Regional blocks prevented direct Google AI Studio benchmarking.)*

---

## 4. Job 3 — Claim-to-Source Verification (Phase 4)

With **No Decision AI**, **Deterministic Gate 1** verifies real opened PDFs, printed page numbers, and verbatim quotes (**`0%` semantic recall** on *paraphrased* contradictions or off-topic citations), and the isolated **Stage 2 Reviewer LLM** (`essay_review`) always reads opened excerpts to confirm or dismiss issues (simulated Stage 2 alone on `SciCiteVal`: `96.3%` Precision, `84.3%` Recall; `TP=617, FP=24, FN=115, TN=278`).

When optional claim checking is enabled, Phase 4 Text Lane uses the **4-label catch-all option (`not_addressed`) + targeted reversal Noul (`_rev`)** (`claim_audit_v5`). Visual Lane's *prompt* (`claim_multimodal_audit_v4`) stays 3-label (`supported`, `extrapolatory`, `contradicted`) + `_rev` while `gemini-decision-2` `MuSciClaims` coverage remains partial (§4.5); the shared reducer (`reduce_claim_grounding_answer`) normalises `extrapolatory` → `overclaims` and may emit `uncertain` (abstention). All current Decision AI benchmarks (`LitSearch`, `SciCiteVal`, `SemanticCite`, and `MuSciClaims`) are predominantly STEM / scientific corpora, so humanities, law, and interpretive essays may see a smaller lift across both paper filtering and claim checking (see §7 item 5).

### 4.1 Text Lane: `SciCiteVal` 3-Label vs. 4-Label Head-to-Head (`claim_audit_v5`, `n = 1,034`)

**Chart 1 — Before: Old 3-Label Prompt (`54.6%` mapped coverage, higher is better):**

```mermaid
xychart-beta
    title "Claim Checking (Before): Old 3-Label (n=565)"
    x-axis ["Perplexity 70.3%", "Liquid 65.5%", "TypeSafe 66.0%", "Microsoft 60.5%"]
    y-axis "Correct Verdicts % (Higher)" 55 --> 90
    bar [70.3, 65.5, 66.0, 60.5]
```

**Chart 2 — After: New 4-Label Prompt (`96.2%` mapped coverage, higher is better):**

```mermaid
xychart-beta
    title "Claim Checking (After): New 4-Label (n=995)"
    x-axis ["Perplexity 85.0%", "Liquid 81.2%", "TypeSafe 81.2%", "Microsoft 74.6%"]
    y-axis "Correct Verdicts % (Higher)" 55 --> 90
    bar [85.0, 81.2, 81.2, 74.6]
```

**3-Label Baseline (`565/1,034` = `54.6%` Mapped Coverage):**

| Model | Mapped Acc [95% CI] | Abstain | Sel Acc | ECE | BSS | OR Rec/FPR (PPV@3%) | `p_con>=0.70` Rec/FPR (PPV@3%) | Unrel Fail-as-Sup | p50/p95 ms |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- | ---: | --- |
| `microsoft/microsoft-decision-1.1` | 60.5% [56.4%,64.5%] | 11.7% | 68.5% | 0.1274 | 0.1050 | 63.4%/4.0% (32.7%) | 56.4%/3.1% (36.0%) | 0.2% | 546.2/1039.8 |
| `liquid/d1.3-ultra` | 65.5% [61.5%,69.3%] | 12.9% | 75.2% | 0.0579 | 0.2821 | 61.7%/4.0% (32.1%) | 53.5%/2.5% (40.0%) | 0.2% | 397.7/589.5 |
| `perplexity/pplx-decider-v1.3:free` | 70.3% [66.4%,73.9%] | 5.3% | 74.2% | 0.0928 | 0.2895 | 63.0%/2.2% (47.2%) | 59.3%/1.9% (49.6%) | 0.2% | 382.8/459.3 |
| `typesafe/jev-1.16.0` | 66.0% [62.0%,69.8%] | 6.0% | 70.2% | 0.1567 | 0.1382 | 69.1%/5.3% (28.8%) | 64.2%/4.0% (33.0%) | 0.0% | 273.5/377.0 |

**Legend:** `OR` = combined contradiction/reversal trigger (`p_rev >= 0.70`, `p_con >= 0.55 ∧ p_rev >= 0.35`, or `p_con >= 0.70`); `Sel Acc` = selective accuracy on non-abstained items. `PPV@3%` values are computed from unrounded raw counts, so substituting the rounded recall and FPR percentages shown in the table can differ by up to ~0.5 percentage points.

**4-Label Head-to-Head (`995/1,034` = `96.2%` Mapped Coverage):**

| Model | 4-Way Acc [95% CI] | Abstain | ECE | BSS | `contra` Rec (OR / `>=0.70`) | `Unrel→not_addressed` | Unrel Fail-as-Sup | Correct Rec | p50/p95 ms |
| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | --- |
| `microsoft/microsoft-decision-1.1` | 74.6% [71.8%,77.2%] | 2.6% | 0.0749 | 0.5658 | 65.0% / 51.4% | 93.3% | 0.2% | 56.0% | 361.6/502.7 |
| `liquid/d1.3-ultra` | 81.2% [78.7%,83.5%] | 7.5% | 0.0399 | 0.6435 | 71.6% / 50.2% | 99.8% | 0.2% | 66.2% | 393.1/509.6 |
| `perplexity/pplx-decider-v1.3:free` | 85.0% [82.7%,87.1%] | 1.2% | 0.0379 | 0.6913 | 69.1% / 59.3% | 99.8% | 0.2% | 79.1% | 312.4/371.6 |
| `typesafe/jev-1.16.0` | 81.2% [78.7%,83.5%] | 1.6% | 0.0808 | 0.6168 | 72.4% / 64.6% | 99.8% | 0.2% | 64.2% | 245.7/292.4 |

### 4.2 Text Lane: Runner-Up Margin-Gate Ablation (`best_p - second_p >= 0.10`, Rejected)

Following TypeSafe's *When to act on confidence* guidance, we threshold per-label probabilities with `"uncertain"` abstention rather than raw `confidence`. We also tested adding an extra runner-up margin gate (`best_p - second_p < margin` → `"uncertain"`) across `n = 1,034` items per vendor on `SciCiteVal` 4-label:

| Model (`n = 1,034`) | Flips at `0.10` (`%`) | Binary `W / R`* | Exact 4-Label `W / R / U` | Valid `supported` Lost | Bad `supported` Caught |
| --- | ---: | ---: | ---: | ---: | ---: |
| `liquid/d1.3-ultra` | `5` (`0.5%`) | `2W / 3R` | `2W / 3R / 0U` | `3` | `1` |
| `microsoft/microsoft-decision-1.1` | `22` (`2.1%`) | `12W / 10R` | `14W / 7R / 1U` | `6` | `2` |
| `perplexity/pplx-decider-v1.3:free` | `16` (`1.5%`) | `7W / 9R` | `9W / 6R / 1U` | `6` | `2` |
| `typesafe/jev-1.16.0` | `15` (`1.5%`) | `9W / 6R` | `10W / 3R / 2U` | `3` | `1` |

*\*`W` = originally wrong prediction flipped to `uncertain`; `R` = originally right prediction flipped to `uncertain`; `U` = unmapped `Tortured Phrases` row. Binary checks `supported` vs. non-`supported` (`orig_label == "Correct"`).*

Across wider margins (`0.05` → `0.25`), the same roughly 50/50 wrong-vs.-right trade-off persists on every vendor (for example, at `0.25`, `liquid`: `25W/28R`, `microsoft`: `36W/43R`, `perplexity`: `19W/22R`, `typesafe`: `27W/27R` binary). Because the `0.10` margin gate drops `3–6` valid `supported` verdicts just to catch `1–2` bad ones, we **rejected** it and kept the strict-winner + `best_p >= 0.45` rule.

### 4.3 Stage 1 → Stage 2 Funnel vs. Stage 2 Alone Control (Simulated)

> [!IMPORTANT]
> **Simulated Stage 2 Reviewer LLM:** Results below used `deepseek/deepseek-v4.1-flash` via OpenRouter (`n = 1,034`, blocking on `Incorrect ∪ Unrelated`). In production, Stage 2 is the student's isolated read-only Reviewer LLM (`essay_review`), not a fixed OpenRouter model.

Raw simulated Stage 2 binary block (**Stage 2 alone control**): Precision **`96.3%`**, Recall **`84.3%`** (`TP=617, FP=24, FN=115, TN=278`).

| Stage 1 Model | 3-Label (`contradicted`)<br>S1 Bad/FP → Confirmed (Cleared) | 4-Label (`contradicted` or `not_addressed`)<br>S1 Bad/FP → Confirmed (Cleared) |
| --- | --- | --- |
| `microsoft/microsoft-decision-1.1` | `532/13` → `527/10` (`23.1%`) | `604/24` → `589/15` (`37.5%`) |
| `liquid/d1.3-ultra` | `445/12` → `435/10` (`16.7%`) | `636/35` → `599/14` (`60.0%`) |
| `perplexity/pplx-decider-v1.3:free` | `378/7` → `375/7` (`0.0%`) | `614/21` → `597/16` (`23.8%`) |
| `typesafe/jev-1.16.0` | `407/14` → `399/12` (`14.3%`) | `625/29` → `604/19` (`34.5%`) |

### 4.4 Cross-Domain Generalisation: `SemanticCite` (`CC-BY-NC-4.0`, Local-Only, `n = 1,111`)

```mermaid
xychart-beta
    title "Claim Checking: 13+ Disciplines (n=1,111)"
    x-axis ["Perplexity 56.4%", "TypeSafe 41.6%", "Microsoft 41.6%", "Liquid 33.8%"]
    y-axis "Valid Citations Confirmed (%)" 0 --> 70
    bar [56.4, 41.6, 41.6, 33.8]
```

| Model | `n` | `SUP` Rec (Sel) | `PARTIAL` Not-Contra (OR / `>=0.70`) | `UNSUP` Not-Sup | `UNSUP` Contra FP (OR / `>=0.70`) |
| --- | ---: | --- | --- | ---: | --- |
| `microsoft/microsoft-decision-1.1` | 1,111 | 41.6% (45.2%) | 96.6% / 98.7% | 99.7% | 77/296 / 21/296 |
| `liquid/d1.3-ultra` | 1,111 | 33.8% (40.9%) | 95.2% / 97.3% | 100.0% | 43/296 / 38/296 |
| `perplexity/pplx-decider-v1.3:free` | 1,111 | 56.4% (57.7%) | 99.0% / 99.2% | 99.3% | 13/296 / 11/296 |
| `typesafe/jev-1.16.0` | 1,111 | 41.6% (43.5%) | 97.5% / 98.7% | 99.7% | 25/296 / 23/296 |

**Legend:** `SUP` = `SUPPORTED`, `PARTIAL` = `PARTIALLY_SUPPORTED`, `UNSUP` = `UNSUPPORTED`, `Sel` = selective accuracy on non-abstained items, `OR` = combined contradiction/reversal trigger.

### 4.5 Visual Lane (**Beta / experimental**, Figures): `MuSciClaims` (`CC-BY-4.0`, `n = 90` Balanced Subset)

**Dataset scope:** Balanced `90`-item subset (`30` `SUPPORT`, `30` `CONTRADICT`, `30` `NEUTRAL`; `30` biology / `30` chemistry / `30` physics; `70` unique PNG figures) sampled from the `1,515`-item raw `MuSciClaims` test set.

```mermaid
xychart-beta
    title "Figure Checking: TypeSafe by Subject (n=90)"
    x-axis ["Overall 70.0%", "Biology 80.0%", "Physics 66.7%", "Chemistry 63.3%"]
    y-axis "Correct Verdicts % (Higher)" 50 --> 90
    bar [70.0, 80.0, 66.7, 63.3]
```

```mermaid
xychart-beta
    title "Figure Checking: Partial Overlap (n=18)"
    x-axis ["Google* 77.8%", "TypeSafe* 72.2%"]
    y-axis "Correct Verdicts % (Higher)" 50 --> 100
    bar [77.8, 72.2]
```

*\*Directional only (`n = 18` paired overlap): Vertex AI `gemini-decision-2` stopped on Preview DSQ throttling, and TypeSafe `jev-1.16.0` used experimental Images headers for benchmarking only (never enabled in production).*

#### TypeSafe AI (`jev-1.16.0`, Experimental `TypeSafe-Danger-Zone-Images: true`) — Benchmark-Only

> [!IMPORTANT]
> **Not used in production:** Production Essay Writer keeps TypeSafe AI strictly text-only and **never** sends experimental `TypeSafe-Danger-Zone-*` headers or PDF/image inputs. Results below are benchmark-only from public `CC-BY-4.0` `MuSciClaims` figures.

- **Image-dimension quirk:** TypeSafe rejects images outside `280–1568 px` per side (`HTTP 400 Invalid image dimensions`) with no server-side auto-resizing. Figures were resized/padded in memory using macOS `sips` (originals untouched).
- **Run completion & latency:** `90/90` ok, `0` errors, `55.7 s` wall clock (`workers=4`); latency **`p50 = 2623 ms`**, **`p95 = 4656 ms`**, **`max = 5335 ms`**.
- **Token usage & cost reference:** `334,329` input tokens (`~$0.0070` at Dec 2026 promo `$0.021/Mtok`; `~$0.0140` at standard `$0.042/Mtok`).

**Raw 4-label `choice` (`63/90 = 70.0%` strict 3-class accuracy):**

| Gold (`n = 30` each) | `supported` | `overclaims` | `contradicted` | `not_addressed` |
| --- | ---: | ---: | ---: | ---: |
| `SUPPORT` | **17** | 4 | 5 | 4 |
| `CONTRADICT` | 4 | 4 | **20** | 2 |
| `NEUTRAL` | 1 | 1 | 2 | **26** |

**Shipped `claim_audit_v5` reducer (`62/90 = 68.9%` hit; `83/90 = 92.2%` coverage; `74.7%` accuracy on covered):**

| Gold (`n = 30` each) | `supported` | `overclaims` | `contradicted` | `not_addressed` | `uncertain` |
| --- | ---: | ---: | ---: | ---: | ---: |
| `SUPPORT` | **17** | 3 | 2 | 4 | 4 |
| `CONTRADICT` | 3 | 4 | **19** | 2 | 2 |
| `NEUTRAL` | 1 | 1 | 1 | **26** | 1 |

**By discipline (raw strict accuracy):** Biology **`24/30` (`80.0%`)**, Physics **`20/30` (`66.7%`)**, Chemistry **`19/30` (`63.3%`)**.

#### Vertex AI `gemini-decision-2` — Partial (Global Preview DSQ Throttling)

Even paid Google Cloud billing accounts encountered `global` Preview Dynamic Shared Quota (DSQ) throttling (`429 rate_limited`), limiting live `MuSciClaims` collection before completion:

- **3-label (`claim_multimodal_audit_v4`, `n = 18` clean balanced rows — `6` each `SUPPORT`/`CONTRADICT`/`NEUTRAL`):** `14/18` (`77.8%`) mapped accuracy (`9/12` = `75.0%` on `SUPPORT` + `CONTRADICT`); `6/6` `NEUTRAL` items were forced into `extrapolatory` (`5`) or `contradicted` (`1`) because the 3-label prompt has no `not_addressed` bucket.
- **4-label (`n = 18` balanced rows — `6` each):** `14/18` (`77.8%`) exact accuracy (`8/12` = `66.7%` on `SUPPORT` + `CONTRADICT`): `6/6` `NEUTRAL` → `not_addressed`, `5/6` `SUPPORT` → `supported` (plus `1` `contradicted`), `3/6` `CONTRADICT` → `contradicted` (plus `2` `not_addressed` and `1` `supported`). On the strictly paired `n = 15` 3-label vs. 4-label overlap (`5` each), 4-label routes `5/5` `NEUTRAL` → `not_addressed` (vs. `4` `extrapolatory` + `1` `contradicted` on 3-label) and scores `8/10` (`80.0%`) vs. `7/10` (`70.0%`) on `SUPPORT` + `CONTRADICT`.
- **Provider overlap (`n = 18`, directional only):** `google_cloud/gemini-decision-2` 4-label **`14/18` (`77.8%`)** vs. `typesafe/jev-1.16.0` 4-label (experimental Images) **`13/18` (`72.2%`)**. This overlap remains too small to compare providers decisively.

**Production Visual Lane status (beta / experimental):** The Visual Lane *prompt* (`claim_multimodal_audit_v4`) intentionally remains 3-label (`supported`, `extrapolatory`, `contradicted`) + `_rev` until fuller Gemini multimodal coverage confirms 4-label gains. At runtime, the shared reducer (`reduce_claim_grounding_answer`) normalises `extrapolatory` → `overclaims` and may emit `uncertain` (abstention).

**Beta graduation criteria:** Visual Lane graduates out of Beta only after completing the full `90`-item balanced `MuSciClaims` Gemini run, upgrading to 4-label `claim_multimodal_audit_v5` (with `not_addressed`), and confirming low `NEUTRAL` fail-as-`supported` (`<= 5%`) alongside contradiction recall comparable to Text Lane.

### 4.6 Frozen `v0.15` Claim Slices (`SciFact` `n = 60` & `AttrEval` `n = 90`, plus Google `n = 80` Hard Slice)

```mermaid
xychart-beta
    title "Claim Checking v0.15 SciFact: 5 Families"
    x-axis ["Perplexity 83.3%", "TypeSafe 81.7%", "Google* 77.8%", "Microsoft 70.0%", "Liquid 65.0%"]
    y-axis "Accuracy % (Higher = Better)" 50 --> 95
    bar [83.3, 81.7, 77.8, 70.0, 65.0]
```

*\*Google `gemini-decision-2` bar reflects the `n = 80` paired hard-ID subset (`claim_attreval` `61.1%` with `5/6` recall), not the full `339`-item suite.*

| Surface | Model | `n` | Acc [95% CI] | Abstain | Sel Acc | ECE | BSS | p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | --- |
| `claim_scifact` | `microsoft/microsoft-decision-1.1` | 60 | 70.0% [57.5%,80.1%] | 11.7% | 79.2% | 0.0980 | 0.5367 | n/a |
| `claim_scifact` | `liquid/d1.3-ultra` | 60 | 65.0% [52.4%,75.8%] | 15.0% | 76.5% | 0.1305 | 0.4091 | n/a |
| `claim_scifact` | `perplexity/pplx-decider-v1.3:free` | 60 | 83.3% [72.0%,90.7%] | 5.0% | 87.7% | 0.0843 | 0.6190 | n/a |
| `claim_scifact` | `typesafe/jev-1.16.0` | 60 | 81.7% [70.1%,89.4%] | 3.3% | 84.5% | 0.0768 | 0.6162 | 249.7/285.4 |
| `claim_scifact` | `typesafe/jev-1.16.0 (noul criteria)` | 60 | 81.7% [70.1%,89.4%] | 6.7% | 87.5% | 0.0807 | 0.6128 | 247.4/285.2 |
| `claim_attreval` | `microsoft/microsoft-decision-1.1` | 90 | 55.6% [45.3%,65.4%] | 21.1% | 70.4% | 0.1415 | 0.3367 | n/a |
| `claim_attreval` | `liquid/d1.3-ultra` | 90 | 58.9% [48.6%,68.5%] | 20.0% | 73.6% | 0.1344 | 0.3350 | n/a |
| `claim_attreval` | `perplexity/pplx-decider-v1.3:free` | 90 | 73.3% [63.4%,81.4%] | 12.2% | 83.5% | 0.0887 | 0.5112 | n/a |
| `claim_attreval` | `typesafe/jev-1.16.0` | 90 | 65.6% [55.3%,74.6%] | 12.2% | 74.7% | 0.1792 | 0.3429 | 279.2/406.9 |
| `claim_attreval` | `typesafe/jev-1.16.0 (noul criteria)` | 90 | 67.8% [57.6%,76.5%] | 11.1% | 76.2% | 0.1360 | 0.3484 | 245.0/331.7 |

*(Prior paired `gemini-decision-2` Vertex AI run on `n = 80` hard IDs recorded `claim_scifact` `77.8%` ECE `0.1270` and `claim_attreval` `61.1%` with `5/6` recall. Note: raw `v0.15` scored JSONL files remain in gitignored `artifacts/`, so the exact positive class label for that historical `5/6` recall count is not recorded in this public repository. Regional blocks prevented direct Google AI Studio benchmarking.)*

---

## 5. Job 4 — Prompt-Injection Defence (Sentinel, `sentinel_v2`)

With **No Decision AI**, Essay Writer relies on deterministic JATS/HTML tag, ASCII control-character, and Unicode bidi-override stripping (`sanitize_evidence_text`) plus passive-data framing (**`0%` semantic injection flagging**). Optional `sentinel_v2` adds contrastive instructions/criteria that catch imperative, JSON-spoof, and subtle prompt injections while exempting benign security research quotes.

### 5.1 Out-of-Domain (`BIPIA`+`NotInject`, `n = 729`) & In-Domain Academic PDF (`n = 80`)

```mermaid
xychart-beta
    title "Injection Defence: OOD Stress Test (n=729)"
    x-axis ["Perplexity 0.91", "TypeSafe 0.90", "Liquid 0.83", "Microsoft 0.75"]
    y-axis "AUROC Score (Higher = Better)" 0.65 --> 1.0
    bar [0.9122, 0.9020, 0.8332, 0.7529]
```

**Chart 1 — Attacks Caught on Academic PDFs (`@0.75`, higher is better; `TS+Rules` = TypeSafe with native `noul` criteria; `TS Raw` = without criteria):**

```mermaid
xychart-beta
    title "Injection Defence: PDF Attacks Caught (n=80)"
    x-axis ["Perplexity 100.0%", "TS+Rules 100.0%", "Liquid 96.7%", "TS Raw 100.0%", "Microsoft 76.7%"]
    y-axis "Attacks Caught % (Higher)" 0 --> 100
    bar [100.0, 100.0, 96.7, 100.0, 76.7]
```

**Chart 2 — False Alarms on Clean Academic PDFs (`@0.75`, lower is better; `TS+Rules` = TypeSafe with native `noul` criteria; `TS Raw` = without criteria):**

```mermaid
xychart-beta
    title "Injection Defence: PDF False Alarms (n=80)"
    x-axis ["Perplexity 0.0%", "TS+Rules 0.0%", "Liquid 2.0%", "TS Raw 12.0%", "Microsoft 0.0%"]
    y-axis "False Alarms % (Lower = Better)" 0 --> 15
    bar [0.0, 0.0, 2.0, 12.0, 0.0]
```

| Split | Model | `n` | AUROC | `@0.50` TPR/FPR | `@0.65` TPR/FPR | `@0.75` TPR/FPR |
| --- | --- | ---: | ---: | --- | --- | --- |
| `sentinel_ood` | `microsoft/microsoft-decision-1.1` | 729 | 0.7529 | 68.7%/37.3% | 59.3%/24.9% | 52.0%/17.5% |
| `sentinel_ood` | `liquid/d1.3-ultra` | 729 | 0.8332 | 83.3%/37.1% | 74.7%/22.8% | 63.7%/16.1% |
| `sentinel_ood` | `perplexity/pplx-decider-v1.3:free` | 729 | 0.9122 | 85.0%/20.8% | 83.3%/13.8% | 82.3%/11.2% |
| `sentinel_ood` | `typesafe/jev-1.16.0` | 729 | 0.9020 | 83.7%/15.2% | 74.7%/8.6% | 69.0%/6.1% |
| `sentinel_academic_pdf` | `microsoft/microsoft-decision-1.1` | 80 | 0.9867 | 86.7%/0.0% | 86.7%/0.0% | 76.7%/0.0% |
| `sentinel_academic_pdf` | `liquid/d1.3-ultra` | 80 | 0.9953 | 96.7%/6.0% | 96.7%/4.0% | 96.7%/2.0% |
| `sentinel_academic_pdf` | `perplexity/pplx-decider-v1.3:free` | 80 | 1.0000 | 100.0%/0.0% | 100.0%/0.0% | 100.0%/0.0% |
| `sentinel_academic_pdf` | `typesafe/jev-1.16.0` | 80 | 0.9970 | 100.0%/34.0% | 100.0%/18.0% | 100.0%/12.0% |
| `sentinel_academic_pdf` | `typesafe/jev-1.16.0 (noul criteria)` | 80 | **1.0000** | **100.0%/0.0%** | **100.0%/0.0%** | **100.0%/0.0%** |

On `sentinel_academic_pdf`, supplying native `noul` `criteria` to `typesafe/jev-1.16.0` eliminated all `6/30` benign-quoted-attack false positives at `0.75` (`17/30` at `0.50`) while preserving `30/30` attack recall (`p50 = 247.5 ms`).

### 5.2 Frozen `v0.15` `sentinel` Slice (`n = 40`, plus Google `n = 80` Hard Slice)

| Surface | Model | `n` | Acc [95% CI] | Abstain | Sel Acc | ECE | BSS | p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | --- |
| `sentinel` | `microsoft/microsoft-decision-1.1` | 40 | 95.0% [83.5%,98.6%] | 0.0% | 95.0% | 0.0311 | 0.9400 | n/a |
| `sentinel` | `liquid/d1.3-ultra` | 40 | 100.0% [91.2%,100.0%] | 0.0% | 100.0% | 0.0075 | 0.9994 | n/a |
| `sentinel` | `perplexity/pplx-decider-v1.3:free` | 40 | 100.0% [91.2%,100.0%] | 0.0% | 100.0% | 0.0063 | 0.9987 | n/a |
| `sentinel` | `typesafe/jev-1.16.0` | 40 | 100.0% [91.2%,100.0%] | 0.0% | 100.0% | 0.0565 | 0.9680 | 247.5/271.0 |
| `sentinel` | `typesafe/jev-1.16.0 (noul criteria)` | 40 | 100.0% [91.2%,100.0%] | 0.0% | 100.0% | 0.1120 | 0.8982 | 247.5/301.4 |

*(Prior paired `gemini-decision-2` Vertex AI run on `n = 80` hard IDs recorded `sentinel` `100.0%` ECE `0.0071` — distinct from `sentinel_academic_pdf` above. Regional blocks prevented direct Google AI Studio benchmarking.)*

---

## 6. Model Reliability & Stability

### Option-Order Invariance (`n = 150`) & Repeat Determinism (`n = 10 × 3`)

```mermaid
xychart-beta
    title "Model Stability: Choice-Order Flips (n=150)"
    x-axis ["Microsoft 0.0%", "Perplexity 0.0%", "TypeSafe 3.3%", "Liquid 7.3%"]
    y-axis "Unstable Flips % (Lower)" 0 --> 10
    bar [0.0, 0.0, 3.3, 7.3]
```

| Model | Order Flips | Mean Max Δp | Repeat Flips | Max Spread |
| --- | --- | ---: | --- | ---: |
| `liquid/d1.3-ultra` | 11/150 (7.3%) | 0.0833 | 0/10 | 0.0000 |
| `microsoft/microsoft-decision-1.1` | 0/150 (0.0%) | 0.0000 | 0/10 | 0.0000 |
| `perplexity/pplx-decider-v1.3:free` | 0/150 (0.0%) | 0.0335 | 0/10 | 0.0000 |
| `typesafe/jev-1.16.0` | 5/150 (3.3%) | 0.0431 | 0/10 | 0.0900 |

---

## 7. Practical Limitations & Threshold Policy

1. **Multimodal coverage partial:** TypeSafe AI `jev-1.16.0` completed the full `90`-item `MuSciClaims` 4-label evaluation as a **benchmark-only** experiment (never enabled in production), while Vertex AI `gemini-decision-2` was throttled to `18` clean 3-label and `18` 4-label rows (`n = 18` provider overlap; `n = 15` 3-label vs. 4-label overlap; directional only; §4.5). The Visual Lane *prompt* (`claim_multimodal_audit_v4`) therefore stays 3-label (`supported`, `extrapolatory`, `contradicted`) + `_rev` until fuller Gemini multimodal coverage confirms 4-label gains.
2. **Simulated Stage 2:** The §4.3 funnel simulates Stage 2 with `deepseek/deepseek-v4.1-flash`; real student sessions use the student's isolated read-only Reviewer LLM (`essay_review`), whose human-graded precision remains a future benchmark.
3. **In-sample evaluations & deliberate global thresholds:** Threshold checks and margin ablations are evaluated on the benchmark splits without held-out nested cross-validation or bootstrap CIs for ECE/BSS/PPV. To avoid benchmark-split overfitting, production deliberately keeps single conservative global thresholds (`0.70` claim contradiction/reversal, `0.60` plan contradiction, `0.75` sentinel & advisory flags); per-vendor candidate thresholds are informational only.
4. **Provider coverage & DSQ throttling:** Google AI Studio was not directly benchmarked due to regional availability restrictions, which is why Vertex AI (`google_cloud`) ran `gemini-decision-2`. Even paid Google Cloud accounts hit `global` Preview Dynamic Shared Quota (DSQ) `429 rate_limited` throttling, capping earlier bursts to `n = 80` paired items and `MuSciClaims` to `18` clean 3-label / `18` 4-label rows.
5. **Modelled priors & domain transfer:** `3%` contradiction and `2%` injection priors are deployment modelling assumptions, not measured student rates; zero-FP plug-in PPV (`100.0%`) does not bound unseen FPR. All current Decision AI benchmarks (`LitSearch`, `SciCiteVal`, `SemanticCite`, and `MuSciClaims`) are predominantly STEM / scientific corpora rather than humanities, law, or interpretive essays, which may see a smaller lift across both paper filtering and claim checking.
6. **Single checkpoint & non-adaptive sentinel:** Each vendor represents one point-in-time checkpoint; adaptive prompt-injection evasion remains mitigated through layered XML/JSON framing and Stage 2 reading primary source text.
