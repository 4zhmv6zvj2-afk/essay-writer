# Essay writing helpers

**Status:** Essay argument shape only. Not a faculty style sheet. A report brief does not use this file.

## Precedence

The module brief, do not invent sources, approve the checkpoint, and the essay's confirmed referencing style still win. Shared checklists, clue words, source use, academic style, reflective writing, and editing habits are in `docs/academic-writing-helpers.md`. Citations follow the confirmed style: **Harvard (Cite Them Right, UK, 13th ed.)** (`docs/referencing-harvard.md`, default when silent), **Harvard (Australian / UNSW)** (`docs/referencing-harvard-au.md`), or **APA 7th Edition** (`docs/referencing-apa.md`).

Antigravity App and Essay Bot / Grok Build walk the phase checklist internally while structured records live in `sequence.db`. Never dump the checklist on the user. Student-facing chat is only what the person must know: warm, concise helper prose, and a clean confirmation prompt. Bullets or a table are fine when the content is long. Limits the person must know, such as Phase 1 limiting conditions, always appear in that prose.

## When to open this file

Open this file when the brief is an essay. If the brief says report, stop and open `docs/report-writing-helpers.md`. If the whole assignment is a reflective diary of entries, open `docs/reflective-diary-helpers.md`. A reflective section inside this essay stays in `docs/academic-writing-helpers.md`.

## Phase 1 (`INGEST_CONTRACT`): Analyse the task

Do not restate this phase. Use the checklist in `docs/academic-writing-helpers.md`.

## Phase 1 (`INGEST_CONTRACT`): Establish a thesis

An essay's kept decision is the thesis: state the argument in one or two sentences that answer the question. This file has no purpose-and-scope alternative.

**Guideline:** Academic skills, How to write a university essay — thesis and argument.

- Record an initial response, possible answers, opinions, and what you already know, including related topics or frameworks, before the thesis is saved.
- Question the terms. Is there an agreed approach? If not, how the approaches differ, which one you will use, and how the key concepts relate.
- Broaden first (brainstorm, keep the ideas), then narrow. An essay's kept decision is the thesis. The kept thesis is the narrowed claim.
- The thesis answers the question in one or two sentences you can discuss throughout.
- The essay is balanced. Opposing views are examined only when a gathered source states them.
- Approve the plan at Stop 1 before this thesis is treated as locked for drafting.

## Phase 2 (`EVIDENCE_GRAPH`): Research and essay plan

### Annotated bibliography and critical review

Do not restate these research checklists here. Use the shared checklists in `docs/academic-writing-helpers.md`.

### Write an essay plan

Outline the introduction, the body, and the conclusion. The points are the reasons for the thesis. Scale the number of points to the length. For about 1,000 to 1,500 words, aim for 3 to 4 main points.

**Guideline:** Academic skills, How to write a university essay — essay plan.

- The plan holds the thesis and the main points as the reasons for that answer, in logical order.
- Each main point has room for reasoning and gathered evidence, and names sources you expect to use.
- Revise the plan after research. If the plan is itself assessed, follow that assessment’s form.
- Approve Stop 1 before the plan is locked for drafting.

### After research, revisit the plan

After verified sources are gathered and reviewed, revisit the essay plan before Stop 1 approval and drafting. Revisit the thesis only if the research breaks it. The thesis should still be the best one-sentence answer. A small wording change is allowed. A break of that claim is not a small change.

Check that the section arguments still hold, that the word weights still match the brief, and that each source type is a real title, with gaps named. Leave out anything the research never showed. Do not invent sources. Use only the year printed in the opened source. Do not add a second year.

If anything changes, show what changed and why from the gathered sources, update the contract and claim graph in `sequence.db`, and record fresh Stop 1 approval before drafting. Do not silently rewrite the plan into the draft.

## Phase 3 (`MICRO_SHEET_AND_DRAFTING`): Write your first draft

Write the essay as an argument that answers the question. The critical-review notes are evidence for that argument. Do not paste those notes in as the draft. The opening follows this argument: a thesis that answers the question, then a road map of the main ideas. Do not open with a general sentence built only from the topic nouns. Each body paragraph is one idea. A paragraph closer must not only restate the topic sentence. Make it assignment-specific: a cited finding, a limit, or a figure. The close stays with this argument and adds no new information. Do not close with an automatic In conclusion that only restates the topic. Walk **Essay shape** below.

A section the brief names as reflection uses the reflective-writing rules in `docs/academic-writing-helpers.md`. The rest of this file stays an essay.

Complete Stop 3 (Micro Writing Sheet via `writing_sheet_create` / `writing_sheet_import`, or `writing_sheet_skip`), then draft one section at a time via `next_section` → `commit_section` as detailed in `docs/academic-writing-helpers.md`. Paraphrase, summary, and quotation follow the source-use note in `docs/academic-writing-helpers.md`. Opposing views come only from gathered material. Do not invent sources. Complete independent review and Stop 4 approval before treating the draft as locked for final Word compilation.

Drafting chat stays quiet until the sections are saved. When the critical-review notes are too long, follow the Phase 3 drafting checklist in `docs/academic-writing-helpers.md`: drop only a repeated model line, then groups that fit, then a re-opened passage. Do not cut a note short in silence, and do not invent a quotation.

## Phase 4 (`VERIFY_AND_REVISE`): Re-read, feedback, edit, and citations

- **Re-read and ask for feedback:** Use the shared checklists in `docs/academic-writing-helpers.md`. The structure test is **Essay shape** below.
- **Edit and redraft your essay:** The conclusion adds nothing new. Each paragraph supports the thesis. Shared re-read and redraft habits are in `docs/academic-writing-helpers.md`. When rolling forward a completed or edited essay to Version `N+1`, students choose a restart point (`Stages 1–4` in the roll-forward UI correspond to Phases 1–4; default Stage 4 — Verify and revise).
- **References and citations:** Follow the confirmed referencing style (`docs/referencing-harvard.md`, `docs/referencing-harvard-au.md`, or `docs/referencing-apa.md`). Independent review (`essay_review`) and Stop 4 approval run before the tool compiles the final `.docx`.

## Phase 5 (`COMPILE`): Finish the Word file

Do not restate this phase. Submission is out of this tool. Follow the brief’s submission rules.

## Essay shape

From How to write a university essay. Phase 3 drafting walks this. Drafting is not a straight line: go back to reading when a draft shows a gap.

**Introduction** follows this argument:

- A thesis that answers the question.
- A road map that names the main ideas.
- No opening sentence built only from the topic nouns.

**Body.** Develop the discussion that answers the question. Show that you have grasped the reading. Use exposition, evidence, and examples. If the question has more than one part, give each part its own stretch of the body.

**Each body paragraph** is one idea:

- A topic sentence that states the idea.
- Supporting sentences that explain it.
- Evidence from the research, or an example.
- Analysis of why that evidence matters.
- A closing sentence that is assignment-specific: a cited finding, a limit, or a figure. It must not only restate the topic sentence.

**Conclusion** stays with this argument:

- No automatic “In conclusion” that only restates the topic.
- End on an assignment-specific cited finding, a limit, or a figure.
- No new information.

A transition into the next part of the argument names the next claim. It does not only restate the paragraph just finished.

## What this file does not contain

No executive summary, no abstract, no report section table, and no `MOD1004AA`.
