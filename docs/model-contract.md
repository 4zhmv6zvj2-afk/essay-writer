# Model contract

This page is the inventory of payloads the model supplies and the tools then
read. It records the check that exists on this tree. It does not change a
prompt.

`src/essay_writer/model_contract.py` defines parsers for structured payloads:
three parsers (`parse_confirmed_question`, `parse_smaller_questions`, and
`parse_word_title`, plus `SEARCH_OPERATOR_RE`) are still called by live runtime
code (`brief/assignment_gate.py`, `research/search.py`,
`research/min_sources.py`, and `word/docx_primitives.py`), while
`parse_stage_draft`, `parse_strip_report`, `parse_verdict`, `parse_draft_tie`,
and `parse_findings` are legacy/test-only parsers exercised solely by
`tests/test_model_contract.py`. A bad shape is a `ContractRefusal`. The tool
either returns the sentence in the refusal column or falls back to the
documented safe value. `smallerQuestions` falls back to the confirmed question.
A refused Word title falls back to the spare title `Essay`. On the live 8-tool
vNext surface (`src/essay_writer/mcp/server_vnext.py`: 7 writer tools — 6 essay
workflow tools plus standalone `camp_cite` — and 1 isolated reviewer tool),
`domain/ir.py` dataclasses (`AssignmentContract`, `EvidenceCatalog`,
`ClaimGraph`, `ManuscriptIR`, `ReviewVerdict`), `engine/gates.py`,
`engine/reviewer.py`, and `engine/compiler.py` validate every structured record
persisted into `sequence.db`. Prose quality stays in the prompt.

The refusal column quotes the string the tool returns. A blank cell means the
bad value is dropped or ignored and no refusal is spoken for that payload.
The Mark column applies to the hard rule, not to whether the payload schema
is validated, so a row marked safe unvalidated can still carry a code-enforced
rule.

## Enforcement

P8.4 checked the deterministic correctness and safety rules that the prompts
still state. Each one already has a code check and a test. No rule moved
from a prompt into a new check. Balance, clarity, repetition, and voice stay
in the prompt on purpose.

| Rule | Mark | Check | Test |
| --- | --- | --- | --- |
| The gather keeps at most three smaller questions, drops blanks, duplicates, and search operators, and keeps the confirmed question when the list is missing or refused. | code-enforced | `min_sources.accept_smaller_questions` | `tests/test_source_floor.py` (`test_the_confirmed_question_is_split_once_and_a_caller_query_is_not_searched`) |
| The shell asks once. | intentionally best-effort | prompt and host | `tests/test_source_floor.py` (`test_the_live_ask_uses_the_shell_field`) |
| An in-text citation in the finished file is on the saved sources. | code-enforced | `engine/gates.py` (`run_unified_gates`) & `engine/compiler.py` | `tests/test_vnext_real_pdf_harvard_and_gates.py`, `tests/test_vnext_fsm_and_compiler.py` |
| A review a student opens drops the model-metadata line and a line that is only the structural marker. A quoted model name stays. | code-enforced | `draft_length.student_review_text` | `tests/test_draft_length_and_shared_helpers.py` (`test_draft_length_trim_split_reopen_and_student_review_text`) |
| The source-floor note names the found count, the floor, and the OpenAlex page budget. | code-enforced | `source_floor` note strings | `tests/test_source_floor.py` (`test_the_page_budget_saves_the_cursor_or_says_pages_are_finished`) |
| Balance, clarity, repetition, and voice. | intentionally best-effort | prompt only | none |

## Payloads

