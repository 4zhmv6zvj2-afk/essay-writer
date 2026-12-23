"""Enforce a downward-only line-count ratchet across ``src/`` Python modules.

New non-excluded Python files under ``src/`` must stay at or below
``MAX_LINES`` (500) lines. Existing oversized modules are pinned to their exact
current line counts in ``LEGACY_FILE_CEILINGS``, and total non-excluded
``src/`` Python lines are pinned to ``MAX_TOTAL_SRC_LINES``, so both can shrink
but never grow. Stale ceilings must be lowered or removed in the same change.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from pathlib import Path

MAX_LINES: int = 500
MAX_TOTAL_SRC_LINES: int = 162_308
EXCLUDED_PREFIXES: tuple[str, ...] = ("src/essay_writer/_vendor/",)

LEGACY_FILE_CEILINGS: dict[str, int] = {
    "src/camp_cite/casing.py": 669,
    "src/camp_cite/coerce.py": 1477,
    "src/camp_cite/docx_io.py": 2000,
    "src/camp_cite/engine.py": 3057,
    "src/camp_cite/names.py": 980,
    "src/camp_cite/styles/_parse_common.py": 2022,
    "src/camp_cite/styles/apa7/__init__.py": 900,
    "src/camp_cite/styles/apa7/_common.py": 938,
    "src/camp_cite/styles/apa7/_extended.py": 1075,
    "src/camp_cite/styles/apa7/_format.py": 732,
    "src/camp_cite/styles/apa7/_parse.py": 574,
    "src/camp_cite/styles/base.py": 638,
    "src/camp_cite/styles/harvard_au/__init__.py": 916,
    "src/camp_cite/styles/harvard_au/_common.py": 726,
    "src/camp_cite/styles/harvard_au/_extended.py": 974,
    "src/camp_cite/styles/harvard_au/_parse.py": 1143,
    "src/camp_cite/styles/harvard_ctr/__init__.py": 787,
    "src/camp_cite/styles/harvard_ctr/_audit.py": 575,
    "src/camp_cite/styles/harvard_ctr/_authors.py": 1607,
    "src/camp_cite/styles/harvard_ctr/_common.py": 602,
    "src/camp_cite/styles/harvard_ctr/_extended.py": 988,
    "src/camp_cite/styles/harvard_ctr/_parse.py": 684,
    "src/camp_cite/styles/harvard_ctr/_runs.py": 543,
    "src/decision_model/cache.py": 985,
    "src/decision_model/providers.py": 939,
    "src/decision_model/runtime.py": 1617,
    "src/decision_model/types.py": 762,
    "src/essay_ui/activity_model.py": 1403,
    "src/essay_ui/draft_model.py": 588,
    "src/essay_ui/evidence_map.py": 681,
    "src/essay_ui/sources_model.py": 1575,
    "src/essay_writer/brief/assignment_gate.py": 2097,
    "src/essay_writer/brief/brief_checks.py": 781,
    "src/essay_writer/brief/cover_spec.py": 1465,
    "src/essay_writer/brief/referencing_detect.py": 1010,
    "src/essay_writer/citations/camp_cite_adapter.py": 765,
    "src/essay_writer/citations/not_in_sources.py": 903,
    "src/essay_writer/citations/pdf_folio_extract.py": 1057,
    "src/essay_writer/citations/pdf_metadata.py": 826,
    "src/essay_writer/citations/pdf_slice.py": 513,
    "src/essay_writer/citations/textutil.py": 788,
    "src/essay_writer/citations/writer_markers.py": 1838,
    "src/essay_writer/decisions/adapter.py": 850,
    "src/essay_writer/decisions/audit_cache.py": 1306,
    "src/essay_writer/decisions/claim_audit.py": 3200,
    "src/essay_writer/decisions/plan_audit.py": 773,
    "src/essay_writer/decisions/provenance_store.py": 876,
    "src/essay_writer/decisions/rerank.py": 507,
    "src/essay_writer/diagnostics/debug_log.py": 648,
    "src/essay_writer/diagnostics/incident.py": 584,
    "src/essay_writer/diagnostics/operator_event.py": 797,
    "src/essay_writer/diagnostics/redaction.py": 690,
    "src/essay_writer/domain/claim_audit.py": 1382,
    "src/essay_writer/domain/consistency.py": 1433,
    "src/essay_writer/domain/ir.py": 1907,
    "src/essay_writer/domain/manuscript_codec.py": 2398,
    "src/essay_writer/domain/source_relevance.py": 3254,
    "src/essay_writer/domain/stylometry.py": 1889,
    "src/essay_writer/domain/stylometry_cleaning.py": 514,
    "src/essay_writer/engine/add_pdf.py": 898,
    "src/essay_writer/engine/compiler.py": 1501,
    "src/essay_writer/engine/evidence_verify.py": 1355,
    "src/essay_writer/engine/fsm.py": 1643,
    "src/essay_writer/engine/gates.py": 1942,
    "src/essay_writer/engine/research_ops.py": 1164,
    "src/essay_writer/engine/reviewer.py": 518,
    "src/essay_writer/engine/roll_forward.py": 1420,
    "src/essay_writer/engine/ui_delete_archived.py": 1026,
    "src/essay_writer/engine/ui_draft.py": 1538,
    "src/essay_writer/engine/ui_sources.py": 1312,
    "src/essay_writer/engine/ui_writing_sheet.py": 884,
    "src/essay_writer/engine/word_import.py": 2106,
    "src/essay_writer/install/dsh_plugin/bundle.py": 660,
    "src/essay_writer/install/first_run_host.py": 545,
    "src/essay_writer/install/first_run_install.py": 1153,
    "src/essay_writer/install/keys_dialog_win.py": 778,
    "src/essay_writer/install/mac_handoff.py": 1103,
    "src/essay_writer/install/mac_keys_dialog.py": 1203,
    "src/essay_writer/install/setup.py": 837,
    "src/essay_writer/install/update.py": 1121,
    "src/essay_writer/mcp/common.py": 989,
    "src/essay_writer/mcp/confirm_mw.py": 1350,
    "src/essay_writer/mcp/popup_copy.py": 1755,
    "src/essay_writer/mcp/schemas.py": 1122,
    "src/essay_writer/mcp/server_vnext.py": 1038,
    "src/essay_writer/mcp/tool_camp_cite.py": 732,
    "src/essay_writer/mcp/tool_compile.py": 512,
    "src/essay_writer/mcp/tool_draft.py": 700,
    "src/essay_writer/mcp/tool_intake.py": 862,
    "src/essay_writer/mcp/tool_project.py": 520,
    "src/essay_writer/mcp/tool_research.py": 948,
    "src/essay_writer/mcp/tool_system.py": 749,
    "src/essay_writer/mcp/transactions.py": 807,
    "src/essay_writer/research/download_state.py": 614,
    "src/essay_writer/research/downloads.py": 1592,
    "src/essay_writer/research/min_sources.py": 723,
    "src/essay_writer/research/research.py": 1327,
    "src/essay_writer/research/resolvers.py": 2407,
    "src/essay_writer/research/safe_url.py": 1485,
    "src/essay_writer/research/saved_sources.py": 1629,
    "src/essay_writer/research/search.py": 2306,
    "src/essay_writer/research/sources.py": 1333,
    "src/essay_writer/store/sequence_db.py": 3079,
    "src/essay_writer/word/docx_ooxml.py": 517,
    "src/essay_writer/word/docx_primitives.py": 1415,
    "src/essay_writer/word/essay_draft.py": 1225,
    "src/essay_writer/word/render.py": 1991,
    "src/essay_writer/word/track_changes.py": 524,
    "src/essay_writer/word/writing_sheet.py": 814,
    "src/essay_writer/word/writing_sheet_extract.py": 684,
    "src/essay_writer/workspace/durable.py": 1069,
    "src/essay_writer/workspace/files.py": 955,
    "src/essay_writer/workspace/paths.py": 1527,
    "src/essay_writer/workspace/sequence_handoff.py": 1488,
    "src/essay_writer/workspace/setup_store.py": 541,
    "src/essay_writer/workspace/vnext_projects.py": 913,
    "src/essay_writer/workspace/voice_profile.py": 1618,
}


def collect_src_python_files(
    root: Path,
    *,
    excluded_prefixes: tuple[str, ...] = EXCLUDED_PREFIXES,
) -> tuple[list[tuple[str, str]], list[str]]:
    """Collect sorted ``(posix_rel, text)`` pairs for non-excluded ``src/`` Python files.

    Returns ``(files, violations)`` where ``violations`` records missing/symlinked
    ``src/`` directories, symlinked entries anywhere under ``src/``, unreadable
    directories, and unreadable or non-UTF-8 Python files.
    """
    src_dir = root / "src"
    if src_dir.is_symlink():
        return (
            [],
            [
                "SYMLINK VIOLATION: src (symlinks under src/ are forbidden; replace with a real directory)"
            ],
        )
    if not src_dir.is_dir():
        return (
            [],
            [
                f"MISSING SRC DIRECTORY: {src_dir} "
                "(pass --root pointing to a repository root that contains src/)"
            ],
        )

    files: list[tuple[str, str]] = []
    violations: list[str] = []

    def _on_walk_error(exc: OSError) -> None:
        if exc.filename is None:
            exc_rel = str(src_dir)
        else:
            filename_str = os.fsdecode(exc.filename)
            try:
                exc_rel = Path(filename_str).relative_to(root).as_posix()
            except ValueError:
                exc_rel = filename_str
        violations.append(
            f"UNREADABLE DIRECTORY: {exc_rel}: {exc} (ensure the directory is readable)"
        )

    for dirpath, dirnames, filenames in os.walk(
        src_dir, topdown=True, followlinks=False, onerror=_on_walk_error
    ):
        dirnames.sort()
        filenames.sort()
        base = Path(dirpath)

        for d in list(dirnames):
            dir_path = base / d
            if dir_path.is_symlink():
                rel = dir_path.relative_to(root).as_posix()
                violations.append(f"SYMLINK VIOLATION: {rel} (symlinks under src/ are forbidden)")
                dirnames.remove(d)
            elif d == "__pycache__":
                dirnames.remove(d)

        for filename in filenames:
            full_path = base / filename
            rel = full_path.relative_to(root).as_posix()
            if full_path.is_symlink():
                violations.append(f"SYMLINK VIOLATION: {rel} (symlinks under src/ are forbidden)")
                continue
            if not filename.endswith(".py"):
                continue
            if any(rel.startswith(prefix) for prefix in excluded_prefixes):
                continue
            try:
                text = full_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                violations.append(
                    f"UNREADABLE FILE: {rel}: {exc} "
                    "(ensure the file is readable UTF-8 Python source)"
                )
                continue
            files.append((rel, text))

    files.sort(key=lambda item: item[0])
    return files, violations


def _check_file_sizes_with_total(
    root: Path,
    *,
    max_lines: int = MAX_LINES,
    legacy_ceilings: Mapping[str, int] | None = None,
    max_total_lines: int | None = None,
    strict_no_stale: bool = True,
) -> tuple[list[str], int]:
    ceilings = LEGACY_FILE_CEILINGS if legacy_ceilings is None else legacy_ceilings
    effective_total_ceiling = (
        MAX_TOTAL_SRC_LINES
        if (max_total_lines is None and legacy_ceilings is None)
        else max_total_lines
    )
    files, violations = collect_src_python_files(root)
    if (
        not files
        and violations
        and any(
            v.startswith(("SYMLINK VIOLATION: src ", "MISSING SRC DIRECTORY:")) for v in violations
        )
    ):
        return violations, 0

    seen: set[str] = set()
    total_lines = 0

    for rel, text in files:
        line_count = len(text.splitlines())
        total_lines += line_count
        seen.add(rel)

        if rel in ceilings:
            ceiling = ceilings[rel]
            if ceiling <= max_lines:
                violations.append(
                    f"INVALID LEGACY CEILING: {rel} (ceiling {ceiling} <= {max_lines}; "
                    "remove it from LEGACY_FILE_CEILINGS in tools/check_file_sizes.py)"
                )
            elif line_count > ceiling:
                violations.append(
                    f"OVERSIZED LEGACY FILE: {rel} has {line_count} lines "
                    f"(ceiling {ceiling}; grew by {line_count - ceiling}). "
                    "Extract new logic into a focused sibling module instead of growing a legacy file."
                )
            elif strict_no_stale and line_count < ceiling:
                if line_count <= max_lines:
                    violations.append(
                        f"STALE LEGACY CEILING: {rel} now has {line_count} lines "
                        f"(<= {max_lines}). Remove its entry from LEGACY_FILE_CEILINGS "
                        "in tools/check_file_sizes.py."
                    )
                else:
                    violations.append(
                        f"STALE LEGACY CEILING: {rel} now has {line_count} lines "
                        f"(ceiling {ceiling}). Lower LEGACY_FILE_CEILINGS[{rel!r}] to "
                        f"{line_count} in tools/check_file_sizes.py."
                    )
        elif line_count > max_lines:
            violations.append(
                f"FILE TOO LARGE: {rel} has {line_count} lines (max {max_lines}). "
                f"Split into focused modules <= {max_lines} lines each."
            )

    if strict_no_stale:
        for rel in sorted(ceilings):
            if rel not in seen:
                violations.append(
                    f"STALE LEGACY CEILING: {rel} does not match an active non-excluded src/ file. "
                    "Remove its entry from LEGACY_FILE_CEILINGS in tools/check_file_sizes.py."
                )

    if effective_total_ceiling is not None:
        if total_lines > effective_total_ceiling:
            violations.append(
                f"TOTAL SRC LOC EXCEEDED: non-excluded src/ Python files total {total_lines} lines "
                f"(ceiling {effective_total_ceiling}; grew by {total_lines - effective_total_ceiling}). "
                "Simplify or delete unused code instead of spreading growth across files; "
                "raising MAX_TOTAL_SRC_LINES requires explicit maintainer approval."
            )
        elif strict_no_stale and total_lines < effective_total_ceiling:
            violations.append(
                f"STALE TOTAL SRC LOC CEILING: non-excluded src/ Python files now total {total_lines} lines "
                f"(ceiling {effective_total_ceiling}). Lower MAX_TOTAL_SRC_LINES to {total_lines} "
                "in tools/check_file_sizes.py."
            )

    return violations, total_lines


def check_file_sizes(
    root: Path,
    *,
    max_lines: int = MAX_LINES,
    legacy_ceilings: Mapping[str, int] | None = None,
    max_total_lines: int | None = None,
    strict_no_stale: bool = True,
) -> list[str]:
    """Return human-readable violations for ``src/`` Python file-size policy."""
    violations, _ = _check_file_sizes_with_total(
        root,
        max_lines=max_lines,
        legacy_ceilings=legacy_ceilings,
        max_total_lines=max_total_lines,
        strict_no_stale=strict_no_stale,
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
    violations, total_lines = _check_file_sizes_with_total(parsed.root, strict_no_stale=True)
    if violations:
        for line in violations:
            sys.stderr.write(f"{line}\n")
        return 1
    sys.stdout.write(
        f"file sizes ok ({total_lines}/{MAX_TOTAL_SRC_LINES} total lines, "
        f"max {MAX_LINES} lines/file, {len(LEGACY_FILE_CEILINGS)} legacy ceilings)\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
