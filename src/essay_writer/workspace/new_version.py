"""Parent to child new version from the edited file.

A copied sequence starts open on stage 1. The writing progress record and the
stage notes are not inherited, open parent or closed. Research and the
papers already on disk stay. The previous final Word file is parked
under reference/. Annotated bibliography researches first, then each saved paper is
kept, dropped, or replaced. A drop removes the list row only. The PDF
stays in uploads and on the Mac. Critical review is skipped only when every
keeper already has a critical note. A keeper is not dug again and is
not put back on the leftovers list. Grok Bot and Grok Build both use
these functions through essay_version_new and essay_stage.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from essay_writer.research.download_state import (
    STATE_NAME as DOWNLOAD_STATE_NAME,
)
from essay_writer.research.download_state import (
    download_state_lock,
    load_download_state,
    save_download_state,
)
from essay_writer.research.saved_sources import (
    has_sources_file,
    prune_dropped_source,
    read_sources_entries,
)
from essay_writer.research.sources import TOKEN_MIN, canonical_doi, same_source
from essay_writer.stages.stage_state import (
    DamagedStageCommit,
    blank_pointer,
    load_pointer,
    write_cloned_pointer,
)
from essay_writer.stages.writing_basics import STAGE_ORDER
from essay_writer.student_voice import say
from essay_writer.workspace.confirm import refuse
from essay_writer.workspace.durable import refuse_repo_write, replace_text
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.paths import (
    confine,
    sequence_dir,
    sequence_write_error,
    work_dir,
    workspace_root,
)
from essay_writer.workspace.roll_forward import (
    as_source,
    keepers,
    read_roll_record,
    roll_forward_lock,
    roll_record_path,
    same_paper,
    write_roll_record,
)
from essay_writer.workspace.roll_forward import (
    load_roll_record as load_record,
)
from essay_writer.workspace.roll_forward import (
    save_roll_record as save_record,
)
from essay_writer.workspace.state import read_folder_state, state_path, update_state

REFERENCE = "reference"
_CHOICES = frozenset({"keep", "drop", "replace"})
_SLUG = re.compile(r"[^a-z0-9]+")
_STAGE_ALIASES: dict[str, str] = {
    "4a": "annotated-bibliography",
    "4b": "critical-review",
}


def _slug(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return _SLUG.sub("-", value.casefold()).strip("-")


def _paper_id(row: dict[str, Any]) -> str:
    for key in ("doi", "url", "path", "title"):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _clean_paper(row: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    paper: dict[str, Any] = {}
    for key in ("doi", "title", "url", "path"):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            paper[key] = value.strip()
    ident = _paper_id(paper)
    if not ident:
        return None
    paper["id"] = ident
    paper["choice"] = None
    return paper


def _papers_on_folder(folder: Path) -> list[dict[str, Any]]:
    data = load_download_state(folder=folder)
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in data.get("papers") or []:
        paper = _clean_paper(raw if isinstance(raw, dict) else {})
        if paper is None or paper["id"] in seen:
            continue
        seen.add(paper["id"])
        found.append(paper)
    return found


def _park_finals(folder: Path) -> list[str]:
    """Move the copied stage-10 final under reference/. The sequence Word file stays.

    annotation.docx and the working sequence file are not the old final.
    Research files stay in output/.
    """
    output = folder / "output"
    if not output.is_dir():
        return []

    reference = folder / REFERENCE
    parked: list[str] = []
    for path in sorted(output.glob("*-10/*-final.docx")):
        if not path.is_file():
            continue
        dest = reference / path.name
        refuse_repo_write(dest)
        if dest.exists() or dest.is_symlink():
            dest = reference / f"{path.stem}-earlier{path.suffix}"
            refuse_repo_write(dest)
            number = 2
            while dest.exists() or dest.is_symlink():
                dest = reference / f"{path.stem}-earlier-{number}{path.suffix}"
                refuse_repo_write(dest)
                number += 1
        reference.mkdir(parents=True, exist_ok=True)
        os.replace(path, dest)
        parked.append(dest.name)
    return parked


def _drop_parent_mac_record(
    folder: Path, *, keep_draft: bool = False, keep_stage7: bool = False
) -> None:
    """The parent's computer paths name that sequence's copies, not the child's."""
    from essay_writer.install.first_run import MAC_DELIVERABLES_NAME

    targets: list[Path] = [folder / MAC_DELIVERABLES_NAME]
    if not keep_stage7:
        targets.append(folder / "tracking" / "stage7.json")
    if not keep_draft:
        from essay_writer.word.saved_draft import draft_json_in

        targets.append(draft_json_in(folder))
        targets.append(folder / "first-draft.md")
    for target in targets:
        if target.is_symlink() or target.is_file():
            target.unlink()


