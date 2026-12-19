# Report writing helpers

**Status:** Report shape. Not a faculty style sheet. Default prose and examples are the business-school *Writing a report* PDF (Business School / `MOD1004AA`). Engineering and science pages are structure only, in their own subsection below. An essay brief does not use this file.

## Precedence

The module brief, do not invent sources, approve the checkpoint, and the report's confirmed referencing style still win. Shared checklists, clue words, source use, academic style, reflective writing, and editing habits are in `docs/academic-writing-helpers.md`. Citations follow the confirmed style: **Harvard (Cite Them Right, UK, 13th ed.)** (`docs/referencing-harvard.md`, default when silent), **Harvard (Australian / UNSW)** (`docs/referencing-harvard-au.md`), or **APA 7th Edition** (`docs/referencing-apa.md`).

Antigravity App and Essay Bot / Grok Build walk the phase checklist internally while structured records live in `sequence.db`. Never dump the checklist on the user. Student-facing chat is only what the person must know: warm, concise helper prose, and a clean confirmation prompt. Bullets or a table are fine when the content is long. Limits the person must know, such as Phase 1 limiting conditions, always appear in that prose.

The Business School *Writing a report* PDF is the primary report voice. Engineering and science pages do not override that voice. Generic engineering author-date remarks, and the Business PDF's statement that most courses require Harvard, do not override the assignment's confirmed referencing style.

## When to open this file

Open this file when the brief says report, case, or a named report module. A business report, including `MOD1004AA`, follows the Business PDF path below, not the engineering subsection. If the whole assignment is a reflective diary of entries, open `docs/reflective-diary-helpers.md`. A reflective section inside this report stays in `docs/academic-writing-helpers.md`. The word report inside a diary brief does not open this file.

## Genre from the brief

`MOD1004AA` is an individual business report. Prose and section jobs come from the Business PDF. Use headed sections and **one named supply chain**. In Phase 1, the kept decision is purpose and scope. The front matter is an executive summary.

`RPT1008AA` is **out of product scope** until a brief and marking sample exist for that module (`docs/samples-study.md`). Do not default essay or MOD1004 report shape onto it. When a brief arrives, take the empirical quantitative shape from that brief only — not from the synthetic samples in `samples-study.md`.

A “report essay” is the Business PDF’s own hybrid: an argument inside a report format. Follow the brief’s section plan first. The kept decision is still purpose and scope. The voice stays the Business PDF.

If a named analytical tool has its own report structure, use that structure even when it differs from the handout. The brief says which sections are in this report.

## Phase 1 (`INGEST_CONTRACT`): Analyse the task

Do not restate this phase. Use the checklist in `docs/academic-writing-helpers.md`. Genre is chosen here and then held.

## Phase 1 (`INGEST_CONTRACT`): Establish purpose and scope

A report's kept decision is purpose and scope in the Business PDF’s sense: purpose and scope, stated so a section can stand alone. A report has no thesis. Do not use an engineering aim line for this kept decision.

- Record an initial response, possible answers, opinions, and what you already know, including related topics or frameworks, before purpose and scope are saved.
- Question the terms. Is there an agreed approach? If not, how the approaches differ, which one you will use, and how the key concepts relate. Those terms apply to purpose and scope.
- Broaden first (brainstorm, keep the ideas), then narrow. The kept purpose and scope is the narrowed claim.
- The kept decision is purpose and scope.

Approve Stop 1 before purpose and scope and the report plan are treated as locked. `MOD1004AA` uses this label for one named supply chain.

## Phase 2 (`EVIDENCE_GRAPH`): Research and report plan

### Annotated bibliography and critical review

Do not restate these research checklists here. Use the shared checklists in `docs/academic-writing-helpers.md`.

### Write a report plan

Plan the brief’s headed sections. Each section should be readable on its own. Default headings and section jobs are the Business PDF, in **Business report shape** below. Do not plan the engineering case-study body as the default.

