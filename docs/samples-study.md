# Synthetic teaching patterns

Synthetic teaching note. No real student work, rubric, or school template was ingested. Nothing here is a citation the writer may reuse. No student identifiers are present.

## What this note is

A small set of synthetic assessment examples used to test the product's brief, rubric, citation, and Word rules. The module codes are synthetic (`MOD1011AA`, `MOD1008AA`, `RPT1008AA`); they do not name a real institution, programme, or module.

The examples are deliberately imperfect. Real briefs contradict themselves, rubrics overlap, and drafts drift from both. The product reads the brief in front of the run; it does not fit every assignment to one template.

## Pattern 1 — a brief can contradict itself

A synthetic report brief can say group in the header and individual in the body, 50% in one place and 100% in another, and “Harvard/APA” in a section table while the rest says Harvard. Its learning outcomes can name one skill set while the rubric scores another.

**Product rule:** surface the contradiction before Word, and use the task headings plus the rubric actually used as the safe default. Do not invent a resolution or pick a side silently.

## Pattern 2 — rubrics weight, and bands overlap

A synthetic essay rubric has eight criteria:

| Criterion | Weight |
| --- | ---: |
| Introduction | 10 |
| Depth of analysis | 25 |
| Evaluation of mitigation | 25 |
| Use of examples and evidence | 10 |
| Recommendations | 10 |
| Use of literature | 10 |
| Structure and coherence | 5 |
| Academic writing and referencing | 5 |

The bands overlap on source count: the top band asks for at least 20 sources, the next says 15–29. A high count alone does not produce the top band. Integration is the limit, not the count.

**Product rule:** read the weights from the brief. A weighted section the draft does not carry is a soft note, never a block. A source count is not a band, and a rubric row is not a hidden pass/fail.

A synthetic report rubric uses five criteria and a shared referencing row. Referencing is a small slice of the mark and still appears when citations are decorative. **Product rule:** read the rows and weights in front of the run; do not invent a band.

## Pattern 3 — decorative citations are not evidence

A synthetic draft appends a citation to a general sentence. The source may be real, but the sentence does not use its specific claim.

**Product rule:** no invented sources (`not-in-sources`). A cite lands only when the gathered text supports the student's own sentence: the same idea, not the shared topic. Do not invent authors, titles, years, quotations, pages, DOIs, or journal names. A reference-list line is not proof that the paper was read. A cite the student rejected stays out.

## Pattern 4 — word count belongs to the brief

One synthetic brief counts 3,000 words ±10% and excludes in-text citations. Another counts 2,000 words ±10% and includes them. Section budgets differ too, and a reflective diary may specify both a total body band and per-entry lengths.

**Product rule:** `AssignmentContract` (`src/essay_writer/domain/ir.py`) stores `word_band`, `cover_spec`, `required_headings`, and `rubric_criteria` (it has no section-budget field). A total body count outside `word_band` blocks Word compilation until a person acknowledges it (`essay_draft(action="acknowledge_word_count")`). Per-section budgets are parsed on demand from brief or mark-scheme text by `brief_checks.section_budget_issues` (`src/essay_writer/brief/brief_checks.py`), and unacknowledged `section-budget` mismatches are added to `before_word` `blockers` (converted to `notes` only once the student confirms via `section_words_acknowledged`) rather than being advisory-only.

## Pattern 5 — referencing comes from the style guide, not memory

Both synthetic briefs in this note require Harvard. Across live runs, the product uses the checked guide for the essay's confirmed style: **Harvard (Cite Them Right, UK, 13th ed.)** (`docs/referencing-harvard.md`, default when silent), **Harvard (Australian / UNSW)** (`docs/referencing-harvard-au.md`), or **APA 7th Edition** (`docs/referencing-apa.md`). Missing pages, DOIs, volumes, access dates, and journal titles stay blank.

**Product rule:** do not fill a blank from memory. A free look-up may fill a blank bibliographic field on a source already gathered when the match rules pass; it may not invent a paper. Live detection selects among the three built-in styles (UK Harvard, Australian Harvard, and APA 7th); any extra course-specific referencing notes stay as written brief guidance rather than overriding built-in formatting rules automatically.

## Pattern 6 — Word shape is shared, with brief overrides

The synthetic examples share a cover shape: module code and word count, and programme rows only when the brief asks. A real stored title is the first line. The conclusion stays on the pack, not on the cover. Body text is Arial 12, 1.5 line spacing, justified, with a page number where the brief says. Figures and tables are numbered, mentioned in the text, titled, and sourced. The reference list follows the body; appendices follow that.

**Product rule:** the brief overrides the shared shape. No student name unless the brief requires one. The student owns what they submit and must follow their school's rules.

## Pattern 7 — three supported genres, three shapes

- **Essay (`essay`):** thesis, argument, evidence, conclusion.
- **Report (`report`):** purpose and scope, headed sections, findings, evaluation, and recommendations where asked.
- **Reflective diary (`reflective_diary`):** named entries in brief order linking decisions or learning events to theory and evidence, in the voice the brief allows.

**Out of scope:** empirical **quantitative reports** (rationale, hypotheses, method, findings, discussion, limitations, appendices) remain out of scope until a brief and marking sample exist for that module.

**Product rule:** do not force one genre's shape onto another. A reflective section inside an essay or report does not turn the whole piece into a reflective diary.

## What the product must not infer

- A band from a source count.
- A conclusion from a brief-clarification or background framing answer.
- A citation from a reference-list line.
- The content of a section the draft does not carry.
- A real institution, module, or student identity.
- A reviewer's judgement from a synthetic pattern.

## What this note supports

The live product checks that this note exercises:

- brief contradictions (`brief/brief_checks.py`)
- weighted rubric criteria and qualitative gap review (`engine/reviewer.py`, `domain/claim_audit.py`)
- decorative-citation and claim-to-source checks (`engine/gates.py`, `engine/reviewer.py`, `domain/claim_audit.py`)
- total `word_band` and cover rules (`engine/gates.py`)
- Phase 5 citation and References compilation via `camp_cite` (`docs/referencing-harvard.md`, `docs/referencing-harvard-au.md`, `docs/referencing-apa.md`)
- Word shape and cover rules (`word/render.py`)
- `not-in-sources` (no invented citations or unverified sources)

This note is a teaching aid, not a second product backlog and not a marking service. The brief in front of the run is the requirement.
