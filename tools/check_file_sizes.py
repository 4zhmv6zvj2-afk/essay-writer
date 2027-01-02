"""Enforce non-blank line-count limits across ``src/`` Python modules.

New non-excluded Python files under ``src/`` must stay at or below
``MAX_LINES`` (450) non-blank lines (comments count toward the limit; blank
lines are excluded). Existing oversized modules are pinned to their exact
current non-blank line counts in ``LEGACY_FILE_CEILINGS`` as a strict
downward-only per-file ratchet, while cohesive schema/IR definition modules are
separately capped in ``COHESIVE_SCHEMA_FILES`` with the same strict
non-growth/non-stale rules; stale ceilings in either table must be lowered or
removed in the same change. Total non-excluded ``src/`` Python non-blank lines
are bounded by ``MAX_TOTAL_SRC_LINES`` as an upper circuit-breaker ceiling
(no stale-downward error when below the ceiling; raising requires explicit
maintainer approval).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from pathlib import Path

MAX_LINES: int = 450
MAX_TOTAL_SRC_LINES: int = 162_000
EXCLUDED_PREFIXES: tuple[str, ...] = ("src/essay_writer/_vendor/",)

COHESIVE_SCHEMA_FILES: dict[str, int] = {
    "src/decision_model/types.py": 640,
    "src/essay_writer/domain/ir.py": 1367,
}

LEGACY_FILE_CEILINGS: dict[str, int] = {
    "src/camp_cite/docx_io.py": 1404,
    "src/camp_cite/engine.py": 1631,
    "src/camp_cite/styles/_parse_common.py": 1487,
    "src/camp_cite/styles/base.py": 553,
    "src/camp_cite/styles/harvard_au/_parse.py": 854,
    "src/camp_cite/styles/harvard_ctr/_parse.py": 523,
    "src/decision_model/cache.py": 824,
    "src/decision_model/providers.py": 634,
    "src/decision_model/runtime.py": 1320,
    "src/essay_ui/activity_model.py": 1193,
    "src/essay_ui/evidence_map.py": 592,
    "src/essay_writer/brief/assignment_gate.py": 1275,
    "src/essay_writer/brief/cover_spec.py": 886,
    "src/essay_writer/brief/referencing_detect.py": 921,
    "src/essay_writer/citations/camp_cite_adapter.py": 583,
    "src/essay_writer/citations/pdf_folio_extract.py": 980,
    "src/essay_writer/citations/pdf_metadata.py": 762,
    "src/essay_writer/citations/textutil.py": 676,
    "src/essay_writer/citations/writer_markers.py": 1188,
    "src/essay_writer/decisions/adapter.py": 730,
    "src/essay_writer/decisions/audit_cache.py": 742,
    "src/essay_writer/decisions/plan_audit.py": 585,
    "src/essay_writer/diagnostics/redaction.py": 460,
    "src/essay_writer/domain/claim_audit.py": 1160,
    "src/essay_writer/domain/consistency.py": 1314,
    "src/essay_writer/domain/stylometry.py": 1244,
    "src/essay_writer/engine/add_pdf.py": 615,
    "src/essay_writer/engine/evidence_verify.py": 1198,
    "src/essay_writer/engine/fsm.py": 882,
    "src/essay_writer/engine/gates.py": 1207,
    "src/essay_writer/engine/research_ops.py": 1029,
    "src/essay_writer/engine/roll_forward.py": 1201,
    "src/essay_writer/engine/ui_delete_archived.py": 855,
    "src/essay_writer/engine/ui_sources.py": 741,
    "src/essay_writer/engine/ui_writing_sheet.py": 651,
    "src/essay_writer/install/dsh_plugin/bundle.py": 599,
    "src/essay_writer/install/first_run_install.py": 960,
    "src/essay_writer/install/keys_dialog_win.py": 644,
    "src/essay_writer/install/mac_handoff.py": 916,
    "src/essay_writer/install/mac_keys_dialog.py": 1002,
    "src/essay_writer/install/setup.py": 711,
    "src/essay_writer/install/update.py": 900,
    "src/essay_writer/mcp/common.py": 831,
    "src/essay_writer/mcp/confirm_mw.py": 595,
    "src/essay_writer/mcp/server_vnext.py": 794,
    "src/essay_writer/mcp/tool_intake.py": 531,
    "src/essay_writer/mcp/tool_research.py": 715,
    "src/essay_writer/mcp/tool_system.py": 625,
    "src/essay_writer/mcp/transactions.py": 608,
    "src/essay_writer/research/downloads.py": 1319,
    "src/essay_writer/research/min_sources.py": 617,
    "src/essay_writer/research/research.py": 1217,
    "src/essay_writer/research/safe_url.py": 1187,
    "src/essay_writer/research/saved_sources.py": 873,
    "src/essay_writer/research/search.py": 1426,
    "src/essay_writer/research/sources.py": 991,
    "src/essay_writer/word/docx_primitives.py": 1110,
    "src/essay_writer/word/essay_draft.py": 907,
    "src/essay_writer/word/writing_sheet.py": 675,
    "src/essay_writer/word/writing_sheet_extract.py": 595,
    "src/essay_writer/workspace/durable.py": 756,
    "src/essay_writer/workspace/files.py": 890,
    "src/essay_writer/workspace/paths.py": 1066,
    "src/essay_writer/workspace/sequence_handoff.py": 1207,
    "src/essay_writer/workspace/vnext_projects.py": 766,
}


def count_nonblank_lines(text: str) -> int:
    """Count non-blank lines in Python source text (comments count toward the limit)."""
    return sum(1 for line in text.splitlines() if line.strip())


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


def _check_pinned_file_ceiling(
    rel: str,
    line_count: int,
    ceiling: int,
    *,
    max_lines: int,
    strict_no_stale: bool,
    kind_label: str,
    table_name: str,
    growth_hint: str,
) -> list[str]:
    if ceiling <= max_lines:
        return [
            f"INVALID {kind_label} CEILING: {rel} (ceiling {ceiling} <= {max_lines}; "
            f"remove it from {table_name} in tools/check_file_sizes.py)"
        ]
    if line_count > ceiling:
        return [
            f"OVERSIZED {kind_label} FILE: {rel} has {line_count} lines "
            f"(ceiling {ceiling}; grew by {line_count - ceiling}). {growth_hint}"
        ]
    if strict_no_stale and line_count < ceiling:
        if line_count <= max_lines:
            return [
                f"STALE {kind_label} CEILING: {rel} now has {line_count} lines "
                f"(<= {max_lines}). Remove its entry from {table_name} "
                "in tools/check_file_sizes.py."
            ]
        return [
            f"STALE {kind_label} CEILING: {rel} now has {line_count} lines "
            f"(ceiling {ceiling}). Lower {table_name}[{rel!r}] to "
            f"{line_count} in tools/check_file_sizes.py."
        ]
    return []


def _check_file_sizes_with_total(
    root: Path,
    *,
    max_lines: int = MAX_LINES,
    legacy_ceilings: Mapping[str, int] | None = None,
    cohesive_ceilings: Mapping[str, int] | None = None,
    max_total_lines: int | None = None,
    strict_no_stale: bool = True,
) -> tuple[list[str], int]:
    ceilings = LEGACY_FILE_CEILINGS if legacy_ceilings is None else legacy_ceilings
    if cohesive_ceilings is None:
        cohesive = COHESIVE_SCHEMA_FILES if legacy_ceilings is None else {}
    else:
        cohesive = cohesive_ceilings
    effective_total_ceiling = (
        MAX_TOTAL_SRC_LINES
        if (max_total_lines is None and legacy_ceilings is None and cohesive_ceilings is None)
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

    overlap = set(ceilings) & set(cohesive)
    for rel in sorted(overlap):
        violations.append(
            f"CEILING TABLE OVERLAP: {rel} appears in both LEGACY_FILE_CEILINGS "
            "and COHESIVE_SCHEMA_FILES in tools/check_file_sizes.py. "
            "Keep it in only one table."
        )

    seen: set[str] = set()
    total_lines = 0

    for rel, text in files:
        line_count = count_nonblank_lines(text)
        total_lines += line_count
        seen.add(rel)

        if rel in overlap:
            continue
        if rel in ceilings:
            violations.extend(
                _check_pinned_file_ceiling(
                    rel,
                    line_count,
                    ceilings[rel],
                    max_lines=max_lines,
                    strict_no_stale=strict_no_stale,
                    kind_label="LEGACY",
                    table_name="LEGACY_FILE_CEILINGS",
                    growth_hint="Extract new logic into a focused sibling module instead of growing a legacy file.",
                )
            )
        elif rel in cohesive:
            violations.extend(
                _check_pinned_file_ceiling(
                    rel,
                    line_count,
                    cohesive[rel],
                    max_lines=max_lines,
                    strict_no_stale=strict_no_stale,
                    kind_label="COHESIVE SCHEMA",
                    table_name="COHESIVE_SCHEMA_FILES",
                    growth_hint="Keep cohesive schema growth bounded or ask for explicit maintainer approval.",
                )
            )
        elif line_count > max_lines:
            violations.append(
                f"FILE TOO LARGE: {rel} has {line_count} lines (max {max_lines}). "
                f"Split into focused modules <= {max_lines} lines each."
            )

    if strict_no_stale:
        for rel in sorted(ceilings):
            if rel not in seen and rel not in overlap:
                violations.append(
                    f"STALE LEGACY CEILING: {rel} does not match an active non-excluded src/ file. "
                    "Remove its entry from LEGACY_FILE_CEILINGS in tools/check_file_sizes.py."
                )
        for rel in sorted(cohesive):
            if rel not in seen and rel not in overlap:
                violations.append(
                    f"STALE COHESIVE SCHEMA CEILING: {rel} does not match an active non-excluded src/ file. "
                    "Remove its entry from COHESIVE_SCHEMA_FILES in tools/check_file_sizes.py."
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
    cohesive_ceilings: Mapping[str, int] | None = None,
    max_total_lines: int | None = None,
    strict_no_stale: bool = True,
) -> list[str]:
    """Return human-readable violations for ``src/`` Python file-size policy."""
    violations, _ = _check_file_sizes_with_total(
        root,
        max_lines=max_lines,
        legacy_ceilings=legacy_ceilings,
        cohesive_ceilings=cohesive_ceilings,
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
        f"max {MAX_LINES} lines/file, {len(LEGACY_FILE_CEILINGS)} legacy ceilings, "
        f"{len(COHESIVE_SCHEMA_FILES)} cohesive schema files)\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
