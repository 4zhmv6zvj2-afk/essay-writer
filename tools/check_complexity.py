"""Enforce downward-only AST complexity, statement-count, and nested-ternary ratchets under ``src/``.

New Python functions and async functions under ``src/`` must stay at or below
``MAX_COMPLEXITY`` (20) cyclomatic complexity and ``MAX_STATEMENTS`` (80)
statements, and new files under ``src/`` must stay at or below
``MAX_NESTED_TERNARIES`` (0) nested ternary expressions. Existing functions and
files above those ceilings are pinned in ``LEGACY_COMPLEX_FUNCTIONS``,
``LEGACY_LONG_FUNCTIONS``, and ``LEGACY_NESTED_TERNARIES`` as strict
downward-only ratchets; stale entries must be lowered or removed in the same
change.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType


def _load_file_sizes() -> ModuleType:
    """Load ``check_file_sizes.py`` from this directory without putting it on sys.path."""
    path = Path(__file__).resolve().parent / "check_file_sizes.py"
    name = "_essay_writer_check_file_sizes_shared"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_file_sizes = _load_file_sizes()

MAX_COMPLEXITY: int = 20
MAX_STATEMENTS: int = 80
MAX_NESTED_TERNARIES: int = 0

LEGACY_COMPLEX_FUNCTIONS: dict[tuple[str, str], int] = {
    ("src/camp_cite/_engine_check_parse.py", "_extract_citations_from_paragraph"): 37,
    ("src/camp_cite/_engine_convert_detect.py", "detect_source_style_and_check_mixing"): 87,
    ("src/camp_cite/_engine_convert_match.py", "match_item_to_references"): 65,
    ("src/camp_cite/_engine_generate.py", "generate"): 23,
    ("src/camp_cite/casing.py", "_is_protected_segment"): 22,
    ("src/camp_cite/casing.py", "to_sentence_case"): 25,
    ("src/camp_cite/casing.py", "to_title_case"): 35,
    ("src/camp_cite/coerce.py", "contributor_from_mapping"): 46,
    ("src/camp_cite/coerce.py", "contributor_to_dict"): 49,
    ("src/camp_cite/coerce.py", "contributors_from_raw"): 24,
    ("src/camp_cite/coerce.py", "mapping_to_source_card"): 59,
    ("src/camp_cite/coerce.py", "parse_partial_date"): 46,
    ("src/camp_cite/coerce.py", "source_card_to_mapping"): 96,
    ("src/camp_cite/docx_io.py", "_apply_span_replacements_to_paragraph"): 50,
    ("src/camp_cite/docx_io.py", "_expand_multiline_reference_paragraph"): 22,
    ("src/camp_cite/docx_io.py", "_extract_paragraph.<locals>._walk"): 30,
    ("src/camp_cite/docx_io.py", "_flatten_third_party_fields_in_paragraph"): 25,
    ("src/camp_cite/docx_io.py", "convert_docx_copy"): 52,
    ("src/camp_cite/docx_io.py", "read_docx"): 29,
    ("src/camp_cite/engine.py", "_check_sources_and_verify"): 21,
    ("src/camp_cite/engine.py", "_render_convert_outputs"): 22,
    ("src/camp_cite/identifiers.py", "_extract_doi_url_path"): 24,
    ("src/camp_cite/identifiers.py", "canonical_doi"): 24,
    ("src/camp_cite/names.py", "_has_multiword_org_cue"): 38,
    ("src/camp_cite/names.py", "author_year_present"): 21,
    ("src/camp_cite/names.py", "is_organisation_name"): 27,
    ("src/camp_cite/names.py", "split_natural_person_parts"): 26,
    ("src/camp_cite/pages.py", "format_locator"): 27,
    ("src/camp_cite/styles/_author_common.py", "extract_initial_tokens"): 27,
    ("src/camp_cite/styles/_cluster_render.py", "render_author_date_cluster"): 51,
    ("src/camp_cite/styles/_field_common.py", "format_locator_common"): 39,
    ("src/camp_cite/styles/_parse_common.py", "_parse_single_parenthetical_segment"): 41,
    ("src/camp_cite/styles/_parse_common.py", "extract_narrative_author_span"): 88,
    ("src/camp_cite/styles/_parse_common.py", "is_plausible_author_phrase"): 23,
    ("src/camp_cite/styles/_parse_common.py", "parse_reference_author_slot"): 29,
    ("src/camp_cite/styles/_parse_common.py", "split_reference_sentences"): 31,
    ("src/camp_cite/styles/apa7/_audit.py", "check_apa_reference_entry"): 26,
    ("src/camp_cite/styles/apa7/_common.py", "format_bib_date"): 28,
    ("src/camp_cite/styles/apa7/_extended.py", "_format_audiovisual_apa"): 38,
    ("src/camp_cite/styles/apa7/_extended.py", "_format_av_creators_apa"): 24,
    ("src/camp_cite/styles/apa7/_format.py", "_append_book_identifier"): 21,
    ("src/camp_cite/styles/apa7/_format.py", "format_reference_styled"): 63,
    ("src/camp_cite/styles/apa7/_parse.py", "_resolve_apa_container_and_type"): 45,
    ("src/camp_cite/styles/base.py", "BaseStylePlugin.check_missing_fields"): 48,
    ("src/camp_cite/styles/harvard_au/_audit.py", "score_unsw_style_detection"): 21,
    ("src/camp_cite/styles/harvard_au/_extended.py", "_format_audiovisual_unsw"): 21,
    ("src/camp_cite/styles/harvard_au/_extended.py", "_format_legislation_unsw"): 24,
    ("src/camp_cite/styles/harvard_au/_extended.py", "_format_software_unsw"): 24,
    ("src/camp_cite/styles/harvard_au/_format.py", "format_reference_styled"): 46,
    ("src/camp_cite/styles/harvard_au/_parse.py", "_parse_unsw_quoted_work"): 37,
    ("src/camp_cite/styles/harvard_au/_parse.py", "_parse_unsw_standalone_body"): 23,
    ("src/camp_cite/styles/harvard_ctr/__init__.py", "HarvardCtrPlugin.render_cluster"): 36,
    ("src/camp_cite/styles/harvard_ctr/__init__.py", "_compute_harvard_disambiguation"): 28,
    ("src/camp_cite/styles/harvard_ctr/_audit.py", "check_ctr_reference_entry"): 35,
    ("src/camp_cite/styles/harvard_ctr/_authors.py", "_normalize_inverted_chunk"): 29,
    ("src/camp_cite/styles/harvard_ctr/_authors.py", "_parse_inverted_sequence"): 23,
    ("src/camp_cite/styles/harvard_ctr/_authors.py", "cite_name"): 33,
    ("src/camp_cite/styles/harvard_ctr/_authors.py", "format_harvard_author"): 55,
    ("src/camp_cite/styles/harvard_ctr/_authors.py", "reference_sort_key"): 34,
    ("src/camp_cite/styles/harvard_ctr/_authors.py", "sort_name"): 22,
    ("src/camp_cite/styles/harvard_ctr/_common.py", "format_day_month_str"): 22,
    ("src/camp_cite/styles/harvard_ctr/_extended.py", "_format_audiovisual_ctr"): 42,
    ("src/camp_cite/styles/harvard_ctr/_extended.py", "_format_case_law_ctr"): 25,
    ("src/camp_cite/styles/harvard_ctr/_extended.py", "_format_conference_paper_ctr"): 25,
    ("src/camp_cite/styles/harvard_ctr/_extended.py", "_format_legislation_ctr"): 33,
    ("src/camp_cite/styles/harvard_ctr/_extended.py", "ctr_in_text_name_and_year"): 30,
    ("src/camp_cite/styles/harvard_ctr/_format.py", "format_reference_styled"): 117,
    ("src/camp_cite/styles/harvard_ctr/_runs.py", "_title_break_end"): 26,
    ("src/camp_cite/styles/harvard_ctr/_runs.py", "runs_for_saved_line"): 44,
    ("src/decision_model/cache.py", "HardenedFileCacheStore._read_doc_unlocked"): 26,
    ("src/decision_model/cache.py", "HardenedFileCacheStore.put_many"): 29,
    ("src/decision_model/cache_fs.py", "read_regular_file_bytes"): 21,
    ("src/decision_model/oauth.py", "GoogleOAuthTokenCache.get_access_token"): 36,
    ("src/decision_model/oauth.py", "read_adc_authorized_user_file"): 23,
    ("src/decision_model/openrouter_limits.py", "call_openrouter_provider"): 48,
    ("src/decision_model/providers.py", "parse_single_answer"): 54,
    ("src/decision_model/providers.py", "post_decision_json"): 21,
    ("src/decision_model/runtime.py", "DecisionRuntime._evaluate_decisions_core"): 52,
    ("src/decision_model/runtime.py", "DecisionRuntime.call_provider_with_model"): 39,
    ("src/decision_model/runtime.py", "DecisionRuntime.emit_diagnostic"): 24,
    ("src/decision_model/runtime.py", "DecisionRuntime.evaluate_check"): 34,
    ("src/decision_model/runtime.py", "DecisionRuntime.resolve_health_state"): 25,
    ("src/decision_model/transport.py", "SafeStdlibTransport.send"): 25,
    ("src/essay_ui/activity_model.py", "_TimelineAssembler.process_provenance"): 26,
    ("src/essay_ui/activity_model.py", "_build_edges_and_roles"): 50,
    ("src/essay_ui/activity_model.py", "_build_requested_changes"): 22,
    ("src/essay_ui/activity_model.py", "_coerce_check_stage"): 44,
    ("src/essay_ui/activity_model.py", "_index_revisions"): 24,
    ("src/essay_ui/evidence_map.py", "_render_entry_card"): 22,
    ("src/essay_ui/sources_model.py", "SourcesViewPayload.from_dict"): 30,
    ("src/essay_ui/sources_model.py", "_collect_draft_usage"): 29,
    ("src/essay_ui/sources_model.py", "build_sources_view"): 70,
    ("src/essay_writer/brief/assignment_gate.py", "_block_after"): 26,
    ("src/essay_writer/brief/assignment_gate.py", "_question_cue"): 21,
    ("src/essay_writer/brief/assignment_gate.py", "read_assignment"): 40,
    ("src/essay_writer/brief/brief_contract.py", "finalize_contract_title_page"): 28,
    ("src/essay_writer/brief/brief_io.py", "marking_table_bounds"): 25,
    ("src/essay_writer/brief/cover_spec.py", "cover_field_rows_from_resolved"): 32,
    ("src/essay_writer/brief/cover_spec.py", "resolve_cover_spec_from_record"): 26,
    ("src/essay_writer/brief/cover_spec.py", "title_page_spec"): 41,
    ("src/essay_writer/brief/diary.py", "named_entries"): 21,
    ("src/essay_writer/brief/diary.py", "section_word_plan"): 39,
    ("src/essay_writer/brief/referencing_detect.py", "_collect_brief_style_scan"): 25,
    ("src/essay_writer/brief/referencing_detect.py", "_scan_sentence_style_events"): 53,
    ("src/essay_writer/brief/referencing_detect.py", "detect_referencing_styles"): 25,
    ("src/essay_writer/brief/weight_tables.py", "_tabular_weight_row"): 36,
    ("src/essay_writer/brief/weight_tables.py", "tabular_weights_block"): 31,
    ("src/essay_writer/citations/camp_cite_adapter.py", "_extract_rendered_author_and_year"): 24,
    ("src/essay_writer/citations/camp_cite_adapter.py", "evidence_record_to_source_card"): 47,
    ("src/essay_writer/citations/camp_cite_adapter.py", "org_acronyms"): 33,
    ("src/essay_writer/citations/camp_cite_adapter.py", "plan_citation_surfaces"): 22,
    ("src/essay_writer/citations/camp_cite_adapter.py", "uncovered_citation_markers"): 24,
    (
        "src/essay_writer/citations/camp_cite_adapter.py",
        "uncovered_citation_markers.<locals>._is_covered",
    ): 24,
    ("src/essay_writer/citations/citation_grounding.py", "apply_opened_citation"): 27,
    ("src/essay_writer/citations/citation_grounding.py", "page_span_printed"): 32,
    ("src/essay_writer/citations/cite_open.py", "open_for_citation"): 26,
    ("src/essay_writer/citations/not_in_sources.py", "_ungathered_reason"): 22,
    ("src/essay_writer/citations/not_in_sources.py", "check_claims"): 28,
    ("src/essay_writer/citations/not_in_sources.py", "gather_source"): 140,
    ("src/essay_writer/citations/pdf_cache.py", "_try_load_cached_pdf_pages"): 28,
    ("src/essay_writer/citations/pdf_extract.py", "_combine_spacing_diacritic"): 24,
    ("src/essay_writer/citations/pdf_folio_extract.py", "_extract_institutional_page_header"): 27,
    ("src/essay_writer/citations/pdf_folio_extract.py", "_extract_multi_page_of"): 28,
    ("src/essay_writer/citations/pdf_folio_extract.py", "edge_folio_tokens"): 41,
    ("src/essay_writer/citations/pdf_folio_extract.py", "strip_repeated_edge_headers_per_page"): 21,
    ("src/essay_writer/citations/pdf_folio_verify.py", "_backfill_unnumbered_opening_page"): 22,
    ("src/essay_writer/citations/pdf_grounding_helpers.py", "extract_two_column_page_text"): 70,
    (
        "src/essay_writer/citations/pdf_grounding_helpers.py",
        "repeated_edge_skeletons_for_pages",
    ): 56,
    ("src/essay_writer/citations/pdf_io.py", "read_regular_pdf"): 31,
    ("src/essay_writer/citations/pdf_metadata.py", "_header_cites"): 23,
    ("src/essay_writer/citations/pdf_metadata.py", "_header_journal_year"): 35,
    ("src/essay_writer/citations/pdf_metadata.py", "_published_date_year"): 27,
    ("src/essay_writer/citations/pdf_slice.py", "_parse_pdf_dict_and_length"): 26,
    ("src/essay_writer/citations/pdf_slice.py", "_skip_pdf_value"): 22,
    ("src/essay_writer/citations/pdf_slice.py", "slice_pdf_page_bytes"): 22,
    ("src/essay_writer/citations/pdf_slice.py", "strip_verified_pdf_stream_bodies"): 21,
    ("src/essay_writer/citations/pdf_visual.py", "_inspect_pdf_pages_visual_objects"): 27,
    ("src/essay_writer/citations/pdf_visual.py", "render_pdf_page_png_bytes"): 21,
    ("src/essay_writer/citations/textutil.py", "_split_sentences"): 24,
    ("src/essay_writer/citations/writer_marker_refs.py", "classify_ref_author"): 24,
    ("src/essay_writer/citations/writer_markers.py", "_author_year_hits"): 88,
    ("src/essay_writer/citations/writer_markers.py", "_check_writer_pack"): 47,
    ("src/essay_writer/citations/writer_markers.py", "parse_markers"): 48,
    ("src/essay_writer/decisions/audit_cache.py", "_sanitize_cache_entry_for_write"): 32,
    ("src/essay_writer/decisions/cache_io.py", "read_bounded_json_dict"): 21,
    ("src/essay_writer/decisions/cache_io.py", "write_disk_cache_many"): 23,
    ("src/essay_writer/decisions/claim_audit_multimodal.py", "build_multimodal_claim_envelope"): 34,
    ("src/essay_writer/decisions/claim_audit_provenance.py", "record_grounding_provenance"): 34,
    ("src/essay_writer/decisions/claim_audit_text_batch.py", "build_text_batch_envelope"): 31,
    ("src/essay_writer/decisions/claim_audit_text_batch.py", "pack_text_microbatches"): 26,
    ("src/essay_writer/decisions/plan_audit.py", "_build_plan_envelope"): 29,
    ("src/essay_writer/decisions/plan_audit.py", "_resolve_plan_verdict_label"): 22,
    ("src/essay_writer/decisions/plan_audit.py", "audit_plan_evidence"): 30,
    ("src/essay_writer/decisions/provenance_store.py", "_sanitize_draft_claim_checks"): 23,
    ("src/essay_writer/decisions/provenance_store.py", "_update_provenance_file"): 26,
    ("src/essay_writer/decisions/provenance_summary.py", "summarize_decision_audit_provenance"): 23,
    ("src/essay_writer/decisions/provenance_summary.py", "summarize_decision_check_details"): 26,
    ("src/essay_writer/decisions/rerank.py", "rerank_search_candidates"): 29,
    ("src/essay_writer/diagnostics/log_io.py", "append_rotating_logs"): 21,
    ("src/essay_writer/diagnostics/operator_event.py", "_door_event"): 54,
    ("src/essay_writer/diagnostics/operator_event.py", "_store"): 45,
    ("src/essay_writer/diagnostics/pack_backup.py", "verify_sequence_backup"): 21,
    ("src/essay_writer/domain/ai_declaration.py", "build_ai_use_declaration"): 33,
    ("src/essay_writer/domain/claim_audit.py", "build_examiner_briefing"): 29,
    ("src/essay_writer/domain/claim_audit.py", "expand_bounded_page_tokens"): 21,
    ("src/essay_writer/domain/claim_audit.py", "extract_source_disagreements"): 22,
    ("src/essay_writer/domain/claim_audit.py", "format_two_line_verification_note"): 24,
    ("src/essay_writer/domain/claim_audit.py", "merge_priority_audit_sentence_ids"): 23,
    ("src/essay_writer/domain/claim_audit.py", "reduce_claim_grounding_answer"): 28,
    ("src/essay_writer/domain/claim_graph_audit.py", "audit_claim_graph_evidence"): 40,
    ("src/essay_writer/domain/consistency.py", "_audit_mixed_hyphenation"): 48,
    ("src/essay_writer/domain/consistency.py", "_audit_mixed_spelling"): 28,
    ("src/essay_writer/domain/consistency.py", "_audit_undefined_acronyms"): 39,
    ("src/essay_writer/domain/consistency.py", "_extract_acronym_definitions"): 28,
    ("src/essay_writer/domain/consistency.py", "_strip_quotes_stateful"): 26,
    ("src/essay_writer/domain/consistency.py", "check_citation_safe_trim"): 31,
    (
        "src/essay_writer/domain/grounding_index.py",
        "SourceGroundingIndex.contains_quote_on_page",
    ): 33,
    ("src/essay_writer/domain/ir.py", "EvidenceRecord.to_dict"): 35,
    ("src/essay_writer/domain/manuscript_citations.py", "missing_printed_pages"): 27,
    ("src/essay_writer/domain/manuscript_codec.py", "_coerce_visual_block"): 27,
    ("src/essay_writer/domain/manuscript_codec.py", "pack_to_manuscript"): 44,
    ("src/essay_writer/domain/manuscript_quotes.py", "_match_normalized_segments"): 25,
    ("src/essay_writer/domain/manuscript_quotes.py", "_match_seam_crossing"): 26,
    ("src/essay_writer/domain/manuscript_quotes.py", "quote_crosses_page_seam"): 37,
    ("src/essay_writer/domain/manuscript_sentences.py", "_is_abbreviation_period"): 26,
    ("src/essay_writer/domain/manuscript_sentences.py", "find_quote_spans"): 23,
    ("src/essay_writer/domain/manuscript_sentences.py", "split_sentences"): 38,
    ("src/essay_writer/domain/numeric_grounding.py", "extract_numeric_facts_v2"): 44,
    ("src/essay_writer/domain/page_map_lookup.py", "lookup_page_map_text"): 30,
    ("src/essay_writer/domain/page_seam.py", "_strip_edge_lines_across_pages"): 67,
    ("src/essay_writer/domain/page_seam.py", "parse_page_of_line"): 23,
    ("src/essay_writer/domain/passage_extract.py", "assess_claim_grounding"): 69,
    ("src/essay_writer/domain/passage_extract.py", "extract_best_passage"): 41,
    ("src/essay_writer/domain/relevance_decisions.py", "apply_decision_verdicts"): 56,
    ("src/essay_writer/domain/relevance_models.py", "normalize_term_str"): 53,
    ("src/essay_writer/domain/relevance_models.py", "prepare_context_profile"): 28,
    ("src/essay_writer/domain/relevance_scoring.py", "evaluate_candidate"): 36,
    ("src/essay_writer/domain/source_identity.py", "_TitleDedupIndex.find"): 22,
    ("src/essay_writer/domain/source_page_extract.py", "extract_full_page_text_raw"): 95,
    ("src/essay_writer/domain/source_page_extract.py", "parse_page_targets"): 21,
    ("src/essay_writer/domain/study_quality.py", "_extract_sample_size"): 26,
    ("src/essay_writer/domain/stylometry.py", "_audit_rlhf_crutches"): 58,
    ("src/essay_writer/domain/stylometry.py", "_audit_uniform_cadence"): 24,
    ("src/essay_writer/domain/stylometry.py", "_register_inflation_metrics"): 29,
    ("src/essay_writer/domain/stylometry.py", "audit_student_voice_preservation"): 63,
    ("src/essay_writer/domain/stylometry.py", "compute_stylometric_profile"): 26,
    ("src/essay_writer/domain/stylometry_cleaning.py", "classify_student_seed"): 27,
    ("src/essay_writer/engine/add_pdf.py", "add_verified_pdf_source"): 48,
    ("src/essay_writer/engine/compiler.py", "_build_word_requirements"): 22,
    ("src/essay_writer/engine/compiler.py", "_collect_manuscript_evidence_usage"): 34,
    ("src/essay_writer/engine/compiler.py", "_render_private_evidence_map_html"): 21,
    ("src/essay_writer/engine/compiler.py", "compile_deliverables"): 25,
    ("src/essay_writer/engine/compiler.py", "generate_version_track_changes"): 24,
    ("src/essay_writer/engine/compiler.py", "resolve_verified_relative_pdf_path"): 29,
    ("src/essay_writer/engine/compiler.py", "verify_ready_for_compile"): 42,
    ("src/essay_writer/engine/evidence_verify.py", "_paper_matches_downloaded"): 21,
    ("src/essay_writer/engine/evidence_verify.py", "build_source_provenance_badge"): 37,
    ("src/essay_writer/engine/evidence_verify.py", "check_downloaded_pdfs"): 39,
    ("src/essay_writer/engine/fsm.py", "HostSliceExecutor.draft_section"): 49,
    ("src/essay_writer/engine/fsm.py", "_build_next_action_summary"): 21,
    ("src/essay_writer/engine/fsm.py", "apply_micro_writing_sheet"): 43,
    ("src/essay_writer/engine/fsm.py", "commit_section"): 26,
    ("src/essay_writer/engine/fsm.py", "next_section_slice"): 80,
    ("src/essay_writer/engine/gate_render_bridge.py", "validate_visual_grid"): 53,
    ("src/essay_writer/engine/gates.py", "_audit_anchor"): 24,
    ("src/essay_writer/engine/gates.py", "_audit_unquoted_exact"): 59,
    ("src/essay_writer/engine/gates.py", "_primary_author_in_source_text"): 21,
    ("src/essay_writer/engine/gates.py", "_run_gate1_citations"): 34,
    ("src/essay_writer/engine/gates.py", "_run_gate2_contract"): 59,
    ("src/essay_writer/engine/research_ops.py", "_resolve_open_source_locator"): 21,
    ("src/essay_writer/engine/research_ops.py", "_resolve_snowball_seeds"): 35,
    ("src/essay_writer/engine/research_ops.py", "_run_semantic_plan_audit_best_effort"): 24,
    ("src/essay_writer/engine/research_ops.py", "build_relevance_context"): 31,
    ("src/essay_writer/engine/research_ops.py", "prune_unused_evidence"): 29,
    ("src/essay_writer/engine/research_ops.py", "run_snowball_for_sequence"): 26,
    ("src/essay_writer/engine/research_ops.py", "save_verified_evidence"): 34,
    ("src/essay_writer/engine/reviewer.py", "build_review_verdict"): 28,
    ("src/essay_writer/engine/reviewer.py", "inspect_for_review"): 34,
    ("src/essay_writer/engine/roll_forward.py", "_validate_stage_tail"): 23,
    ("src/essay_writer/engine/roll_forward.py", "execute_roll_forward_payload"): 38,
    ("src/essay_writer/engine/roll_forward.py", "parse_roll_forward_stage"): 28,
    ("src/essay_writer/engine/roll_forward.py", "prepare_roll_forward_plan"): 21,
    ("src/essay_writer/engine/roll_forward.py", "resolve_roll_forward_parent"): 21,
    ("src/essay_writer/engine/roll_forward.py", "roll_forward_sequence"): 64,
    ("src/essay_writer/engine/ui_access.py", "discover_projects_readonly"): 36,
    ("src/essay_writer/engine/ui_delete_archived.py", "compute_archived_trash_plan"): 30,
    ("src/essay_writer/engine/ui_delete_archived.py", "trash_archived_essay"): 39,
    ("src/essay_writer/engine/ui_draft.py", "_attach_exact_hash_notes"): 30,
    ("src/essay_writer/engine/ui_draft.py", "_format_sentence_citations"): 26,
    ("src/essay_writer/engine/ui_draft.py", "load_draft_state"): 83,
    ("src/essay_writer/engine/ui_draft_free_edit.py", "save_draft_section_free_edit"): 26,
    ("src/essay_writer/engine/ui_draft_markers.py", "reattach_locked_markers"): 28,
    ("src/essay_writer/engine/ui_sources.py", "_build_decision_checks_dict"): 47,
    ("src/essay_writer/engine/ui_sources.py", "_resolve_verified_deliverables"): 28,
    ("src/essay_writer/engine/ui_sources.py", "load_sources_view_state"): 27,
    ("src/essay_writer/engine/ui_writing_sheet.py", "_build_section_sources"): 27,
    ("src/essay_writer/engine/ui_writing_sheet.py", "load_writing_sheet_state"): 34,
    ("src/essay_writer/engine/word_import.py", "import_edited_word_manuscript"): 42,
    ("src/essay_writer/engine/word_import_extract.py", "extract_single_paragraph"): 25,
    ("src/essay_writer/engine/word_import_extract.py", "strip_cover_and_references"): 50,
    ("src/essay_writer/engine/word_import_lookup.py", "author_variants_for_record"): 23,
    ("src/essay_writer/engine/word_import_lookup.py", "given_initial_forms"): 28,
    ("src/essay_writer/engine/word_import_narrative.py", "_match_narrative_primary_author"): 24,
    (
        "src/essay_writer/engine/word_import_narrative.py",
        "_relink_narrative_secondary_citations",
    ): 23,
    ("src/essay_writer/engine/word_import_ooxml.py", "citation_field_visible_edited"): 46,
    ("src/essay_writer/engine/word_import_relink.py", "_is_non_citation_author_label"): 31,
    ("src/essay_writer/engine/word_import_relink.py", "relink_parenthetical_citations"): 46,
    ("src/essay_writer/install/dsh_plugin/cli.py", "_find_cmd_shim_js_entrypoint"): 21,
    ("src/essay_writer/install/first_run.py", "_parse"): 56,
    ("src/essay_writer/install/first_run_install.py", "install_uploaded_copy"): 46,
    ("src/essay_writer/install/mac_handoff.py", "_validate_mac_handoff_dir"): 52,
    ("src/essay_writer/install/mac_handoff.py", "copy_deliverable_to_mac"): 35,
    ("src/essay_writer/install/mac_keys_dialog.py", "set_keys_via_mac_dialog"): 37,
    ("src/essay_writer/install/setup.py", "_prepare_setup_context"): 24,
    ("src/essay_writer/install/setup.py", "_write_setup_tree_and_record"): 36,
    ("src/essay_writer/install/update.py", "_safe_extract"): 35,
    ("src/essay_writer/install/update.py", "_update_lock"): 26,
    ("src/essay_writer/install/update.py", "apply_update"): 47,
    ("src/essay_writer/mcp/archive_guard.py", "find_archived_version"): 27,
    ("src/essay_writer/mcp/common.py", "version_archived_refusal"): 21,
    ("src/essay_writer/mcp/draft_writing_sheet.py", "parse_seed_notes_from_args"): 30,
    ("src/essay_writer/mcp/elicitation.py", "_localized_pending_display"): 29,
    ("src/essay_writer/mcp/intake_upload.py", "upload_file_to_vnext_folder"): 23,
    ("src/essay_writer/mcp/project_discovery.py", "discover_projects"): 31,
    ("src/essay_writer/mcp/server_vnext.py", "_dispatch_writer_tool_inner"): 21,
    ("src/essay_writer/mcp/server_vnext.py", "_load_staged_pending"): 26,
    ("src/essay_writer/mcp/server_vnext.py", "_resolve_mrtr_resumption"): 57,
    ("src/essay_writer/mcp/tool_camp_cite.py", "_action_convert"): 21,
    ("src/essay_writer/mcp/tool_camp_cite.py", "_validate_camp_cite_output_path"): 24,
    ("src/essay_writer/mcp/tool_intake.py", "_action_read_brief"): 21,
    ("src/essay_writer/mcp/tool_intake.py", "_build_contract_from_args"): 46,
    ("src/essay_writer/mcp/tool_project.py", "_action_delete"): 35,
    ("src/essay_writer/mcp/tool_review.py", "_parse_review_rubric_rows"): 33,
    ("src/essay_writer/mcp/tool_review.py", "handle_review"): 22,
    ("src/essay_writer/mcp/tool_system.py", "_action_copy_to_documents"): 26,
    ("src/essay_writer/mcp/tool_system.py", "_action_support_bundle"): 25,
    ("src/essay_writer/mcp/transactions.py", "_resolve_db_pending_tx.<locals>._build_result"): 21,
    ("src/essay_writer/mcp/transactions.py", "execute_confirmed_payload"): 47,
    ("src/essay_writer/research/abstract_backfill.py", "backfill_missing_abstracts"): 51,
    ("src/essay_writer/research/download_state.py", "SavedPdfIndex.for_sequence"): 25,
    ("src/essay_writer/research/download_state.py", "SavedPdfIndex.matches"): 31,
    ("src/essay_writer/research/download_state.py", "load_download_state"): 23,
    ("src/essay_writer/research/downloads.py", "_merge_download_state"): 28,
    ("src/essay_writer/research/downloads.py", "_run_work_loop"): 31,
    ("src/essay_writer/research/downloads.py", "classify_download"): 22,
    ("src/essay_writer/research/downloads.py", "leftover_addresses"): 23,
    ("src/essay_writer/research/downloads.py", "run_downloads"): 32,
    ("src/essay_writer/research/min_sources.py", "_sentence_count"): 31,
    ("src/essay_writer/research/min_sources.py", "decide_gather"): 35,
    ("src/essay_writer/research/min_sources.py", "question_lines"): 22,
    ("src/essay_writer/research/openalex_parse.py", "openalex_abstract_from_index"): 24,
    ("src/essay_writer/research/openalex_parse.py", "record_from_openalex_work"): 26,
    ("src/essay_writer/research/registry_check.py", "is_pinned_registry_url"): 22,
    ("src/essay_writer/research/research.py", "_failed_source_stubs"): 34,
    ("src/essay_writer/research/research.py", "_prepare"): 32,
    ("src/essay_writer/research/research.py", "_run"): 63,
    ("src/essay_writer/research/resolvers.py", "openalex_lookup"): 21,
    ("src/essay_writer/research/safe_url.py", "_GuardedRedirectHandler.http_error_302"): 26,
    ("src/essay_writer/research/safe_url.py", "_GuardedRedirectHandler.redirect_request"): 25,
    ("src/essay_writer/research/safe_url.py", "_normalize_open_url_args"): 33,
    ("src/essay_writer/research/safe_url.py", "_resolve_addresses"): 23,
    ("src/essay_writer/research/safe_url.py", "open_url"): 45,
    ("src/essay_writer/research/safe_url_read.py", "read_capped_stream"): 31,
    ("src/essay_writer/research/saved_sources.py", "_enrich_frozen"): 32,
    ("src/essay_writer/research/search.py", "_apply_decision_rerank_to_card"): 27,
    ("src/essay_writer/research/search.py", "_filter_candidates_for_relevance"): 36,
    ("src/essay_writer/research/search.py", "_gather_floor_slots"): 38,
    ("src/essay_writer/research/search.py", "_open_candidates"): 25,
    ("src/essay_writer/research/search.py", "consensus_search"): 35,
    ("src/essay_writer/research/search.py", "essay_dig"): 37,
    ("src/essay_writer/research/search.py", "openalex_search"): 25,
    ("src/essay_writer/research/search_cards.py", "_aggregate_floor_slots"): 34,
    ("src/essay_writer/research/search_cards.py", "card_hits_for_summary"): 23,
    ("src/essay_writer/research/search_helpers.py", "merge_pdf_record"): 27,
    ("src/essay_writer/research/search_helpers.py", "save_lookup_abstracts"): 39,
    ("src/essay_writer/research/search_state.py", "enrich_candidate_rows"): 26,
    ("src/essay_writer/research/snowball.py", "openalex_snowball"): 45,
    ("src/essay_writer/research/sources.py", "_parse_comma_chunk"): 30,
    ("src/essay_writer/research/sources.py", "distinct_works"): 32,
    ("src/essay_writer/research/sources.py", "same_source"): 24,
    ("src/essay_writer/research/sources.py", "short_form"): 26,
    ("src/essay_writer/server.py", "main"): 49,
    ("src/essay_writer/store/evidence_merge.py", "merge_evidence_record"): 30,
    ("src/essay_writer/store/sequence_codecs.py", "summarize_gate_blocker_rows"): 28,
    (
        "src/essay_writer/store/sequence_db_lifecycle.py",
        "SequenceLifecycleMixin.reset_for_roll_forward",
    ): 37,
    (
        "src/essay_writer/store/sequence_db_manuscripts.py",
        "SequenceManuscriptsMixin.save_writing_sheet_import",
    ): 22,
    ("src/essay_writer/store/sequence_db_recovery.py", "sanitize_imported_db_conn"): 30,
    ("src/essay_writer/store/sequence_db_recovery.py", "snapshot_consistent_db_bytes"): 24,
    ("src/essay_writer/store/sequence_db_schema.py", "lookup_expected_deliverable_sha256"): 25,
    ("src/essay_writer/store/sequence_db_schema.py", "resolve_compiled_deliverable_path"): 22,
    ("src/essay_writer/student_voice.py", "_scrub_value"): 24,
    ("src/essay_writer/word/citation_fields.py", "paragraph_segments"): 31,
    ("src/essay_writer/word/citation_fields.py", "parse_citation_instruction"): 22,
    ("src/essay_writer/word/docx_ooxml.py", "_xml_parts_from_content_types"): 21,
    (
        "src/essay_writer/word/docx_primitives.py",
        "_collect_document_comment_anchors.<locals>._walk",
    ): 38,
    (
        "src/essay_writer/word/docx_primitives.py",
        "_collect_revision_text_without_citations.<locals>._walk",
    ): 33,
    ("src/essay_writer/word/docx_primitives.py", "_resolve_comment_thread_fields"): 22,
    ("src/essay_writer/word/docx_primitives.py", "extract_docx_body"): 25,
    ("src/essay_writer/word/docx_primitives.py", "extract_docx_comments_from_bytes"): 29,
    ("src/essay_writer/word/essay_draft.py", "ship_4b"): 46,
    ("src/essay_writer/word/ooxml_charts.py", "build_chart_xml"): 24,
    ("src/essay_writer/word/render.py", "_prepare_render_draft"): 26,
    ("src/essay_writer/word/render.py", "_render_references_section"): 29,
    ("src/essay_writer/word/render.py", "_strip_redundant_narrative_author"): 22,
    ("src/essay_writer/word/render.py", "_validate_draft"): 30,
    ("src/essay_writer/word/render.py", "render_cover_lines"): 35,
    ("src/essay_writer/word/render.py", "render_word_document"): 35,
    ("src/essay_writer/word/render.py", "validate_table_grid"): 30,
    ("src/essay_writer/word/track_changes.py", "_diff_word_ops"): 26,
    ("src/essay_writer/word/track_changes.py", "write_track_changes_docx"): 28,
    ("src/essay_writer/word/writing_sheet.py", "_resolve_import_source"): 36,
    ("src/essay_writer/word/writing_sheet_extract.py", "_collect_document_entries"): 23,
    ("src/essay_writer/word/writing_sheet_extract.py", "extract_student_seed_notes"): 36,
    ("src/essay_writer/word/writing_sheet_extract.py", "extract_writing_sheet"): 38,
    ("src/essay_writer/workspace/files.py", "_render_pdf_page_image"): 49,
    ("src/essay_writer/workspace/files.py", "_resolve_page_image_locator"): 39,
    ("src/essay_writer/workspace/files.py", "_strip_read_prefix"): 26,
    ("src/essay_writer/workspace/files.py", "essay_originals"): 37,
    ("src/essay_writer/workspace/known_paths.py", "_collect_paths"): 21,
    ("src/essay_writer/workspace/known_paths.py", "allow_research_path"): 27,
    ("src/essay_writer/workspace/paths.py", "is_roam_root"): 23,
    ("src/essay_writer/workspace/paths.py", "locator_target"): 22,
    ("src/essay_writer/workspace/paths.py", "resolve_upload_source_path"): 29,
    ("src/essay_writer/workspace/paths.py", "student_chat_path"): 63,
    ("src/essay_writer/workspace/paths.py", "validate_upload_source_path"): 26,
    ("src/essay_writer/workspace/sequence_handoff.py", "_import_sequence"): 33,
    ("src/essay_writer/workspace/sequence_handoff.py", "_inspect_archive"): 39,
    ("src/essay_writer/workspace/sequence_handoff.py", "_validate_arcname"): 24,
    ("src/essay_writer/workspace/sequence_handoff.py", "_validate_embedded_json_paths"): 24,
    ("src/essay_writer/workspace/setup_adoption.py", "_legacy_record"): 21,
    ("src/essay_writer/workspace/setup_store.py", "safe_beside_mirror_dir"): 49,
    ("src/essay_writer/workspace/setup_store.py", "update_setup_secrets"): 21,
    ("src/essay_writer/workspace/ui_language.py", "_parse_bcp47_subtags"): 31,
    ("src/essay_writer/workspace/ui_language.py", "normalize_ui_language"): 56,
    ("src/essay_writer/workspace/vnext_projects.py", "_validate_local_file"): 24,
    ("src/essay_writer/workspace/vnext_projects.py", "vnext_project_delete"): 63,
    ("src/essay_writer/workspace/vnext_projects.py", "vnext_upload_unassigned"): 27,
    ("src/essay_writer/workspace/voice_profile.py", "_voice_profile_save"): 27,
    ("src/essay_writer/workspace/voice_profile_presets.py", "_validate_loaded_profile"): 31,
    ("src/essay_writer/workspace/voice_profile_samples.py", "validate_sample_path_raw"): 24,
    ("src/essay_writer/workspace/voice_profile_text.py", "extract_excerpts_from_paragraphs"): 23,
    ("src/essay_writer/workspace/zip_guard.py", "validate_member_name"): 28,
}

LEGACY_LONG_FUNCTIONS: dict[tuple[str, str], int] = {
    ("src/camp_cite/_engine_convert_detect.py", "detect_source_style_and_check_mixing"): 132,
    ("src/camp_cite/coerce.py", "mapping_to_source_card"): 115,
    ("src/camp_cite/coerce.py", "source_card_to_mapping"): 174,
    ("src/camp_cite/docx_io.py", "_apply_span_replacements_to_paragraph"): 111,
    ("src/camp_cite/docx_io.py", "convert_docx_copy"): 141,
    ("src/camp_cite/docx_io.py", "read_docx"): 96,
    ("src/camp_cite/styles/_cluster_render.py", "render_author_date_cluster"): 100,
    ("src/camp_cite/styles/_parse_common.py", "_parse_single_parenthetical_segment"): 91,
    ("src/camp_cite/styles/_parse_common.py", "extract_narrative_author_span"): 147,
    ("src/camp_cite/styles/apa7/_extended.py", "_format_audiovisual_apa"): 82,
    ("src/camp_cite/styles/apa7/_format.py", "format_reference_styled"): 129,
    ("src/camp_cite/styles/harvard_au/_format.py", "format_reference_styled"): 97,
    ("src/camp_cite/styles/harvard_au/_parse.py", "_parse_unsw_quoted_work"): 88,
    ("src/camp_cite/styles/harvard_au/_parse.py", "_parse_unsw_standalone_body"): 83,
    ("src/camp_cite/styles/harvard_ctr/_authors.py", "format_harvard_author"): 85,
    ("src/camp_cite/styles/harvard_ctr/_format.py", "format_reference_styled"): 176,
    ("src/camp_cite/styles/harvard_ctr/_runs.py", "runs_for_saved_line"): 84,
    ("src/decision_model/openrouter_limits.py", "call_openrouter_provider"): 94,
    ("src/decision_model/providers.py", "parse_single_answer"): 100,
    ("src/decision_model/runtime.py", "DecisionRuntime._evaluate_decisions_core"): 86,
    ("src/decision_model/runtime.py", "DecisionRuntime.call_provider_with_model"): 104,
    ("src/essay_writer/brief/referencing_detect.py", "_scan_sentence_style_events"): 98,
    ("src/essay_writer/citations/camp_cite_adapter.py", "evidence_record_to_source_card"): 92,
    ("src/essay_writer/citations/not_in_sources.py", "gather_source"): 238,
    ("src/essay_writer/citations/pdf_grounding_helpers.py", "extract_two_column_page_text"): 89,
    ("src/essay_writer/citations/writer_markers.py", "_author_year_hits"): 144,
    ("src/essay_writer/citations/writer_markers.py", "parse_markers"): 91,
    ("src/essay_writer/decisions/claim_audit_multimodal.py", "build_multimodal_claim_envelope"): 92,
    ("src/essay_writer/diagnostics/operator_event.py", "_door_event"): 96,
    ("src/essay_writer/domain/manuscript_sentences.py", "split_sentences"): 90,
    ("src/essay_writer/domain/passage_extract.py", "assess_claim_grounding"): 88,
    ("src/essay_writer/domain/relevance_decisions.py", "apply_decision_verdicts"): 112,
    ("src/essay_writer/domain/source_page_extract.py", "extract_full_page_text_raw"): 176,
    ("src/essay_writer/domain/stylometry.py", "audit_student_voice_preservation"): 92,
    ("src/essay_writer/engine/add_pdf.py", "add_verified_pdf_source"): 97,
    ("src/essay_writer/engine/fsm.py", "HostSliceExecutor.draft_section"): 82,
    ("src/essay_writer/engine/fsm.py", "next_section_slice"): 122,
    ("src/essay_writer/engine/gates.py", "_audit_unquoted_exact"): 86,
    ("src/essay_writer/engine/roll_forward.py", "roll_forward_sequence"): 122,
    ("src/essay_writer/engine/ui_draft.py", "load_draft_state"): 129,
    ("src/essay_writer/engine/word_import_extract.py", "strip_cover_and_references"): 99,
    ("src/essay_writer/engine/word_import_ooxml.py", "citation_field_visible_edited"): 93,
    ("src/essay_writer/engine/word_import_relink.py", "relink_parenthetical_citations"): 112,
    ("src/essay_writer/install/first_run.py", "_parse"): 105,
    ("src/essay_writer/install/first_run_install.py", "install_uploaded_copy"): 109,
    ("src/essay_writer/install/update.py", "apply_update"): 100,
    ("src/essay_writer/mcp/server_vnext.py", "_resolve_mrtr_resumption"): 81,
    ("src/essay_writer/mcp/transactions.py", "execute_confirmed_payload"): 81,
    ("src/essay_writer/research/abstract_backfill.py", "backfill_missing_abstracts"): 111,
    ("src/essay_writer/research/research.py", "_run"): 130,
    ("src/essay_writer/research/safe_url.py", "open_url"): 103,
    ("src/essay_writer/research/search.py", "essay_dig"): 87,
    ("src/essay_writer/research/snowball.py", "openalex_snowball"): 104,
    ("src/essay_writer/server.py", "main"): 137,
    ("src/essay_writer/word/essay_draft.py", "ship_4b"): 92,
    ("src/essay_writer/word/ooxml_charts.py", "build_chart_xml"): 143,
    ("src/essay_writer/word/render.py", "_prepare_render_draft"): 97,
    ("src/essay_writer/word/writing_sheet_extract.py", "extract_writing_sheet"): 81,
    ("src/essay_writer/workspace/sequence_handoff.py", "_import_sequence"): 100,
    ("src/essay_writer/workspace/vnext_projects.py", "vnext_project_delete"): 118,
}

LEGACY_NESTED_TERNARIES: dict[str, int] = {
    "src/camp_cite/_engine_convert_detect.py": 1,
    "src/camp_cite/styles/_cluster_render.py": 1,
    "src/camp_cite/styles/_parse_ref_common.py": 1,
    "src/camp_cite/styles/apa7/_common.py": 1,
    "src/camp_cite/styles/harvard_ctr/_authors.py": 2,
    "src/camp_cite/styles/harvard_ctr/_format.py": 2,
    "src/decision_model/runtime.py": 1,
    "src/essay_ui/activity_model.py": 8,
    "src/essay_ui/draft_model.py": 2,
    "src/essay_ui/writing_sheet_model.py": 1,
    "src/essay_writer/brief/referencing_detect.py": 1,
    "src/essay_writer/decisions/audit_cache.py": 1,
    "src/essay_writer/decisions/claim_audit_text_lane.py": 1,
    "src/essay_writer/decisions/claim_audit_visual_lane.py": 1,
    "src/essay_writer/domain/relevance_scoring.py": 1,
    "src/essay_writer/domain/source_identity.py": 1,
    "src/essay_writer/engine/compiler.py": 1,
    "src/essay_writer/engine/fsm.py": 5,
    "src/essay_writer/engine/research_ops.py": 5,
    "src/essay_writer/engine/ui_access.py": 2,
    "src/essay_writer/engine/ui_draft.py": 1,
    "src/essay_writer/engine/ui_sources.py": 1,
    "src/essay_writer/engine/word_import.py": 4,
    "src/essay_writer/mcp/action_helpers.py": 1,
    "src/essay_writer/mcp/archive_guard.py": 1,
    "src/essay_writer/mcp/elicitation.py": 1,
    "src/essay_writer/mcp/transactions.py": 1,
    "src/essay_writer/research/downloads.py": 1,
    "src/essay_writer/research/saved_sources_format.py": 1,
    "src/essay_writer/word/render.py": 2,
    "src/essay_writer/workspace/files.py": 2,
}


@dataclass(frozen=True)
class _FunctionMetrics:
    rel: str
    qualname: str
    lineno: int
    complexity: int
    statements: int


@dataclass(frozen=True)
class _RatchetSpec:
    new_prefix: str
    legacy_prefix: str
    invalid_prefix: str
    stale_prefix: str
    metric_label: str
    legacy_table_name: str
    limit: int
    advice: str


def _walk_scope(body: list[ast.stmt]) -> Iterator[ast.AST]:
    stack: list[ast.AST] = list(reversed(body))
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        children = list(ast.iter_child_nodes(node))
        stack.extend(reversed(children))


def _function_complexity(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    score = 1
    for node in _walk_scope(fn.body):
        if isinstance(
            node,
            (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler),
        ):
            score += 1
        elif isinstance(node, ast.comprehension):
            score += 1 + len(node.ifs)
        elif isinstance(node, ast.match_case):
            is_wildcard = (
                isinstance(node.pattern, ast.MatchAs)
                and node.pattern.pattern is None
                and node.guard is None
            )
            if not is_wildcard:
                score += 1
        elif isinstance(node, ast.BoolOp):
            score += len(node.values) - 1
    return score


def _function_statements(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    body = fn.body
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body = body[1:]
    return sum(1 for node in _walk_scope(body) if isinstance(node, ast.stmt))


def _collect_functions(
    rel: str,
    body: list[ast.stmt],
    prefix: str,
    in_function: bool,
    seen: dict[str, int],
    out: list[_FunctionMetrics],
) -> None:
    for node in _walk_scope(body):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        separator = ".<locals>." if in_function else "."
        raw_qualname = f"{prefix}{separator}{node.name}" if prefix else node.name
        occurrence = seen.get(raw_qualname, 0) + 1
        seen[raw_qualname] = occurrence
        qualname = raw_qualname if occurrence == 1 else f"{raw_qualname}#{occurrence}"
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(
                _FunctionMetrics(
                    rel=rel,
                    qualname=qualname,
                    lineno=node.lineno,
                    complexity=_function_complexity(node),
                    statements=_function_statements(node),
                )
            )
            _collect_functions(rel, node.body, qualname, True, seen, out)
        else:
            _collect_functions(rel, node.body, qualname, False, seen, out)


def _check_metric_ratchet(
    observed: Mapping[tuple[str, str], tuple[int, int]],
    ceilings: Mapping[tuple[str, str], int],
    spec: _RatchetSpec,
    *,
    strict_no_stale: bool,
) -> list[str]:
    violations: list[str] = []
    for key in sorted(observed):
        score, lineno = observed[key]
        rel, qualname = key
        if key in ceilings:
            ceiling = ceilings[key]
            if ceiling <= spec.limit:
                violations.append(
                    f"{spec.invalid_prefix}: {rel}: {qualname} "
                    f"(ceiling {ceiling} <= {spec.limit}; "
                    f"remove it from {spec.legacy_table_name} in tools/check_complexity.py)"
                )
            elif score > ceiling:
                violations.append(
                    f"{spec.legacy_prefix}: {rel}:{lineno}: {qualname} has "
                    f"{spec.metric_label} {score} (ceiling {ceiling}; "
                    f"grew by {score - ceiling}). {spec.advice}"
                )
            elif strict_no_stale and score < ceiling:
                if score <= spec.limit:
                    violations.append(
                        f"{spec.stale_prefix}: {rel}:{lineno}: {qualname} now has "
                        f"{spec.metric_label} {score} (<= {spec.limit}). "
                        f"Remove its entry from {spec.legacy_table_name} in "
                        "tools/check_complexity.py."
                    )
                else:
                    violations.append(
                        f"{spec.stale_prefix}: {rel}:{lineno}: {qualname} now has "
                        f"{spec.metric_label} {score} (ceiling {ceiling}). "
                        f"Lower {spec.legacy_table_name}[{key!r}] to {score} in "
                        "tools/check_complexity.py."
                    )
        elif score > spec.limit:
            violations.append(
                f"{spec.new_prefix}: {rel}:{lineno}: {qualname} has "
                f"{spec.metric_label} {score} (max {spec.limit}). {spec.advice}"
            )

    if strict_no_stale:
        for key in sorted(ceilings):
            if key not in observed:
                rel, qualname = key
                violations.append(
                    f"{spec.stale_prefix}: {rel}: {qualname} does not match an active "
                    f"function under src/. Remove its entry from {spec.legacy_table_name} "
                    "in tools/check_complexity.py."
                )

    return violations


def _count_nested_ternaries(tree: ast.AST) -> tuple[int, int]:
    count = 0
    first_lineno = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.IfExp) and (
            isinstance(node.test, ast.IfExp)
            or isinstance(node.body, ast.IfExp)
            or isinstance(node.orelse, ast.IfExp)
        ):
            count += 1
            if first_lineno == 0 or node.lineno < first_lineno:
                first_lineno = node.lineno
    return count, first_lineno


def _check_nested_ternary_ratchet(
    observed: Mapping[str, tuple[int, int]],
    ceilings: Mapping[str, int],
    *,
    limit: int,
    strict_no_stale: bool,
) -> list[str]:
    advice = "Replace chained if/else expressions with clear if/elif/else statements or a helper."
    violations: list[str] = []
    for rel in sorted(observed):
        count, lineno = observed[rel]
        location = f"{rel}:{lineno}" if lineno else rel
        if rel in ceilings:
            ceiling = ceilings[rel]
            if ceiling <= limit:
                violations.append(
                    f"INVALID LEGACY NESTED TERNARIES: {rel} "
                    f"(ceiling {ceiling} <= {limit}; "
                    "remove it from LEGACY_NESTED_TERNARIES in tools/check_complexity.py)"
                )
            elif count > ceiling:
                violations.append(
                    f"OVERSIZED LEGACY NESTED TERNARIES: {location}: file has {count} "
                    f"nested ternary expression(s) (ceiling {ceiling}; "
                    f"grew by {count - ceiling}). {advice}"
                )
            elif strict_no_stale and count < ceiling:
                if count <= limit:
                    violations.append(
                        f"STALE LEGACY NESTED TERNARIES: {location}: file now has {count} "
                        f"nested ternary expression(s) (<= {limit}). "
                        "Remove its entry from LEGACY_NESTED_TERNARIES in "
                        "tools/check_complexity.py."
                    )
                else:
                    violations.append(
                        f"STALE LEGACY NESTED TERNARIES: {location}: file now has {count} "
                        f"nested ternary expression(s) (ceiling {ceiling}). "
                        f"Lower LEGACY_NESTED_TERNARIES[{rel!r}] to {count} in "
                        "tools/check_complexity.py."
                    )
        elif count > limit:
            violations.append(
                f"NESTED TERNARY: {location}: file has {count} "
                f"nested ternary expression(s) (max {limit}). {advice}"
            )

    if strict_no_stale:
        for rel in sorted(ceilings):
            if rel not in observed:
                violations.append(
                    f"STALE LEGACY NESTED TERNARIES: {rel}: does not match an active "
                    "file under src/. Remove its entry from LEGACY_NESTED_TERNARIES "
                    "in tools/check_complexity.py."
                )

    return violations


def check_complexity(
    root: Path,
    *,
    max_complexity: int = MAX_COMPLEXITY,
    max_statements: int = MAX_STATEMENTS,
    max_nested_ternaries: int = MAX_NESTED_TERNARIES,
    legacy_complex: Mapping[tuple[str, str], int] | None = None,
    legacy_long: Mapping[tuple[str, str], int] | None = None,
    legacy_nested_ternaries: Mapping[str, int] | None = None,
    strict_no_stale: bool = True,
) -> list[str]:
    """Return human-readable violations for ``src/`` complexity, length, and ternary ratchets."""
    complex_ceilings = LEGACY_COMPLEX_FUNCTIONS if legacy_complex is None else legacy_complex
    long_ceilings = LEGACY_LONG_FUNCTIONS if legacy_long is None else legacy_long
    nested_ceilings = (
        LEGACY_NESTED_TERNARIES if legacy_nested_ternaries is None else legacy_nested_ternaries
    )

    files, violations = _file_sizes.collect_src_python_files(root)
    if (
        not files
        and violations
        and any(
            v.startswith(("SYMLINK VIOLATION: src ", "MISSING SRC DIRECTORY:")) for v in violations
        )
    ):
        return violations

    observed_complex: dict[tuple[str, str], tuple[int, int]] = {}
    observed_long: dict[tuple[str, str], tuple[int, int]] = {}
    observed_nested: dict[str, tuple[int, int]] = {}
    for rel, text in files:
        try:
            tree = ast.parse(text, filename=rel)
        except SyntaxError as exc:
            violations.append(f"SYNTAX ERROR: {rel}: {exc} (fix invalid Python syntax)")
            continue
        metrics: list[_FunctionMetrics] = []
        _collect_functions(rel, tree.body, "", False, {}, metrics)
        for item in metrics:
            key = (item.rel, item.qualname)
            observed_complex[key] = (item.complexity, item.lineno)
            observed_long[key] = (item.statements, item.lineno)
        observed_nested[rel] = _count_nested_ternaries(tree)

    violations.extend(
        _check_metric_ratchet(
            observed_complex,
            complex_ceilings,
            _RatchetSpec(
                new_prefix="COMPLEX FUNCTION",
                legacy_prefix="OVERSIZED LEGACY COMPLEXITY",
                invalid_prefix="INVALID LEGACY COMPLEXITY",
                stale_prefix="STALE LEGACY COMPLEXITY",
                metric_label="complexity",
                legacy_table_name="LEGACY_COMPLEX_FUNCTIONS",
                limit=max_complexity,
                advice=f"Extract focused helpers to bring complexity <= {max_complexity}.",
            ),
            strict_no_stale=strict_no_stale,
        )
    )
    violations.extend(
        _check_metric_ratchet(
            observed_long,
            long_ceilings,
            _RatchetSpec(
                new_prefix="LONG FUNCTION",
                legacy_prefix="OVERSIZED LEGACY LENGTH",
                invalid_prefix="INVALID LEGACY LENGTH",
                stale_prefix="STALE LEGACY LENGTH",
                metric_label="statements",
                legacy_table_name="LEGACY_LONG_FUNCTIONS",
                limit=max_statements,
                advice=f"Extract focused helpers to bring statements <= {max_statements}.",
            ),
            strict_no_stale=strict_no_stale,
        )
    )
    violations.extend(
        _check_nested_ternary_ratchet(
            observed_nested,
            nested_ceilings,
            limit=max_nested_ternaries,
            strict_no_stale=strict_no_stale,
        )
    )
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="repository root containing src/",
    )
    parsed = parser.parse_args(argv)
    violations = check_complexity(parsed.root, strict_no_stale=True)
    if violations:
        for line in violations:
            sys.stderr.write(f"{line}\n")
        return 1
    sys.stdout.write(
        f"complexity ok (max {MAX_COMPLEXITY} complexity, max {MAX_STATEMENTS} statements, "
        f"max {MAX_NESTED_TERNARIES} nested ternaries, "
        f"{len(LEGACY_COMPLEX_FUNCTIONS)} legacy complex, "
        f"{len(LEGACY_LONG_FUNCTIONS)} legacy long, "
        f"{len(LEGACY_NESTED_TERNARIES)} legacy nested-ternary files)\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
