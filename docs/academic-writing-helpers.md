# Academic writing helpers

This page routes a brief to the right helper. The reflective-diary helper is separate, and, because this page is pasted into tool text, it does not name a shell.

## What this note is

When the brief does not name a module-specific writing guide (LD referencing guide, faculty style sheet, or equivalent in the brief), the writer uses the academic skills notes as **shape and process helpers**. These helpers never override:

1. The **module brief** for that essay id (task, word count, sections, voice, marking criteria).
2. **Do not invent sources** and **approve the save** (README and `docs/workflow.md`).
3. **Harvard Referencing** for citations and the reference list (`docs/referencing-harvard.md`). Academic skills pages may mention Harvard in a generic sense; this tool stays on Harvard Referencing, not APA.

If a later note supplies a module writing guide, that guide **replaces** these helpers for writing shape on that module. Referencing stays Harvard Referencing unless the brief explicitly names another style (none do today).

These notes are shape only, and only when the brief names no writing guide for that module. Synthetic teaching patterns inform briefs and rubrics only, not student writing as a model (`docs/samples-study.md`). Slack stays out of this tool. The draft is model-assisted; the student owns what they submit and must follow their school's rules. No student name or number unless the brief requires one.

All three genres share the same five-phase vNext workflow (`INGEST_CONTRACT`, `EVIDENCE_GRAPH`, `MICRO_SHEET_AND_DRAFTING`, `VERIFY_AND_REVISE`, `COMPILE`). The brief picks the helper file. Chat and status use the genre label for that brief. This router names each genre label where it differs.

## Which helper to open

| Brief | Open |
| --- | --- |
| The whole assignment is a reflective diary of entries | `docs/reflective-diary-helpers.md` |
| Essay | `docs/essay-writing-helpers.md` |
| Report, case, or a named report module, including `MOD1004AA` | `docs/report-writing-helpers.md` |

Check the diary before treating a missing essay or report label as no format. An essay or a report with one reflective section does not open the diary guide. A brief that is none of the three is not forced into essay shape.

Do not default to essay shape. `MOD1004AA` is an individual business report: headed sections and one named supply chain, in the report helper. `RPT1008AA` stays out of scope until a brief and mark sample exist; do not force MOD1011 or MOD1008 shapes onto it. A “report essay” opens the report helper: report sections, purpose and scope, Business School voice.

Report section jobs, the executive summary, and report headings are in `docs/report-writing-helpers.md`. Essay introduction, body, and conclusion are in `docs/essay-writing-helpers.md`. Diary entries are in `docs/reflective-diary-helpers.md`. A checklist line below may still name this file for those jobs. That line is the tool text. Follow the helper the brief picked. Case analysis is in the report helper. A reflective section inside an essay or a report stays in this note.

## Phase and genre label table

Same five-phase vNext workflow for essay, report, and reflective diary (`INGEST_CONTRACT`, `EVIDENCE_GRAPH`, `MICRO_SHEET_AND_DRAFTING`, `VERIFY_AND_REVISE`, `COMPILE`). Chat and status use the genre label only. This note names the labels where **Same name?** is No.

| Phase | Activity | Essay label | Report label | Diary label | Same name? |
| --- | --- | --- | --- | --- | --- |
| 1. `INGEST_CONTRACT` | Analyse the task | Analyse the task | Analyse the task | Analyse the task | Yes |
| 1. `INGEST_CONTRACT` | Set central direction | Establish a thesis | Establish purpose and scope | Establish the entries | No |
| 2. `EVIDENCE_GRAPH` | Research & evidence | Annotated bibliography & critical review | Annotated bibliography & critical review | Annotated bibliography & critical review | Yes |
| 2. `EVIDENCE_GRAPH` | Argument plan (Stop 1) | Write an essay plan | Write a report plan | Write a diary plan | No |
| 3. `MICRO_SHEET_AND_DRAFTING` | Voice sheet & section drafting | Write your first draft | Write your first draft | Write your first draft | Yes |
| 4. `VERIFY_AND_REVISE` | Student read-through, feedback & revision | Re-read, ask for feedback, edit and redraft | Re-read, ask for feedback, edit and redraft | Re-read, ask for feedback, edit and redraft your diary | No |
| 4–5. `VERIFY_AND_REVISE` → `COMPILE` | References & final Word | Verify citations and compile the Word file | Verify citations and compile the Word file | Verify citations and compile the Word file | Yes |

Labels differ for thesis/purpose/entries, planning, and redrafting across essay, report, and reflective diary genres, while the 5-phase vNext workflow (`docs/workflow.md`) stays one unified path.

## Activities with one shared checklist

Task analysis, research (annotated bibliography and critical review), student read-through and feedback, reference verification, and final Word compilation are written out below. Genre helpers point here and do not copy those checklists. Living product behaviour for workflow paths and deliverables is in `docs/workflow.md` (Essay Bot: `docs/templates/bot.md`). **Approve the save** and **do not invent sources** apply throughout.

## Activities whose text follows the genre helper

Setting the thesis/purpose/entries, building the section plan, drafting sections, and genre-specific redraft checks follow the helper the brief picked. Do not use this file as a second copy of both genre jobs.

- Essay: `docs/essay-writing-helpers.md`
- Report: `docs/report-writing-helpers.md`
- Reflective diary: `docs/reflective-diary-helpers.md`

The genre writing guidance lives in the helper the brief picked (`docs/essay-writing-helpers.md`, `docs/report-writing-helpers.md`, or `docs/reflective-diary-helpers.md`), while drafting saves one section at a time into `sequence.db`.

## How the reply is said

The writing checklist runs internally while structured records live in `sequence.db`. Before locking the plan, chat opens with a short opening summary: what the mark scheme scores, the format the brief names, and the assignment question in the student's words. Later bullets stay short. Chat otherwise shows only what the student must know: warm, concise helper prose. A bullet list or a table is fine when the content is long. Limits they must know, such as limiting words in the brief, always appear in that prose. Do not paste internal checklists into chat. Setup notes in `FIRST-RUN.txt` stay with the person installing the tool. Student chat does not recite install steps, and it does not offer a leftover module unless the student names that sequence. On first use in student-facing prose, gloss jargon and acronyms in plain English (for example GHG Scope 1, 2, and 3). The example is not a closed list. Plain-English gloss only. Do not invent a company's methods or data practices. Name a method only when an opened gathered file states it in a sentence you can point to. Name a Documents folder only when that folder is already on this computer. When it is not, the file stays in this chat and on this sequence. Do not invent a Documents path.

## After research, revisit the plan

After verified sources are gathered and reviewed, revisit the section argument plan (`ClaimGraph`) before Stop 1 approval (`essay_research(action="approve_plan")`) and drafting. Revisit the thesis, purpose and scope, or diary entries if the gathered evidence breaks that kept decision. On an essay the kept decision is the thesis. On a report the kept decision is purpose and scope. On a diary the kept decision is the entries the brief names. The report’s one-sentence answer is the central theme. A small wording change of that sentence is allowed. A break of that claim is not a small change. A report has no thesis. A diary has no thesis.

