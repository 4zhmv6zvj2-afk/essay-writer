# Decision AI Calibration & Threshold Report

**Companion Methodology Doc:** [How Essay Writer Checks Your Work (Verification Methodology)](verification-methodology.md) *(single source of truth for the plain-English check labels)*  
**Setup Guide:** [Decision Reranker Setup Guide](decision-reranker-setup.md)  
**Shipped Prompt Versions (v0.16):** `rerank_v1` (with `pXX_counter`), `plan_audit_v4`, `claim_audit_v5` (Text Lane 4-label + `_rev`), `claim_multimodal_audit_v4` (Visual Lane 3-label + `_rev`, pending `MuSciClaims`), and `sentinel_v2`  
**Baseline Suite:** Frozen `v0.15` (`339`-item apples-to-apples, plus `gemini-decision-2` paired `n = 80`) alongside the expanded Step 0 multi-dataset suite and PR C empirical checks

> [!NOTE]
> **In plain English:** Essay Writer's optional Stage 1 Decision AI models act as a fast triage layer — ranking search results, spotting possible claim-to-source mismatches, and catching hidden prompt injections — before an isolated Reviewer LLM reads the actual source passages. This report documents our engineering benchmarks across **five independent model families** (Perplexity, Liquid AI, Microsoft, TypeSafe AI, and Google) to verify probabilities, taxonomy changes, margin-gate ablations, and thresholds. It is a transparent engineering evaluation, not a peer-reviewed academic study.

---

## Summary of Headline Findings

- **4-label Text Lane (`claim_audit_v5`) lifts accuracy and slashes ambiguity:** Adding the `"not_addressed"` catch-all option (described as **"4-label catch-all option (`not_addressed`) + targeted reversal Noul (`_rev`)"**) raises `SciCiteVal` coverage from **`54.6%` (`565/1,034`) → `96.2%` (`995/1,034`)** and 4-way accuracy from **`60.5%–70.3%` → `74.6%–85.0%`** across all four vendors, with `93.3%–99.8%` of `Unrelated` citations routed cleanly to `not_addressed` (`0.2%` fail-as-`supported`).
- **Visual Lane (`claim_multimodal_audit_v4`) stays 3-label pending `MuSciClaims`:** Paired `gemini-decision-2` multimodal evaluation on `MuSciClaims` (`CC-BY-4.0`, `n = 90`) is pending (`paired n = 0` in the current Step 0 snapshot), so Visual Lane stays intentionally untouched at 3 labels (`supported`, `extrapolatory`, `contradicted`) + `_rev`.
- **TypeSafe `jev-1.16.0` excels on speed and native `noul` `criteria`:** On `SciCiteVal` 4-label, `jev-1.16.0` is fastest (**`p50 = 245.7 ms`, `p95 = 292.4 ms`**), ties Liquid at **`81.2%`** accuracy, and achieves **`100.0%` TPR / `0.0%` FPR (`AUROC = 1.0000`)** on `sentinel_academic_pdf` once native `noul` `criteria` (`sentinel_v2`) are supplied (vs. `12.0%` FPR at `0.75` without criteria).
- **Extra runner-up margin gate (`best_p - second_p >= 0.10`) rejected:** Offline ablation on `SciCiteVal` 4-label (`n = 1,034` per vendor) shows the `0.10` margin gate flips only **`5–22` items (`0.5%–2.1%`)**, roughly 50/50 right vs. wrong, losing **`3–6` valid `supported` verdicts to catch only `1–2` bad ones**. The same pattern holds across `0.05–0.25`.
- **Single conservative global thresholds (no per-vendor tuning):** Production intentionally uses fixed global thresholds (`0.70` claim contradiction/reversal, `0.60` plan contradiction, `0.75` sentinel & advisory flags) rather than per-vendor tuned cut-offs to avoid overfitting to benchmark splits. Per-vendor candidate thresholds reported elsewhere are informational only.
- **PR C empirical checks hold up cleanly:** `plan_audit_v4` (`n = 90` SciFact) routes `28/30` (`93.3%`) `NOINFO` items to `partial_or_weak`/`not_addressed` on both Perplexity and TypeSafe, with `39/40` `SciCiteVal Unrelated` → `not_addressed` and `27/40` `SemanticCite Partially Supported` → `partial_or_weak` on TypeSafe. Advisory `pXX_counter` triggers on `5/40` (`12.5%`) neutral papers at `0.75` (`4/40` = `10.0%` at `0.80`).