def _park_earlier_word(folder: Path, essay_id: str) -> str | None:
    """Park an inherited sequence Word draft under reference/ when restarting before Stage 6."""
    source = folder / "output" / f"{essay_id}.docx"
    if source.is_symlink() or not source.is_file():
        return None
    reference = folder / REFERENCE
    dest = reference / f"{essay_id}-earlier.docx"
    refuse_repo_write(dest)
    number = 2
    while dest.exists() or dest.is_symlink():
        dest = reference / f"{essay_id}-earlier-{number}.docx"
        refuse_repo_write(dest)
        number += 1
    reference.mkdir(parents=True, exist_ok=True)
    os.replace(source, dest)
    return dest.name


def shape_cloned_child(folder: Path, essay_id: str, *, start_stage: str = "1") -> None:
    """Park the old final and remember papers already on the copied sequence.

    Research in state.json is left as copied. PDFs are not moved. The
    marking table and the brief are outside this folder and are not written.
    The parent's record of Word and zip paths on the computer is not kept.
    When start_stage carries forward past the draft or feedback steps,
    draft.json, first-draft.md, output/<essay_id>.docx, and stage7.json stay on
    the child sequence as needed.
    """
    start_idx = STAGE_ORDER.index(start_stage) if start_stage in STAGE_ORDER else 0
    keep_draft = start_idx >= STAGE_ORDER.index("6")
    keep_stage7 = start_idx >= STAGE_ORDER.index("8")
    carried_past_bib = start_idx > STAGE_ORDER.index("annotated-bibliography")
    _park_finals(folder)
    if not keep_draft:
        _park_earlier_word(folder, essay_id)
    _drop_parent_mac_record(folder, keep_draft=keep_draft, keep_stage7=keep_stage7)
    papers = _papers_on_folder(folder)
    if not papers:
        existing = read_roll_record(folder)
        if existing is not None:
            if existing.get("inherited_locks"):
                existing["essay_id"] = essay_id
                existing["papers"] = []
                write_roll_record(folder, existing)
            else:
                roll_path = roll_record_path(folder)
                if roll_path.is_symlink() or roll_path.is_file():
                    roll_path.unlink()
        return
    if carried_past_bib:
        for paper in papers:
            paper["choice"] = "keep"
    record = read_roll_record(folder) or {}
    record["essay_id"] = essay_id
    record["papers"] = papers
    write_roll_record(folder, record)


def normalize_start_stage(raw: object) -> tuple[str | None, dict[str, Any] | None]:
    """Validate optional start_stage; None resolves to stage '1'."""
    if raw is None:
        return "1", None
    if not isinstance(raw, str) or not raw.strip():
        return None, refuse(
            "version",
            "Send a starting step from 1 to 10, including annotated-bibliography and critical-review.",
            next="Choose Step 1 or an available step from this version.",
        )
    token = raw.strip()
    lowered = token.casefold().replace(" ", "-")
    candidate = _STAGE_ALIASES.get(lowered, lowered if lowered in STAGE_ORDER else token)
    if candidate not in STAGE_ORDER:
        return None, refuse(
            "version",
            "Send a starting step from 1 to 10, including annotated-bibliography and critical-review.",
            next="Choose Step 1 or an available step from this version.",
        )
    return candidate, None


