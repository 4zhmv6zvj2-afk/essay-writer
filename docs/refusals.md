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
| brief-mapping | (built at the tool) | refuse | The reason sentence names the next step. | assignment_gate.py |
| assignment-gate | (built at the tool) | refuse | The reason sentence names the next step. | brief/assignment_gate.py |
| basics-pass | (built at the tool) | refuse | The reason sentence names the next step. | brief/basics_opening.py |
| assignment-gate | (built at the tool) | refuse | The reason sentence names the next step. | brief/basics_opening.py |
| saved-sources | (built at the tool) | refuse | The reason sentence names the next step. | saved_sources.py |
| saved-sources | That source is not in the saved sources. Nothing was written. | refuse | Add that source to the saved sources, then try this step again. | saved_sources.py |
| saved-sources | That saved-sources entry has no research note to point at. Nothing was written. | refuse | The reason sentence names the next step. | saved_sources.py |
| preview | That step was not shown in a form this chat can save. | refuse | The reason sentence names the next step. | confirm.py |
| preview | This step has not been shown yet. Ask me to show it, then save. | refuse | The reason sentence names the next step. | confirm.py |
| preview | (built at the tool) | refuse | The reason sentence names the next step. | confirm.py |
| preview | The saved files changed after that step was shown. Ask me to show it again. | refuse | The reason sentence names the next step. | confirm.py |
| repo-not-save | The code checkout is not a student save. | refuse | The reason sentence names the next step. | confirm.py |
| debug-export | (built at the tool) | refuse | The reason sentence names the next step. | debug_log.py |
| debug-export | The export could not be written. | refuse | Ask me to export the log again. | debug_log.py |
| debug-wipe | That request does not clear the run log. | refuse | Ask again with delete the logs, or clear debug log. | debug_log.py |
| debug-wipe | Say what you want cleared, such as delete the logs or clear debug log. | refuse | The reason sentence names the next step. | debug_log.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | search.py |
| preview | (built at the tool) | refuse | The reason sentence names the next step. | search.py |
| search | Name the search query. An empty query does not invent papers. | refuse | The reason sentence names the next step. | search.py |
| search | (built at the tool) | refuse | The reason sentence names the next step. | search.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | downloads.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | files.py |
| files | action must be list, read, or page_image | refuse | Send action as list, read, or page_image. | files.py |
| files | kind must be upload, brief, or sequence | refuse | Ask for uploaded files, the assignment brief, or sequence files, then try again. | files.py |
| files | sequence read needs a numbered sequence id, such as MOD1011AA-1 | refuse | Send a numbered essay ID such as MOD1011AA-1, then try again. | files.py |
| files | read needs the file name inside this essay | refuse | The reason sentence names the next step. | files.py |
| files | brief read only opens brief.md, brief.txt, brief.docx, or brief.pdf | refuse | The reason sentence names the next step. | files.py |
| files | that file is not in this essay | refuse | The reason sentence names the next step. | files.py |
| cross-essay | (built at the tool) | refuse | Name a PDF file from this essay. | files.py |
| invented | Do not invent a student folder path. | refuse | Name a folder you chose. I will not invent one. | files.py |
| snapshot-corrupt | (built at the tool) | refuse | The reason sentence names the next step. | pack_backup.py |
| snapshot-missing | (built at the tool) | refuse | The reason sentence names the next step. | pack_backup.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | pack_backup.py |
| snapshot-missing | Name the snapshot to restore. Nothing was written. | refuse | The reason sentence names the next step. | pack_backup.py |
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
| confirm-card | A typed reply does not save this step. Pick the card in the draft reply. | refuse | The reason sentence names the next step. | specialists/grok_bot.py |
| confirm-card | Not yet leaves this step unsaved. | refuse | The reason sentence names the next step. | specialists/grok_bot.py |
| state | (built at the tool) | refuse | The reason sentence names the next step. | state.py |
| stage | (built at the tool) | refuse | The reason sentence names the next step. | state.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | sequence_handoff.py |
| handoff | (built at the tool) | refuse | The reason sentence names the next step. | sequence_handoff.py |
| voice-profile | (built at the tool) | refuse | The reason sentence names the next step. | voice_profile.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | writing_sheet.py |
| writing-sheet | (built at the tool) | refuse | The reason sentence names the next step. | writing_sheet.py |
| writing-sheet | No student prose was found in the writing sheet yet. | refuse | Write or dictate your draft under at least one section heading in writing-sheet.docx, save it, and try importing again. | writing_sheet.py |
| smaller-questions | A missing or refused smaller-question list leaves the confirmed question. | fallback | The gather continues with the confirmed question. | search.py |
| word-title-spare | A refused Word title becomes the spare title Essay. | fallback | The Word file still uses the spare title. | docx_primitives.py |
| pdf-gap-unwritten | A gap note that cannot be saved stays in memory for this read. | fallback | The paper is still opened. The gap file is unchanged. | cite_open.py |
| state-damaged | The state file is damaged. | refuse | Ask me to show this step again. The file is not replaced. | state.py |
| state-field-filled | A missing state field is filled in memory. | fallback | The file is unchanged until the next save. | state.py |
| state-unknown-field | An unknown state field is kept. | fallback | The file is unchanged until the next save. | state.py |
| read-retry | A read is tried again after a timeout, a DNS failure, a 429, or a 5xx. | retry | The next try uses the same address. | safe_url.py |
| read-fallback | A read stopped after its tries. | fallback | Try this look-up again. | safe_url.py |
| read-dns | The host did not resolve. | fallback | Check the address and try again. | safe_url.py |
| read-redirect | The address redirected too many times. | fallback | Use a direct link. | safe_url.py |
| read-too-large | The file is larger than the cap. | fallback | Use a smaller file. | safe_url.py |
| read-bad-json | The look-up did not return JSON. | fallback | Try this look-up again. | search.py |
| page-cursor-repeat | This page repeated a cursor. | fallback | The gather stops on this page. Try the look-up again. | search.py |
| version-archived-readonly | (built at the tool) | refuse | Upload your edited Word file or start a new version to make changes. | mcp/common.py |
| invalid-roll-forward-stage | (built at the tool) | refuse | Choose Stage 4 (Verify and revise), or pick Stage 1 (brief), Stage 2 (sources and plan), or Stage 3 (drafting). | mcp/common.py |
| rubric-numeric-score-forbidden | (built at the tool) | refuse | Rewrite the examiner feedback in plain qualitative language tied to the rubric criteria without marks out of 100 or predicted grades, then record the verdict again. | mcp/common.py |
| evidence-source-in-use | (built at the tool) | refuse | Remove or replace citations to that source in your argument plan or saved draft first, then try removing the source again. | mcp/tool_research.py |
| review-stale-draft | (built at the tool) | refuse | Inspect the latest saved draft again, then record the review outcome. | mcp/tool_review.py |
