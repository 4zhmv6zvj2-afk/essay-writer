"""Read-only diagnostic summary for a single essay sequence version directory.

Inspects ``state.json``, ``tracking/stage.json``, ``sources.json``,
``pdf-read-gaps.json``, ``extracted-text/``, workspace ``debug.log`` /
``incident.jsonl`` tails, and any ``.docx`` deliverables in one bounded call.

    .venv/bin/python tools/inspect_run.py Essay-writer/MOD1004AA/versions/1
    .venv/bin/python tools/inspect_run.py Essay-writer/MOD1004AA/versions/1 --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _load_json(path: Path) -> tuple[Any, str | None]:
    if not path.is_file():
        return None, None
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, json.JSONDecodeError) as exc:
        return None, str(exc)


def _tail_lines(path: Path, limit: int) -> list[str]:
    if limit <= 0 or not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return lines[-limit:]


def _find_workspace_root(version_dir: Path) -> Path | None:
    for parent in (version_dir, *version_dir.parents):
        if (parent / "Essay-writer").is_dir() or (parent / "incident.jsonl").is_file():
            return parent
    return None


def _summarize_sources(data: Any) -> dict[str, Any]:
    entries: list[Any]
    if isinstance(data, dict) and isinstance(data.get("entries"), list):
        entries = data["entries"]
    elif isinstance(data, list):
        entries = data
    else:
        return {"count": 0, "shape": type(data).__name__}
    missing_author = 0
    missing_year = 0
    missing_doi = 0
    short_ids: list[str] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        sid = item.get("short_id") or item.get("id") or item.get("source_id")
        if isinstance(sid, str) and sid:
            short_ids.append(sid)
        if not item.get("author") and not item.get("authors"):
            missing_author += 1
        if not item.get("year"):
            missing_year += 1
        if not item.get("doi"):
            missing_doi += 1
    return {
        "count": len(entries),
        "short_ids": short_ids[:30],
        "missing_author": missing_author,
        "missing_year": missing_year,
        "missing_doi": missing_doi,
    }


def _summarize_docx(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"path": str(path), "size_bytes": path.stat().st_size}
    try:
        from docx import Document
    except ImportError:
        info["error"] = "python-docx not installed"
        return info
    try:
        doc = Document(str(path))
    except Exception as exc:  # noqa: BLE001
        info["error"] = str(exc)
        return info
    non_empty = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    words = sum(len(text.split()) for text in non_empty)
    sections = []
    for idx, sec in enumerate(doc.sections):
        footer_text = " ".join(
            p.text.strip() for p in sec.footer.paragraphs if p.text.strip()
        ).strip()
        header_text = " ".join(
            p.text.strip() for p in sec.header.paragraphs if p.text.strip()
        ).strip()
        sections.append(
            {
                "index": idx,
                "different_first_page": bool(sec.different_first_page_header_footer),
                "header": header_text[:120],
                "footer": footer_text[:120],
            }
        )
    info.update(
        {
            "paragraphs": len(non_empty),
            "approx_words": words,
            "tables": len(doc.tables),
            "sections": sections,
        }
    )
    return info


def inspect_version_dir(
    version_dir: Path,
    *,
    docx_paths: list[Path] | None = None,
    tail: int = 10,
) -> dict[str, Any]:
    """Build a bounded diagnostic summary dictionary for ``version_dir``."""
    vdir = version_dir.resolve()
    state, state_err = _load_json(vdir / "state.json")
    pointer, pointer_err = _load_json(vdir / "tracking" / "stage.json")
    sources, sources_err = _load_json(vdir / "sources.json")
    gaps, gaps_err = _load_json(vdir / "pdf-read-gaps.json")

    extracted_dir = vdir / "extracted-text"
    extracted_files = (
        sorted(p.name for p in extracted_dir.iterdir() if p.is_file())
        if extracted_dir.is_dir()
        else []
    )

    candidate_docx: list[Path] = []
    if docx_paths:
        candidate_docx.extend(p.resolve() for p in docx_paths if p.is_file())
    else:
        candidate_docx.extend(sorted(vdir.glob("*.docx")))

    ws_root = _find_workspace_root(vdir)
    logs: dict[str, list[str]] = {}
    if ws_root is not None:
        for name in ("incident.jsonl", "debug.log"):
            lines = _tail_lines(ws_root / name, tail)
            if lines:
                logs[name] = lines

    summary: dict[str, Any] = {
        "version_dir": str(vdir),
        "workspace_root": str(ws_root) if ws_root is not None else None,
        "state": state if state_err is None else {"error": state_err},
        "stage_pointer": pointer if pointer_err is None else {"error": pointer_err},
        "sources": (
            _summarize_sources(sources)
            if sources is not None and sources_err is None
            else ({"error": sources_err} if sources_err else None)
        ),
        "pdf_read_gaps": gaps if gaps_err is None else {"error": gaps_err},
        "extracted_text_count": len(extracted_files),
        "extracted_text_files": extracted_files[:30],
        "docx": [_summarize_docx(p) for p in candidate_docx],
        "logs_tail": logs,
    }
    return summary


def _format_text(summary: dict[str, Any]) -> str:
    lines = [f"version_dir: {summary['version_dir']}"]
    if summary.get("workspace_root"):
        lines.append(f"workspace_root: {summary['workspace_root']}")
    pointer = summary.get("stage_pointer")
    if isinstance(pointer, dict):
        lines.append(
            f"stage_pointer: current={pointer.get('current')!r} saved={pointer.get('saved')!r}"
        )
    state = summary.get("state")
    if isinstance(state, dict):
        lines.append(f"state keys: {sorted(state.keys())}")
    sources = summary.get("sources")
    if isinstance(sources, dict):
        lines.append(f"sources: {sources}")
    gaps = summary.get("pdf_read_gaps")
    if gaps is not None:
        gap_count = len(gaps) if isinstance(gaps, (list, dict)) else 1
        lines.append(f"pdf_read_gaps: {gap_count} item(s)")
    lines.append(f"extracted_text: {summary['extracted_text_count']} file(s)")
    for doc in summary.get("docx", []):
        lines.append(
            f"docx: {Path(doc['path']).name} "
            f"words~{doc.get('approx_words')} paras={doc.get('paragraphs')} "
            f"tables={doc.get('tables')} sections={len(doc.get('sections', []))}"
        )
    for name, tail_lines in summary.get("logs_tail", {}).items():
        lines.append(f"--- {name} (last {len(tail_lines)}) ---")
        lines.extend(f"  {line[:200]}" for line in tail_lines)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("version_dir", type=Path, help="path to Essay-writer/<module>/versions/<n>")
    parser.add_argument(
        "--docx",
        action="append",
        type=Path,
        default=[],
        help="extra .docx file(s) to inspect",
    )
    parser.add_argument("--tail", type=int, default=10, help="log tail lines per file (default 10)")
    parser.add_argument("--json", action="store_true", help="emit JSON output")
    args = parser.parse_args(argv)
    if not args.version_dir.is_dir():
        sys.stderr.write(f"not a directory: {args.version_dir}\n")
        return 2
    summary = inspect_version_dir(args.version_dir, docx_paths=args.docx or None, tail=args.tail)
    if args.json:
        sys.stdout.write(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    else:
        sys.stdout.write(_format_text(summary) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