def _read_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def parent_stage9_carry_ready(parent_id: str, parent_folder: Path) -> tuple[bool, str]:
    """True when parent has a verified, unchanged Stage 9 review pass on its Word file."""
    from essay_writer.word.review_state import stored_review_word_hashes, submit_pass_unlocked

    word_path = parent_folder / "output" / f"{parent_id}.docx"
    if not word_path.is_file() or word_path.is_symlink():
        return False, ""
    unlocked = submit_pass_unlocked(parent_id)
    if unlocked.get("unlocked") is not True:
        return False, ""
    word_sha = file_sha256(word_path)
    if word_sha not in stored_review_word_hashes(parent_folder):
        return False, ""
    return True, word_sha


def _start_stage_options(
    child_id: str,
    available: list[str],
    recommended: str,
    genre: str | None,
) -> tuple[list[dict[str, Any]], str]:
    from essay_writer.stages.stage_llm import stage_title

    step1_label = stage_title("1", genre)
    rec_label = stage_title(recommended, genre)
    options: list[dict[str, Any]] = [
        {
            "choice": "start_from_step_1",
            "stage": "1",
            "label": f"Start from Step 1 ({step1_label})",
        },
        {
            "choice": "start_from_recommended",
            "stage": recommended,
            "label": f"Start from the recommended step ({rec_label})",
        },
        {
            "choice": "pick_another_step",
            "stages": [{"stage": stage, "label": stage_title(stage, genre)} for stage in available],
            "label": "Pick another available step",
        },
    ]
    if len(available) <= 1:
        summary = say(f"This starts {child_id} from Step 1 ({step1_label}).")
    else:
        summary = say(
            f"You can start {child_id} from Step 1 ({step1_label}), "
            f"start from the recommended step ({rec_label}), "
            "or pick another available step."
        )
    return options, summary


def inspect_parent_start_options(
    module: str,
    parent_number: int | None,
    *,
    child_id: str,
) -> dict[str, Any]:
    """Inspect a parent sequence read-only to compute available and recommended start stages."""
    from essay_writer.stages.stage_llm import brief_genre

    genre = (
        brief_genre(f"{module}-{parent_number}")
        if parent_number is not None
        else brief_genre(module)
    )
    if parent_number is None:
        fresh_available = ["1"]
        recommended = "1"
        options, summary = _start_stage_options(child_id, fresh_available, recommended, genre)
        return {
            "available_start_stages": fresh_available,
            "recommended_start_stage": recommended,
            "start_stage_options": options,
            "start_stage_summary": summary,
            "parent_saved": [],
            "stage9_unlocked": False,
        }

    parent_id = f"{module}-{parent_number}"
    parent_folder = sequence_dir(module, parent_number)
    try:
        pointer = load_pointer(parent_id)
    except DamagedStageCommit:
        pointer = blank_pointer()
    raw_saved = pointer.get("saved")
    parent_saved_list = (
        [item for item in raw_saved if isinstance(item, str) and item in STAGE_ORDER]
        if isinstance(raw_saved, list)
        else []
    )
    parent_saved_set = set(parent_saved_list)

    state = read_folder_state(parent_folder) or {}
    raw_research = state.get("research")
    research: dict[str, Any] = raw_research if isinstance(raw_research, dict) else {}
    raw_eqr = state.get("eqr")
    eqr: dict[str, Any] = raw_eqr if isinstance(raw_eqr, dict) else {}
    raw_eqr6 = eqr.get("6")
    eqr6: dict[str, Any] = raw_eqr6 if isinstance(raw_eqr6, dict) else {}

    has_sources = has_sources_file(parent_folder)
    has_summary = bool(
        research.get("summary")
        or research.get("full")
        or has_sources
        or (parent_folder / DOWNLOAD_STATE_NAME).is_file()
        or (parent_folder / "tracking" / "annotated-bibliography.md").is_file()
    )
    has_full = bool(
        research.get("full")
        or research.get("summary")
        or has_sources
        or (parent_folder / "tracking" / "critical-review.md").is_file()
    )
    from essay_writer.word.saved_draft import draft_json_in

    has_draft = (
        draft_json_in(parent_folder).is_file() or (parent_folder / "tracking" / "5.md").is_file()
    )
    word_path = parent_folder / "output" / f"{parent_id}.docx"
    has_word = word_path.is_file() and not word_path.is_symlink()
    has_stage7 = (parent_folder / "tracking" / "stage7.json").is_file() or (
        parent_folder / "tracking" / "7.md"
    ).is_file()
    stage6_failed = eqr6.get("verdict") == "FAIL"
    stage9_unlocked, _word_sha = parent_stage9_carry_ready(parent_id, parent_folder)

    available: list[str] = ["1"]
    for idx in range(1, len(STAGE_ORDER)):
        stage = STAGE_ORDER[idx]
        if not all(prev in parent_saved_set for prev in STAGE_ORDER[:idx]):
            break
        if stage == "critical-review" and not has_summary:
            break
        if stage == "5" and not has_full:
            break
        if stage == "6" and not (has_draft or has_word):
            break
        if stage == "7" and (stage6_failed or not (has_draft or has_word)):
            break
        if stage == "8" and (
            stage6_failed or not (has_draft or has_word) or not (has_stage7 or has_word)
        ):
            break
        if stage == "9" and (stage6_failed or not has_word):
            break
        if stage == "10" and not stage9_unlocked:
            break
        available.append(stage)

    recommended = _compute_recommended_stage(
        parent_folder=parent_folder,
        available=available,
        parent_saved_set=parent_saved_set,
        stage6_failed=stage6_failed,
        stage9_unlocked=stage9_unlocked,
    )
    options, summary = _start_stage_options(child_id, available, recommended, genre)
    return {
        "available_start_stages": available,
        "recommended_start_stage": recommended,
        "start_stage_options": options,
        "start_stage_summary": summary,
        "parent_saved": parent_saved_list,
        "stage9_unlocked": stage9_unlocked,
    }


