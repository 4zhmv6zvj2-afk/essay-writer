# Research gather and citation list

The student files an assignment, asks for sources, and gets a citation list of the works the catalogs actually returned. A silent brief states a length and no source count. At 2000 words the floor is 16 distinct works. Each counted work has a title, an author, and a year. Legacy helper names below (`essay_version_new`, `essay_search`, `essay_research_full`) are retained for harness test compatibility alongside the live `essay_project` and `essay_research` tools.

## Sub-features

- `research-file-brief` files the assignment onto the module.
- `research-open-sequence` opens sequence 1 for that module.
- `research-dig` runs OpenAlex, and Consensus or Unpaywall when those switches are on, then stores the card.
- `research-floor` keeps a sourced list or a draft from being written under the floor while another official page is still available.
- `research-citation-list` writes `sources.json` from the saved gather when the gather is allowed to continue.

## How to get to it (user POV)

- Put `brief.md` in `loose/`. The file used here is a question line plus `The assignment is 2000 words.` It does not state a source count.
- Confirm filing that file on `MOD1004AA`.
- Confirm starting the first sequence.
- Confirm the source card `essay_search` shows. The card lists only look-up hits.
- When the gather is allowed to continue, confirm full research. Critical review writes the saved sources list. The student can open `sources.json` on the sequence.

## Driving it with verify-essay-writer

Preconditions:

- Launch has finished and the student folder is empty of essays.
- Doctor reports the installed package version and `essay_search` is mounted.
- `ESSAY_WRITER_ROOT` is the student folder from launch.

- **File the brief.** The helper writes `loose/brief.md`, then calls `essay_intake` with `name` `brief.md`, `module` `MOD1004AA`, `step` `preview`, then `save`. The save path ends with `Essay-writer/MOD1004AA/brief.md`.
- **Open the sequence.** Call `essay_version_new` with `module` `MOD1004AA`, preview then save. `sequence_id` is `MOD1004AA-1`.
- **Gather.** Call `essay_search` with `essay_id` `MOD1004AA-1`, `query` set to the question on the brief, and `step` `preview`. Omit `smallerQuestions`. Send `save` with the preview's `previewFingerprint`. The command is `drive-research-gather`.
- **Catalogs.** OpenAlex `called` is true. When `CONSENSUS_API_KEY` is already set and `ESSAY_WRITER_CONSENSUS` is not `0`, Consensus `called` is true or the card records a refusal. When `ESSAY_WRITER_UNPAYWALL_EMAIL` is unset, Unpaywall stays off.
- **Count.** Read `search-results.json`. Count distinct hits that have a title, an author, and a year. The card's `gather.floor` is 16, `gather.words` is 2000, and `gather.floor_from` is `word_rate`.
- **Citation list.** When `gather.blocked` is not true and `essay_search` saved an abstract or a PDF, call `essay_research_full` with the locators whose text uses a word from the question, `origin` `upload`, and each clarify field `{"leave_open": true}`. Call `step` `preview`, then `save` with `previewFingerprint`. The list file is `Essay-writer/MOD1004AA/versions/1/sources.json`.
- **Floor.** If the distinct count is under 16 and `gather.further_page` is true, `sources.json` is not written and the sequence Word file `<sequence-id>.docx` is absent. `download-list.docx` is the gather's leftover list, not that draft. A written citation list or essay draft in that state fails the run. When the catalogs are exhausted (`further_page` false) under the floor, the gather is not blocked and the citation list may still be written.
- **Proof.** `research-gather.json` in `/tmp/essay-verify-evidence/` names the distinct count, the floor, the catalog flags, and the citation-list result.

## Gotchas

- OpenAlex asks for five works per page and follows `next_cursor` until the floor is met or the page is short. A run under the floor with a cursor still available is not finished.
- Consensus turns to a later page only when `ESSAY_WRITER_CONSENSUS_PAID` is `1`. A free or unset plan keeps the first page and says this plan does not return another page.
- Unpaywall is not a question search. It runs per DOI only when an email is already stored. A missing email is `called` false, not an empty paper list.
- Save does not call OpenAlex, Consensus, or Unpaywall again. Count the stored card.
- A hit missing an author or a year is not a distinct work. Do not fill the missing field in.
- `essay_research_full` may refuse a file that is not tied to the assignment ask. Record that refusal. Do not invent a source to replace it.
- There is no floor switch. A run without a confirmed question asks for the question and does not search. A run with a confirmed question on the brief searches that question.
- Optional neural reranking supports `TYPESAFE_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, and Google Cloud ADC; `scripts/verify-essay-writer` does not forward `TYPESAFE_API_KEY`, so local ranking remains active when running the helper.
