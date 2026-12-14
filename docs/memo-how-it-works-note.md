# How the essay tool works — research and evidence

Essay-writer reference for one module id at a time. It sets out the research inputs, the preview-then-save rule, and the evidence rules.

## Research inputs

The research actions under `essay_research` (`search`, `download_remaining`, `check_pdfs`, `summarize`, `critical_review`, `save_evidence`, `save_claim_graph`, `approve_plan`) operate on one sequence at a time backed by `sequence.db`.

- `essay_id`: the sequence ID (for example `MOD1004AA-1`). Required so sources never cross projects.
- `topic` / `question`: the assignment question saved in `AssignmentContract`. The tool never invents it.
- `clarify_context`: optional framing fields (`objective`, `background`, `issues`, and `guidance`) for `critical_review`, or `{"leave_open": true}` when the student leaves a field open.
- `packs`: optional local subject-note names under `Essay-writer/<essay_id>/kb1/`. Unknown names are refused, and a pack is never itself a citation.
- `exclude_section_ids`: optional closed sections excluded from evidence.

`essay_research(action="summarize")` uses the same evidence rules without requiring `clarify_context`.

## The five-phase order

The student and the model take turns across 5 phases with 3–4 meaningful student checkpoints (**Stop 1**: plan approval; **Stop 2**: missing PDFs if needed; **Stop 3**: Micro Writing Sheet or explicit skip; **Stop 4**: final draft approval before compile). On Form Elicitation–capable hosts, Stops 1, 3, and 4 open native checkpoint popups automatically (falling back cleanly to chat confirmation if unsupported).

1. `essay_system(action="health")` if tool state is unclear. Do not invent that the tool is up.
2. `essay_intake(action="read_brief")` and `save_contract` read uploaded materials and store the assignment contract for **one** sequence ID.
3. `essay_research(action="search" | "download_remaining" | "check_pdfs" | "summarize" | "critical_review" | "save_evidence" | "save_claim_graph" | "approve_plan")` gathers verified opened sources and records Stop 1 plan approval.
4. `essay_draft(action="writing_sheet_create" | "writing_sheet_import" | "writing_sheet_skip")` records Stop 3, then `next_section` and `commit_section` draft one section at a time using `@S#` markers and unified gate checks (`gates`).
5. `essay_review(action="inspect" | "record_verdict")` runs on the isolated read-only reviewer seat (`essay-writer --reviewer`) to seal a verdict to the exact draft revision.
6. `essay_compile(action="preview" | "approve_draft" | "compile")` records Stop 4 student approval and deterministically compiles `<module>-final.docx`, `<module>-findings.docx`, `<module>-comments.docx`, and `<module>-provenance.json`.
7. `essay_project(action="resume" | "export" | "import")` resumes surviving progress or moves a verified handoff archive between devices.

`essay_system(action="health")`, `essay_intake(action="read_brief")`, `essay_research(action="check_pdfs")`, `essay_draft(action="gates")`, `essay_compile(action="preview")`, and `essay_review(action="inspect")` are strictly read-only.

## Enough to start is not enough to close

Framing the question is enough to **start** research. It is not enough to **close** or compile the essay without verified opened evidence.

`essay_research(action="critical_review")` requires explicit framing answers or `{"leave_open": true}` for each clarify field when used.

Those clarify answers are not sources. They cannot be cited. Evidence is still only what was gathered: an upload for this essay id, the assignment for this essay id, or a local subject note that was read, with the excerpt in hand.

If a page, DOI, author, title, year, quotation, or journal is not in that gathered text, it stays blank. A free look-up may fill a blank bibliographic field on a source that was already gathered when the match rules pass. A look-up **miss** is an honest miss. It is not a made-up source and it is not support for a claim.

## Only gathered sources (`not-in-sources`)

Cite only a gathered source. Do not invent authors, titles, years, quotations, page numbers, DOIs, or journal names. If the source is missing, omit the citation.

`docs/samples-study.md` is a synthetic teaching note. Reference-list lines in that note were not gathered. Do not treat them as sources, and do not copy student names or numbers out of sample drafts.

Paid resolvers are refused. Free look-ups may fill blanks on a gathered source under the match rule; they may not invent a paper.

## What stays essay-specific

- One essay id per module folder, such as `Essay-writer/MOD1004AA/` and `uploads/MOD1004AA/`. Briefs and uploads do not cross ids.
- Referencing is Harvard Referencing. See `docs/referencing-harvard.md`. The EndNote style name to select is Harvard Referencing 13th Edition. Module detail lives in the local subject notes for that id, not in this file.
- Output is Word `.docx` only.
- The draft is model-assisted; the student owns what they submit and must follow their school's rules.
- No chat-app integration. A bot template is not this tool.
- Programme values (Teaching partner, Awarding university, Undergraduate programme, PROG01) are an example with no student name and no student number. They are printed on the cover only when the brief asks.

## What does not transfer

Do not run a library search, a client-pack review, a standards book choice, or a client-file shelf from this tool. Do not send the essay by email. Do not treat another job's conclusion as this essay's conclusion.