def _compute_recommended_stage(
    *,
    parent_folder: Path,
    available: list[str],
    parent_saved_set: set[str],
    stage6_failed: bool,
    stage9_unlocked: bool,
) -> str:
    """Earliest stage needing attention or resumption on a rolled-forward child."""
    if not parent_saved_set or len(available) <= 1:
        return "1"

    roll = read_roll_record(parent_folder)
    if isinstance(roll, dict):
        papers = [item for item in roll.get("papers") or [] if isinstance(item, dict)]
        if papers:
            has_undecided = any(item.get("choice") not in _CHOICES for item in papers)
            has_replaced = any(item.get("choice") == "replace" for item in papers)
            has_dropped = any(item.get("choice") == "drop" for item in papers)
            kept = [item for item in papers if item.get("choice") == "keep"]
            missing_note = any(
                not _has_critical_note_in_folder(parent_folder, item) for item in kept
            )
            if has_undecided and "annotated-bibliography" in available:
                return "annotated-bibliography"
            if (has_replaced or (kept and missing_note)) and "critical-review" in available:
                return "critical-review"
            if has_dropped:
                if "5" in available:
                    return "5"
                if "critical-review" in available:
                    return "critical-review"

    if stage6_failed and "6" in available:
        return "6"
    if "9" in parent_saved_set and not stage9_unlocked and "9" in available:
        return "9"

    for stage in available:
        if stage not in parent_saved_set:
            return stage
    return available[-1]


