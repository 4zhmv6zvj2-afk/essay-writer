# Refusals

A student is stopped only when continuing would be wrong, misleading, or lose saved state.
A recoverable defect is a fallback. The same code is the incident record.
Internal detail stays in the operator log.
The where column is a file name. The test owns the codes.

| code | student copy | disposition | next step | where |
| --- | --- | --- | --- | --- |
| no-brief | (built at the tool) | refuse | Add the assignment brief, then answer the format or the question. | assignment_gate.py |
| answer | (built at the tool) | refuse | The brief is unchanged. This stage was not saved. | assignment_gate.py |
| named-parts | (built at the tool) | refuse | The reason sentence names the next step. | assignment_gate.py |
| named-parts | (built at the tool) | refuse | The reason sentence names the next step. | validate.py |
| brief-mapping | (built at the tool) | refuse | The reason sentence names the next step. | assignment_gate.py |
| brief-mapping | (built at the tool) | refuse | The reason sentence names the next step. | validate.py |
| title-page | (built at the tool) | refuse | The reason sentence names the next step. | validate.py |
| saved-sources | (built at the tool) | refuse | The reason sentence names the next step. | saved_sources.py |
| saved-sources | That source is not in the saved sources. Nothing was written. | refuse | Add that source to the saved sources, then try this step again. | saved_sources.py |
| saved-sources | That saved-sources entry has no research note to point at. Nothing was written. | refuse | The reason sentence names the next step. | saved_sources.py |
| preview | That step was not shown in a form this chat can save. | refuse | The reason sentence names the next step. | confirm.py |
| preview | This step has not been shown yet. Ask me to show it, then save. | refuse | The reason sentence names the next step. | confirm.py |
| preview | (built at the tool) | refuse | The reason sentence names the next step. | confirm.py |
| preview | The saved files changed after that step was shown. Ask me to show it again. | refuse | The reason sentence names the next step. | confirm.py |
| debug-export | (built at the tool) | refuse | The reason sentence names the next step. | debug_log.py |
| debug-wipe | That request does not clear the run log. | refuse | Ask again with delete the logs, or clear debug log. | debug_log.py |
| debug-export | The export could not be written. | refuse | Ask me to export the log again. | debug_log.py |
| debug-wipe | Say what you want cleared, such as delete the logs or clear debug log. | refuse | The reason sentence names the next step. | debug_log.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | search.py |
| preview | (built at the tool) | refuse | The reason sentence names the next step. | search.py |
| search | Name the search query. An empty query does not invent papers. | refuse | The reason sentence names the next step. | search.py |
| search | (built at the tool) | refuse | The reason sentence names the next step. | search.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | downloads.py |
| annotated-bibliography | Confirm the annotated bibliography before fetching leftovers. | refuse | The reason sentence names the next step. | downloads.py |
| lock-choice | lockChoice must be revise, keep, or relock. | refuse | The reason sentence names the next step. | stage_state.py |
| delete | Choose whether to delete the essay workspace only, copies on your computer only, or both. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| harvard-references | (built at the tool) | refuse | The reason sentence names the next step. | word/reference_gates.py |
| seat | (built at the tool) | refuse | The reason sentence names the next step. | word/reference_gates.py |
| preview | The latest Word file changed after the draft. Fresh preview required. | refuse | Ask me to show this step again, then save. | intake.py |
| intake | (built at the tool) | refuse | The reason sentence names the next step. | intake.py |
| intake | This is a photo, not a Word draft. Name the module and I'll file the words for every sequence. | refuse | The reason sentence names the next step. | intake.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | intake.py |
| intake | Say whether this is a new module or a roll-forward onto a module you already have. | refuse | Choose either a new module or a roll-forward onto an existing module, then try again. | intake.py |
| intake | create is yes or no. | refuse | Send create as yes or no. | intake.py |
| intake | rollForward is yes or no. | refuse | Send rollForward as yes or no. | intake.py |
| intake | Name the module. I roll this forward onto that module's next sequence. | refuse | The reason sentence names the next step. | intake.py |
| intake | That file isn't a Word draft, so I can't roll it forward. Name the module if you want it filed for every sequence. | refuse | The reason sentence names the next step. | intake.py |
| intake | Name the module code for the new essay, such as MOD1008AA. | refuse | The reason sentence names the next step. | intake.py |
| intake | A new essay from Word needs a Word file. Name the module if you want this one filed for every sequence. | refuse | The reason sentence names the next step. | intake.py |
| version | (built at the tool) | refuse | The reason sentence names the next step. | intake.py |
| intake | Show the words from this photo first. Nothing was filed. | refuse | The reason sentence names the next step. | intake.py |
| intake | I couldn't file this photo. It is still waiting, and nothing was saved. | refuse | The reason sentence names the next step. | intake.py |
| version | I couldn't finish the new sequence, so I didn't keep a partial copy. Say if you want me to try again. | refuse | The reason sentence names the next step. | intake.py |
| repo-not-save | The code checkout is not a student save. | refuse | The reason sentence names the next step. | confirm.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | files.py |
| files | action must be list, read, or page_image | refuse | Send action as list, read, or page_image. | files.py |
| files | kind must be upload, brief, or sequence | refuse | Ask for uploaded files, the assignment brief, or sequence files, then try again. | files.py |
| files | sequence read needs a numbered sequence id, such as MOD1011AA-1 | refuse | Send a numbered essay ID such as MOD1011AA-1, then try again. | files.py |
| files | read needs the file name inside this essay | refuse | The reason sentence names the next step. | files.py |
| files | brief read only opens brief.md, brief.txt, or brief.docx | refuse | The reason sentence names the next step. | files.py |
| files | that file is not in this essay | refuse | The reason sentence names the next step. | files.py |
| cross-essay | (built at the tool) | refuse | Name a PDF file from this essay. | files.py |
| invented | Do not invent a student folder path. | refuse | Name a folder you chose. I will not invent one. | files.py |
| snapshot-corrupt | (built at the tool) | refuse | The reason sentence names the next step. | pack_backup.py |
| snapshot-missing | (built at the tool) | refuse | The reason sentence names the next step. | pack_backup.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | pack_backup.py |
| snapshot-missing | Name the snapshot to restore. Nothing was written. | refuse | The reason sentence names the next step. | pack_backup.py |
| delete | Choose where to delete: essay workspace only, copies on your computer only, or both. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | projects.py |
| projects | (built at the tool) | refuse | The reason sentence names the next step. | projects.py |
| projects | view must be continue, roll-forward, archive, delete, or unarchive. | refuse | Send view as continue, roll-forward, archive, delete, or unarchive. | projects.py |
| archive | (built at the tool) | refuse | The reason sentence names the next step. | projects.py |
| unarchive | (built at the tool) | refuse | The reason sentence names the next step. | projects.py |
| delete | Name each Word file or zip on your computer as a path. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | That path is not a file name. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | Name the full path of the Word file or zip, starting from the top of the computer. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | That path is not a named file on this computer. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | That path is a link. Name the Word file or zip itself. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | Name the Word file or zip in its folder. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | That path is not a Word file or a zip. Name a .docx or a .zip on your computer. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | That file is in this essay workspace. It is not a copy on your computer. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | This computer will not remove a folder. Name the Word file or zip. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | I can't see that file on this computer, so it was not removed. Name a Word file or zip this computer can already open. If that copy sits on a Mac folder that is not mounted here, it stays until this computer can see it. | refuse | The reason sentence names the next step. | projects.py |
| delete | A workspace-only delete does not remove files on your computer. Choose local or both to include those Word and zip files. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | Name each Word file or zip on your computer. Nothing is removed until those paths are listed and you say yes to that list. | refuse | The reason sentence names the next step. | projects.py |
| delete | (built at the tool) | refuse | The reason sentence names the next step. | projects.py |
| delete | The confirm did not say the files on your computer will be removed. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| confirm-card | That card does not match this list. Show the list again in this chat. | refuse | The reason sentence names the next step. | projects.py |
| version | (built at the tool) | refuse | The reason sentence names the next step. | projects.py |
| projects | Name the module code for roll-forward. | refuse | Give the module code you want to roll forward, then try again. | projects.py |
| delete | That file changed after the draft, or this computer can no longer see it. Nothing was removed. Show the list again in this chat. | refuse | The reason sentence names the next step. | projects.py |
| delete | Name the sequence id, such as MOD1004AA-2. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | Name a sequence of this module, such as MOD1004AA-2. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | A sequence delete removes that sequence in this essay workspace. Choose the workspace, or both. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | The saved Word and zip copies for this sequence are not on this computer. Name the full path of each file. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| delete | The saved Word and zip copies for this module are not on this computer. Name the full path of each file. Nothing was removed. | refuse | The reason sentence names the next step. | projects.py |
| version | parent must be a sequence id of this module, such as MOD1011AA-5. | refuse | Name a sequence in this module, such as MOD1011AA-5. | projects.py |
| delete | I could not remove every named file. The essay workspace was left in place. | refuse | The reason sentence names the next step. | projects.py |
| stage | (built at the tool) | refuse | The reason sentence names the next step. | projects.py |
| version | I couldn't finish the new sequence, so I didn't keep a partial copy. Say if you want me to try again. | refuse | The reason sentence names the next step. | projects.py |
| preview | (built at the tool) | refuse | Ask me to show this step again, then save. | projects.py |
| delete | Each path must be a Word file or a zip on your computer. Nothing was removed. | refuse | Name a Word file or a zip on this computer. | projects.py |
| misses | (built at the tool) | refuse | The reason sentence names the next step. | research.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | research.py |
| topic | (built at the tool) | refuse | The reason sentence names the next step. | research.py |
| preview | (built at the tool) | refuse | The reason sentence names the next step. | research.py |
| industry | Industry was not sent in a form I can read. It is not evidence. | refuse | Send industry in a form I can read, or leave it off. | research.py |
| exclude | (built at the tool) | refuse | The reason sentence names the next step. | research.py |
| clarify | (built at the tool) | refuse | The reason sentence names the next step. | research.py |
| packs | Reference sets must be a list of local reference set names. Do not invent one. | refuse | Send the local reference set names. | research.py |
| exclude | exclude_section_ids must be the section ids a person chose to leave closed. | refuse | Send the section ids you chose to leave closed. | research.py |
| host_voice | That extra field is not stored evidence. Leave it off this save. | refuse | The reason sentence names the next step. | research.py |
| packs | At most two local reference sets. Do not invent extras. | refuse | Keep at most two local reference sets. | research.py |
| packs | (built at the tool) | refuse | Choose a local reference set that already exists for this essay, then try again. | research.py |
| seat | (built at the tool) | refuse | The reason sentence names the next step. | review.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | review.py |
| review | The independent review stage is 6 (first Word) or 9 (final Word). | refuse | Send stage 6 or stage 9. | review.py |
| review | (built at the tool) | refuse | The reason sentence names the next step. | review.py |
| review | The saved Word file could not be opened. Nothing was recorded. | refuse | The reason sentence names the next step. | review.py |
| review | The finished Word file is saved and was not opened. Nothing was recorded. | refuse | The reason sentence names the next step. | review.py |
| review | References and citations checks the opened Word file. Nothing was recorded. | refuse | Save the Word file with citations first, then run the independent review again. | review.py |
| review | Only a draft that answers the assignment question can pass this check. Nothing was recorded. | refuse | Revise the draft so it directly answers the assignment question, then run the independent review again. | review.py |
| review | The opened Word file has no citations. Nothing was recorded. | refuse | The reason sentence names the next step. | review.py |
| review | The saved draft is not intact. Ask me to show this step again. | refuse | The reason sentence names the next step. | review.py |
| review | The saved draft is not intact. Ask me to show this step again. | refuse | Save an intact first draft first, then ask me to show this review step again. | review.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | revise.py |
| revise | message says what to change. I do not invent the revision. | refuse | The reason sentence names the next step. | revise.py |
| revise | Nothing is confirmed yet. Confirm research, or Word, before revise. | refuse | The reason sentence names the next step. | revise.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | new_version.py |
| papers | Name the paper and whether to keep, drop, or replace it. | refuse | The reason sentence names the next step. | new_version.py |
| papers | choice must be keep, drop, or replace. | refuse | Send keep, drop, or replace. | new_version.py |
| papers | This sequence has no saved papers to keep, drop, or replace. | refuse | Gather or upload sources first, or continue without choosing papers to keep, drop, or replace. | new_version.py |
| papers | That paper is not on this sequence. | refuse | Choose a paper that is on this sequence. | new_version.py |
| version | Send a starting step from 1 to 10, including annotated-bibliography and critical-review. | refuse | Choose Step 1 or an available step from this version. | new_version.py |
| setup | The file-work program stays where it is already installed. This step does not install it, and it does not install it on the Mac. Set up again without asking me to install it. | refuse | The reason sentence names the next step. | setup.py |
| setup | Save both folders on the cloud computer, or both on this computer. A split between the two is refused. | refuse | The reason sentence names the next step. | setup.py |
| setup | The Unpaywall email is not usable. Skip it, or give an email address. The value is not repeated here. | refuse | The reason sentence names the next step. | setup.py |
| setup | (built at the tool) | refuse | The reason sentence names the next step. | setup.py |
| setup | Say whether the Consensus plan is Free or Pro before the key is saved. Teams, Deep, and Enterprise use the same paid flag as Pro. Nothing was written. | refuse | The reason sentence names the next step. | setup.py |
| setup | Skip is not saved until the warning is confirmed. Nothing was written. | refuse | The reason sentence names the next step. | setup.py |
| setup | This computer has no cloud workspace. Name both app_path and kb1_path to save on this computer. Documents is not used, and it is not labelled as the cloud computer. | refuse | The reason sentence names the next step. | setup.py |
| setup | Give both app_path and kb1_path, or omit both to use the cloud computer. | refuse | The reason sentence names the next step. | setup.py |
| repo-not-save | The code checkout is not a student save. | refuse | The reason sentence names the next step. | setup.py |
| setup | Could not create the folders. Allow file access, then try setup again. | refuse | Allow file access, then try setup again. | setup.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | copy.py |
| draft | The draft was not sent in a form I can read. | refuse | Send the draft again. | copy.py |
| copy | That id has characters the saved copy will not store. | refuse | Use an id this saved copy can store. | copy.py |
| copy | The topic does not match the draft title. Confirm one title, not two. | refuse | The reason sentence names the next step. | copy.py |
| copy | A saved copy is kept only after Word confirm for that same draft. | refuse | The reason sentence names the next step. | copy.py |
| preview | The draft or its gathered files changed after Word. Validate and write Word again before the saved copy. | refuse | The reason sentence names the next step. | copy.py |
| copy | That id is not a saved-copy id. | refuse | Choose an id from this saved copy. | copy.py |
| copy | No saved copy for this essay. | refuse | Save a copy of a confirmed Word draft first, then ask to open it. | copy.py |
| cross-essay | That saved copy is not this essay. | refuse | Choose a draft saved for this essay. | copy.py |
| engagement | (built at the tool) | refuse | The reason sentence names the next step. | review.py |
| assignment-gate | (built at the tool) | refuse | The reason sentence names the next step. | review.py |
| confirm-card | A typed reply does not save this step. Pick the card in the draft reply. | refuse | The reason sentence names the next step. | specialists/grok_bot.py |
| basics-pass | (built at the tool) | refuse | The reason sentence names the next step. | brief/basics_opening.py |
| assignment-gate | (built at the tool) | refuse | The reason sentence names the next step. | brief/basics_opening.py |
| confirm-card | Not yet leaves this step unsaved. | refuse | The reason sentence names the next step. | specialists/grok_bot.py |
| word-band | (built at the tool) | refuse | The reason sentence names the next step. | word/draft_record.py |
| citation-cap | (built at the tool) | refuse | The reason sentence names the next step. | word/draft_record.py |
| assignment-gate | (built at the tool) | refuse | The reason sentence names the next step. | brief/assignment_gate.py |
| draft | (built at the tool) | refuse | The reason sentence names the next step. | word/draft_record.py |
| guidance-only | (built at the tool) | refuse | The reason sentence names the next step. | stage_run.py |
| stage | Write what changed, or that the plan still holds, and which gathered source shows it. | refuse | The reason sentence names the next step. | stage_run.py |
| stage | (built at the tool) | refuse | The reason sentence names the next step. | stage_run.py |
| master | (built at the tool) | refuse | The reason sentence names the next step. | stage_run.py |
| eqr | (built at the tool) | refuse | The reason sentence names the next step. | stage_run.py |
| draft | (built at the tool) | refuse | The reason sentence names the next step. | stage_run.py |
| word-band | This first draft is not inside the brief's word band. Change the draft so it fits the brief, then save again. | refuse | The reason sentence names the next step. | stage_run.py |
| pointer | (built at the tool) | refuse | The reason sentence names the next step. | stage_run.py |
| stage | (built at the tool) | refuse | The reason sentence names the next step. | stage_run.py |
| stage | The last stage is already saved. Ask me to show the finished step. This tool does not submit. | refuse | Ask me to show the finished step, or start a new sequence. | stage_run.py |
| stage | Save the plan note first. The first draft waits until that save. | refuse | The reason sentence names the next step. | stage_run.py |
| stage | Save the plan again before the first draft. The earlier kept decision changed. | refuse | The reason sentence names the next step. | stage_run.py |
| word | (built at the tool) | refuse | The reason sentence names the next step. | stage_run.py |
| misses | (built at the tool) | refuse | The reason sentence names the next step. | stage_run.py |
| lock-choice | The inherited lock is empty. Revise instead. | refuse | The reason sentence names the next step. | stage_run.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | stage_run.py |
| stage | Send a stage from 1 to 10, including annotated-bibliography and critical-review. | refuse | The reason sentence names the next step. | stage_run.py |
| confirm-card | This step moves on when the draft is stored. There is no save-card between this step and the next. | refuse | The reason sentence names the next step. | stage_run.py |
| stage | (built at the tool) | refuse | The reason sentence names the next step. | stage_run.py |
| turn | (built at the tool) | refuse | The reason sentence names the next step. | stage_run.py |
| stage | Send the look as plain text. | refuse | The reason sentence names the next step. | stage_run.py |
| state | (built at the tool) | refuse | The reason sentence names the next step. | state.py |
| stage | (built at the tool) | refuse | The reason sentence names the next step. | state.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | validate.py |
| draft | The draft was not sent in a form I can read. | refuse | Send the draft again. | validate.py |
| preview | (built at the tool) | refuse | The reason sentence names the next step. | validate.py |
| footer | (built at the tool) | refuse | The reason sentence names the next step. | word.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | word.py |
| draft | The draft was not sent in a form I can read. | refuse | Send the draft again. | word.py |
| word-only | Word .docx is the only output. PDF is refused. | refuse | Send a Word .docx file. | word.py |
| stage | Word stage is 6 for the first Word file or 7 after the questions and edits. | refuse | Send stage 6 or stage 7. | word.py |
| validate | This draft did not pass validation. Word was not written. | refuse | Fix the draft, then ask me to write the Word file again. | word.py |
| validate | Validate this draft, show it, then save, before Word save. A changed draft needs both steps again. | refuse | The reason sentence names the next step. | word.py |
| preview | Gathered files changed after validation. Fresh validate preview required. | refuse | Ask me to validate again, then save. | word.py |
| stage | Ask, then edit from the answers, before this Word save. | refuse | The reason sentence names the next step. | word.py |
| footer | The page number is missing. An empty footer is refused. | refuse | Add the page number, then save the Word file again. | word.py |
| eqr | (built at the tool) | refuse | The reason sentence names the next step. | word.py |
| render-word | (built at the tool) | refuse | The reason sentence names the next step. | word.py |
| empty-references | The References section has no entries. Add reference lines before this step can close. | refuse | The reason sentence names the next step. | word/reference_gates.py |
| references-cites | (built at the tool) | refuse | The reason sentence names the next step. | word/reference_gates.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | sequence_handoff.py |
| handoff | (built at the tool) | refuse | The reason sentence names the next step. | sequence_handoff.py |
| voice-profile | (built at the tool) | refuse | The reason sentence names the next step. | voice_profile.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | writing_sheet.py |
| writing-sheet | (built at the tool) | refuse | The reason sentence names the next step. | writing_sheet.py |
| writing-sheet | No student prose was found in the writing sheet yet. | refuse | Write or dictate your draft under at least one section heading in writing-sheet.docx, save it, and try importing again. | writing_sheet.py |
| smaller-questions | A missing or refused smaller-question list leaves the confirmed question. | fallback | The gather continues with the confirmed question. | tests/test_source_floor.py |
| word-title-spare | A refused Word title becomes the spare title Essay. | fallback | The Word file still uses the spare title. | tests/test_model_contract.py |
| pdf-gap-unwritten | A gap note that cannot be saved stays in memory for this read. | fallback | The paper is still opened. The gap file is unchanged. | tests/test_refusals.py |
| pointer-damaged | A stage progress record that is not JSON is not rewritten. | fallback | Ask me to show this step again before saving. | tests/test_refusals.py |
| crash-recovered | A load found a stage-commit temp. The temp stays. A valid save log beside it is still replayed. | fallback | The load continues and the temp is not removed. | stage_state.py |
| encourage-unwritten | A follow-up question note that cannot be saved is not stored. | fallback | The plan or the answer is unchanged on disk. Ask again. | tests/test_refusals.py |
| state-damaged | The state file is damaged. | refuse | Ask me to show this step again. The file is not replaced. | state.py |
| state-field-filled | A missing state field is filled in memory. | fallback | The file is unchanged until the next save. | state.py |
| state-unknown-field | An unknown state field is kept. | fallback | The file is unchanged until the next save. | state.py |
| pointer-field-filled | A missing progress record field is filled in memory. | fallback | The file is unchanged until the next save. | stage_state.py |
| pointer-unknown-field | An unknown progress record field is kept. | fallback | The file is unchanged until the next save. | stage_state.py |
| pointer-unknown-current | A current value that is not a stage becomes stage 1 in memory. | fallback | The file is unchanged until the next save. | stage_state.py |
| pointer-field-dropped | A saved or files value of the wrong shape is left out of the loaded progress record. | fallback | The file is unchanged until the next save. | stage_state.py |
| read-retry | A read is tried again after a timeout, a DNS failure, a 429, or a 5xx. | retry | The next try uses the same address. | safe_url.py |
| read-fallback | A read stopped after its tries. | fallback | Try this look-up again. | safe_url.py |
| read-dns | The host did not resolve. | fallback | Check the address and try again. | safe_url.py |
| read-redirect | The address redirected too many times. | fallback | Use a direct link. | safe_url.py |
| read-too-large | The file is larger than the cap. | fallback | Use a smaller file. | safe_url.py |
| read-bad-json | The look-up did not return JSON. | fallback | Try this look-up again. | search.py |
| page-cursor-repeat | This page repeated a cursor. | fallback | The gather stops on this page. Try the look-up again. | search.py |