Check that the section arguments still hold, that the word weights still match the brief, and that each source type is a real title, with gaps named. The one-sentence answer should still be the best one. Leave out anything the research never showed. Do not invent sources. Use only the year printed in the opened source. Do not add a second year.

If anything changes, show what changed and why from the gathered sources, update the contract or claim graph in `sequence.db`, and record fresh Stop 1 student approval before drafting. Do not silently rewrite the plan into the draft.

## Phase checklists

### Phase 1 (`INGEST_CONTRACT`): Analyse the task

Understand the question and **marking guideline**: **task words**, **content words**, and **limiting words** in the brief for this essay id.

**Guideline:** Academic skills, Answering assignment & essay questions, plus the module brief and any rubric or marking criteria in `docs/samples-study.md`.

**Stage checklist:**
- Respond to the question. Split the brief into task words, content words, and limiting words.
- The task word sets the shape of the answer. Use the clue-word list in docs/academic-writing-helpers.md. Discuss is for and against, then a conclusion. Compare is similarities and differences. Contrast is differences. Evaluate is a supported judgement with advantages and disadvantages. Do not treat clue words as the same job.
- Content words set the topic. Limiting words narrow it. The required length sets how much research and how deep.
- Note assessment rules and formatting from the course outline.
- Genre-from-brief: essay, report, or a reflective diary of entries (MOD1004AA = report). A reflective section inside an essay or a report stays that kind of writing. Do not default to essay shape.
- Marking guideline or rubric noted before you approve later saves.
- Do not invent a word budget or per-section count the brief and rubric do not state.
- If the brief names a database, keep that name and a slot for a file the student holds. Do not look that database up, and do not store a folder path.
- The opening summary opens the reply, the task analysis is the look, and a reply that is only the opening summary is refused.

### Phase 1 (`INGEST_CONTRACT`): Essay thesis, report purpose and scope, or diary entries

Read the helper the brief picked. Essay: establish the thesis in one or two sentences (`docs/essay-writing-helpers.md`). Report: establish purpose and scope (`docs/report-writing-helpers.md`). Diary: establish the entries the brief names (`docs/reflective-diary-helpers.md`). A report has no thesis. A diary has no thesis. Chat shows one label, the brief’s. Approve the save before the kept decision is saved.

**Guideline:** Academic skills, How to write a university essay, for an essay thesis. Business School *Writing a report* for a report’s purpose and scope.

**Stage checklist:**
- Record an initial response, possible answers, opinions, and what you already know, including related topics or frameworks, before the kept decision.
- Question the terms. Is there an agreed approach? If not, how the approaches differ, which one you will use, and how the key concepts relate.
- Broaden first (brainstorm, keep the ideas), then narrow. The kept decision is the narrowed claim.
- The kept decision answers the brief's question in the genre the brief names.
- Opposing views are examined only when a gathered source states them.
- Argument direction clear before you approve this save. Genre-from-brief still respected.
- Approve the save before this kept decision is treated as saved.

### Phase 2 (`EVIDENCE_GRAPH`): Write an essay, report, or diary plan

Read the helper the brief picked. An essay plan is introduction, body, and conclusion. A report plan is the brief’s headed sections. A diary plan is one part for each entry the brief names. Default report section jobs, the executive summary, and headings are the Business School *Writing a report* PDF in `docs/report-writing-helpers.md`. The engineering case-study body is not the default plan. Approve the save before the plan is locked.

**Guideline:** the helper the brief picked.

**Stage checklist:**
- The plan holds the main points as the reasons for the answer, in logical order.
- Scale the number of points to the length and to the brief's sections.
- Each main point has room for reasoning and gathered evidence, and names sources you expect to use.
- Revise the plan after research. If the plan is itself assessed, follow that assessment's form.
- Genre-from-brief: essay flow versus report sections. Do not default to essay shape.
- Section headings and word weights in the plan follow only what the brief, rubric, or mark scheme lists. Do not invent a section list or word budget.
- When the student hands in an outline or their own prose, that outline is the plan. Keep its headings and their order, and do not add a section the outline does not name.
- Present the plan in chat as a scannable table or concise bullet points (Section, main point, planned evidence/sources, and brief-stated length if any) instead of long paragraphs.
- Approve the save before the plan is locked.

### Phase 2 (`EVIDENCE_GRAPH`): Research the topic

**Annotated bibliography.** First pass: gathered sources only. Each note is a few full sentences: what the paper did, what it found, and how it helps this assignment. **Approve the save** when the bibliography is ready to lock.

**Guideline:** Academic skills, Annotated bibliography. When written up, citations use **Harvard Referencing**, not APA.

**Stage checklist (annotated-bibliography):**
- Gathered sources only (do not invent sources). Choose sources that answer the question, cover more than one view, and include the key works.
- Each annotation is a few full sentences after the citation, written so a student can read them aloud: what the paper did, what it found, and how it helps this assignment. Keep mark-scheme words the brief uses, and gloss each one in plain English the first time. Do not delete those words.
- Evidence vs claim: what the source shows versus what you will argue.
- Harvard Referencing annotated bibliography format: the citation line stays exact, then the annotation sentences (what the paper did, what it found, and how it helps this assignment).
- Do not delete those words.
- Do not replace that paragraph with a shortened bibliography or a citation line that has no sentences.
- Journal: Surname, Initial. (Year) 'Article title', Journal Title, volume(issue), pp. start–end. Available at: https://doi.org/10.xxxx/xxxxx. Book: Surname, Initial. (Year) Title. Publisher. Web page: Organisation (Year) Title. Available at: URL (Accessed: date).
- A missing page, DOI, volume, journal, publisher, or access date stays blank.
- Do not invent it.
- The full reference verification and compilation pass runs in Phase 4/5 (`essay_review` + `essay_compile`).
- download-list.docx is leftovers only: sources that match the assignment question and support the plan, and that are not already in the papers zip, plus failed look-up addresses for those sources that are not saved PDFs. A gathered source that does not match stays off that list. Do not repeat citation lines from annotation.docx.
- When you name other gathered sources or free alternatives already found after this save, speech only. Do not open a new look-up or free-alt download in this step.
- After this save is approved, a later download step can fetch leftover free alternatives already found. That step does not open a new look-up and does not invent an address.
- The citation year is the year in the PDF page title or header. Do not use the file's modified time as the year.
- An abstract-only source stays on download-list.docx until a PDF of that source is opened. It is not an annotated-bibliography entry before that PDF is opened.
- A PDF larger than 20MB is read in parts on this machine. Each part stays readable. A part that cannot be read is recorded for the later citation pass. The PDF bytes stay on this machine.
- Before a Word file or a zip is handed across, clear the Mac quarantine mark and the provenance mark on the Documents copy. If those marks are absent, leave the file unchanged.
- A database the brief names is not a look-up. The file the student holds fills that slot. Do not store a folder path.