- The plan holds the central theme and the headed sections that develop it, in the brief’s order.
- Scale the points to the report’s length and to its sections. The 3 to 4 main points guide is for an essay of about 1,000 to 1,500 words. A longer report scales its points to that length and to its sections.
- Each section has room for reasoning and gathered evidence, and names sources you expect to use.
- Revise the plan after research. If the plan is itself assessed, follow that assessment’s form.

Approve Stop 1 before the plan is locked for drafting.

### After research, revisit the plan

After verified sources are gathered and reviewed, revisit the report plan before Stop 1 approval and drafting. Revisit purpose and scope only if the research breaks them. The central theme should still be the best one-sentence answer. A small wording change is allowed. A break of that claim is not a small change. A report has no thesis.

Check that the section arguments still hold, that the word weights still match the brief, and that each source type is a real title, with gaps named. Leave out anything the research never showed. Do not invent sources. Use only the year printed in the opened source. Do not add a second year.

If anything changes, show what changed and why from the gathered sources, update the contract and claim graph in `sequence.db`, and record fresh Stop 1 approval before drafting. Do not silently rewrite the plan into the draft.

## Phase 3 (`MICRO_SHEET_AND_DRAFTING`): Write your first draft

Write the report as an argument that answers the question. The critical-review notes are evidence for that argument. Do not paste those notes in as the draft. Default report content is the Business PDF’s section jobs below, not the essay introduction–body–conclusion walk, and not the engineering case-study body.

A section the brief names as reflection uses the reflective-writing rules in `docs/academic-writing-helpers.md`. The rest of the report stays a report.

Complete Stop 3 (Micro Writing Sheet via `writing_sheet_create` / `writing_sheet_import`, or `writing_sheet_skip`), then draft one section at a time via `next_section` → `commit_section` as detailed in `docs/academic-writing-helpers.md`. Do not invent sources. Complete independent review and Stop 4 approval before treating the draft as locked for final Word compilation.

Drafting chat stays quiet until the sections are saved. When the critical-review notes are too long, follow the Phase 3 drafting checklist in `docs/academic-writing-helpers.md`: drop only a repeated model line, then groups that fit, then a re-opened passage. Do not cut a note short in silence, and do not invent a quotation.

## Phase 4 (`VERIFY_AND_REVISE`): Re-read, feedback, edit, and citations

- **Re-read and ask for feedback:** Use the shared checklists in `docs/academic-writing-helpers.md`. The structure test is the report’s sections. On the default path those sections are the Business PDF’s. The engineering case-study shape is not this test unless the brief is that case.
- **Edit and redraft your report:** The Business PDF conclusion summarises and evaluates the findings, with limitations, in qualified language. Recommendations appear only as the brief allows, as that PDF’s “should” statements (who, what, where, when, how, and sometimes cost). Do not use the engineering marker list as this test. The default quality test is **What makes a good report (business)** below. Shared re-read and redraft habits are in `docs/academic-writing-helpers.md`. When rolling forward a completed or edited report to Version `N+1`, students choose a restart point (`Stages 1–4` in the roll-forward UI correspond to Phases 1–4; default Stage 4 — Verify and revise).
- **References and citations:** Follow the confirmed referencing style (`docs/referencing-harvard.md`, `docs/referencing-harvard-au.md`, or `docs/referencing-apa.md`). Independent review (`essay_review`) and Stop 4 approval run before the tool compiles the final `.docx`.

## Phase 5 (`COMPILE`): Finish the Word file

Do not restate this phase. Submission is out of this tool. Follow the brief’s submission rules.

## Business report shape

**Primary. Default path.** Section jobs below are from *Writing a report*. Prose and examples in this part of the file come from that PDF, not from the engineering pages.

A report communicates information. In Business School courses it also analyses and evaluates that information. Kinds named in the PDF include financial reports, case study reports (the PDF points at *Writing a case analysis*), feasibility reports, risk management reports, project reports, and academic research reports. Requirements differ by assignment.