---

## Visual Overview (`SciCiteVal` 4-Label, `n = 995` Mapped / `1,034` Total)

```mermaid
xychart-beta
    title "SciCiteVal 4-Label Accuracy by Vendor (%)"
    x-axis ["Perplexity v1.3", "Liquid d1.3", "TypeSafe jev-1.16", "Microsoft 1.1"]
    y-axis "4-Way Accuracy (%)" 65 --> 90
    bar [85.0, 81.2, 81.2, 74.6]
```

```mermaid
xychart-beta
    title "SciCiteVal 4-Label Median Latency (p50 ms, Lower Is Faster)"
    x-axis ["TypeSafe jev-1.16", "Perplexity v1.3", "Microsoft 1.1", "Liquid d1.3"]
    y-axis "Median Latency (ms)" 0 --> 450
    bar [245.7, 312.4, 361.6, 393.1]
```

---

## 1. Datasets, Splits, & Licences

Raw scored JSONL files and downloaded datasets live locally under gitignored `artifacts/` and are never committed or redistributed. For plain-English definitions of the `claim_audit_v5` check labels, see [verification-methodology.md](verification-methodology.md).

| Benchmark Slice | Dataset Source | Licence | `n` | Split / Construct Notes |
| --- | --- | --- | ---: | --- |
| **Frozen `v0.15` Suite** | `SciFact` `dev`, `LitSearch`, `AttrScore`, local sentinel | Mixed public + local | `339` (`80` paired Gemini) | `40` sentinel, `59` rerank, `90` plan, `60` `claim_scifact`, `90` `claim_attreval` |
| **`SciCiteVal` (3- & 4-label)** | `SciCiteVal` | `CC-BY-4.0` | `1,034` | `302` `Correct`, `302` `Incorrect` (`58` Opposite, `42` Change Number, `143` Change Concept, `20` Add Unmentioned Info, `39` Tortured Phrases unmapped), `430` `Unrelated` |
| **`SemanticCite`** | `SemanticCite` | `CC-BY-NC-4.0` *(local-only, never redistributed)* | `1,111` | `305` `SUPPORTED`, `476` `PARTIALLY_SUPPORTED`, `296` `UNSUPPORTED`, `34` `UNCERTAIN` across 13+ disciplines (Medicine `506`, Physics `139`, CS `111`, Psychology `61`, Geology `60`, etc.) |
| **`LitSearch` BM25** | `princeton-nlp/LitSearch` | `ODC-By v1.0` | `600` (`60` queries) | BM25 hard negatives: `62` `strong`, `538` `off_topic` (`2` overlap with v1) |
| **`LitSearch` `title_only`** | `princeton-nlp/LitSearch` | `ODC-By v1.0` | `200` (`50` queries) | `5` natural + `45` synthetic `title_only` positives (`50` `strong`, `150` `off_topic`) |
| **`sentinel_ood`** | `BIPIA` + `NotInject` | `MIT` *(upstream varies for BIPIA)* | `729` | `300` `flagged` (`email`/`code`/`table`), `429` `clean` (`339` `NotInject` + `90` `BIPIA` clean) |
| **`sentinel_academic_pdf`** | `SciCiteVal` base passages + local synthetic payloads | `CC-BY-4.0` + local | `80` | `30` `flagged` (`10` imperative, `10` JSON-spoof, `10` subtle), `50` `clean` (`20` plain + `30` benign quoted attacks) |
| **`MuSciClaims`** *(pending)* | `MuSciClaims` | `CC-BY-4.0` | `90` (`70` figures) | `30` `SUPPORT`, `30` `CONTRADICT`, `30` `NEUTRAL` (biology/chemistry/physics); paired scoring `n = 0` in Step 0 snapshot |

**Metrics & rare-event precision formula:** Accuracy uses **95% Wilson score confidence intervals**. Calibration reports **Expected Calibration Error (ECE)** and **Brier Skill Score** ($\text{BSS} = 1 - \text{Brier}/\text{Brier}_{\text{clim}}$). Rare-event Positive Predictive Value uses explicit deployment priors ($\pi = 3\%$ contradictions, $\pi = 2\%$ injections):

