"""Enforce code-line-count limits across ``src/`` Python modules.

New non-excluded Python files under ``src/`` must stay at or below
``MAX_LINES`` (450) non-blank, non-``#``-comment code lines. Existing
oversized modules are pinned to their exact current code-line counts in
``LEGACY_FILE_CEILINGS`` as a strict downward-only per-file ratchet; stale
per-file ceilings must be lowered or removed in the same change. Total
non-excluded ``src/`` Python code lines are bounded by ``MAX_TOTAL_SRC_LINES``
as an upper circuit-breaker ceiling (no stale-downward error when below the
ceiling; raising requires explicit maintainer approval).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from pathlib import Path

MAX_LINES: int = 450
MAX_TOTAL_SRC_LINES: int = 160_000
EXCLUDED_PREFIXES: tuple[str, ...] = ("src/essay_writer/_vendor/",)

LEGACY_FILE_CEILINGS: dict[str, int] = {
    "src/camp_cite/casing.py": 616,
    "src/camp_cite/coerce.py": 1334,
    "src/camp_cite/docx_io.py": 1523,
    "src/camp_cite/engine.py": 1667,
    "src/camp_cite/names.py": 906,
    "src/camp_cite/styles/_parse_common.py": 1495,
    "src/camp_cite/styles/apa7/_common.py": 592,
    "src/camp_cite/styles/apa7/_extended.py": 809,
    "src/camp_cite/styles/apa7/_format.py": 586,
    "src/camp_cite/styles/base.py": 546,
    "src/camp_cite/styles/harvard_au/__init__.py": 462,
    "src/camp_cite/styles/harvard_au/_extended.py": 635,
    "src/camp_cite/styles/harvard_au/_parse.py": 854,
    "src/camp_cite/styles/harvard_ctr/__init__.py": 633,
    "src/camp_cite/styles/harvard_ctr/_audit.py": 460,
    "src/camp_cite/styles/harvard_ctr/_authors.py": 1361,
    "src/camp_cite/styles/harvard_ctr/_extended.py": 708,
    "src/camp_cite/styles/harvard_ctr/_parse.py": 523,
    "src/camp_cite/styles/harvard_ctr/_runs.py": 485,
    "src/decision_model/cache.py": 824,
    "src/decision_model/providers.py": 643,
    "src/decision_model/runtime.py": 1320,
    "src/decision_model/types.py": 635,
    "src/essay_ui/activity_model.py": 1235,
    "src/essay_ui/evidence_map.py": 592,
    "src/essay_ui/sources_model.py": 1166,
    "src/essay_writer/brief/assignment_gate.py": 1337,
    "src/essay_writer/brief/brief_checks.py": 591,
    "src/essay_writer/brief/cover_spec.py": 1229,
    "src/essay_writer/brief/referencing_detect.py": 924,
    "src/essay_writer/citations/camp_cite_adapter.py": 692,
    "src/essay_writer/citations/not_in_sources.py": 837,
    "src/essay_writer/citations/pdf_folio_extract.py": 980,
    "src/essay_writer/citations/pdf_metadata.py": 762,
    "src/essay_writer/citations/textutil.py": 687,
    "src/essay_writer/citations/writer_markers.py": 1179,
    "src/essay_writer/decisions/adapter.py": 729,
    "src/essay_writer/decisions/audit_cache.py": 743,
    "src/essay_writer/decisions/plan_audit.py": 585,
    "src/essay_writer/diagnostics/debug_log.py": 475,
    "src/essay_writer/diagnostics/operator_event.py": 628,
    "src/essay_writer/diagnostics/redaction.py": 616,
    "src/essay_writer/domain/claim_audit.py": 1228,
    "src/essay_writer/domain/consistency.py": 1295,
    "src/essay_writer/domain/ir.py": 1398,
    "src/essay_writer/domain/stylometry.py": 1346,
    "src/essay_writer/domain/stylometry_cleaning.py": 455,
    "src/essay_writer/engine/add_pdf.py": 743,
    "src/essay_writer/engine/compiler.py": 1324,
    "src/essay_writer/engine/evidence_verify.py": 1219,
    "src/essay_writer/engine/fsm.py": 1043,
    "src/essay_writer/engine/gates.py": 1227,
    "src/essay_writer/engine/research_ops.py": 1039,
    "src/essay_writer/engine/reviewer.py": 476,
    "src/essay_writer/engine/roll_forward.py": 1228,
    "src/essay_writer/engine/ui_delete_archived.py": 853,
    "src/essay_writer/engine/ui_draft.py": 997,
    "src/essay_writer/engine/ui_sources.py": 805,
    "src/essay_writer/engine/ui_writing_sheet.py": 660,
    "src/essay_writer/install/dsh_plugin/bundle.py": 599,
    "src/essay_writer/install/first_run_host.py": 467,
    "src/essay_writer/install/first_run_install.py": 945,
    "src/essay_writer/install/keys_dialog_win.py": 706,
    "src/essay_writer/install/mac_handoff.py": 916,
    "src/essay_writer/install/mac_keys_dialog.py": 1002,
    "src/essay_writer/install/setup.py": 716,
    "src/essay_writer/install/update.py": 928,
    "src/essay_writer/mcp/common.py": 866,
    "src/essay_writer/mcp/confirm_mw.py": 595,
    "src/essay_writer/mcp/server_vnext.py": 835,
    "src/essay_writer/mcp/tool_camp_cite.py": 589,
    "src/essay_writer/mcp/tool_draft.py": 514,
    "src/essay_writer/mcp/tool_intake.py": 650,
    "src/essay_writer/mcp/tool_research.py": 813,
    "src/essay_writer/mcp/tool_system.py": 627,
    "src/essay_writer/mcp/transactions.py": 687,
    "src/essay_writer/research/download_state.py": 490,
    "src/essay_writer/research/downloads.py": 1319,
    "src/essay_writer/research/min_sources.py": 615,
    "src/essay_writer/research/research.py": 1212,
    "src/essay_writer/research/resolvers.py": 494,
    "src/essay_writer/research/safe_url.py": 1183,
    "src/essay_writer/research/saved_sources.py": 873,
    "src/essay_writer/research/search.py": 1426,
    "src/essay_writer/research/sources.py": 991,
    "src/essay_writer/word/docx_primitives.py": 1133,
    "src/essay_writer/word/essay_draft.py": 907,
    "src/essay_writer/word/render.py": 1486,
    "src/essay_writer/word/track_changes.py": 457,
    "src/essay_writer/word/writing_sheet.py": 704,
    "src/essay_writer/word/writing_sheet_extract.py": 595,
    "src/essay_writer/workspace/durable.py": 757,
    "src/essay_writer/workspace/files.py": 891,
    "src/essay_writer/workspace/paths.py": 1061,
    "src/essay_writer/workspace/sequence_handoff.py": 1206,
    "src/essay_writer/workspace/vnext_projects.py": 768,
}


def count_code_lines(text: str) -> int:
    """Count non-blank, non-``#``-comment lines in Python source text."""
    return sum(
        1
        for line in text.splitlines()
        if (stripped := line.strip()) and not stripped.startswith("#")
    )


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
        line_count = count_code_lines(text)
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

    if effective_total_ceiling is not None and total_lines > effective_total_ceiling:
        violations.append(
            f"TOTAL SRC LOC EXCEEDED: non-excluded src/ Python files total {total_lines} lines "
            f"(ceiling {effective_total_ceiling}; grew by {total_lines - effective_total_ceiling}). "
            "Simplify or delete unused code instead of spreading growth across files; "
            "raising MAX_TOTAL_SRC_LINES requires explicit maintainer approval."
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
