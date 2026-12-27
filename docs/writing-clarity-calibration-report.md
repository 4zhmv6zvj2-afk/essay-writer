# Writing clarity and readability calibration report

- Companion methodology: [How Essay Writer checks your work (Verification Methodology)](verification-methodology.md) (single source of truth for the five-tier voice and clarity precedence and active constants)
- Writing helpers: [Academic writing helpers](academic-writing-helpers.md)
- Offline gate calibration suite: `tests/test_stylometry_clarity.py` (`n = 25` passages across disciplines)
- Cross-discipline spot-check: frozen 3-discipline benchmark (Business report, Law essay, STEM paper) scored locally, with LanguageTool (`en-GB`, `level=picky`), and by two blind cross-family judges (Grok 4.7 and DeepSeek V4.1 Flash)

> [!NOTE]
> Many university drafts are hard to follow because sentences bury the main point under nested clauses and undefined jargon. Essay Writer's default Standard academic (`standard`) preset uses plain-first university prose: it opens each section and complex concept with a plain takeaway before moving into formal theory or technical detail, while keeping sentence lengths varied and academic rigor intact. Every clarity check is advisory only: it never blocks compilation or fails a review, and it never overrides your assignment brief, your own written sentences, or an uploaded student voice profile. This report records our gate tests and blind evaluation. It is an internal engineering benchmark, not a peer-reviewed study.

## 1. Performance at a glance

### Previous academic baseline vs. shipped plain-first preset

| Evaluation dimension | Previous baseline | Plain-first preset (shipped) | Shift |
| --- | --- | --- | --- |
| Flesch Reading Ease (university target `35-55`) | `25.2` mean (`22.5-29.8`) | `40.9` mean (`34.1-48.6`) | `+15.7` points |
| Flesch-Kincaid grade level | `14.4` mean (`13.8-14.9`) | `12.0` mean (`10.9-13.0`) | `-2.4` grades |
| Sentence-length burstiness (`std`, higher is more varied) | `5.3` words (`5.1-5.6`) | `6.5` words (`6.2-6.9`) | `+1.2` words |
| Clarity clause depth (true subordinators per sentence) | `0.54` mean (`0.38-0.67`) | `0.36` mean (`0.30-0.48`) | `-33%` nesting |
| Nominalizations (%) | `2.4%` mean (`1.9%-3.3%`) | `1.6%` mean (`1.3%-1.8%`) | `-33%` |
| Long words (`>= 12` chars, %) | `11.1%` mean (`7.1%-13.7%`) | `7.4%` mean (`6.9%-8.3%`) | `-33%` |
| LanguageTool (`picky`) style, redundancy, and plain-English flags | `0` flags | `0` flags | `0` regressions |
| Blind non-specialist clarity (`1-10`, 2 model families) | `6.75 / 10` | `9.00 / 10` (`9.0` on all 6 runs) | `+2.25` |
| Blind naturalness and rhythm (`1-10`, 2 model families) | `7.58 / 10` | `8.42 / 10` (won `5/6` runs) | `+0.83` |
| Blind lecturer and rubric rigor (`1-10`, 2 model families) | `8.17 / 10` | `8.00 / 10` (`+1.0` on STEM) | `-0.17` |
| Blind pairwise preference (`6` judgments) | `1 / 6` | `5 / 6` (`83%`) | Plain-first preferred |

```mermaid
xychart-beta
    title "Readability: Bar 1 = Baseline, Bar 2 = Tuned (Higher = Easier, Target 35-55)"
    x-axis [Business, Law, STEM]
    y-axis "Flesch Ease" 0 --> 60
    bar [23.3, 29.8, 22.5]
    bar [40.1, 48.6, 34.1]
```

```mermaid
xychart-beta
    title "Blind Judges (Grok 4.7 + DeepSeek): Bar 1 = Baseline, Bar 2 = Tuned (Higher = Better)"
    x-axis [Clarity, Flow, Rigor]
    y-axis "Score (1-10)" 0 --> 10
    bar [6.75, 7.58, 8.17]
    bar [9.0, 8.42, 8.0]
```

## 2. Offline gate calibration suite (`n = 25` passages)

To check that advisory readability rules catch tangled or monotone assistant prose without nagging clean student writing, we run a 25-passage regression suite (`tests/test_stylometry_clarity.py`) spanning Law, Medicine, Engineering, Finance, Humanities, and ESL student writing.

| Calibration category | Passages (`n`) | Expected outcome | Observed result |
| --- | ---: | --- | --- |
| Clean university and student prose (including dense STEM/Law, short-bullet ESL, and published-style prose) | `13` | Zero clarity gate triggers (`0%` false-positive rate) | `0 / 13` triggered (`0.0%` FPR) |
| Tangled multi-clause walls and dense nominalized blocks | `10` | Advisory highlight (`clause-overload`, `dense-prose-drift`, or `long-wall-paragraph`) | `10 / 10` caught (`100.0%` TPR) |
| Flat, mechanically uniform sentence runs | `2` | Advisory rhythm warning (`stylometry-uniform-cadence`) | `2 / 2` caught (`100.0%` TPR) |

### Threshold design choices

`stylometry-clause-overload` counts genuine nesting subordinators in `TRUE_CLAUSE_SUBORDINATORS` (`although`, `whereas`, `while`, `unless`, `because`, `provided`, `whereby`, `notwithstanding`, and similar tokens) while excluding everyday `that` and `since`, so normal citations and relative clauses do not trigger false alarms.