**Shared rules:**
- Research file work on this computer opens only a path already allowed for this sequence.
- Allowed: the code checkout, and that checkout is code only, not a student save.
- Essay-writer/<module>/ workflow files.
- uploads/<module>/ when that is the product path.
- a path already named on the download list, the annotation, or a known project file for this sequence.
- local subject notes for this module when the module needs it.
- Do not search the home folder, whole Documents, or whole Volumes for papers.
- Do not invent a student folder path.
- Do not save student work in the code checkout.

**Critical review.** Deep read of selected papers (aim, methods, scope, evaluation, fit to the argument). Output is one Word file per paper in `critical-reviews.zip`. **Approve the save** when that review is ready to lock.

**Guideline:** Academic skills, Critical review.

**Stage checklist (critical-review):**
- When you offer the step into critical review after annotated bibliography, include option C: Download leftovers first. The library guide is for after the person fetches those files; do not fetch those files for them during file work.
- Before the step into the critical review is saved, compare download-list.docx with PDF files already on disk and in Documents only when that path is already named.
- Do not search the home folder, whole Documents, or whole Volumes.
- Do not treat the papers zip as the only copy.
- When a listed source now has a PDF, refresh the annotated bibliography and the papers zip, say what is saved and what is still leftover, then ask to save.
- Open each critical-review markdown file on disk before that note is kept, including when a subagent writes the note. The note a student opens does not name a model.
- A critical review judges the text. It is not a negative attack. Read the content, the purpose, the audience, and how the text is built.
- Record the aim, the methods, the scope, what the text adds, what it leaves out, and whether the conclusions follow from the evidence.
- Evidence vs claim. Bias, validity, and reliability only from the gathered text. Opposing views only if a gathered source states them. Do not invent them.
- Fit to the argument on the papers you will use.
- When the assignment is itself a critical review: introduction with author, title, topic, aim, findings, and your overall judgement; a summary of about a quarter to a third; a critique ordered by importance or by criterion; a conclusion that restates the judgement. The brief wins on structure.
- This step ends with one verified evidence catalog stored in `sequence.db` (`EvidenceCatalog`). Each entry keeps its short id (`S1`, `S2`, …) and stored details, shown to the writer as `S3 · Author (Year) · N authors · what it supports · printed pages`. A source already listed keeps that entry and note, and the student is told it was already there.
- A research note may use a plain heading. It does not have to be a Harvard line. The opened file, the research note, and the saved evidence entry share one source id. Each one keeps its own copy of the source id, DOI, author, year, and title. A heading that leaves the year out does not change those stored details. A missing detail on the note is filled from the opened source. A newer uploaded file refreshes the opened source, the research note, and the evidence catalog together.

**Shared rules:**
- Research file work on this computer opens only a path already allowed for this sequence.
- Allowed: the code checkout, and that checkout is code only, not a student save.
- Essay-writer/<module>/ workflow files.
- uploads/<module>/ when that is the product path.
- a path already named on the download list, the annotation, or a known project file for this sequence.
- local subject notes for this module when the module needs it.
- Do not search the home folder, whole Documents, or whole Volumes for papers.
- Do not invent a student folder path.
- Do not save student work in the code checkout.

The annotated bibliography and critical review steps feed the saved research files (`docs/workflow.md`, research steps).

### Phase 3 (`MICRO_SHEET_AND_DRAFTING`): Write your first draft

The name is the same for both genres. Essay shape is in `docs/essay-writing-helpers.md`. Report section jobs default to the Business School *Writing a report* PDF in `docs/report-writing-helpers.md`. The engineering case-study body is not that default. There is no second draft stage.

**Guideline:** the helper the brief picked. Word is draft, then approve the save (`docs/workflow.md`).

**Stage checklist:**
- Write the report or the essay as an argument that answers the question. Show the framework, how you will answer, and which gathered evidence and examples you will use. The critical-review notes are evidence for that argument; do not paste them in as the draft. It is not the final draft.
- When the brief states a word band, write the first draft inside that band, counting both ends as inside. Keep writing until the count is inside the band. A short draft is not the finished first draft.
- When a look-up returns an author, a year, a title, or a DOI, those details stay on the source, including when a full PDF is kept. Do not invent an author from the PDF. A detail the look-up did not return stays blank.
- If a citation check removes a name and year and the sentence is no longer readable, do not save that text as the finished first draft, do not move on, and do not treat the word count as a finished draft. A first-draft Word file is written only from intact saved text, and only after the independent review is clear. Do not mark that review clear yourself.
- The body answers by developing the discussion. It shows grasp of what you read, with exposition, evidence, and relevant examples.
- If the question has more than one part, give each part its own stretch of the body.
- Each body paragraph develops one idea with evidence and analysis of why it matters, letting paragraph shape vary naturally rather than forcing an identical template, while keeping student base prose and the voice ceiling intact.
- Paraphrase, summary, and quotation follow the source-use note in docs/academic-writing-helpers.md.
- Cite saved sources with source markers only, using the short ids from the verified evidence catalog shown as `S3 · Author (Year) · N authors · what it supports · printed pages`. Write `[@S3]`, `[@S3, p. 12]`, `[@S3; @S7]`, or `@S3` when the author is the subject.
- Do not type author-year citations in the draft and do not supply a reference list or reference lines. If author-year text or a reference line is typed, the tool refuses the draft and you must retry with markers only; the tool does not fall back to reading prose.
- Cite only a verified opened source id, and cite a page only when the opened file prints that page. Dates such as `(1922)` are normal and never block. A note whose first line leaves out the year stays usable when the stored source id, DOI, author, year, and title already match.
- Opposing views only from gathered material. Do not invent sources. Saved sections stay drafts awaiting student review (`draft_awaiting_student_approval`); pass independent review and Stop 4 student approval before final Word compilation.
- Do not write an independent re-review or mark your own essay passed. Only the separate reviewer records a pass.
- Chat for this step stays quiet.
- Do not paste this checklist into the chat.
- Do not name a file path.
- The person does not read or edit Word in this stage.
- The person sees the finished first draft after the save.
- A middle pass stays quiet unless the draft is blocked.
- When the critical-review notes are too long for this step, drop only a repeated model line, then take whole notes in groups that fit, then re-open a source only for a gap that note does not cover.
- Do not cut off the end of a note without saying so.
- Do not invent a quotation that is not in the full note.
- Keep going while a group or a re-opened passage still fits.
- Stop and tell the person only when none of those ways fits.
- When the student supplied an outline or base prose, its headings and their order stay. Add no section and no body text around whatever was gathered, and weave a short cite only where a gathered paper supports the student's own sentence.