def apply_cloned_start_stage(
    folder: Path,
    module: str,
    child: int,
    start_stage: str,
    *,
    kept_notes: dict[str, str],
    review_drafts: dict[str, str] | None = None,
) -> None:
    """Carry forward earlier stage notes and open the child pointer at start_stage."""
    start_idx = STAGE_ORDER.index(start_stage)
    carried = list(STAGE_ORDER[:start_idx])
    for rel, text in kept_notes.items():
        replace_text(folder / rel, text, mkdir=True)
    write_cloned_pointer(folder, module, child, start_stage, carried)
    existing_roll = read_roll_record(folder)
    if isinstance(existing_roll, dict) and isinstance(existing_roll.get("inherited_locks"), list):
        carried_set = frozenset(carried)
        remaining = [
            row
            for row in existing_roll["inherited_locks"]
            if not (isinstance(row, dict) and row.get("stage") in carried_set)
        ]
        if len(remaining) != len(existing_roll["inherited_locks"]):
            updated_roll = dict(existing_roll)
            if remaining:
                updated_roll["inherited_locks"] = remaining
            else:
                updated_roll.pop("inherited_locks", None)
            write_roll_record(folder, updated_roll)
    if review_drafts:
        review_dir = folder / ".drafts" / "essay_review"
        for name, text in review_drafts.items():
            replace_text(review_dir / name, text, mkdir=True)


def _match_paper(papers: list[dict[str, Any]], which: object) -> dict[str, Any] | None:
    if not isinstance(which, str) or not which.strip():
        return None
    probe = {
        "id": which.strip(),
        "doi": which.strip(),
        "url": which.strip(),
        "title": which.strip(),
        "path": which.strip(),
    }
    for paper in papers:
        if paper.get("id") == which.strip() or same_paper(paper, probe):
            return paper
    return None


