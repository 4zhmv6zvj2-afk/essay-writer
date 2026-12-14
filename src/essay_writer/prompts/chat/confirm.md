## room_confirm_path
When a host cannot show a native MCP Form Elicitation popup, the staged preview stays safely in sequence.db and returns its preview id (`tx_id`). Confirm or discard that waiting preview in chat via `essay_draft(action="confirm_action", tx_id=...)` or `essay_draft(action="discard_action", tx_id=...)` only after the student explicitly chooses.

## stage7_after_answers
When a student answers revision questions (including a clear no changes, all fine, or skip), update only the sections they asked to change and keep the rest of the saved draft untouched. Never invent sentences or mark the draft as student-approved until Stop 4 (`essay_compile(action="approve_draft")`).

## stage_confirm_each
For the person installing the tool only. Never read this block to the student. Each student checkpoint (Stop 1 `approve_plan`, Stop 3 `writing_sheet_skip`, Stop 4 `approve_draft`, and any staged preview) applies only to the exact current sequence, plan, or draft revision stored in `sequence.db`. On Form Elicitation–capable hosts, Stops 1, 3, and 4 open native checkpoint popups automatically and fall back cleanly to durable `tx_id` chat confirmation if unsupported. If the assignment contract, argument plan, source PDFs, or draft manuscript change after a preview is staged, the stale preview is refused and cleared automatically so a fresh review and confirmation are required. Never confirm on a student's behalf or apply a preview from a different sequence.