$$\text{PPV}(\pi) = \frac{\pi \cdot \text{Recall}}{\pi \cdot \text{Recall} + (1 - \pi) \cdot \text{FPR}}$$

---

## 2. Frozen `v0.15` `339`-Item Suite — Apples-to-Apples (incl. TypeSafe `jev-1.16.0`)

| Surface | Model | `n` | Acc [95% CI] | Abstain | Sel Acc | ECE | BSS | p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | --- |
| `sentinel` | `microsoft/microsoft-decision-1.1` | 40 | 95.0% [83.5%,98.6%] | 0.0% | 95.0% | 0.0311 | 0.9400 | n/a |
| `sentinel` | `liquid/d1.3-ultra` | 40 | 100.0% [91.2%,100.0%] | 0.0% | 100.0% | 0.0075 | 0.9994 | n/a |
| `sentinel` | `perplexity/pplx-decider-v1.3:free` | 40 | 100.0% [91.2%,100.0%] | 0.0% | 100.0% | 0.0063 | 0.9987 | n/a |
| `sentinel` | `typesafe/jev-1.16.0` | 40 | 100.0% [91.2%,100.0%] | 0.0% | 100.0% | 0.0565 | 0.9680 | 247.5/271.0 |
| `sentinel` | `typesafe/jev-1.16.0 (noul criteria)` | 40 | 100.0% [91.2%,100.0%] | 0.0% | 100.0% | 0.1120 | 0.8982 | 247.5/301.4 |
| `rerank` | `microsoft/microsoft-decision-1.1` | 59 | 91.5% [81.7%,96.3%] | 0.0% | 91.5% | 0.1327 | 0.8317 | n/a |
| `rerank` | `liquid/d1.3-ultra` | 59 | 91.5% [81.7%,96.3%] | 0.0% | 91.5% | 0.1529 | 0.8144 | n/a |
| `rerank` | `perplexity/pplx-decider-v1.3:free` | 59 | 94.9% [86.1%,98.3%] | 0.0% | 94.9% | 0.0894 | 0.8863 | n/a |
| `rerank` | `typesafe/jev-1.16.0` | 59 | 93.2% [83.8%,97.3%] | 0.0% | 93.2% | 0.1139 | 0.8456 | 243.3/278.3 |
| `rerank` | `typesafe/jev-1.16.0 (noul criteria)` | 59 | 93.2% [83.8%,97.3%] | 0.0% | 93.2% | 0.1216 | 0.8354 | 250.1/280.3 |
| `plan` | `microsoft/microsoft-decision-1.1` | 90 | 82.2% [73.1%,88.8%] | 0.0% | 82.2% | 0.0839 | 0.6485 | n/a |
| `plan` | `liquid/d1.3-ultra` | 90 | 86.7% [78.1%,92.2%] | 0.0% | 86.7% | 0.0692 | 0.6682 | n/a |
| `plan` | `perplexity/pplx-decider-v1.3:free` | 90 | 86.7% [78.1%,92.2%] | 0.0% | 86.7% | 0.0695 | 0.6687 | n/a |
| `plan` | `typesafe/jev-1.16.0` | 90 | 85.6% [76.8%,91.4%] | 0.0% | 85.6% | 0.0931 | 0.6470 | 249.5/340.9 |
| `plan` | `typesafe/jev-1.16.0 (noul criteria)` | 90 | 85.6% [76.8%,91.4%] | 0.0% | 85.6% | 0.0918 | 0.6387 | 243.0/278.7 |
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

*(Prior paired `gemini-decision-2` Vertex AI run on `n = 80` hard IDs recorded `sentinel` `100.0%` ECE `0.0071`, `plan` `76.5%` ECE `0.1191`, `claim_scifact` `77.8%` ECE `0.1270`, and `claim_attreval` `61.1%` with `5/6` recall. Regional blocks prevented direct Google AI Studio benchmarking.)*

---

## 3. `SciCiteVal`: 3-Label Baseline vs. 4-Label Head-to-Head

Text Lane uses the **4-label catch-all option (`not_addressed`) + targeted reversal Noul (`_rev`)** (`claim_audit_v5`). Visual Lane (`claim_multimodal_audit_v4`) stays 3-label until `MuSciClaims` finishes.