| Prompt | Payload | Today's validation | Schema | Validator | Refusal | Test | Mark |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `prompts/vnext/instructions.md` (`essay_intake`, `essay_research`) | Confirmed question. A labelled question read from the brief or mark scheme, or saved into `AssignmentContract` via `essay_intake(action="save_contract")`. | `confirmed_question` uses the labelled read first and ignores a loose cue. `AssignmentContract` requires a non-empty question before `essay_research` or drafting proceeds. | `ConfirmedQuestion`, `AssignmentContract` | `model_contract.parse_confirmed_question`, `assignment_gate.confirmed_question`, `assignment_gate.store_brief_answer`, `domain.ir.AssignmentContract` | `Name the essay question. An empty question is not searched.` Search also refuses an empty query with `Name the search query. An empty query does not invent papers.` | `tests/test_source_floor.py`, `tests/test_cross_platform_core_coverage.py`, `tests/test_properties.py`, `tests/test_vnext_domain_ir_and_stylometry.py` | code-enforced |
| `essay_research(action="search")` (`smallerQuestions`) | `smallerQuestions`: up to three ordinary-language questions the host asked once, passed on search. | `accept_smaller_questions` keeps a non-empty string that is not a duplicate of the confirmed question or of an earlier item, drops search operators (`site:`, `filetype:`, `AND`, `OR`, `NOT`), and stops at three. The confirmed question is appended. A missing or unusable reply leaves only the confirmed question. | `SmallerQuestions` | `model_contract.parse_smaller_questions`, `min_sources.accept_smaller_questions` | Not spoken. A refused or missing list leaves the confirmed question. | `tests/test_source_floor.py` | code-enforced; the one ask is intentionally best-effort |
| `essay_research(action="save_claim_graph" \| "approve_plan")` | Section argument plan (`ClaimGraph`) and Stop 1 student plan approval stored in `sequence.db`. | `ClaimGraph` requires a non-empty thesis/purpose and section claim nodes. Editing either the contract or claim graph invalidates prior `plan_approved_sha256` and refuses stale approval previews (`plan-approval-required`). | `ClaimGraph` | `domain.ir.ClaimGraph`, `domain.ir.lint_claim_graph`, `store.sequence_db.SequenceStore.approve_plan`, `engine.fsm.require_drafting_stops` | `plan-approval-required`: `Review the updated plan and request approval again.` | `tests/test_vnext_student_stops_and_ux.py`, `tests/test_vnext_checkpoint_popups.py` | code-enforced; plan prose intentionally best-effort |
| `essay_draft(action="commit_section" \| "gates")` | Section draft markdown (`body_markdown`, `heading`, `section_id`, optional `visuals`) validated by unified gates and stored in `sequence.db`. | `commit_section` parses `@S#` citation markers, enforces Stop 1 plan approval and Stop 3 Micro Writing Sheet (imported or skipped), and runs unified gates (citations, opened PDFs, word band, cover rules, and always-on stylometry advisories). Drafts stay `draft_awaiting_review` until review seals PASS, then `draft_awaiting_student_approval` until Stop 4. | `ManuscriptIR`, `SectionIR`, legacy `StageDraft` | `domain.ir.ManuscriptIR`, `engine.fsm.commit_section`, `engine.gates.run_unified_gates` (legacy/test-only: `model_contract.parse_stage_draft`) | Gate blockers list each failing check (`gate-blockers`, `plan-approval-required`, `writing-sheet-required`). | `tests/test_vnext_fsm_and_compiler.py`, `tests/test_vnext_real_pdf_harvard_and_gates.py`, `tests/test_vnext_student_stops_and_ux.py` | code-enforced; voice and elegance intentionally best-effort |
| `essay_review(action="inspect" \| "record_verdict")` (isolated `--reviewer` seat) | Independent review verdict (`passed`: bool, `ir_sha256`, `rubric_rows`, `craft_findings`, `revision_tickets`, `claim_support_notes`, `examiner_summary`) sealed to `ir_sha256`. | `essay_review` is mounted only on `--reviewer`; the writer seat refuses it (`reviewer-seat-required`). `inspect_for_review` opens `sequence.db` read-only (`?mode=ro` + `query_only=ON`). `record_verdict` requires `ir_sha256` matching the inspected draft (`review-stale-draft`) and rejects numeric marks out of 100 or predicted grades (`rubric-numeric-score-forbidden`). Any failing required gate blocker or blocker claim contradiction forces `passed=False`, and any subsequent draft edit invalidates the sealed verdict. | `ReviewVerdict`, `ClaimSupportNote` | `domain.ir.ReviewVerdict`, `engine.reviewer.inspect_for_review`, `engine.reviewer.build_review_verdict`, `engine.reviewer.record_review_verdict` (legacy/test-only: `model_contract.parse_verdict`) | `reviewer-seat-required` on writer seat; `review-stale-draft` on missing/mismatched `ir_sha256`; `rubric-numeric-score-forbidden` on numeric marks or predicted grades; `unreviewed-manuscript` on unsealed or edited drafts. | `tests/test_vnext_mcp_surface.py`, `tests/test_vnext_e2e_angry_paths.py`, `tests/test_vnext_stdio_e2e.py`, `tests/test_vnext_claim_support_and_rubric_feedback.py` | code-enforced |
| `essay_compile(action="approve_draft" \| "compile")` | Stop 4 student approval and deterministic Word compilation (`<module>-final.docx`, `-findings.docx`, `-comments.docx`, `-provenance.json`, plus V2+ `-track-changes-v<N-1>-to-v<N>.docx`). | `compile_deliverables` requires a saved manuscript, passing unified gates, a passing `--reviewer` verdict sealed to the exact `ir_sha256`, and explicit Stop 4 `approve_draft` approval bound to that `ir_sha256`. Word title falls back to `Essay` if invalid; required cover fields are never invented (`engine/gates.py` enforces `contract-missing-cover-field` and anonymous-marking blocks). | `CompileResult`, `WordTitle` | `engine.compiler.compile_deliverables`, `word.render.render_word`, `model_contract.parse_word_title`, `brief_contract.finalize_contract_title_page`, `engine.gates.run_unified_gates` | `unreviewed-manuscript`, `gate-blockers`, `student-approval-required`, `word-render-failed`. | `tests/test_vnext_fsm_and_compiler.py`, `tests/test_vnext_student_stops_and_ux.py`, `tests/test_vnext_checkpoint_popups.py` | code-enforced |
| `essay_draft` / `essay_research` (student-facing text hygiene) | Model-metadata scrub and plain-English student replies (`sanitize_student_text`, `student_review_text`). | Strips tracebacks, raw 64-hex SHA-256 digests, `sqlite3.*` errors, internal jargon, and model-metadata marker lines from student-facing text while preserving quoted text. | safe unvalidated | `mcp.server_vnext.sanitize_student_text`, `word.draft_length.student_review_text` | | `tests/test_vnext_mcp_surface.py`, `tests/test_vnext_student_stops_and_ux.py` | code-enforced |
| `essay_research` (source lookup & gap fills) | Official `source_id`, `doi`, `author`, `year`, and `title` on opened sources and saved evidence records. | Free look-ups may fill blank fields on an already gathered source when match rules pass; missing details stay blank and conflicts across stored copies are flagged. Unopened sources are refused by `verify_and_open_evidence`. | `EvidenceCatalog`, `EvidenceRecord` | `research.saved_sources`, `engine.evidence_verify.verify_and_open_evidence` | `The stored details for {label} do not agree across the opened source, the research note, and the citation list.` | `tests/test_vnext_real_pdf_harvard_and_gates.py`, `tests/test_vnext_e2e_angry_paths.py` | code-enforced |
