# Writing Clarity & Readability Calibration Report

- **Companion Methodology Doc:** [How Essay Writer Checks Your Work (Verification Methodology)](verification-methodology.md) *(single source of truth for the 5-tier Voice & Clarity Precedence and active constants)*
- **Academic Helpers Guide:** [Academic Writing Helpers](academic-writing-helpers.md)
- **Offline Gate Calibration Suite:** `tests/test_stylometry_clarity.py` (`n = 25` cross-discipline passages)
- **Cross-Discipline Spot-Check:** Frozen 3-discipline benchmark (Business Report, Law Essay, STEM Paper) scored locally, via LanguageTool (`en-GB`, `level=picky`), and via two independent blind cross-family judges (Grok 4.7 and DeepSeek V4.1 Flash)

> [!NOTE]
> **In plain English:** University essays often become hard to read—not because the ideas are advanced, but because sentences pile up multiple nested clauses, abstract nouns, and undefined jargon before stating the point. Essay Writer's **Plain-First University** default opens complex ideas with a clear takeaway before technical depth while preserving natural sentence-length variety and strict academic rigor. Every clarity check is **advisory-only** (it never blocks compilation or fails a review) and **never overrides** your assignment brief, your own written sentences, or an uploaded student voice profile. This report documents our engineering calibration and blind evaluation—it is a transparent engineering check, not a peer-reviewed linguistics study.

---

## 1. Performance at a Glance

### Default Academic Baseline vs. Plain-First University Preset

| Evaluation Dimension | Previous Academic Baseline | Plain-First University Preset (Shipped) | Shift |
| --- | --- | --- | --- |
| **Flesch Reading Ease** *(university target `35–55`)* | `25.2` mean (`22.5–29.8`) | `40.9` mean (`34.1–48.6`) | **`+15.7` points** |
| **Flesch-Kincaid Grade Level** | `14.4` mean (`13.8–14.9`) | `12.0` mean (`10.9–13.0`) | **`-2.4` grades** |
| **Sentence-Length Burstiness (`std`, higher = more varied)** | `5.3` words (`5.1–5.6`) | `6.5` words (`6.2–6.9`) | **`+1.2` words** |
| **Clarity Clause Depth** *(true subordinators/sentence)* | `0.54` mean (`0.38–0.67`) | `0.36` mean (`0.30–0.48`) | **`-33%` nesting** |
| **Nominalizations (%)** | `2.4%` mean (`1.9%–3.3%`) | `1.6%` mean (`1.3%–1.8%`) | **`-33%`** |
| **Long Words (`>= 12` chars, %)** | `11.1%` mean (`7.1%–13.7%`) | `7.4%` mean (`6.9%–8.3%`) | **`-33%`** |
| **LanguageTool (`picky`) Style / Redundancy / Plain-English Flags** | `0` flags | `0` flags | **`0` regressions** |
| **Blind Non-Specialist Clarity (`1–10`, 2 model families)** | `6.75 / 10` | **`9.00 / 10`** *(unanimous `9.0` on 6/6 runs)* | **`+2.25`** |
| **Blind Naturalness & Rhythm (`1–10`, 2 model families)** | `7.58 / 10` | **`8.42 / 10`** *(won `5/6` runs)* | **`+0.83`** |
| **Blind Lecturer & Rubric Rigor (`1–10`, 2 model families)** | `8.17 / 10` | **`8.00 / 10`** *(held steady; `+1.0` on STEM)* | **`-0.17`** |
| **Overall Blind Pairwise Preference (`6` judgments)** | `1 / 6` | **`5 / 6` (`83%`)** | **Clear win** |

```mermaid
xychart-beta
    title "Readability: Flesch Reading Ease (Target Band 35-55)"
    x-axis ["Business Base", "Business Tuned", "Law Base", "Law Tuned", "STEM Base", "STEM Tuned"]
    y-axis "Flesch Reading Ease" 0 --> 60
    bar [23.3, 40.1, 29.8, 48.6, 22.5, 34.1]
```