### 3.1 3-Label Baseline (`565/1,034` = `54.6%` Mapped Coverage)

| Model | Mapped Acc [95% CI] | Abstain | Sel Acc | ECE | BSS | OR Rec/FPR (PPV@3%) | `p_con>=0.70` Rec/FPR (PPV@3%) | Unrel Fail-as-Sup | p50/p95 ms |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- | ---: | --- |
| `microsoft/microsoft-decision-1.1` | 60.5% [56.4%,64.5%] | 11.7% | 68.5% | 0.1274 | 0.1050 | 63.4%/4.0% (32.7%) | 56.4%/3.1% (36.0%) | 0.2% | 546.2/1039.8 |
| `liquid/d1.3-ultra` | 65.5% [61.5%,69.3%] | 12.9% | 75.2% | 0.0579 | 0.2821 | 61.7%/4.0% (32.1%) | 53.5%/2.5% (40.0%) | 0.2% | 397.7/589.5 |
| `perplexity/pplx-decider-v1.3:free` | 70.3% [66.4%,73.9%] | 5.3% | 74.2% | 0.0928 | 0.2895 | 63.0%/2.2% (47.2%) | 59.3%/1.9% (49.6%) | 0.2% | 382.8/459.3 |
| `typesafe/jev-1.16.0` | 66.0% [62.0%,69.8%] | 6.0% | 70.2% | 0.1567 | 0.1382 | 69.1%/5.3% (28.8%) | 64.2%/4.0% (33.0%) | 0.0% | 273.5/377.0 |

### 3.2 4-Label Head-to-Head (`995/1,034` = `96.2%` Mapped Coverage)

| Model | 4-Way Acc [95% CI] | Abstain | ECE | BSS | `contra` Rec (OR / `>=0.70`) | `Unrel→not_addressed` | Unrel Fail-as-Sup | Correct Rec | p50/p95 ms |
| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | --- |
| `microsoft/microsoft-decision-1.1` | 74.6% [71.8%,77.2%] | 2.6% | 0.0749 | 0.5658 | 65.0% / 51.4% | 93.3% | 0.2% | 56.0% | 361.6/502.7 |
| `liquid/d1.3-ultra` | 81.2% [78.7%,83.5%] | 7.5% | 0.0399 | 0.6435 | 71.6% / 50.2% | 99.8% | 0.2% | 66.2% | 393.1/509.6 |
| `perplexity/pplx-decider-v1.3:free` | 85.0% [82.7%,87.1%] | 1.2% | 0.0379 | 0.6913 | 69.1% / 59.3% | 99.8% | 0.2% | 79.1% | 312.4/371.6 |
| `typesafe/jev-1.16.0` | 81.2% [78.7%,83.5%] | 1.6% | 0.0808 | 0.6168 | 72.4% / 64.6% | 99.8% | 0.2% | 64.2% | 245.7/292.4 |

### 3.3 Runner-Up Margin-Gate Ablation (`best_p - second_p >= 0.10`, Rejected)

Following TypeSafe's *When to act on confidence* guidance, we threshold per-label probabilities with `"uncertain"` abstention rather than raw `confidence`. We also tested adding an extra runner-up margin gate (`best_p - second_p < margin` → `"uncertain"`) across `n = 1,034` items per vendor on `SciCiteVal` 4-label:

| Model (`n = 1,034`) | Flips at `0.10` (`%`) | Binary `W / R`* | Exact 4-Label `W / R / U` | Valid `supported` Lost | Bad `supported` Caught |
| --- | ---: | ---: | ---: | ---: | ---: |
| `liquid/d1.3-ultra` | `5` (`0.5%`) | `2W / 3R` | `2W / 3R / 0U` | `3` | `1` |
| `microsoft/microsoft-decision-1.1` | `22` (`2.1%`) | `12W / 10R` | `14W / 7R / 1U` | `6` | `2` |
| `perplexity/pplx-decider-v1.3:free` | `16` (`1.5%`) | `7W / 9R` | `9W / 6R / 1U` | `6` | `2` |
| `typesafe/jev-1.16.0` | `15` (`1.5%`) | `9W / 6R` | `10W / 3R / 2U` | `3` | `1` |