An essay is one logical argument. The reader is the lecturer or tutor. It usually has no sub-headings, it uses transition sentences, and the reader must read the whole essay. A report uses sub-headings. Each section has a distinct purpose. A reader may open one section only. Both genres still need analysis, critical thinking, and clear precise expression.

Not every section below is in every report. University reports still show and apply the relevant theory. They are not a workplace report with the theory left out.

| Section | What it contains |
| --- | --- |
| Title page | Almost always. Details vary, and a tutor may supply the page. This tool does not add a student name or number unless the brief requires one. |
| Letter of transmittal | A short cover noting terms of reference, scope, and problems addressed. Not needed for most reports. Only when the brief asks for a very formal professional model. |
| Executive summary | Purpose, findings, conclusions, and recommendations. See **Executive summary (business)**. |
| Contents | Main sections plus second and third level headings, with page numbers, when the brief asks. Not required on a short report. |
| Introduction | Brief background, purpose, scope, outline, and definitions. The purpose is explicit here even if the executive summary is skipped. |
| Body | The brief chooses the sections. Not all of these appear in every report: background, theoretical framework, review of literature, methodology, findings, discussion. At university the usual order is framework, then findings as facts, then discussion as a qualified reading of those facts. Findings are facts. Discussion is a reading of the facts. The wording shows which is which. |
| Conclusion | Always. Summarise and evaluate the findings, including the key recommendations. It may identify limitations. The language is qualified, as in the discussion. |
| Recommendations | Not always a separate section. Point or numbered form. Usually “should” statements: who should do what, where, when, how, and sometimes at what cost. |
| Appendix | Charts, tables, and other detail that would clog the body. A table or figure the argument depends on may stay in the body. |
| References | Confirmed style: UK Harvard (`docs/referencing-harvard.md`), Australian Harvard (`docs/referencing-harvard-au.md`), or APA 7th (`docs/referencing-apa.md`). |

Example main headings the PDF names, which are not always present: introduction, literature review, methodology, findings, discussion, conclusion.

## Executive summary (business)

**Primary default.** This is the front matter for a business report, including `MOD1004AA`.

It is a short summary for a busy reader: purpose, findings, conclusions, and recommendations. Write it after the report. Give it its own page. For an assignment, keep it to about one page. It is not needed on a short report unless the brief asks. The introduction must still make sense if this page is skipped. Some of the same material appears in both, and they are read separately, so the purpose must be clear in the introduction.

## Do not call the business summary an abstract

The PDF says the executive summary is “like an abstract or a synopsis”. That is a comparison. The heading on a business report, including `MOD1004AA`, is **Executive summary**.

## Reader and writer (business)

**Primary voice.** The reader is often an imagined client as well as the lecturer. Write clear and direct, for a busy reader. The tone is respectful (client or employer) and authoritative (the writer has the expert knowledge). University reports still show and apply the relevant theory.

Do not use I, we, or you. Keep a less familiar tone. Passive is acceptable because it can put events, ideas, and objects first. Shared academic-style habits (third person usual, no contractions, hedge, cohesion) stay in `docs/academic-writing-helpers.md`. This voice is not the engineering audience note.

## What makes a good report (business)

**Primary quality test.** From the Business PDF, not from the engineering marker list:

- The purpose is clear in the introduction.
- The introduction does not assume the executive summary was read.
- The information is sufficient and accurate.
- The methodology or theoretical framework is explained.
- The framework is used on the findings.
- The discussion uses qualifying language.
- Headings are clear and parallel, and the format fits the report type.
- The executive summary covers the report.
- Recommended actions are clear, concise, and justified from the findings.
- The language matches the writer–reader relationship.

## Engineering and science case-study report

**Structure only.** Use this subsection when the brief is an engineering or science case-study report. It is kept apart from the business table above. Do not import science or engineering voice, lab-report habits, or engineering-marker framing into the headings above.