Long-sentence detection scales to the active profile with `max(40, round(profile.sentence_len_mean * 1.8))` words. Students whose uploaded samples naturally use longer sentences are not flagged by default limits.

The `standard` preset targets `mean = 17.5` words with a wide standard deviation (`std = 7.0`, a `10-24` word band). That keeps sentences readable while preserving varied pacing.

## 3. Cross-discipline quantitative breakdown

Three matched ~380-word university body sections (a Business report on Scope 3 carbon accounting, a Law essay on implied good faith in relational contracts, and a STEM paper on brackish reverse osmosis fouling) were drafted blind from real section-slice briefs under the previous baseline and the shipped plain-first preset.

| Discipline | Variant | Flesch Ease | FK grade | Mean len | Burstiness (`std`) | Clarity depth | Nom (%) | Long words (%) | LT `picky` style flags |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Business report | Baseline | `23.3` | `14.6` | `18.4` | `5.2` | `0.67` | `2.1%` | `13.7%` | `0` |
| Business report | Plain-first | `40.1` | `12.2` | `18.4` | `6.9` | `0.48` | `1.3%` | `8.3%` | `0` |
| Law essay | Baseline | `29.8` | `13.8` | `18.8` | `5.6` | `0.38` | `3.3%` | `12.4%` | `0` |
| Law essay | Plain-first | `48.6` | `10.9` | `18.7` | `6.2` | `0.31` | `1.8%` | `6.9%` | `0` |
| STEM paper | Baseline | `22.5` | `14.9` | `19.3` | `5.1` | `0.58` | `1.9%` | `7.1%` | `0` |
| STEM paper | Plain-first | `34.1` | `13.0` | `18.1` | `6.3` | `0.30` | `1.7%` | `6.9%` | `0` |

Simpler phrasing did not flatten sentence rhythm. Sentence-length burstiness (`std`) rose on all three topics (by `0.6` to `1.7` words), and LanguageTool (`en-GB`, `level=picky`) logged zero `STYLE`, `REDUNDANCY`, `PLAIN_ENGLISH`, or `GRAMMAR` flags across the tuned drafts.

## 4. Blind cross-family judge evaluation

Draft pairs were randomized into `Draft X` and `Draft Y` order so neither judge knew which version was tuned. Grok 4.7 and DeepSeek V4.1 Flash scored each pair independently across three personas on a `1-10` scale.

| Topic | Independent judge | Non-specialist clarity | Lecturer and rubric rigor | Naturalness and rhythm | Blind winner |
| --- | --- | ---: | ---: | ---: | :---: |
| Business report | Grok 4.7 | `6.0 -> 9.0` | `8.0 -> 7.0` | `7.0 -> 8.0` | Plain-first |
| Business report | DeepSeek V4.1 Flash | `8.0 -> 9.0` | `9.0 -> 8.5` | `8.5 -> 9.0` | Plain-first |
| Law essay | Grok 4.7 | `6.0 -> 9.0` | `8.0 -> 7.0` | `6.0 -> 8.0` | Plain-first |
| Law essay | DeepSeek V4.1 Flash | `8.5 -> 9.0` | `9.0 -> 8.5` | `9.0 -> 8.5` | Baseline (narrow) |
| STEM paper | Grok 4.7 | `5.0 -> 9.0` | `7.0 -> 8.0` | `7.0 -> 8.0` | Plain-first |
| STEM paper | DeepSeek V4.1 Flash | `7.0 -> 9.0` | `8.0 -> 9.0` | `8.0 -> 9.0` | Plain-first |

## 5. Rejected ablation: stricter gloss and register rules

Both judges noticed minor glossary-style parentheticals in the tuned Business and Law drafts. We tested a second prompt variant that restricted glossing to "only genuinely unfamiliar terms without stacked parenthetical or em-dash definitions" and tightened formal register rules, then ran a blind head-to-head comparison against the shipped prompt using the same two judges.

The stricter variant lost `1 / 6` to `5 / 6`. Grok 4.7 picked the shipped prompt on all three topics (`3 / 3`), and DeepSeek V4.1 Flash picked the shipped prompt on Business and STEM (`2 / 3`), awarding only Law to the stricter variant on lecturer rigor (`9.0` vs. `7.5`).

Restricting first-use glosses caused the drafter to skip defining core terms (`critical flux`, `SEC`, `strict necessity test`), which dropped STEM non-specialist comprehension from `9` to `6` on Grok and lowered sentence-length burstiness across every topic (`std` fell from `6.9` to `5.2` on Business, `6.2` to `5.5` on Law, and `6.3` to `5.6` on STEM). As with the rejected `0.10` runner-up margin gate in [decision-calibration-report.md](decision-calibration-report.md), we discarded the stricter prompt variant and kept the shipped Iteration-1 rules.

## 6. Limitations and scope policy

The blind judge evaluation is a small cross-discipline spot-check (`n = 3` paired sections across Business, Law, and STEM), used alongside the 25-passage deterministic gate suite to check directional clarity and rhythm changes.

Clarity rules remain advisory only. They appear as optional polish highlights in `commit_section`, `gates`, `preview`, and `<module>-findings.docx`, and never block compilation or override Stage 2 claim-support verdicts.

Uploaded student writing samples, Micro Writing Sheet notes, and student-edited sentences always take priority over the default preset (see [Verification Methodology §4](verification-methodology.md#4-voice--clarity-precedence-5-tiers)).