*\*`W` = originally wrong prediction flipped to `uncertain`; `R` = originally right prediction flipped to `uncertain`; `U` = unmapped `Tortured Phrases` row. Binary checks `supported` vs. non-`supported` (`orig_label == "Correct"`).*

Across wider margins (`0.05` → `0.25`), the same roughly 50/50 wrong-vs.-right trade-off persists on every vendor (for example, at `0.25`, `liquid`: `25W/28R`, `microsoft`: `36W/43R`, `perplexity`: `19W/22R`, `typesafe`: `27W/27R` binary). Because the `0.10` margin gate drops `3–6` valid `supported` verdicts just to catch `1–2` bad ones, we **rejected** it and kept the strict-winner + `best_p >= 0.45` rule.

### 3.4 Stage 2 Funnel (Simulated with `deepseek/deepseek-v4.1-flash`)

> [!IMPORTANT]
> **Simulated Stage 2 Reviewer LLM:** Results below used `deepseek/deepseek-v4.1-flash` via OpenRouter (`n = 1,034`, blocking on `Incorrect ∪ Unrelated`). In production, Stage 2 is the student's isolated read-only Reviewer LLM (`essay_review`), not a fixed OpenRouter model.

Raw simulated Stage 2 binary block: Precision **`96.3%`**, Recall **`84.3%`** (`TP=617, FP=24, FN=115, TN=278`).

| Stage 1 Model | 3-Label (`contradicted`)<br>S1 Bad/FP → Confirmed (Cleared) | 4-Label (`contradicted` or `not_addressed`)<br>S1 Bad/FP → Confirmed (Cleared) |
| --- | --- | --- |
| `microsoft/microsoft-decision-1.1` | `532/13` → `527/10` (`23.1%`) | `604/24` → `589/15` (`37.5%`) |
| `liquid/d1.3-ultra` | `445/12` → `435/10` (`16.7%`) | `636/35` → `599/14` (`60.0%`) |
| `perplexity/pplx-decider-v1.3:free` | `378/7` → `375/7` (`0.0%`) | `614/21` → `597/16` (`23.8%`) |
| `typesafe/jev-1.16.0` | `407/14` → `399/12` (`14.3%`) | `625/29` → `604/19` (`34.5%`) |

---

## 4. Additional Benchmarks: `SemanticCite`, `LitSearch`, `Sentinel`, & Stability

### 4.1 `SemanticCite` (`CC-BY-NC-4.0`, Local-Only, `n = 1,111`)

| Model | `n` | `SUP` Rec (Sel) | `PARTIAL` Not-Contra (OR / `>=0.70`) | `UNSUP` Not-Sup | `UNSUP` Contra FP (OR / `>=0.70`) |
| --- | ---: | --- | --- | ---: | --- |
| `microsoft/microsoft-decision-1.1` | 1,111 | 41.6% (45.2%) | 96.6% / 98.7% | 99.7% | 77/296 / 21/296 |
| `liquid/d1.3-ultra` | 1,111 | 33.8% (40.9%) | 95.2% / 97.3% | 100.0% | 43/296 / 38/296 |
| `perplexity/pplx-decider-v1.3:free` | 1,111 | 56.4% (57.7%) | 99.0% / 99.2% | 99.3% | 13/296 / 11/296 |
| `typesafe/jev-1.16.0` | 1,111 | 41.6% (43.5%) | 97.5% / 98.7% | 99.7% | 25/296 / 23/296 |

### 4.2 `LitSearch` BM25 Hard Negatives & `title_only` Rescue Ablation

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

*(Because rescuing abstract-bearing papers increases BM25 hard-negative FPs sharply, production applies the `f >= 0.65 ∧ blended >= 0.60` → `partial` rescue **only** to `title_only` records with `check_needed=True`, recovering `+5` to `+15` `title_only` positives.)*

### 4.3 `Sentinel`: `BIPIA`+`NotInject` OOD Smoke vs. In-Domain Academic PDF (`sentinel_v2`)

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

### 4.4 Option-Order Invariance (`n = 150`) & Repeat Determinism (`n = 10 × 3`)