def public_papers(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(record, dict):
        return []
    shown: list[dict[str, Any]] = []
    for paper in record.get("papers") or []:
        if not isinstance(paper, dict):
            continue
        row = {
            "id": paper.get("id"),
            "choice": paper.get("choice"),
            "reuse_ok": True,
        }
        for key in ("doi", "title", "url", "path"):
            if isinstance(paper.get(key), str):
                row[key] = paper[key]
        shown.append(row)
    return shown


def pending_choice_reason(essay_id: str) -> str | None:
    """Annotated bibliography cannot be saved until each inherited paper has a choice."""
    record = load_record(essay_id)
    if record is None:
        return None
    papers = [item for item in record.get("papers") or [] if isinstance(item, dict)]
    if not papers:
        return None
    if any(item.get("choice") not in _CHOICES for item in papers):
        return (
            "Choose keep, drop, or replace for each saved paper before this step is saved. "
            "Research runs first. A kept paper can be reused."
        )
    return None


def attach_stage_roll(body: dict[str, Any], essay_id: str, stage: str) -> None:
    """Name the annotated bibliography order on a sequence that inherited papers."""
    record = load_record(essay_id)
    if record is None or stage != "annotated-bibliography":
        return
    papers = public_papers(record)
    if not papers:
        return
    body["roll_forward"] = {
        "research_first": True,
        "order": ["research", "keep-drop-replace"],
        "reuse_ok": True,
        "papers": papers,
    }


def _norm_locator(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    cleaned = value.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/").casefold()


def _source_matches_paper(row: dict[str, Any], paper: dict[str, Any]) -> bool:
    probe = as_source(paper)
    paper_loc = _norm_locator(probe.get("path") or probe.get("locator"))
    if paper_loc and not probe.get("locator"):
        probe["locator"] = paper_loc
    row_doi = canonical_doi(row.get("doi"))
    paper_doi = canonical_doi(probe.get("doi"))
    if row_doi and paper_doi and row_doi != paper_doi:
        return False
    if same_source(row, probe):
        return True
    row_loc = _norm_locator(row.get("locator") or row.get("path"))
    if paper_loc and row_loc and paper_loc == row_loc:
        return True
    return same_paper(row, probe)


def _prune_research_state(essay_id: str, paper: dict[str, Any]) -> None:
    """Remove the dropped or replaced paper from this sequence's state.json research lists."""
    if not state_path(essay_id).is_file():
        return

    paper_loc = _norm_locator(paper.get("path") or paper.get("locator"))

    def _prune(state: dict[str, Any]) -> bool:
        research = state.get("research") if isinstance(state, dict) else None
        if not isinstance(research, dict):
            return False
        changed = False
        for depth in ("summary", "full"):
            record = research.get(depth)
            if not isinstance(record, dict):
                continue
            sources = record.get("sources")
            if isinstance(sources, list):
                kept_sources = [
                    item
                    for item in sources
                    if not (isinstance(item, dict) and _source_matches_paper(item, paper))
                ]
                if len(kept_sources) != len(sources):
                    record["sources"] = kept_sources
                    changed = True
            files = record.get("files")
            if isinstance(files, list) and paper_loc:
                kept_files = [
                    item
                    for item in files
                    if not (
                        isinstance(item, dict)
                        and _norm_locator(item.get("locator") or item.get("path")) == paper_loc
                    )
                ]
                if len(kept_files) != len(files):
                    record["files"] = kept_files
                    changed = True
        return changed

    update_state(essay_id, _prune)


def _unlist(essay_id: str, paper: dict[str, Any]) -> None:
    """Take the paper off the child sequence's lists. Do not delete the shared PDF."""
    with download_state_lock(essay_id):
        state = load_download_state(essay_id)
        state["papers"] = [
            item
            for item in state.get("papers") or []
            if isinstance(item, dict) and not same_paper(item, paper)
        ]
        save_download_state(essay_id, state)
    prune_dropped_source(essay_id, paper)
    _prune_research_state(essay_id, paper)


def _file_still_there(paper: dict[str, Any]) -> bool:
    raw = paper.get("path")
    if not isinstance(raw, str) or not raw.strip():
        return False

    text = raw.strip()
    candidate = Path(text)
    if candidate.is_absolute():
        return False
    raw_target = workspace_root() / text
    try:
        if raw_target.is_symlink():
            return False
        path = confine(workspace_root(), text)
    except (OSError, ValueError):
        return False
    return not path.is_symlink() and path.is_file()


def _saved_source_papers(essay_id: str) -> list[dict[str, Any]]:
    """Convert saved entries in sources.json into roll-forward paper rows."""
    entries = read_sources_entries(work_dir(essay_id))
    if not entries:
        return []
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in entries:
        row: dict[str, Any] = dict(raw)
        if not row.get("path") and isinstance(row.get("locator"), str):
            row["path"] = row["locator"]
        paper = _clean_paper(row)
        if paper is None or paper["id"] in seen:
            continue
        seen.add(paper["id"])
        found.append(paper)
    return found


def choose_paper(essay_id: str, choice: object) -> dict[str, Any]:
    """Record keep, drop, or replace. Drop unlists. The PDF stays."""

    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then try updating your papers again.",
        )
    from essay_writer.workspace.confirm import guard_write_door
    from essay_writer.workspace.state import record_damage_refusal

    blocked = guard_write_door(work_dir(essay_id))
    if blocked:
        return blocked
    damaged = record_damage_refusal(essay_id)
    if damaged:
        return damaged
    if load_pointer(essay_id).get("closed"):
        return refuse(
            "papers",
            "This sequence is closed. Open a new sequence to choose papers.",
            next="Start a new version first, then choose which papers to keep, drop, or replace.",
        )
    if not isinstance(choice, dict):
        return refuse(
            "papers",
            "Name the paper and whether to keep, drop, or replace it.",
            next="Name the paper and say whether to keep, drop, or replace it, then try again.",
        )
    decision = choice.get("choice")
    if decision not in _CHOICES:
        return refuse(
            "papers", "choice must be keep, drop, or replace.", next="Send keep, drop, or replace."
        )
    which = choice.get("paper") or choice.get("id") or choice.get("doi") or choice.get("url")
    with roll_forward_lock(essay_id):
        record = load_record(essay_id)
        saved_papers = _saved_source_papers(essay_id)
        if record is None and not saved_papers:
            return refuse(
                "papers",
                "This sequence has no saved papers to keep, drop, or replace.",
                next="Gather or upload sources first, or continue without choosing papers to keep, drop, or replace.",
            )
        if record is None:
            record = {"essay_id": essay_id, "papers": []}
        else:
            record.setdefault("essay_id", essay_id)
        papers = [item for item in record.get("papers") or [] if isinstance(item, dict)]
        paper = _match_paper(papers, which)
        if paper is None and saved_papers:
            matched_source = _match_paper(saved_papers, which)
            if matched_source is not None:
                papers.append(matched_source)
                paper = matched_source
        if paper is None:
            return refuse(
                "papers",
                "That paper is not on this sequence.",
                next="Choose a paper that is on this sequence.",
            )
        before = {key: paper.get(key) for key in ("doi", "title", "url", "path")}
        paper["choice"] = decision
        if decision in {"drop", "replace"}:
            _unlist(essay_id, paper)
        for key, value in before.items():
            if value is None:
                paper.pop(key, None)
            else:
                paper[key] = value
        record["papers"] = papers
        save_record(essay_id, record)
        public = public_papers(record)
    return {
        "ok": True,
        "essay_id": essay_id,
        "choice": decision,
        "unlisted": decision != "keep",
        "file_kept": _file_still_there(paper) or decision == "keep",
        "paper": {
            "id": paper.get("id"),
            "doi": paper.get("doi"),
            "title": paper.get("title"),
            "url": paper.get("url"),
            "path": paper.get("path"),
            "choice": decision,
        },
        "papers": public,
    }


_CRITICAL_MARKER = re.compile(r"(?im)^\s*critical note\b")


def _has_critical_note_in_folder(root: Path, paper: dict[str, Any]) -> bool:
    folder = root / "output" / "reviews"
    if not folder.is_dir():
        return False
    tokens: list[str] = []
    for key in ("id", "doi", "title", "url"):
        value = paper.get(key)
        if isinstance(value, str) and value.strip():
            tokens.append(value.strip())
    slugs = [_slug(token) for token in tokens if len(_slug(token)) >= TOKEN_MIN]
    for path in folder.glob("*.md"):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if not text.strip() or _CRITICAL_MARKER.search(text) is None:
            continue
        hay = text.casefold()
        name = _slug(path.stem)
        if any(token.casefold() in hay for token in tokens if len(token) >= TOKEN_MIN):
            return True
        if any(slug and (slug == name or slug in name) for slug in slugs):
            return True
    return False


def has_critical_note(essay_id: str, paper: dict[str, Any]) -> bool:
    """True when a review markdown has a Critical note marker and names this paper.

    A non-empty file that only names the paper does not count. The marker is
    the structural line. The model name on that line is not required.
    """

    return _has_critical_note_in_folder(work_dir(essay_id), paper)


def four_b_action(essay_id: str) -> str | None:
    """skip only when every keeper already has a critical note.

    A keeper or a replacement without a note still runs critical review research.
    A sequence with no inherited papers is unchanged.
    """
    record = load_record(essay_id)
    if record is None:
        return None
    papers = [item for item in record.get("papers") or [] if isinstance(item, dict)]
    if not papers:
        return None
    if any(item.get("choice") not in _CHOICES for item in papers):
        return "research"
    kept = [item for item in papers if item.get("choice") == "keep"]
    replaced = [item for item in papers if item.get("choice") == "replace"]
    if not kept or replaced:
        return "research"
    if all(has_critical_note(essay_id, item) for item in kept):
        return "skip"
    return "research"


def omit_keepers_from_card(essay_id: str, card: dict[str, Any]) -> dict[str, Any]:
    """A kept paper is not dug again. Its recorded doi, title, and url stay."""
    kept = keepers(essay_id)
    if not kept:
        return card

    def held(row: dict[str, Any]) -> bool:
        return any(same_paper(row, paper) for paper in kept)

    for bucket in ("openalex", "consensus"):
        block = card.get(bucket)
        if isinstance(block, dict) and isinstance(block.get("hits"), list):
            block["hits"] = [
                hit for hit in block["hits"] if not (isinstance(hit, dict) and held(hit))
            ]
    unpaywall = card.get("unpaywall")
    if isinstance(unpaywall, list):
        card["unpaywall"] = [row for row in unpaywall if not (isinstance(row, dict) and held(row))]
    return card
