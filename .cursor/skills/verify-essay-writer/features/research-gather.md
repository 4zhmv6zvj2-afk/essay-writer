# Research gather and citation list

The student files an assignment, asks for sources, and gets verified evidence grounded in the works the catalogs actually returned. A silent brief states a length and no source count. At 2000 words the floor is 16 distinct works. Each counted work has a title, an author, and a year.

## Sub-features

- `research-file-brief` files the assignment onto the module via `essay_intake`.
- `research-open-sequence` opens sequence 1 for that module via `essay_project(action="create")`.
- `research-dig` runs OpenAlex, and Consensus or Unpaywall when those switches are on, via `essay_research(action="search")`.
- `research-floor` keeps a sourced list or a draft from being written under the floor while another official page is still available.
- `research-citation-list` records verified evidence in `sequence.db` when the gather is allowed to continue.

## How to get to it (user POV)

- Put `brief.md` in `loose/`. The file used here is a question line plus `The assignment is 2000 words.` It does not state a source count.
- File that brief on `MOD1004AA`.
- Create the first sequence (`MOD1004AA-1`).
- Run source search for the assignment question and review the returned candidates.
- When the gather is allowed to continue, run critical review and approve the plan (Stop 1) so verified evidence is stored in `sequence.db`.

## Driving it with verify-essay-writer

Preconditions:

- `verify-essay-writer launch` has finished and the student folder is empty of essays.
- `verify-essay-writer check-setup` reports the installed package version, all 7 writer tools mounted (`essay_project`, `essay_intake`, `essay_research`, `essay_draft`, `essay_compile`, `essay_system`, `camp_cite`), and no `essay_review` on the writer server.
- `ESSAY_WRITER_ROOT` is the student folder from launch.

The helper script stops after `launch` and `check-setup`. Drive the calls below directly against `python -m essay_writer` on the launched student folder (or run the vNext `sequence.db` pytest suite for automated offline coverage):

- **File the brief.** Write `loose/brief.md`, then call `essay_intake` for `MOD1004AA`. Confirm the saved brief path ends under `Essay-writer/MOD1004AA/`.
- **Open the sequence.** Call `essay_project(action="create", module="MOD1004AA")` (or pass the module ID as prompted). The returned `essay_id` is `MOD1004AA-1`.
- **Gather.** Call `essay_research(action="search", essay_id="MOD1004AA-1", query=<question from the brief>)`.
- **Catalogs.** OpenAlex runs automatically. When `CONSENSUS_API_KEY` is already set and `ESSAY_WRITER_CONSENSUS` is not `0`, Consensus runs or records a refusal. When `ESSAY_WRITER_UNPAYWALL_EMAIL` is unset, Unpaywall stays off.
- **Count.** Count distinct works that have a title, an author, and a year. At 2000 words with no explicit source count, the floor is 16.
- **Verify evidence.** When the gather is not blocked and search saved usable abstracts or PDFs, run `essay_research(action="critical_review", essay_id="MOD1004AA-1", ...)` so verified evidence is written into `Essay-writer/MOD1004AA/versions/1/sequence.db`.
- **Floor.** If the distinct count is under 16 and more official pages are still available, the student must not be handed a short sourced list or a draft. When the catalogs are exhausted under the floor, the gather is not blocked and work may continue with a clear note.
- **Proof.** Record the distinct work count, the floor, the catalog flags, and the `sequence.db` evidence rows written under `Essay-writer/MOD1004AA/versions/1/`.

## Gotchas

- OpenAlex requests five works per page and follows `next_cursor` until the floor is met or the page is short. A run under the floor with a cursor still available is not finished.
- Consensus turns to a later page only when `ESSAY_WRITER_CONSENSUS_PAID` is `1`. A free or unset plan keeps the first page and says this plan does not return another page.
- Unpaywall is not a question search. It runs per DOI only when an email is already stored. A missing email leaves it off rather than returning an empty paper list.
- A hit missing an author or a year is not a distinct work. Do not fill the missing field in.
- `essay_research` refuses sources that are not tied to the assignment question. Record that refusal. Do not invent a source to replace it.
- Optional neural reranking supports `TYPESAFE_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, and Google Cloud ADC; `scripts/verify-essay-writer` does not forward `TYPESAFE_API_KEY`, so local ranking remains active when running the helper.