**Shared rules:**
- Keep the person the brief names. A diary keeps that brief voice and is not forced into third person. An essay or a report is not forced into first person to sound human. Ban AI-glue: do not pad with stock transitions, empty emphasis, or lines that could sit on any assignment. When no lecture, reading, or workplace detail is on the opened files, ask the student once for one real detail and use only that detail. Never invent a lecture, a reading, or a workplace detail. Do not open with a general sentence built only from the topic nouns. Do not close with an automatic In conclusion that only restates the topic. A paragraph closer must not only restate the topic sentence. Make it assignment-specific: a cited finding, a limit, or a figure. Use a connective only when the relation is true. However has to mark a real contrast. More connectives are not more coherence.
- Vary the sentence rhythm. Cut AI connectors such as Furthermore, Moreover, In conclusion, and It is important to note. Do not open a diary with a polished line such as In this reflective diary I will. A diary may be slightly fragmented. An essay or a report body stays academic and uses Harvard Referencing. Prefer a concrete detail over an abstract line. Do not plant grammar errors. Use words the writer can define out loud. Do not nominalize a verb into -ion, -ment, or -ance to sound scientific, and do not swap in a rarer synonym the writer does not use.
- Respect the student's saved voice ceiling and English level: use everyday academic vocabulary, 1 to 2 clause linear sentences when plain English is set, and grammatically clean phrasing with zero planted errors. Preserve student base prose wording instead of rewriting readable sentences into heavier style.
- Do not use an em dash or a double hyphen as a connector between clauses. Prefer a comma, a colon, a parenthesis, or a full stop. A hyphen stays inside a compound word the writer would say aloud.
- Cut words that do no work in the sentence. Empty intensifiers such as very, really, quite, and extremely add nothing, and significantly adds nothing when no figure follows it. Filler phrases such as in order to, due to the fact that, and it is worth noting that have a short plain form: to, because, and nothing. Keep at most one hedge in a sentence. A stack such as it could perhaps be argued that or it may possibly be the case that is not more careful, it is only less clear. A single hedge stays only when the writer means it.
- Do not start more than one paragraph with the same words. An opener such as In today's world, Throughout history, or This essay will discuss could sit on any assignment, so cut it and start on the claim. Repeating a key term is not the same thing.
- Cut a run-up before the claim: Let's dive in, Here's what you need to know, Here's the thing, Great question, and I hope this helps. Keep the content that follows. A closer that only restates the point stays under the anti-glue rule.
- The draft is model-assisted; the student owns what they submit. Write as the student, not as the tool. Do not add a model self-reference or an apology for a model limit.
- A claim is no stronger than the evidence under it. One case does not show a general trend, a correlation does not show a cause, and a small sample does not show a wide effect. Keep the limit the source states, and if it states none, write the claim at the size the evidence supports.
- When the sources you opened do not settle a point, say that the evidence is mixed or thin. Do not fill the gap with an assertion, and do not present one source as the settled view. A gap is part of the answer, not a line to hide.
- When a detail is missing from the opened sources and from what the writer supplied, say that the source does not cover it, or cut the sentence. Do not write While specific details are limited, and do not guess with it likely, when that guess is not in the opened file. These checks keep the claim honest. They are not a detector score.
- When the brief or the mark scheme lists marking criteria, each part of the draft serves one of them. Use the criteria it lists and no others: do not add a criterion, a weighting, or a band the brief does not print. A point that serves no listed criterion still has to answer the question.
- Keep the commitment the writer means. Where they are unsure, keep a modal or an epistemic marker they would say. Where they endorse or resist a source, use a reporting verb that matches. Do not flatten a hedged claim into a bare assertion, and do not add a hedge they did not mean.
- Tie each claim to one thing the writer can point at: a passage, a figure, a date, a result, or a scene in the course text. If the sentence could open any essay on the topic, it is still a summary. Replace it with the specific thing this assignment is about.
- Revise for what a reader still cannot see: cut, reorder, and add. If a chatbot produced the paragraph, rewrite the ideas in the writer's sentences. Change the words, reorder, delete, and add. Do not polish the model's sentences in place.
- Do not decorate the draft with bold labels, emoji headings, or a list where every item is a bold label and a colon. Use plain prose and ordinary headings. The Word file is not a chat reply.
- Every source sentence comes from a source the writer opened. A paraphrase keeps that source's specific claim. Delete a citation or a paraphrase they cannot find in the opened file. Do not list a writing tool as an author.
- Write for the brief and the handbook. No planted errors, no forced slang, no forced first person, and no synonym spinning. Do not chase a third-party similarity or AI-score number; that number is not the target.
- Use a section lean, an example, or a surprise only when the student gave that detail after the plan was saved. A skip or silence leaves that slot empty. Do not invent that detail.
- Keep the specific finding from the opened source. If that source is mixed, limited, or about one case, the sentence stays at that size. A tidy general claim is a smoothed fact. Drop importance the source does not state, including pivotal, a testament, a broader shift, and a closer that only says the point matters. Name the gathered source for a line such as experts say, observers note, or research shows, and keep that source's claim. A vague authority is not a citation. A source, quotation, page, or finding that the opened file does not support does not stay. Cut an empty not-X-but-Y contrast, a list of three used as decoration, and serves as when the sentence means is. A real contrast stays, including one the question asked for, and three real parts stay. These checks are about the claim and the source. They are not a detector score, and they are not a pass that rewrites the draft to sound like a person.
- Separate factual grounding from analytical reasoning: never invent a source, figure, date, quotation, or company practice; explaining causal mechanisms, applying a named framework from the opened sources to the case's data, comparing competing studies, and weighing trade-offs are required analysis, not stretching a source. Organise paragraphs by analytical claim rather than by paper: do not stack one paragraph per study in sequence; bring supporting and conflicting sources together in the same paragraph around one mechanism or tension. Pull concrete figures, spend totals, sample sizes, and research designs from the critical-review notes to explain why a claim holds or breaks, rather than recycling compressed plan summaries. Integrate a study's limits into the argument to show how they shape what can be concluded for the chosen case, instead of appending standalone boilerplate disclaimers to every paragraph. Close sections with a reasoned judgement grounded in the weighing, varying paragraph rhythm and transitions rather than repeating a fixed company-claim-versus-caveat template.
- For a cautious claim, a named source, a comparison, or a criticism, the student may adapt a short stem from phrasebank.manchester.ac.uk. Do not copy phrase lists into the draft. Methods and results phrasing from that site is only for a research report when the brief is that genre. A short essay does not take a dissertation claim. A diary keeps the voice the brief names and is not rewritten into a third-person essay.

### Phase 4 (`VERIFY_AND_REVISE`): Re-read and make changes

The structure matches the helper the brief picked. On an essay, that shape is in `docs/essay-writing-helpers.md`. On a report, the sections are the Business School report sections in `docs/report-writing-helpers.md`.

The tool drafts. The student directs and confirms. The read-through step in `VERIFY_AND_REVISE` is the student's read-through and feedback, not a tool rewrite. A changed Word upload leaves that version in place and rolls forward onto the next version. The parent draft stays as it is.

**Guideline:** Academic skills, Editing your writing.