```mermaid
xychart-beta
    title "Blind Cross-Family Judge Scores (Mean of Grok 4.7 + DeepSeek V4.1 Flash)"
    x-axis ["Plain-First Base", "Plain-First Tuned", "Naturalness Base", "Naturalness Tuned", "Lecturer Base", "Lecturer Tuned"]
    y-axis "Score (1-10)" 0 --> 10
    bar [6.75, 9.0, 7.58, 8.42, 8.17, 8.0]
```

---

## 2. Offline Gate Calibration Suite (`n = 25` Passages)

To verify that always-on advisory readability checks catch genuinely tangled or robotic assistant prose **without nagging clean student or university writing**, we run a permanent 25-passage regression suite (`tests/test_stylometry_clarity.py`) across Law, Medicine, Engineering, Finance, Humanities, and ESL student writing:

| Calibration Category | Passages (`n`) | Expected Outcome | Observed Result |
| --- | ---: | --- | --- |
| **Clean university & student prose** *(incl. dense legitimate STEM/Law, short-bullet ESL, and published-style prose)* | `13` | Zero clarity gate triggers (`0%` false-positive rate) | **`0 / 13` triggered (`0.0%` FPR)** |
| **Tangled multi-clause walls & dense nominalized blocks** | `10` | Advisory clarity highlight (`clause-overload` / `dense-prose-drift` / `long-wall-paragraph`) | **`10 / 10` caught (`100.0%` TPR)** |
| **Flat, mechanically uniform sentence runs** | `2` | Advisory rhythm warning (`monotone-cadence`) | **`2 / 2` caught (`100.0%` TPR)** |

### Key Threshold Design Choices

- **True subordinator counting (`TRUE_CLAUSE_SUBORDINATORS`):** `stylometry-clause-overload` counts genuine nesting subordinators (`although`, `whereas`, `while`, `unless`, `because`, `provided`, `whereby`, `notwithstanding`, etc.) while excluding everyday `that` and `since` so normal analytical citations and relative clauses do not trigger false alarms.
- **Profile-scaled long-sentence floor:** Long-sentence detection uses `max(40, round(profile.sentence_len_mean * 1.8))` words, so students whose uploaded writing samples naturally use longer sentences are never nagged by default thresholds.
- **Wide natural burstiness guardrail:** The `standard` preset targets `mean = 17.5` words with a **wide standard deviation (`std = 7.0`, `10–24` word band)** rather than a narrow uniform length—keeping prose crisp while actively discouraging mechanical uniformity.

---

## 3. Cross-Discipline Quantitative Breakdown

Three matched ~380-word university body sections (Business Report on Scope 3 carbon accounting, Law Essay on implied good faith in relational contracts, and STEM Paper on brackish reverse osmosis fouling) were drafted blind from real section-slice briefs under the previous baseline vs. the shipped Plain-First preset:

| Discipline | Variant | Flesch Ease | FK Grade | Mean Len | Burstiness (`std`) | Clarity Depth | Nom (%) | Long Words (%) | LT `picky` Style Flags |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Business Report** | Baseline | `23.3` | `14.6` | `18.4` | `5.2` | `0.67` | `2.1%` | `13.7%` | `0` |
| **Business Report** | **Plain-First** | **`40.1`** | **`12.2`** | `18.4` | **`6.9`** | **`0.48`** | **`1.3%`** | **`8.3%`** | **`0`** |
| **Law Essay** | Baseline | `29.8` | `13.8` | `18.8` | `5.6` | `0.38` | `3.3%` | `12.4%` | `0` |
| **Law Essay** | **Plain-First** | **`48.6`** | **`10.9`** | `18.7` | **`6.2`** | **`0.31`** | **`1.8%`** | **`6.9%`** | **`0`** |
| **STEM Paper** | Baseline | `22.5` | `14.9` | `19.3` | `5.1` | `0.58` | `1.9%` | `7.1%` | `0` |
| **STEM Paper** | **Plain-First** | **`34.1`** | **`13.0`** | `18.1` | **`6.3`** | **`0.30`** | **`1.7%`** | **`6.9%`** | **`0`** |

