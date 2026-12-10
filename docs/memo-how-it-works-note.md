# How the essay tool works — research and evidence

Essay-writer reference for one module id at a time. It sets out the research inputs, the preview-then-save rule, and the evidence rules.

## research.full inputs

The same inputs serve the short and the full research step, pointed at this essay's store.

- `step`: `preview` or `save`. Required on the write. Missing it is a refusal, not a silent save.
- `topic`: the essay question. Required. The tool does not invent it.
- `clarify_context`: `objective`, `background`, `issues`, and `guidance`. Each is an answer or `{"leave_open": true}`. `leave_open` is a person's choice. The tool never fills it in.
- `packs`: optional, at most two names taken from `essay_health` `local_packs`. Those names are local subject-note markdown under `Essay-writer/<essay_id>/kb1/`. A name that is not on that list is refused. The tool does not invent a pack, and a named pack is not itself a citation.
- `exclude_section_ids`: optional. Sections a person closed. A source in that list is not evidence.
- `industry` and `host_voice`: optional context. They are stored on the preview so a change needs a fresh save. They are not evidence and they are not written into the reference list.

`essay_research_summary` uses the same save rule and the same optional `packs`, `exclude_section_ids`, `industry`, and `host_voice`. It does not require `clarify_context`.

## The write-and-save order

The human and the model take turns. A write is never one shot.

1. `essay_health` if the tool state is unclear. Do not invent that the tool is up.
2. `essay_files` lists or reads uploads and the brief for **one** essay id.
3. Research is `essay_research_summary` or `essay_research_full`.
4. Call the write tool with `step: "preview"`. Stop. Show that preview to the person.
5. Save only after an explicit yes on **that** preview: the same arguments with `step: "save"`.
6. Never silent save. Never save a changed draft, topic, or source list. Preview again.
7. Then `essay_draft_validate` (preview, then save), then `essay_draft_render_word` (preview, then save).
8. `essay_revise` records feedback on the same essay. It does not write a new Word file and does not replace the Word save.
9. `essay_copy_save` / `essay_copy_open` are a **saved copy** for that essay id. They are local to that essay id.

`essay_health` and `essay_files` are read-only. Every other tool above is preview-then-save.

## Enough to start is not enough to close

Answering the four clarify boxes only frames the question. That is enough to **start** full research. It is not enough to **close** the essay without gathered evidence.

`essay_research_full` will not run until `clarify_context` has all four parts: `objective`, `background`, `issues`, and `guidance`. Each part is a non-empty answer or `{"leave_open": true}`.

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
