# Glossary

The code and prompts use a small private vocabulary. It is consistent but not
obvious from the outside. This page maps it to plain terms; the module names
are unchanged.

| Word | Plain meaning | Where it lives |
| --- | --- | --- |
| **door** | One MCP tool. "Calling a door" means calling a tool. | `src/essay_writer/doors.py`, `src/essay_writer/prompts/front_office/tools.json` |
| **seat** | The prompt subset a specialist stage is allowed to read. The write seat reads Harvard referencing and a pointer to the writing helpers; the reviewer seat reads neither. | `src/essay_writer/seats.py`, `src/essay_writer/prompts/seats/` |
| **spine** | The ordered stage definitions, and the one rule that stage 5 stores on its draft and starts stage 6 without a confirm card. | `src/essay_writer/spine.py` |
| **shelf** | The local per-essay store for confirmed research packs (`essay.shelf.get` / `essay.shelf.put`). Both directions are draft-then-confirm. | `src/essay_writer/shelf.py` |
| **dig** | The research card: an OpenAlex lookup (no key), an optional Consensus lookup, and an Unpaywall lookup for free copies. Draft shows the card; confirm writes `dig-card.json` / `dig-card.md`. | `src/essay_writer/dig.py` |
| **citation list** | The stored sources for one essay, written when stage 4b finishes. Each entry keeps the author, year, title, DOI, the short in-text citation, the Harvard line, a short id, and structured authors. | `src/essay_writer/citation_list.py` |
| **source id** | The stable name of one stored work. It stays the same when the list is rebuilt. A short in-text form is not an id. | `src/essay_writer/source_ids.py` |
| **short id** | The `S1`, `S2`, … label stored on a citation-list entry when that source is saved. It stays on that entry. A removed id is not given to another source. | `src/essay_writer/sources.py` |
| **source floor** | How many official works a gather must reach. A count on the assignment is the floor. When the assignment is silent, the floor is eight works for each 1,000 words, rounded up. | `src/essay_writer/source_floor.py` |
| **essay cites** | How many distinct relevant works the essay cites. The citation list may be longer. The cap is 12 works per 1,000 words, or the stated count when that count is higher. | `src/essay_writer/essay_cites.py` |
| **download shortlist** | The works chosen for download after research. Works that do not fit the confirmed question are dropped. From what remains, the works that fit the saved plan are the download set. A missing question or a missing plan leaves that set empty. | `src/essay_writer/download_shortlist.py` |
| **stage next** | The writer of the next sentence on an `essay.stage` reply. | `src/essay_writer/stage_next.py` |
| **canon** | Canonical JSON (sorted keys, no whitespace) plus SHA-256. It makes a Confirm identity: same arguments, same digest. | `src/essay_writer/canon.py` |
| **confirm / card** | The two-phase write protocol. A write call with `confirmPhase: "draft"` returns a card; the same call with `confirmPhase: "confirm"` writes, and only if the canonical digest and the on-disk file fingerprint still match. The full gate is in [Confirm](workflow.md#confirm). | `src/essay_writer/confirm.py` |
| **pack** | A validated research pack. A pack's ending is **noted** when it stands on gathered evidence, and **open** when it does not. The door never turns open into noted. | `src/essay_writer/research_packs.py`, `docs/workflow.md` |
| **mid-office** | The child process that serves the MCP tools over stdio. The "mid-office shell" is whichever host runs it (Cursor by default, or Grok Build). | `src/essay_writer/mid_spawn.py` |
| **Grok Build** | An alternative agent host to Cursor, selected by the operator. | `FIRST-RUN.txt` |
| **front office** | The chat-facing operator instructions, as opposed to file work. | `src/essay_writer/prompts/front_office/` |
| **stage track** | The stage runner. | `src/essay_writer/stage_run.py` |
| **stage context** | The typed values between the tool signature and the reply writers: `StageArgs` is the public `essay.stage` tool call; `StageContext` is one resolved stage call. | `src/essay_writer/stage_context.py` |
| **confirm state** | The resolved fields a confirm returns before the body is built (phase, text, pointer, and the draft fields). A refusal stays a plain dict. | `src/essay_writer/stage_context.py` |
| **stage_state** | The pointer, the commit journal, and the stage lock. | `src/essay_writer/stage_state.py` |
| **stage_note** | The tracking-note renderer and the reader for the working or final look. | `src/essay_writer/stage_note.py` |
| **stage 1–10** | The workflow steps: assignment, thesis or purpose, plan, 4a annotated bibliography, 4b critical review, first draft, re-read and make changes, feedback, edit, references, final Word. | `src/essay_writer/stage_run.py` |
| **AC1, AC2** | Stable local labels for acceptance criteria in test names and docstrings. They are not tracker ids. See `docs/testing.md`. | `tests/test_*.py` |
| **operator** | The person (or agent) setting the tool up on the computer, as opposed to the student writing the essay. | `FIRST-RUN.txt` |

If a term is missing here, treat the module docstring as the definition and
open an issue so this table can be extended.

## Student-facing terms

The table above is for people reading the code. This section is the same words
in plain English, for someone writing the essay. The chat is meant to use these
plain words. It does not change what the tools do.

| Word | In plain English |
| --- | --- |
| **Basics pass** | The short opening before a save: what the mark scheme scores, the format the brief names, and the assignment question in your words. Later points stay short. It is not the whole checklist, and it is not the annotated bibliography by itself. |
| **final look** | A stage needs one sentence of your own. A draft that is only the checklist or guidance is refused. Confirm saves your sentence in the tracking note. |
| **lock** | The decision later stages keep. On an essay it is the thesis. On a report it is purpose and scope. On a reflective diary it is the entries. A small edit is allowed. A break is not a small edit: that earlier stage is confirmed again. |
| **central theme** | On a report, the one-sentence answer the plan holds. A report has no thesis. |
| **Confirm** | The save for the stage you just reviewed. One Confirm saves that stage only. If the card cannot be used, typing yes, ok, or Confirm saves that same waiting stage. The full gate is in [Confirm](workflow.md#confirm). |
| **card** | The message that shows what will be saved and waits for Confirm. The chat shows the card the tool returned for this stage. It does not invent the next stage's card. |
| **pack** | The checked set of sources and sections for this essay. Its ending is **noted** when it stands on the gathered evidence, and **open** when it does not. The tool does not turn open into noted. |
| **shelf** | A saved copy of that pack, kept with this essay after you confirm it. |
| **dig** | The research look-up. It shows papers on a card before anything is saved. The chat is meant to talk about the papers, not this name. |
| **front office** | The chat you talk to. |
| **mid-office** | The file work on the computer. Cursor does that work unless setup chose Grok Build. The chat is meant to talk about the work, not this name. |
| **EQR** | The independent review of the draft. The chat is meant to say independent review. |
| **MCP** | The local connection the chat uses to call these tools. You do not set it up inside the essay. |
| **4a and 4b** | The two parts of stage 4: the annotated bibliography, then the critical review. |
| **references confirm** | The stage 9 Word file the independent review reads, before the final Word file. |
| **Counted words** | The number of words in the essay. The cover prints it. A first draft inside the word band also says it in the chat. |