The two pages are How to write a case study report and How to organise an engineering case study report. The writing index also names technical writing, lab reports, and a wider engineering report page. This note does not invent rules from those unread pages.

## What a case study is

**Structure only.** A case study is an activity, an event, or a problem. The writing page cites Kardos and Smith (1979) for four features of a good case. A historical case sits outside the situation. A problem-orientated case leads to recommendations, or to a new design.

## How to write it

**Structure only.** Define the task, choose the theories and analysis tools that fit, identify the problems, document the results, then recommendations and conclusions, then write. The writing page cites Jarvis (2002) on recommendations: will it work, who, when, how, and cost. Jarvis does not replace the Business PDF’s “should” recommendations on the default path.

The executive summary, introduction, conclusions, references, and appendices are usually written last.

## How to organise it

**Structure only.** Title page, executive summary, contents, introduction. The body is historical (context, approach, conclusion) or problem-orientated (facts, methodology and tools, findings, action plan). Then conclusions, appendices, and a reference list.

## Executive summary (engineering case study)

**Structure comparison only.** On the organising page the executive summary is usually read by senior management. It is an overview of the whole report. It is longer than an abstract for a professional journal. Keep it about one page and under two. It covers topic, primary aims, approach, significant findings, and recommendations. Do not retitle it Abstract. Do not replace the business one-page executive summary as the default.

## Abstract (science and engineering only)

Use an abstract only for a journal-style or postgraduate abstract. The writing index places “Writing abstracts” under postgraduate research writing, not under the case-study report. It is the shorter journal form the case-study page contrasts with the executive summary. It is not a business section, and it is not the case-study front matter.

## Where business and engineering case-study reports diverge

Voice, examples, and the default section path stay the Business PDF. The case-study pages supply a different section shape only.

- Summary length: about one page for a business assignment, under two pages on the engineering case-study page.
- Letter of transmittal: business formal reports only, and only when the brief asks.
- Introduction contents differ. The business introduction is background, purpose, scope, outline, and definitions.
- Body template: framework, then findings, then discussion on the business path; historical or problem-orientated on the case-study path.
- Recommendations on the default path use the Business “should” line, not Jarvis.
- The quality test on the default path is “What makes a good report?”, not the engineering marker list.

The brief wins if it names an analytical tool’s own structure. Do not import science or engineering voice, lab-report habits, or engineering-marker framing into `MOD1004AA`.

## Case analysis

From business-school *Writing a case analysis*. Use this when the brief is a business case. Present it as a report. This is a business source, not the engineering case-study pages.

- Name the core problem and justify that choice.
- Analyse the issues with the relevant theory and the field’s terms.
- Set out feasible alternatives and justify them with that theory. There is more than one defensible reading.
- Choose one solution and say why.
- Recommendations are precise, complementary, and feasible.

## Headings

**Primary, from the Business PDF.** Each section and subsection has a heading. Heading levels look different from each other. Leave space between sections. Headings also appear in the contents when the brief asks for a contents page.

Headings are nouns or noun phrases, parallel with each other, and not questions. The PDF’s examples of main headings include “Competitive advantages of Company X” and “Macro-economic indicators in China”. Parallel subheadings pair “Decrease in costs” with “Increase in passenger numbers”, not with “Increasing passenger numbers”.

## Marker on an engineering case study

**Structure-only context** from the organising page. It does not set this file’s quality voice. The default test is the Business PDF’s “What makes a good report?”.

The organising page says a marker looks for a clear and well-supported analysis, recommendations that can be carried out, logical organisation and cohesion, credible evidence and justification, and clear writing.

## What this file does not contain

Phase 1's kept decision is purpose and scope. Phase 2 holds the central theme and report plan. No essay thesis kept decision, and no general-to-specific essay introduction as the default draft. No science or engineering voice, lab-report habits, or engineering-marker framing as the default report helper.