**Takeaway:** Simpler phrasing did **not** flatten prose rhythm—sentence-length burstiness (`std`) rose on all three disciplines (`+0.6` to `+1.7` words), and LanguageTool (`en-GB`, `level=picky`) reported zero `STYLE`, `REDUNDANCY`, `PLAIN_ENGLISH`, or `GRAMMAR` flags across all tuned drafts.

---

## 4. Blind Cross-Family Judge Evaluation

Draft pairs were presented in randomized `Draft X` / `Draft Y` order (no model knew which draft was tuned) to two independent model families—**Grok 4.7** and **DeepSeek V4.1 Flash**—scoring three distinct personas on a `1–10` scale:

| Topic | Independent Judge | Non-Specialist Clarity | Lecturer & Rubric Rigor | Naturalness & Rhythm | Blind Winner |
| --- | --- | ---: | ---: | ---: | :---: |
| **Business Report** | Grok 4.7 | `6.0 → 9.0` | `8.0 → 7.0` | `7.0 → 8.0` | **Plain-First** |
| **Business Report** | DeepSeek V4.1 Flash | `8.0 → 9.0` | `9.0 → 8.5` | `8.5 → 9.0` | **Plain-First** |
| **Law Essay** | Grok 4.7 | `6.0 → 9.0` | `8.0 → 7.0` | `6.0 → 8.0` | **Plain-First** |
| **Law Essay** | DeepSeek V4.1 Flash | `8.5 → 9.0` | `9.0 → 8.5` | `9.0 → 8.5` | Baseline *(narrow)* |
| **STEM Paper** | Grok 4.7 | `5.0 → 9.0` | `7.0 → 8.0` | `7.0 → 8.0` | **Plain-First** |
| **STEM Paper** | DeepSeek V4.1 Flash | `7.0 → 9.0` | `8.0 → 9.0` | `8.0 → 9.0` | **Plain-First** |

---

## 5. Rejected Ablation: Stricter Gloss & Register Constraints

Because both judges noted minor glossary-style parentheticals on the tuned Business and Law drafts, we tested an **Iteration-2 prompt ablation** that restricted glossing to *"only genuinely unfamiliar terms without stacked parenthetical or em-dash definitions"* and tightened formal register rules, then evaluated Iteration 1 vs. Iteration 2 head-to-head with the same two blind judges:

- **Result: Rejected (`1 / 6` wins for the stricter prompt; `5 / 6` wins for shipped Iteration 1).**
  - **Grok 4.7:** Shipped Iteration 1 won **3 / 3** (`Business`, `Law`, `STEM`).
  - **DeepSeek V4.1 Flash:** Shipped Iteration 1 won **2 / 3** (`Business`, `STEM`); the stricter prompt won only `Law` on lecturer rigor (`9.0` vs. `7.5`).
- **Why it failed:** Restricting first-use glosses caused the drafter to skip explaining core technical terms (`critical flux`, `SEC`, `strict necessity test`), dropping STEM non-specialist comprehension (`9 → 6` on Grok) and compressing sentence-length burstiness (`std` dropped on all three topics: `6.9 → 5.2`, `6.2 → 5.5`, `6.3 → 5.6`).
- **Policy decision:** Just as we rejected the extra `0.10` runner-up margin gate in [decision-calibration-report.md](decision-calibration-report.md), we **rejected** the stricter gloss-restriction prompt and kept the simpler, higher-performing Iteration-1 guidance.

---

## 6. Practical Limitations & Scope Policy

- **Small cross-discipline sample (`n = 3` paired sections):** The blind judge evaluation is a focused cross-discipline spot-check across Business, Law, and STEM rather than a large statistical corpus. It validates directional clarity and rhythm gains alongside the deterministic 25-passage gate calibration suite.
- **Advisory-only enforcement:** Clarity rules surface as optional polish highlights (`commit_section`, `gates`, `preview`, and `<module>-findings.docx`) and never block compilation or override Stage 2 claim-support verdicts.
- **Strict voice hierarchy:** Uploaded student writing samples, Micro Writing Sheet notes, and student-edited sentences always take precedence over the default preset (see [Verification Methodology §4](verification-methodology.md#4-voice--clarity-precedence-5-tiers)).