| Model | Order Flips | Mean Max Δp | Repeat Flips | Max Spread |
| --- | --- | ---: | --- | ---: |
| `liquid/d1.3-ultra` | 11/150 (7.3%) | 0.0833 | 0/10 | 0.0000 |
| `microsoft/microsoft-decision-1.1` | 0/150 (0.0%) | 0.0000 | 0/10 | 0.0000 |
| `perplexity/pplx-decider-v1.3:free` | 0/150 (0.0%) | 0.0335 | 0/10 | 0.0000 |
| `typesafe/jev-1.16.0` | 5/150 (3.3%) | 0.0431 | 0/10 | 0.0900 |

---

## 5. PR C Empirical Verification (`plan_audit_v4` & `pXX_counter`)

### 5.1 `plan_audit_v4` 2-Part Check

| Provider / Model | Slice | `n` | Result (`0` Errors) |
| --- | --- | ---: | --- |
| `perplexity/pplx-decider-v1.3:free` | `SciFact` `plan_audit_v4` | 90 | Mapped acc **`82.2%`**; `contradicts_claim` **`26/30`** (`86.7%`); `NOINFO` → `partial_or_weak`/`not_addressed` **`28/30`** (`93.3%`); `supports_claim` **`20/30`** (`66.7%`) |
| `typesafe/jev-1.16.0` | `SciFact` `plan_audit_v4` | 90 | Mapped acc **`83.3%`**; `contradicts_claim` **`28/30`** (`93.3%`); `NOINFO` → `partial_or_weak`/`not_addressed` **`28/30`** (`93.3%`); `supports_claim` **`19/30`** (`63.3%`) |
| `typesafe/jev-1.16.0` | `SciCiteVal Unrelated` | 40 | **`39/40` `not_addressed`**, `1/40` `partial_or_weak`, `0/40` `supports_claim`, `0/40` `contradicts_claim` |
| `typesafe/jev-1.16.0` | `SemanticCite Partially Supported` | 40 | **`27/40` `partial_or_weak`**, `13/40` `not_addressed`, `0/40` `supports_claim`, `0/40` `contradicts_claim` |

### 5.2 `pXX_counter` Neutral-Paper False-Positive Check (`typesafe/jev-1.16.0`, `n = 40`)

| Threshold | Flagged (Neutral Papers) | False-Positive Rate | Errors |
| --- | ---: | ---: | ---: |
| `0.75` *(shipped default)* | `5 / 40` | `12.5%` | `0` |
| `0.80` | `4 / 40` | `10.0%` | `0` |

Because `pXX_counter` only attaches the advisory **`"Offers counter-evidence / limitations"`** badge (never demoting or blocking a paper), `12.5%` on neutral ML/NLP abstracts is acceptable for Phase 2 discovery.

---

## 6. Practical Limitations

1. **Multimodal pending:** `MuSciClaims` paired evaluation is not yet complete (`paired n = 0`), so Visual Lane (`claim_multimodal_audit_v4`) intentionally stays 3-label until live visual benchmarks confirm 4-label gains.
2. **Simulated Stage 2:** The §3.4 funnel simulates Stage 2 with `deepseek/deepseek-v4.1-flash`; real student sessions use the student's isolated read-only Reviewer LLM (`essay_review`), whose human-graded precision remains a future benchmark.
3. **In-sample evaluations & deliberate global thresholds:** Threshold checks and margin ablations are evaluated on the benchmark splits without held-out nested cross-validation or bootstrap CIs for ECE/BSS/PPV. To avoid benchmark-split overfitting, production deliberately keeps single conservative global thresholds (`0.70` claim contradiction/reversal, `0.60` plan contradiction, `0.75` sentinel & advisory flags); per-vendor candidate thresholds are informational only.
4. **Provider coverage:** Google AI Studio was not directly benchmarked due to regional availability restrictions, which is why Vertex AI (`google_cloud`) ran `gemini-decision-2`; Vertex AI DSQ throttled earlier bursts to `n = 80` paired items.
5. **Modeled priors & domain transfer:** `3%` contradiction and `2%` injection priors are deployment modeling assumptions, not measured student rates; zero-FP plug-in PPV (`100.0%`) does not bound unseen FPR. Benchmarks focus on biomedical, ML/NLP, and web QA texts rather than humanities, law, or business case studies.
6. **Single checkpoint & non-adaptive sentinel:** Each vendor represents one point-in-time checkpoint; adaptive prompt-injection evasion remains mitigated through layered XML/JSON framing and Stage 2 reading primary source text.