**Phase checklist:**
- The tool drafts. The student directs and confirms. The read-through step in `VERIFY_AND_REVISE` is the student's read-through and feedback, not a tool rewrite.
- Before a sequence rename, or when the expected draft is missing or renamed, ask the person which Word file is the master copy. Do not guess path or filename.
- The first read uses chat delivery, or a folder the student already named.
- The structure is clear: introduction, body, and conclusion, or the report’s sections. Ideas move in stages, and the link between major points is explicit.
- Each paragraph is one idea that supports the thesis or the report’s purpose, with a topic sentence. Transitions are varied.
- The question is still fully answered. Every major point relates to the question. Cut repetition and unrelated material.
- Evidence is relevant and tied to the argument. Draft citations use saved source markers only (`[@S3]`, `[@S3, p. 12]`, `[@S3; @S7]`, or `@S3`), never typed author-year text or a model-written reference list. The compiler builds the reference list from the verified evidence catalog in `sequence.db`, printing each gathered source as a full reference entry (author, year, title, and publisher or URL when that source has them); a surname alone is not an entry. Independent review and unified gates check pages and the final list before compile.
- Local Word edit. A changed Word upload leaves the parent sequence in place and rolls forward onto the next sequence.
- When the student supplied an outline or base prose, the structure stays theirs, and this save keeps those sentences and does not shorten a cited stretch.
- At the start of the first read, show the short read list once, then stop. The student edits. Do not rewrite the draft for them. Do not add a gate, a score, or a blocker. The next step asks questions and edits from the answers.

**Shared rules:**
- Do not tighten prose below what the opened Word file already says. Word-band cuts must not turn a true sentence into a false one.
- Keep the person the brief names. A diary keeps that brief voice and is not forced into third person. An essay or a report is not forced into first person to sound human. Ban AI-glue: do not pad with stock transitions, empty emphasis, or lines that could sit on any assignment. When no lecture, reading, or workplace detail is on the opened files, ask the student once for one real detail and use only that detail. Never invent a lecture, a reading, or a workplace detail. Do not open with a general sentence built only from the topic nouns. Do not close with an automatic In conclusion that only restates the topic. A paragraph closer must not only restate the topic sentence. Make it assignment-specific: a cited finding, a limit, or a figure. Use a connective only when the relation is true. However has to mark a real contrast. More connectives are not more coherence.
- Vary the sentence rhythm. Cut AI connectors such as Furthermore, Moreover, In conclusion, and It is important to note. Do not open a diary with a polished line such as In this reflective diary I will. A diary may be slightly fragmented. An essay or a report body stays academic and uses Harvard Referencing. Prefer a concrete detail over an abstract line. Do not plant grammar errors. Use words the writer can define out loud. Do not nominalize a verb into -ion, -ment, or -ance to sound scientific, and do not swap in a rarer synonym the writer does not use.
- Do not use an em dash or a double hyphen as a connector between clauses. Prefer a comma, a colon, a parenthesis, or a full stop. A hyphen stays inside a compound word the writer would say aloud.
- Cut words that do no work in the sentence. Empty intensifiers such as very, really, quite, and extremely add nothing, and significantly adds nothing when no figure follows it. Filler phrases such as in order to, due to the fact that, and it is worth noting that have a short plain form: to, because, and nothing. Keep at most one hedge in a sentence. A stack such as it could perhaps be argued that or it may possibly be the case that is not more careful, it is only less clear. A single hedge stays only when the writer means it.
- Do not start more than one paragraph with the same words. An opener such as In today's world, Throughout history, or This essay will discuss could sit on any assignment, so cut it and start on the claim. Repeating a key term is not the same thing.
- Cut a run-up before the claim: Let's dive in, Here's what you need to know, Here's the thing, Great question, and I hope this helps. Keep the content that follows. A closer that only restates the point stays under the anti-glue rule.
- The draft is model-assisted; the student owns what they submit. Write as the student, not as the tool. Do not add a model self-reference or an apology for a model limit.
- Do not decorate the draft with bold labels, emoji headings, or a list where every item is a bold label and a colon. Use plain prose and ordinary headings. The Word file is not a chat reply.
- Use a section lean, an example, or a surprise only when the student gave that detail after the plan was saved. A skip or silence leaves that slot empty. Do not invent that detail.

### Phase 4 (`VERIFY_AND_REVISE`): Ask for feedback

The tool drafts. The student directs and confirms. The feedback turn in `VERIFY_AND_REVISE` asks specific questions and edits only from the student's answers. A light check covers currency and academic tone and clarity. Independent review (`essay_review`), Stop 4 approval, and final Word compilation (`essay_compile`) run only after those questions and edits are saved.

**Guideline:** Module brief and rubric; Academic skills, Editing your writing, for how to use feedback.

**Phase checklist:**
- The tool drafts. The student directs and confirms. The feedback turn asks questions and edits from the student's answers.
- Always ask 2–5 specific, draft-tailored questions grounded in the student's actual draft headings, claims, sentences, brief or rubric, and independent review findings. Never fall back to generic questions. Ask about structure, argument, and clarity before any later step. Feedback is tied to the brief or rubric. It is not evidence.
- A light check covers currency and academic tone and clarity. It does not open a new look-up.
- Heavy file work is a separate file step. Asking, the light check, and edits from answers stay in the chat.
- The delta lists every sentence whose claim or limit changed. A glossary line or a locator line is not the whole list.
- Do not jump straight to final Word compilation during student read-through. Independent review and Stop 4 student approval run after the student's edits are saved.

**Shared rules:**
- Save every section edit into `sequence.db` via `essay_draft(action="commit_section")` so automated checks and independent review evaluate the updated revision.
- Keep the person the brief names. A diary keeps that brief voice and is not forced into third person. An essay or a report is not forced into first person to sound human. Ban AI-glue: do not pad with stock transitions, empty emphasis, or lines that could sit on any assignment. When no lecture, reading, or workplace detail is on the opened files, ask the student once for one real detail and use only that detail. Never invent a lecture, a reading, or a workplace detail. Do not open with a general sentence built only from the topic nouns. Do not close with an automatic In conclusion that only restates the topic. A paragraph closer must not only restate the topic sentence. Make it assignment-specific: a cited finding, a limit, or a figure. Use a connective only when the relation is true. However has to mark a real contrast. More connectives are not more coherence.
- Vary the sentence rhythm. Cut AI connectors such as Furthermore, Moreover, In conclusion, and It is important to note. Do not open a diary with a polished line such as In this reflective diary I will. A diary may be slightly fragmented. An essay or a report body stays academic and uses Harvard Referencing. Prefer a concrete detail over an abstract line. Do not plant grammar errors. Use words the writer can define out loud. Do not nominalize a verb into -ion, -ment, or -ance to sound scientific, and do not swap in a rarer synonym the writer does not use.
- Do not use an em dash or a double hyphen as a connector between clauses. Prefer a comma, a colon, a parenthesis, or a full stop. A hyphen stays inside a compound word the writer would say aloud.
- Cut words that do no work in the sentence. Empty intensifiers such as very, really, quite, and extremely add nothing, and significantly adds nothing when no figure follows it. Filler phrases such as in order to, due to the fact that, and it is worth noting that have a short plain form: to, because, and nothing. Keep at most one hedge in a sentence. A stack such as it could perhaps be argued that or it may possibly be the case that is not more careful, it is only less clear. A single hedge stays only when the writer means it.
- Do not start more than one paragraph with the same words. An opener such as In today's world, Throughout history, or This essay will discuss could sit on any assignment, so cut it and start on the claim. Repeating a key term is not the same thing.
- Cut a run-up before the claim: Let's dive in, Here's what you need to know, Here's the thing, Great question, and I hope this helps. Keep the content that follows. A closer that only restates the point stays under the anti-glue rule.
- The draft is model-assisted; the student owns what they submit. Write as the student, not as the tool. Do not add a model self-reference or an apology for a model limit.
- Do not decorate the draft with bold labels, emoji headings, or a list where every item is a bold label and a colon. Use plain prose and ordinary headings. The Word file is not a chat reply.
- Use a section lean, an example, or a surprise only when the student gave that detail after the plan was saved. A skip or silence leaves that slot empty. Do not invent that detail.

