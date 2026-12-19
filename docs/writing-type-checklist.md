# Writing-type checklist

A new writing type does not ride the essay or report contract. Brief parsing and writing-type mapping live in `src/essay_writer/brief/brief_contract.py` (producing the brief-to-record dict), while live workflow state persists as the `AssignmentContract` dataclass (`src/essay_writer/domain/ir.py`) inside `sequence.db`. Phase 1 (`essay_intake`), Phase 2 (`essay_research`), Phase 3 (`essay_draft`), and Phase 5 compilation (`essay_compile` / `word/render.py`) read that persisted `AssignmentContract`.

## Required mapping

Register a brief-to-record mapping before the type can be saved. The mapping fills:

- named parts, in brief order, or a count with the note that the brief did not name them
- title-page fields, including whether a registration number or a name is required
- the findings-opening label: `how_to_score_high`, `mark_scheme`, or `none`
- the lock the save enforces

A type with no mapping fails closed. The workflow instructions and gate checks say so. The save and Word compiler do not fall through to an essay thesis or a report purpose and scope.

Essay stays a thesis. Report stays purpose and scope. Neither stores a diary part list.

## Named parts

For reflective diaries (`src/essay_writer/brief/diary.py`, `named_entries`), the reader accepts a colon sentence (`One entry for each ...:`), or a heading followed by `-`, `*`, `•`, or `1.` / `1)` items (with a short tail on the heading, such as `Workshop topics`). It skips blank lines while another list item follows within the next two lines and skips indented continuation/description lines (`continue`) rather than adding continuation text to `named_entries`, stopping once the list ends or a new heading/block begins. For reports (`src/essay_writer/brief/brief_contract.py`, `report_section_names`), the reader captures `named_entries` from `-`, `*`, or `1.` / `1)` items under a sections heading and stops at the first blank line after items start. Neither reader hardcodes a type name, a module code, or a real title. `Entry 1` is refused when the brief named the parts.

## Findings opening

The label lives on the brief-to-record mapping. Diary with a mark table uses `how_to_score_high`. Essay and report with a scheme use `mark_scheme`.

## Title page

The fields are the ones the brief lists. Word compilation refuses while a required registration number or name is empty, and the refusal names the field. The number printed is the one the student supplied, stored once on the sequence contract and reused on every Word compile. It is not invented and it is not copied from a sample. A name is printed only when the brief asks. Essay and report still refuse a student number unless that brief asks. Compiled Word deliverables use one cover and one footer through `essay_writer.word.render`. The page number sits where the assignment record says, including the lower right when the brief says so.