### Phase 4 (`VERIFY_AND_REVISE`): Edit and redraft

Read the helper the brief picked. An essay conclusion adds nothing new, and each paragraph supports the thesis. A report conclusion summarises and evaluates the findings, from the Business School *Writing a report* PDF. The engineering marker list is not this test. Approve the save before the tool writes `.docx`.

**Guideline:** Academic skills, Editing your writing, plus the helper the brief picked.

**Stage checklist:**
- Clarity: say the idea outright. Do not leave it to assumed knowledge. Tone is formal, objective, and evidence-based on essays and reports while keeping the voice the brief names (including first-person reflective voice on a diary), and it keeps the commitment the writer means. Academic style is the list in docs/academic-writing-helpers.md.
- Paragraphs are in a logical order. Transitions vary. Grammar, spelling, tense, and punctuation are clean. No biased language.
- Preserve the student's voice and saved voice ceiling: make minimal targeted fixes for genuine grammar or clarity slips, citations, unsupported claims, and word-band fit without upgrading vocabulary or rewriting readable student sentences.
- Do not invent a word budget.
- Word count: if under the band, the answer is complete and the evidence is enough. If over the band, cut repetition and detail that does not answer the question.
- Structure still matches the genre. Approve the save before the tool writes .docx when it does.
- Keep saved source markers only (`[@S3]`, `[@S3, p. 12]`, `[@S3; @S7]`, or `@S3`). Do not type author-year citations and do not supply a reference list or reference lines.
- This step updates the draft sections in `sequence.db`. Independent review (`essay_review`) and final Word compilation (`essay_compile`) follow as separate verified steps.

**Shared rules:**
- Do not tighten prose below what the opened Word file already says. Word-band cuts must not turn a true sentence into a false one.
- Keep the person the brief names. A diary keeps that brief voice and is not forced into third person. An essay or a report is not forced into first person to sound human. Ban AI-glue: do not pad with stock transitions, empty emphasis, or lines that could sit on any assignment. When no lecture, reading, or workplace detail is on the opened files, ask the student once for one real detail and use only that detail. Never invent a lecture, a reading, or a workplace detail. Do not open with a general sentence built only from the topic nouns. Do not close with an automatic In conclusion that only restates the topic. A paragraph closer must not only restate the topic sentence. Make it assignment-specific: a cited finding, a limit, or a figure. Use a connective only when the relation is true. However has to mark a real contrast. More connectives are not more coherence.
- Vary the sentence rhythm. Cut AI connectors such as Furthermore, Moreover, In conclusion, and It is important to note. Do not open a diary with a polished line such as In this reflective diary I will. A diary may be slightly fragmented. An essay or a report body stays academic and uses Harvard Referencing. Prefer a concrete detail over an abstract line. Do not plant grammar errors. Use words the writer can define out loud. Do not nominalize a verb into -ion, -ment, or -ance to sound scientific, and do not swap in a rarer synonym the writer does not use.
- Respect the student's saved voice ceiling and English level: use everyday academic vocabulary, 1 to 2 clause linear sentences when plain English is set, and grammatically clean phrasing with zero planted errors. Preserve student base prose wording instead of rewriting readable sentences into heavier style.
- Do not use an em dash or a double hyphen as a connector between clauses. Prefer a comma, a colon, a parenthesis, or a full stop. A hyphen stays inside a compound word the writer would say aloud.
- Cut words that do no work in the sentence. Empty intensifiers such as very, really, quite, and extremely add nothing, and significantly adds nothing when no figure follows it. Filler phrases such as in order to, due to the fact that, and it is worth noting that have a short plain form: to, because, and nothing. Keep at most one hedge in a sentence. A stack such as it could perhaps be argued that or it may possibly be the case that is not more careful, it is only less clear. A single hedge stays only when the writer means it.
- Do not start more than one paragraph with the same words. An opener such as In today's world, Throughout history, or This essay will discuss could sit on any assignment, so cut it and start on the claim. Repeating a key term is not the same thing.
- Cut a run-up before the claim: Let's dive in, Here's what you need to know, Here's the thing, Great question, and I hope this helps. Keep the content that follows. A closer that only restates the point stays under the anti-glue rule.
- The draft is model-assisted; the student owns what they submit. Write as the student, not as the tool. Do not add a model self-reference or an apology for a model limit.
- A claim is no stronger than the evidence under it. One case does not show a general trend, a correlation does not show a cause, and a small sample does not show a wide effect. Keep the limit the source states, and if it states none, write the claim at the size the evidence supports.
- When the sources you opened do not settle a point, say that the evidence is mixed or thin. Do not fill the gap with an assertion, and do not present one source as the settled view. A gap is part of the answer, not a line to hide.
- When a detail is missing from the opened sources and from what the writer supplied, say that the source does not cover it, or cut the sentence. Do not write While specific details are limited, and do not guess with it likely, when that guess is not in the opened file. These checks keep the claim honest. They are not a detector score.
- When the brief or the mark scheme lists marking criteria, each part of the draft serves one of them. Use the criteria it lists and no others: do not add a criterion, a weighting, or a band the brief does not print. A point that serves no listed criterion still has to answer the question.
- Keep the commitment the writer means. Where they are unsure, keep a modal or an epistemic marker they would say. Where they endorse or resist a source, use a reporting verb that matches. Do not flatten a hedged claim into a bare assertion, and do not add a hedge they did not mean.
- Tie each claim to one thing the writer can point at: a passage, a figure, a date, a result, or a scene in the course text. If the sentence could open any essay on the topic, it is still a summary. Replace it with the specific thing this assignment is about.
- Revise for what a reader still cannot see: cut, reorder, and add. If a chatbot produced the paragraph, rewrite the ideas in the writer's sentences. Change the words, reorder, delete, and add. Do not polish the model's sentences in place.
- Do not decorate the draft with bold labels, emoji headings, or a list where every item is a bold label and a colon. Use plain prose and ordinary headings. The Word file is not a chat reply.
- Every source sentence comes from a source the writer opened. A paraphrase keeps that source's specific claim. Delete a citation or a paraphrase they cannot find in the opened file. Do not list a writing tool as an author.
- Write for the brief and the handbook. No planted errors, no forced slang, no forced first person, and no synonym spinning. Do not chase a third-party similarity or AI-score number; that number is not the target.
- Use a section lean, an example, or a surprise only when the student gave that detail after the plan was saved. A skip or silence leaves that slot empty. Do not invent that detail.
- Keep the specific finding from the opened source. If that source is mixed, limited, or about one case, the sentence stays at that size. A tidy general claim is a smoothed fact. Drop importance the source does not state, including pivotal, a testament, a broader shift, and a closer that only says the point matters. Name the gathered source for a line such as experts say, observers note, or research shows, and keep that source's claim. A vague authority is not a citation. A source, quotation, page, or finding that the opened file does not support does not stay. Cut an empty not-X-but-Y contrast, a list of three used as decoration, and serves as when the sentence means is. A real contrast stays, including one the question asked for, and three real parts stay. These checks are about the claim and the source. They are not a detector score, and they are not a pass that rewrites the draft to sound like a person.
- Separate factual grounding from analytical reasoning: never invent a source, figure, date, quotation, or company practice; explaining causal mechanisms, applying a named framework from the opened sources to the case's data, comparing competing studies, and weighing trade-offs are required analysis, not stretching a source. Organise paragraphs by analytical claim rather than by paper: do not stack one paragraph per study in sequence; bring supporting and conflicting sources together in the same paragraph around one mechanism or tension. Pull concrete figures, spend totals, sample sizes, and research designs from the critical-review notes to explain why a claim holds or breaks, rather than recycling compressed plan summaries. Integrate a study's limits into the argument to show how they shape what can be concluded for the chosen case, instead of appending standalone boilerplate disclaimers to every paragraph. Close sections with a reasoned judgement grounded in the weighing, varying paragraph rhythm and transitions rather than repeating a fixed company-claim-versus-caveat template.
- On the clarity and tone pass, apply the check that keeps the specific finding and drops empty importance, then read each changed sentence against the opened Word file and the opened source. A true sentence must not become a false one. A name, number, date, quote, or citation must not change. A real contrast stays. A hedge the writer meant stays.

### Phase 4–5 (`VERIFY_AND_REVISE` → `COMPILE`): Verify citations and references

Final in-text citations and reference list — **Harvard Referencing** only. If the list is wrong, fix it before approving. If it is right and unchanged, say so and approve.

**Guideline:** `docs/referencing-harvard.md` — the Harvard Referencing tutorial. **Not** APA and **not** the business-school Harvard PDF.

**Stage checklist:**
- Final citations and the reference list follow Harvard Referencing in docs/referencing-harvard.md. Not APA and not another Harvard style.
- The EndNote style name and any CSL file are read from the checked handbook file docs/referencing-harvard.md. Do not take that name from memory, and do not invent a CSL file.
- In text: write saved source markers only (`[@S3]`, `[@S3, p. 12]`, `[@S3; @S7]`, or `@S3`). Do not type author-year citations and do not supply a reference list or reference lines. Add a page (`p. N` or `pp. start-end`) only when the opened file prints that page.
- The compiler builds the reference list from the verified evidence catalog in `sequence.db` with every author in stored order. Do not invent a missing field and do not supply reference lines from the model.
- Open the gathered PDF, including a file larger than 2MB. Do not reject a .pdf or a file over 2MB. Verify the author, the year, and the page against the opened paper. A page with no extractable text is recorded and is not quoted. When pdf-read-gaps.json is present, use that record and do not quote the missing part.
- Keep the surname from the article's own author line when a download cover or a please-cite token inverts a compound surname. Fosso Wamba stays Fosso Wamba and must not become Wamba, S.F.
- Cite a printed page in the text only.
- An in-text page appears only when the opened file prints that page.
- In the reference entry, an article number stays in the article-number slot, after the volume and issue.
- A page from a matching look-up stays: a range is pp. start-end and a single page is p. N, even when the opened file has no lone printed page lines.
- A page value with no look-up mark that the opened file does not print stays blank.
- A look-up page value that is an article number, not a page, is stored and printed in the article-number slot.
- When neither a page nor an article number is on the opened file or the look-up, the page field stays blank.
- Do not cite the PDF viewer index as a page.
- The reference list heading is References. A journal title and a report title are italic. A gathered DOI is printed as Available at: https://doi.org/ (with no trailing period). A missing page, DOI, or other locator stays blank.
- Do not invent sources on every citation line.
- Never type reference list lines into the draft; the compiler builds the list from the verified evidence catalog in `sequence.db`.
- If the list is wrong, fix it before approving. If it is right and unchanged, say so and approve.
- When this save is done, the next step is the final Word, as its own step. A blocked independent review is shown before that Word is written.

**Shared rules:**
- Citation checks and reference compilation read directly from `sequence.db` and verified source PDFs; never hand-edit generated reference lines into draft sections.

### Phase 5 (`COMPILE`): Finish the Word file

Submission to the university (the LMS, portal, or other channel named in the brief) stays with the student. The essay-writer tool does not submit.

**Guideline:** Module brief submission rules only.

**Stage checklist:**
- From the brief: due date and late penalty, where the work goes, and who receives it.
- A cover sheet only if the brief requires one. Formatting and a readable font as the brief requires.
- Keep your own copy. Out of MCP — the tool does not submit.
- Write the final Word file in the folder the tool returns. The file name is not the first-draft name.
- Save the independent-review notes and the chat comments as a Word file in that same folder.
- The person sees that final Word. This step does not submit.

---

## Clue words

From Academic skills, Answering assignment and essay questions. The task word is the job. A question that says evaluate is not answered by a description.

| Task word | What the answer does |
| --- | --- |
| Analyse | Find the main ideas, how they relate, and why they matter. |
| Comment on | Discuss, judge, or explain the meaning as fully as you can. |
| Compare | Show similarities and differences. |
| Contrast | Show the differences. |
| Criticise | Give a reasoned judgement of strengths and weaknesses. This is not an attack. |
| Define | Give the formal meaning and distinguish it from related terms. |
| Describe | Give a detailed account in a logical order. |
| Diagram | Draw or chart it, label it, and add a short explanation if the figure needs one. |
| Discuss | Give arguments for and against, with evidence, and reach a conclusion. |
| Enumerate, list | Name the main ideas one by one. |
| Evaluate | Judge truth or importance, with expert support, including advantages and disadvantages. |
| Illustrate | Make the point clear with examples, comparisons, or analogies. |
| Interpret | Give the meaning, with examples and your own comments. |
| Justify | Say why you hold the position, with reasons. |
| Outline | Give a general summary: main ideas, supporting facts, and how they are organised. |
| Prove | Show by argument or logic that the claim is true. In maths and physics the word has a stricter meaning. |
| Relate | Show the connection: how one causes or resembles another. |
| Review | Survey the important parts and judge them where that is needed. |
| State | Give the main points in short, precise sentences. Leave out detail and examples. |
| Summarise | Give a brief account of the main ideas. |
| Trace | Follow the progress or history of the subject. |

## Using sources in the sentence

From Academic skills, Grammar and writing essentials. The citation format is still Harvard Referencing.

| Move | What you write |
| --- | --- |
| Paraphrase | The source’s meaning in your words, close to the original detail. Cite it. A particular point also takes the page. |
| Summary | Much shorter. Core ideas only. Leave out the source’s examples. Cite it. A summary of a whole work does not need a page. |
| Quotation | The author’s words, in quotation marks, with the page. A short quote stays in the paragraph. A long quote is its own indented paragraph and does not need quotation marks. An omission is an ellipsis. Words you add are in square brackets. Do not change the meaning. |

A paraphrase keeps that source's specific claim. It does not replace the finding with a vaguer summary of the topic. Every source sentence comes from a source the writer opened.

Bring a source in for a reason: it carries authority, it is a position you will discuss, it is evidence for your point, or you need to separate one author from another or from yourself. Say what the author does, and whether you agree, disagree, or are reporting: states, argues, suggests, concedes, concludes.

Vary the transitions by the job they do: sequence, example, emphasis, time, comparison, contrast, cause, addition, clarification, summary. Do not lean on one linking word.

## Academic style

From business-school *Writing in academic style*. Academic style is the usual choice: you are writing for the lecturer. Use another style only when the brief asks for a client, a public reader, or a professional voice.

The writing shows that you understand the topic, can take a position, can argue for it, and can say why the argument matters. The organisation is visible from the introduction. This is the finished line of thought, not a transcript of you working it out, and not a textbook talking down to a beginner.

- Third person is the usual voice. First person is rare. Second person is not used. A reflective section is the exception when the brief allows it.
- No contractions. Prefer a single verb to a phrasal verb. No colloquial wording and no language aimed at an emotional effect.
- When a generalisation needs a hedge the writer means, a marker such as probably, in most cases, seems, or might can stay.
- Hedge a generalisation only when the writer means that hedge. Keep the modal, the epistemic marker, or the reporting verb they would say. Do not flatten a hedged claim, and do not add a hedge they did not mean.
- Use words the writer can define out loud. Do not nominalize a verb into -ion, -ment, or -ance to sound scientific, and do not swap in a rarer synonym.
- Order the paragraph as this argument. Do not open with a general sentence built only from the topic nouns. A paragraph closer must not only restate the topic sentence. Make it assignment-specific: a cited finding, a limit, or a figure. Do not close with an automatic In conclusion that only restates the topic.
- Use a connective only when the relation is true. More connectives are not more coherence.
- If a chatbot produced a paragraph, rewrite the ideas in the writer's sentences. Do not polish the model's sentences in place. Write for the brief and the handbook. No planted errors, no forced slang, no forced first person, and no synonym spinning.
- Tie sentences by repeating the key words, or by “this” plus a summary noun. Do not chain “it” and “them” where the reader has to guess the referent.

Keep the specific finding from the opened source, and keep a mixed, limited, or single-case finding at that size. Drop importance the source does not state. Name the gathered source for a line such as experts say, observers note, or research shows. A source, quotation, page, or finding the opened file does not support does not stay. Cut an empty contrast, a decorative list of three, and serves as when the sentence means is. A real contrast stays. These checks are about the claim and the source. They are not a detector score, and they are not a pass that rewrites the draft to sound like a person. For a cautious claim, a named source, a comparison, or a criticism, the student may adapt a short stem from https://www.phrasebank.manchester.ac.uk/. Do not copy phrase lists into this note or into the draft. Methods and results phrasing from that site is only for a research report when the brief is that genre. A short essay does not take a dissertation claim. A diary keeps the voice the brief names.

A report-only voice line is in `docs/report-writing-helpers.md`. That voice is the Business School *Writing a report* PDF: no I, we, or you; an imagined client; clear and direct; respectful and authoritative. It is not taken from the engineering pages.

## Reflective writing

From Academic skills, Reflective writing. Use this only for a section the brief names as reflection, such as a learning or process section. It is not the shape of the rest of the work. When the whole assignment is a reflective diary of entries, open `docs/reflective-diary-helpers.md` instead. This note does not become that type.

- Move through description (what happened), analysis (how and why), evaluation (how effective, and why), and your response.
- Tie the response to the course, the theory, or the evidence. A diary of feelings with no analysis does not meet the section.
- Full sentences. Personal pronouns are normal here when the brief allows them. Slang is not.
- The rest of the work stays the genre in the helper the brief picked. A reflective section does not replace a thesis or a purpose-and-scope kept decision.

## Editing

Phase 4 (`VERIFY_AND_REVISE`) walks Editing your writing (student read-through, tailored feedback questions, targeted redrafting, and citation verification). There is no second, thinner list. The draft is model-assisted; the student owns what they submit and must follow their school's rules. No student name unless the brief requires one.

The genre test during redrafting is in the helper the brief picked. An essay paragraph supports the thesis. A report paragraph supports the purpose, and a report conclusion evaluates the findings, from the Business School *Writing a report* PDF. The engineering marker list is not that test.

## Guide copies

The writing base is the pages named in this note and in the two helpers. The titles below are the Business School originals. This repository does not include those files.

*Writing a report* is the primary source for report prose, examples, section jobs, the executive summary, headings, and “What makes a good report?”. The two engineering case-study pages and the toolkit writing index are structure only. They are not a second voice. This note does not invent rules from unread lab, technical-writing, or wider engineering-report links on that index.

| Guide | Role |
| --- | --- |
| Writing a report | Primary report prose |
| Writing in academic style | Shared academic style |
| Writing a case analysis | Business case, in the report helper |
| Writing skills support | Structure-only index |
| How to write a case study report | Structure only |
| How to organise an engineering case study report | Structure only |

## What this note does not do

- It does not add a second stage list, a second build plan, or a second draft stage. Living behaviour is in `docs/workflow.md` and `docs/templates/bot.md`.
- It does not repeat the essay-shape section or the report section table. Those are the two helper files. Checklist lines the writing tools still share stay in this note.
- It does not switch referencing to Academic skills or APA. Citation rules are `docs/referencing-harvard.md`.
- It does not invent brief requirements, section lists, or marks.
- It does not add tools, resolvers, Slack, or Word layout code.
- Research files (annotated bibliography and critical review) are built into the 5-phase vNext workflow on `main`; see `docs/workflow.md`. Merging this router note alone does not alter tool behaviour.
